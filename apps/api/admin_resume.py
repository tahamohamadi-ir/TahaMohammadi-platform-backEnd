"""Admin API for structured, editable ``ResumeDocument`` records."""

from __future__ import annotations

from datetime import UTC, datetime

from django.utils import timezone
from ninja import Router, Schema

from apps.api.admin_common import (
    AdminError,
    _audit_log,
    _check_csrf,
    _require_admin_otp,
)
from apps.content.models import ResumeDocument, ResumeVariant
from apps.rebuild.services import enqueue_publication_job

admin_resume_router = Router()

VALID_VARIANTS = frozenset(choice for choice, _ in ResumeVariant.choices)
VALID_LOCALES = frozenset({"fa", "en"})
VALID_STATUSES = frozenset({"draft", "review", "published", "archived"})


def _fmt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    text = dt.isoformat()
    if dt.microsecond:
        text = text[:23] + text[26:]
    if text.endswith("+00:00"):
        text = text.removesuffix("+00:00") + "Z"
    return text


def _matches_if_match(header: str | None, current: datetime) -> bool:
    raw = (header or "").strip().strip('"')
    if not raw:
        return False
    try:
        expected = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if expected.tzinfo is None:
        return False
    return expected.astimezone(UTC).replace(
        microsecond=(expected.microsecond // 1000) * 1000
    ) == current.astimezone(UTC).replace(microsecond=(current.microsecond // 1000) * 1000)


class ResumeSummaryOut(Schema):
    id: int
    variant: str
    locale: str
    title: str
    status: str
    updatedAt: str
    publishedAt: str | None = None


class ResumeDetailOut(ResumeSummaryOut):
    data: dict


class ResumeUpsertIn(Schema):
    title: str | None = None
    data: dict | None = None
    status: str | None = None


def _serialize(doc: ResumeDocument) -> dict:
    return {
        "id": doc.pk,
        "variant": doc.variant,
        "locale": doc.locale,
        "title": doc.title,
        "status": doc.status,
        "data": doc.data if isinstance(doc.data, dict) else {},
        "updatedAt": _fmt(doc.updated_at) or "",
        "publishedAt": _fmt(doc.published_at),
    }


def _check_coords(variant: str, locale: str) -> None:
    if variant not in VALID_VARIANTS:
        raise AdminError(400, "VALIDATION", f"Invalid variant '{variant}'.")
    if locale not in VALID_LOCALES:
        raise AdminError(400, "VALIDATION", f"Invalid locale '{locale}'.")


@admin_resume_router.get("", response=list[ResumeSummaryOut], summary="List structured resumes.")
def list_resumes(request):
    _require_admin_otp(request)
    rows = ResumeDocument.objects.all().order_by("variant", "locale")
    return [
        {
            "id": r.pk,
            "variant": r.variant,
            "locale": r.locale,
            "title": r.title,
            "status": r.status,
            "updatedAt": _fmt(r.updated_at) or "",
            "publishedAt": _fmt(r.published_at),
        }
        for r in rows
    ]


@admin_resume_router.get(
    "/{variant}/{locale}",
    response=ResumeDetailOut,
    summary="Fetch a structured resume document.",
)
def get_resume(request, variant: str, locale: str):
    _require_admin_otp(request)
    _check_coords(variant, locale)
    doc = ResumeDocument.objects.filter(variant=variant, locale=locale).first()
    if doc is None:
        raise AdminError(404, "NOT_FOUND", "Resume document not found.")
    return _serialize(doc)


@admin_resume_router.put(
    "/{variant}/{locale}",
    response=ResumeDetailOut,
    summary="Create or update a structured resume document.",
)
def upsert_resume(request, variant: str, locale: str, payload: ResumeUpsertIn):
    _require_admin_otp(request)
    _check_csrf(request)
    _check_coords(variant, locale)

    if payload.status is not None and payload.status not in VALID_STATUSES:
        raise AdminError(400, "VALIDATION", f"Invalid status '{payload.status}'.")

    doc = ResumeDocument.objects.filter(variant=variant, locale=locale).first()
    if doc is None:
        title = (payload.title or f"{variant.title()} CV ({locale.upper()})").strip()
        if not title:
            raise AdminError(400, "VALIDATION", "title must not be empty.")
        status = payload.status or "draft"
        doc = ResumeDocument.objects.create(
            variant=variant,
            locale=locale,
            title=title,
            data=payload.data if isinstance(payload.data, dict) else {},
            status=status,
            published_at=timezone.now() if status == "published" else None,
        )
        _audit_log(
            request,
            action="resume.create",
            model_name="resumedocument",
            object_id=str(doc.pk),
            detail=f"Created {variant}/{locale} ({status})",
        )
    else:
        if not _matches_if_match(request.headers.get("If-Match"), doc.updated_at):
            raise AdminError(409, "STALE_REVISION", "Resume was modified; reload before saving.")
        if payload.title is not None:
            title = payload.title.strip()
            if not title:
                raise AdminError(400, "VALIDATION", "title must not be empty.")
            doc.title = title
        if payload.data is not None:
            doc.data = payload.data
            if doc.status == "published" and payload.status != "published":
                doc.status = "draft"
        if payload.status is not None:
            doc.status = payload.status
            if payload.status == "published" and doc.published_at is None:
                doc.published_at = timezone.now()
        doc.save()
        _audit_log(
            request,
            action="resume.update",
            model_name="resumedocument",
            object_id=str(doc.pk),
            detail=f"Updated {variant}/{locale} ({doc.status})",
        )

    if doc.status == "published":
        enqueue_publication_job(
            locale=locale,
            requested_revision=_fmt(doc.updated_at) or "",
            affected_paths=[f"/{locale}/cv/"],
            removal_state="not_requested",
        )
    return _serialize(doc)
