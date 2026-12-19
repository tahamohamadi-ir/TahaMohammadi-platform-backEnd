"""Public read-only API & on-demand export for published ``ResumeDocument`` records."""

from __future__ import annotations

import json

from django.http import HttpResponse
from ninja import Router, Schema

from apps.content.models import ResumeDocument, ResumeVariant
from apps.content.resume_export import render_resume_html, render_resume_markdown

public_resume_router = Router()

VALID_VARIANTS = frozenset(choice for choice, _ in ResumeVariant.choices)
VALID_LOCALES = frozenset({"fa", "en"})


class PublicResumeOut(Schema):
    variant: str
    locale: str
    title: str
    updatedAt: str
    data: dict


def _published_qs(locale: str):
    return ResumeDocument.objects.filter(locale=locale, status="published").order_by("variant")


@public_resume_router.get("/v1/cv/{locale}", response=list[PublicResumeOut])
def list_public_resumes(request, locale: str):
    if locale not in VALID_LOCALES:
        return []
    return [
        {
            "variant": r.variant,
            "locale": r.locale,
            "title": r.title,
            "updatedAt": r.updated_at.isoformat(),
            "data": r.data if isinstance(r.data, dict) else {},
        }
        for r in _published_qs(locale)
    ]


@public_resume_router.get("/v1/cv/{locale}/{variant}", response={200: PublicResumeOut, 404: dict})
def get_public_resume(request, locale: str, variant: str):
    if locale not in VALID_LOCALES or variant not in VALID_VARIANTS:
        return 404, {"detail": "Resume not found."}
    doc = _published_qs(locale).filter(variant=variant).first()
    if doc is None:
        return 404, {"detail": "Resume not found."}
    return 200, {
        "variant": doc.variant,
        "locale": doc.locale,
        "title": doc.title,
        "updatedAt": doc.updated_at.isoformat(),
        "data": doc.data if isinstance(doc.data, dict) else {},
    }


@public_resume_router.get("/v1/cv/{locale}/{variant}/export")
def export_public_resume(
    request,
    locale: str,
    variant: str,
    format: str = "html",
    print: str = "0",
):
    if locale not in VALID_LOCALES or variant not in VALID_VARIANTS:
        return HttpResponse("Not found", status=404, content_type="text/plain; charset=utf-8")
    doc = _published_qs(locale).filter(variant=variant).first()
    if doc is None:
        return HttpResponse("Not found", status=404, content_type="text/plain; charset=utf-8")
    data = doc.data if isinstance(doc.data, dict) else {}
    fmt = (format or "html").lower()
    base_name = f"Taha-Mohammadi-CV-{variant}-{locale}"

    if fmt == "json":
        body = json.dumps(
            {
                "variant": doc.variant,
                "locale": doc.locale,
                "title": doc.title,
                "updatedAt": doc.updated_at.isoformat(),
                "data": data,
            },
            ensure_ascii=False,
            indent=2,
        )
        resp = HttpResponse(body, content_type="application/json; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="{base_name}.json"'
        return resp

    if fmt in ("md", "markdown"):
        body = render_resume_markdown(data, title=doc.title, locale=doc.locale)
        resp = HttpResponse(body, content_type="text/markdown; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="{base_name}.md"'
        return resp

    body = render_resume_html(
        data,
        title=doc.title,
        locale=doc.locale,
        auto_print=str(print).strip() in ("1", "true", "yes"),
    )
    return HttpResponse(body, content_type="text/html; charset=utf-8")
