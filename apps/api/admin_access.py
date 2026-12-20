"""Admin access policies, plans, cohorts and entitlements — ``/api/v1/admin/*`` (ADR-0013)."""

from __future__ import annotations

import datetime
import json

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from ninja import Router

from apps.access.evaluator import (
    AccessTarget,
    candidate_chain,
    evaluate_access,
    evaluate_many,
    grant_entitlement,
)
from apps.access.models import (
    AccessMode,
    AccessPolicy,
    DeniedVisibility,
    Entitlement,
    EntitlementEffect,
    EntitlementSource,
    MemberGroup,
    MemberGroupMembership,
    Plan,
    PreviewMode,
    TargetType,
)
from apps.api.admin_common import (
    NOT_FOUND,
    VALIDATION,
    AdminError,
    _audit_log,
    _check_csrf,
    _require_admin_otp,
)
from apps.content.models import Article, Book, Chapter, Course, Lesson, Project
from apps.membership.models import Account

admin_access_router = Router(tags=["access"])


def _json_body(request) -> dict:
    try:
        parsed = json.loads(request.body or b"{}")
    except ValueError:
        raise AdminError(400, VALIDATION, "Invalid JSON body.") from None
    if not isinstance(parsed, dict):
        raise AdminError(400, VALIDATION, "A JSON object is required.")
    return parsed


def _parse_iso_dt(raw: object, field_name: str) -> datetime.datetime | None:
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise AdminError(400, VALIDATION, f"Invalid {field_name}.", {field_name: ["invalid"]})
    try:
        dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise AdminError(
            400, VALIDATION, f"Invalid {field_name}.", {field_name: ["invalid"]}
        ) from None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, datetime.UTC)
    return dt


def _policy_out(row: AccessPolicy) -> dict:
    return {
        "id": row.pk,
        "targetType": row.target_type,
        "targetKey": row.target_key,
        "accessMode": row.access_mode,
        "previewMode": row.preview_mode,
        "previewBlocks": row.preview_blocks,
        "deniedVisibility": row.denied_visibility,
        "creditCost": row.credit_cost,
        "requiredPlanSlugs": list(row.required_plan_slugs or []),
        "isActive": row.is_active,
        "note": row.note,
        "updatedAt": row.updated_at.isoformat(),
    }


def _plan_out(row: Plan) -> dict:
    return {
        "id": row.pk,
        "slug": row.slug,
        "titleFa": row.title_fa,
        "titleEn": row.title_en,
        "descriptionFa": row.description_fa,
        "descriptionEn": row.description_en,
        "includedScopes": list(row.included_scopes or []),
        "monthlyCreditGrant": row.monthly_credit_grant,
        "durationDays": row.duration_days,
        "priceIrt": row.price_irt,
        "priceUsdCents": row.price_usd_cents,
        "isActive": row.is_active,
        "sortOrder": row.sort_order,
        "updatedAt": row.updated_at.isoformat(),
    }


def _group_out(row: MemberGroup, member_count: int | None = None) -> dict:
    return {
        "id": row.pk,
        "slug": row.slug,
        "nameFa": row.name_fa,
        "nameEn": row.name_en,
        "description": row.description,
        "isActive": row.is_active,
        "memberCount": member_count if member_count is not None else row.memberships.count(),
        "createdAt": row.created_at.isoformat(),
    }


def _entitlement_out(row: Entitlement) -> dict:
    now = timezone.now()
    return {
        "id": row.pk,
        "accountId": row.account_id,
        "groupId": row.group_id,
        "groupSlug": row.group.slug if row.group else None,
        "planId": row.plan_id,
        "planSlug": row.plan.slug if row.plan else None,
        "scopeType": row.scope_type,
        "scopeKey": row.scope_key,
        "source": row.source,
        "effect": row.effect,
        "quotaTotal": row.quota_total,
        "quotaUsed": row.quota_used,
        "quotaRemaining": row.quota_remaining,
        "startsAt": row.starts_at.isoformat() if row.starts_at else None,
        "expiresAt": row.expires_at.isoformat() if row.expires_at else None,
        "revokedAt": row.revoked_at.isoformat() if row.revoked_at else None,
        "isActive": row.is_currently_valid(now),
        "reason": row.reason,
        "createdAt": row.created_at.isoformat(),
    }


# ---------------------------------------------------------------------------
# Policies & Course Inheritance Tree
# ---------------------------------------------------------------------------


@admin_access_router.get("/access/policies", summary="List access policies")
def list_policies(request):
    _require_admin_otp(request)
    qs = AccessPolicy.objects.all()
    t_type = (request.GET.get("targetType") or "").strip()
    if t_type:
        qs = qs.filter(target_type=t_type)
    mode = (request.GET.get("accessMode") or "").strip()
    if mode:
        qs = qs.filter(access_mode=mode)
    query = (request.GET.get("q") or "").strip()
    if query:
        qs = qs.filter(Q(target_key__icontains=query) | Q(note__icontains=query))
    return {"items": [_policy_out(row) for row in qs]}


def _parse_preview_blocks(raw: object, default: int = 2) -> int:
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        raise AdminError(
            400, VALIDATION, "previewBlocks must be an integer between 1 and 20."
        ) from None
    if val < 1 or val > 20:
        raise AdminError(400, VALIDATION, "previewBlocks must be an integer between 1 and 20.")
    return val


@admin_access_router.post(
    "/access/policies",
    response={200: dict},
    summary="Create or upsert an access policy",
)
def upsert_policy(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    t_type = str(payload.get("targetType") or "").strip()
    t_key = str(payload.get("targetKey") or "").strip()
    mode = str(payload.get("accessMode") or AccessMode.PUBLIC).strip()
    preview = str(payload.get("previewMode") or PreviewMode.SUMMARY).strip()
    denied_vis = str(payload.get("deniedVisibility") or DeniedVisibility.SHOW_LOCKED).strip()
    preview_blocks = _parse_preview_blocks(payload.get("previewBlocks"), default=2)

    if t_type not in TargetType.values:
        raise AdminError(400, VALIDATION, "Unknown targetType.", {"targetType": ["invalid"]})
    if not t_key or len(t_key) > 160:
        raise AdminError(400, VALIDATION, "targetKey is required.", {"targetKey": ["invalid"]})
    if mode not in AccessMode.values:
        raise AdminError(400, VALIDATION, "Unknown accessMode.", {"accessMode": ["invalid"]})
    if preview not in PreviewMode.values:
        raise AdminError(400, VALIDATION, "Unknown previewMode.", {"previewMode": ["invalid"]})
    if denied_vis not in DeniedVisibility.values:
        raise AdminError(
            400, VALIDATION, "Unknown deniedVisibility.", {"deniedVisibility": ["invalid"]}
        )

    credit_cost = payload.get("creditCost")
    if credit_cost is not None:
        try:
            credit_cost = int(credit_cost)
            if credit_cost < 0:
                raise ValueError
        except (TypeError, ValueError):
            raise AdminError(
                400, VALIDATION, "creditCost must be >= 0.", {"creditCost": ["invalid"]}
            ) from None

    required_plans = payload.get("requiredPlanSlugs", [])
    if not isinstance(required_plans, list):
        raise AdminError(400, VALIDATION, "requiredPlanSlugs must be a list.")

    row, created = AccessPolicy.objects.update_or_create(
        target_type=t_type,
        target_key=t_key,
        defaults={
            "access_mode": mode,
            "preview_mode": preview,
            "preview_blocks": preview_blocks,
            "denied_visibility": denied_vis,
            "credit_cost": credit_cost,
            "required_plan_slugs": [str(s).strip() for s in required_plans if str(s).strip()],
            "is_active": payload.get("isActive", True) is True,
            "note": str(payload.get("note") or "")[:240],
        },
    )
    _audit_log(
        request,
        action="access.policy_upsert",
        model_name="access.accesspolicy",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> {201 if created else 200} ({t_type}:{t_key}={mode})",
    )
    return {"policy": _policy_out(row)}


@admin_access_router.patch("/access/policies/{int:policy_id}", summary="Update an access policy")
def update_policy(request, policy_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = AccessPolicy.objects.filter(pk=policy_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such access policy.")
    payload = _json_body(request)
    if "accessMode" in payload:
        mode = str(payload["accessMode"] or "")
        if mode not in AccessMode.values:
            raise AdminError(400, VALIDATION, "Unknown accessMode.")
        row.access_mode = mode
    if "previewMode" in payload:
        preview = str(payload["previewMode"] or "")
        if preview not in PreviewMode.values:
            raise AdminError(400, VALIDATION, "Unknown previewMode.")
        row.preview_mode = preview
    if "previewBlocks" in payload:
        row.preview_blocks = _parse_preview_blocks(
            payload["previewBlocks"], default=row.preview_blocks
        )
    if "deniedVisibility" in payload:
        denied_vis = str(payload["deniedVisibility"] or "")
        if denied_vis not in DeniedVisibility.values:
            raise AdminError(400, VALIDATION, "Unknown deniedVisibility.")
        row.denied_visibility = denied_vis
    if "creditCost" in payload:
        row.credit_cost = payload["creditCost"]
    if "requiredPlanSlugs" in payload:
        if not isinstance(payload["requiredPlanSlugs"], list):
            raise AdminError(400, VALIDATION, "requiredPlanSlugs must be a list.")
        row.required_plan_slugs = [
            str(s).strip() for s in payload["requiredPlanSlugs"] if str(s).strip()
        ]
    if "isActive" in payload:
        row.is_active = payload["isActive"] is True
    if "note" in payload:
        row.note = str(payload["note"] or "")[:240]
    row.save()
    _audit_log(
        request,
        action="access.policy_update",
        model_name="access.accesspolicy",
        object_id=str(row.pk),
        detail=f"PATCH {request.path} -> 200",
    )
    return {"policy": _policy_out(row)}


@admin_access_router.delete(
    "/access/policies/{int:policy_id}",
    response={204: None},
    summary="Delete an access policy",
)
def delete_policy(request, policy_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = AccessPolicy.objects.filter(pk=policy_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such access policy.")
    label = f"{row.target_type}:{row.target_key}"
    row.delete()
    _audit_log(
        request,
        action="access.policy_delete",
        model_name="access.accesspolicy",
        object_id=str(policy_id),
        detail=f"DELETE {request.path} -> 204 ({label})",
    )
    return 204, None


@admin_access_router.get("/access/tree", summary="Course/chapter/lesson access inheritance tree")
def access_tree(request):
    _require_admin_otp(request)
    course_slug_filter = (request.GET.get("courseSlug") or "").strip()

    policies = {
        (p.target_type, p.target_key): p for p in AccessPolicy.objects.filter(is_active=True)
    }

    courses_qs = Course.objects.all().order_by("slug", "locale")
    if course_slug_filter:
        courses_qs = courses_qs.filter(slug=course_slug_filter)

    seen_courses: dict[str, Course] = {}
    for c in courses_qs:
        if c.slug not in seen_courses or c.locale == "fa":
            seen_courses[c.slug] = c

    course_items = []
    for slug, course in seen_courses.items():
        c_dec = evaluate_access(None, TargetType.COURSE, slug)
        c_pol = policies.get((TargetType.COURSE, slug))
        chapters_out = []
        chapters = list(course.chapters.order_by("position", "id"))
        lessons = list(
            Lesson.objects.filter(course=course)
            .select_related("chapter")
            .order_by("chapter__position", "position", "id")
        )
        lessons_by_chap: dict[int | None, list[Lesson]] = {}
        for lesson in lessons:
            lessons_by_chap.setdefault(lesson.chapter_id, []).append(lesson)

        for chap in chapters:
            chap_key = f"{slug}/{chap.slug}"
            ch_dec = evaluate_access(None, TargetType.CHAPTER, chap_key)
            ch_pol = policies.get((TargetType.CHAPTER, chap_key))
            chap_lessons = []
            for lesson in lessons_by_chap.get(chap.id, []):
                l_key = f"{slug}/{lesson.slug}"
                l_dec = evaluate_access(None, TargetType.LESSON, l_key, chapter_key=chap_key)
                l_pol = policies.get((TargetType.LESSON, l_key))
                chap_lessons.append(
                    {
                        "targetKey": l_key,
                        "slug": lesson.slug,
                        "title": lesson.title,
                        "effectiveMode": l_dec.access_mode,
                        "inheritedFrom": l_dec.inherited_from,
                        "policy": _policy_out(l_pol) if l_pol else None,
                    }
                )
            chapters_out.append(
                {
                    "targetKey": chap_key,
                    "slug": chap.slug,
                    "title": chap.title,
                    "effectiveMode": ch_dec.access_mode,
                    "inheritedFrom": ch_dec.inherited_from,
                    "policy": _policy_out(ch_pol) if ch_pol else None,
                    "lessons": chap_lessons,
                }
            )
        course_items.append(
            {
                "targetKey": slug,
                "slug": slug,
                "title": course.title,
                "effectiveMode": c_dec.access_mode,
                "inheritedFrom": c_dec.inherited_from,
                "policy": _policy_out(c_pol) if c_pol else None,
                "chapters": chapters_out,
            }
        )

    return {
        "learningSectionPolicy": (
            _policy_out(policies[(TargetType.SECTION, "learning")])
            if (TargetType.SECTION, "learning") in policies
            else None
        ),
        "courses": course_items,
    }


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------


@admin_access_router.get("/plans", summary="List subscription/access plans")
def list_plans(request):
    _require_admin_otp(request)
    return {"items": [_plan_out(p) for p in Plan.objects.all()]}


@admin_access_router.post("/plans", response={201: dict}, summary="Create a plan")
def create_plan(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    slug = str(payload.get("slug") or "").strip().lower()
    title_fa = str(payload.get("titleFa") or "").strip()
    title_en = str(payload.get("titleEn") or "").strip()
    if not slug or not title_fa or not title_en:
        raise AdminError(400, VALIDATION, "slug, titleFa, and titleEn are required.")
    if Plan.objects.filter(slug=slug).exists():
        raise AdminError(409, VALIDATION, "Plan slug already exists.", {"slug": ["taken"]})

    scopes = payload.get("includedScopes") or []
    if not isinstance(scopes, list):
        raise AdminError(400, VALIDATION, "includedScopes must be a list.")

    row = Plan.objects.create(
        slug=slug,
        title_fa=title_fa[:120],
        title_en=title_en[:120],
        description_fa=str(payload.get("descriptionFa") or ""),
        description_en=str(payload.get("descriptionEn") or ""),
        included_scopes=scopes,
        monthly_credit_grant=int(payload.get("monthlyCreditGrant") or 0),
        duration_days=payload.get("durationDays"),
        price_irt=payload.get("priceIrt"),
        price_usd_cents=payload.get("priceUsdCents"),
        is_active=payload.get("isActive", True) is True,
        sort_order=int(payload.get("sortOrder") or 0),
    )
    _audit_log(
        request,
        action="access.plan_create",
        model_name="access.plan",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> 201 ({row.slug})",
    )
    return 201, {"plan": _plan_out(row)}


@admin_access_router.patch("/plans/{int:plan_id}", summary="Update a plan")
def update_plan(request, plan_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = Plan.objects.filter(pk=plan_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such plan.")
    payload = _json_body(request)
    field_map = {
        "titleFa": "title_fa",
        "titleEn": "title_en",
        "descriptionFa": "description_fa",
        "descriptionEn": "description_en",
        "includedScopes": "included_scopes",
        "monthlyCreditGrant": "monthly_credit_grant",
        "durationDays": "duration_days",
        "priceIrt": "price_irt",
        "priceUsdCents": "price_usd_cents",
        "isActive": "is_active",
        "sortOrder": "sort_order",
    }
    for camel, snake in field_map.items():
        if camel in payload:
            setattr(row, snake, payload[camel])
    row.save()
    _audit_log(
        request,
        action="access.plan_update",
        model_name="access.plan",
        object_id=str(row.pk),
        detail=f"PATCH {request.path} -> 200 ({row.slug})",
    )
    return {"plan": _plan_out(row)}


@admin_access_router.delete("/plans/{int:plan_id}", response={204: None}, summary="Delete a plan")
def delete_plan(request, plan_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = Plan.objects.filter(pk=plan_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such plan.")
    slug = row.slug
    row.delete()
    _audit_log(
        request,
        action="access.plan_delete",
        model_name="access.plan",
        object_id=str(plan_id),
        detail=f"DELETE {request.path} -> 204 ({slug})",
    )
    return 204, None


# ---------------------------------------------------------------------------
# Member Groups (Cohorts)
# ---------------------------------------------------------------------------


@admin_access_router.get("/access/groups", summary="List member groups / cohorts")
def list_groups(request):
    _require_admin_otp(request)
    groups = MemberGroup.objects.annotate(member_count=Count("memberships")).order_by("slug")
    return {
        "items": [
            {
                **_group_out(g, member_count=g.member_count),
                "entitlements": [
                    _entitlement_out(e) for e in g.entitlements.select_related("plan", "group")
                ],
            }
            for g in groups
        ]
    }


@admin_access_router.post(
    "/access/groups",
    response={201: dict},
    summary="Create a member group / cohort",
)
def create_group(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    slug = str(payload.get("slug") or "").strip().lower()
    name_fa = str(payload.get("nameFa") or "").strip()
    if not slug or not name_fa:
        raise AdminError(400, VALIDATION, "slug and nameFa are required.")
    if MemberGroup.objects.filter(slug=slug).exists():
        raise AdminError(409, VALIDATION, "Group slug already exists.", {"slug": ["taken"]})
    row = MemberGroup.objects.create(
        slug=slug,
        name_fa=name_fa[:120],
        name_en=str(payload.get("nameEn") or "")[:120],
        description=str(payload.get("description") or ""),
        is_active=payload.get("isActive", True) is True,
    )
    _audit_log(
        request,
        action="access.group_create",
        model_name="access.membergroup",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> 201 ({row.slug})",
    )
    return 201, {"group": _group_out(row, member_count=0)}


@admin_access_router.patch("/access/groups/{int:group_id}", summary="Update a member group")
def update_group(request, group_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = MemberGroup.objects.filter(pk=group_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such group.")
    payload = _json_body(request)
    if "nameFa" in payload:
        row.name_fa = str(payload["nameFa"] or "").strip()[:120]
    if "nameEn" in payload:
        row.name_en = str(payload["nameEn"] or "").strip()[:120]
    if "description" in payload:
        row.description = str(payload["description"] or "")
    if "isActive" in payload:
        row.is_active = payload["isActive"] is True
    row.save()
    _audit_log(
        request,
        action="access.group_update",
        model_name="access.membergroup",
        object_id=str(row.pk),
        detail=f"PATCH {request.path} -> 200",
    )
    return {"group": _group_out(row)}


@admin_access_router.delete(
    "/access/groups/{int:group_id}",
    response={204: None},
    summary="Delete a member group",
)
def delete_group(request, group_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = MemberGroup.objects.filter(pk=group_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such group.")
    slug = row.slug
    row.delete()
    _audit_log(
        request,
        action="access.group_delete",
        model_name="access.membergroup",
        object_id=str(group_id),
        detail=f"DELETE {request.path} -> 204 ({slug})",
    )
    return 204, None


@admin_access_router.post(
    "/access/groups/{int:group_id}/entitlements",
    response={201: dict},
    summary="Grant an entitlement to a whole group",
)
def grant_group_entitlement(request, group_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    group = MemberGroup.objects.filter(pk=group_id).first()
    if group is None:
        raise AdminError(404, NOT_FOUND, "No such group.")
    ent = _create_entitlement_from_payload(request, _json_body(request), group=group)
    _audit_log(
        request,
        action="access.group_entitlement_grant",
        model_name="access.entitlement",
        object_id=str(ent.pk),
        detail=f"POST {request.path} -> 201 ({ent.scope_type}:{ent.scope_key})",
    )
    return 201, {"entitlement": _entitlement_out(ent)}


# ---------------------------------------------------------------------------
# Per-member Entitlements
# ---------------------------------------------------------------------------


def _create_entitlement_from_payload(
    request, payload: dict, *, account: Account | None = None, group: MemberGroup | None = None
) -> Entitlement:
    scope_type = str(payload.get("scopeType") or "").strip()
    scope_key = str(payload.get("scopeKey") or "").strip()
    plan_slug = str(payload.get("planSlug") or "").strip()
    plan: Plan | None = None

    if plan_slug:
        plan = Plan.objects.filter(slug=plan_slug).first()
        if plan is None:
            raise AdminError(404, NOT_FOUND, "No such plan.", {"planSlug": ["not_found"]})
        scope_type = "plan"
        scope_key = plan.slug
    else:
        valid_types = {*TargetType.values, "plan"}
        if scope_type not in valid_types or not scope_key:
            raise AdminError(400, VALIDATION, "Valid scopeType/scopeKey or planSlug is required.")

    quota_total = payload.get("quotaTotal")
    if quota_total is not None:
        try:
            quota_total = int(quota_total)
            if quota_total < 1:
                raise ValueError
        except (TypeError, ValueError):
            raise AdminError(400, VALIDATION, "quotaTotal must be >= 1.") from None

    duration_days = payload.get("durationDays")
    if duration_days is not None:
        try:
            duration_days = int(duration_days)
            if duration_days < 1:
                raise ValueError
        except (TypeError, ValueError):
            raise AdminError(400, VALIDATION, "durationDays must be >= 1.") from None

    expires_at = _parse_iso_dt(payload.get("expiresAt"), "expiresAt")
    reason = str(payload.get("reason") or "").strip()
    effect = str(payload.get("effect") or EntitlementEffect.ALLOW).strip()
    if effect not in EntitlementEffect.values:
        raise AdminError(400, VALIDATION, "Invalid effect.", {"effect": ["invalid"]})

    return grant_entitlement(
        account=account,
        group=group,
        plan=plan,
        scope_type=scope_type,
        scope_key=scope_key,
        source=EntitlementSource.ADMIN,
        effect=effect,
        quota_total=quota_total,
        duration_days=duration_days,
        expires_at=expires_at,
        granted_by=request.user,
        reason=reason,
    )


@admin_access_router.get(
    "/members/{int:member_id}/entitlements",
    summary="List a member's entitlements",
)
def list_member_entitlements(request, member_id: int):
    _require_admin_otp(request)
    account = Account.objects.filter(pk=member_id).first()
    if account is None:
        raise AdminError(404, NOT_FOUND, "No such member.")
    memberships = list(
        MemberGroupMembership.objects.filter(account=account).select_related("group")
    )
    group_ids = [m.group_id for m in memberships]
    owner_q = Q(account=account)
    if group_ids:
        owner_q |= Q(group_id__in=group_ids)
    rows = (
        Entitlement.objects.filter(owner_q).select_related("plan", "group").order_by("-created_at")
    )
    return {
        "groups": [
            {
                "id": m.group_id,
                "slug": m.group.slug,
                "nameFa": m.group.name_fa,
                "nameEn": m.group.name_en,
                "role": m.role,
            }
            for m in memberships
        ],
        "items": [_entitlement_out(r) for r in rows],
    }


@admin_access_router.post(
    "/members/{int:member_id}/entitlements",
    response={201: dict},
    summary="Grant an entitlement to a member",
)
def grant_member_entitlement(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = Account.objects.filter(pk=member_id).first()
    if account is None:
        raise AdminError(404, NOT_FOUND, "No such member.")
    ent = _create_entitlement_from_payload(request, _json_body(request), account=account)
    _audit_log(
        request,
        action="member.entitlement_grant",
        model_name="access.entitlement",
        object_id=str(ent.pk),
        detail=f"POST {request.path} -> 201 ({ent.scope_type}:{ent.scope_key})",
    )
    return 201, {"entitlement": _entitlement_out(ent)}


@admin_access_router.delete(
    "/members/{int:member_id}/entitlements/{int:entitlement_id}",
    response={204: None},
    summary="Revoke a member's entitlement",
)
def revoke_member_entitlement(request, member_id: int, entitlement_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = Entitlement.objects.filter(pk=entitlement_id, account_id=member_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such member entitlement.")
    if row.revoked_at is None:
        row.revoked_at = timezone.now()
        row.save(update_fields=["revoked_at", "updated_at"])
    _audit_log(
        request,
        action="member.entitlement_revoke",
        model_name="access.entitlement",
        object_id=str(row.pk),
        detail=f"DELETE {request.path} -> 204",
    )
    return 204, None


# ---------------------------------------------------------------------------
# Unified Access Catalog, Item Inspector, Group Detail & Bulk Operations
# ---------------------------------------------------------------------------


def _pair_titles(rows, key_fn):
    """Merge fa/en titles keyed by locale-independent targetKey."""
    merged: dict[str, dict] = {}
    for row in rows:
        key = key_fn(row)
        entry = merged.setdefault(key, {"titleFa": "", "titleEn": "", "obj": row})
        if row.locale == "fa":
            entry["titleFa"] = row.title
            entry["obj"] = row
        elif row.locale == "en":
            entry["titleEn"] = row.title
    return merged


@admin_access_router.get(
    "/access/catalog",
    summary="Unified content access catalog across all gated content types",
)
def access_catalog(request):
    _require_admin_otp(request)
    type_filter = (request.GET.get("type") or "").strip().lower()
    query = (request.GET.get("q") or "").strip().lower()

    policies = {
        (p.target_type, p.target_key): p for p in AccessPolicy.objects.filter(is_active=True)
    }
    now = timezone.now()
    active_ents = list(
        Entitlement.objects.filter(revoked_at__isnull=True, starts_at__lte=now).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now)
        )
    )
    counts_by_scope: dict[tuple[str, str], dict[str, int]] = {}
    for ent in active_ents:
        bucket = counts_by_scope.setdefault(
            (ent.scope_type, ent.scope_key), {"allow": 0, "deny": 0}
        )
        if ent.effect == EntitlementEffect.DENY:
            bucket["deny"] += 1
        else:
            bucket["allow"] += 1

    raw_items: list[dict] = []

    if not type_filter or type_filter in ("course", "courses"):
        for slug, info in _pair_titles(
            Course.objects.all().order_by("slug", "locale"), lambda r: r.slug
        ).items():
            raw_items.append(
                {
                    "targetType": TargetType.COURSE,
                    "targetKey": slug,
                    "parentKey": "",
                    "chapterKey": None,
                    "titleFa": info["titleFa"] or info["titleEn"],
                    "titleEn": info["titleEn"] or info["titleFa"],
                }
            )

    if not type_filter or type_filter in ("chapter", "chapters"):
        for chap in Chapter.objects.select_related("course").order_by(
            "course__slug", "position", "slug"
        ):
            key = f"{chap.course.slug}/{chap.slug}"
            raw_items.append(
                {
                    "targetType": TargetType.CHAPTER,
                    "targetKey": key,
                    "parentKey": chap.course.slug,
                    "chapterKey": None,
                    "titleFa": chap.title if chap.course.locale == "fa" else "",
                    "titleEn": chap.title if chap.course.locale == "en" else "",
                }
            )

    if not type_filter or type_filter in ("lesson", "lessons"):
        seen_lessons: dict[str, dict] = {}
        for lesson in Lesson.objects.select_related("course", "chapter").order_by(
            "course__slug", "position", "id"
        ):
            key = f"{lesson.course.slug}/{lesson.slug}"
            ch_key = f"{lesson.course.slug}/{lesson.chapter.slug}" if lesson.chapter_id else None
            entry = seen_lessons.setdefault(
                key,
                {
                    "targetType": TargetType.LESSON,
                    "targetKey": key,
                    "parentKey": lesson.course.slug,
                    "chapterKey": ch_key,
                    "titleFa": "",
                    "titleEn": "",
                },
            )
            if lesson.locale == "fa":
                entry["titleFa"] = lesson.title
            elif lesson.locale == "en":
                entry["titleEn"] = lesson.title
            if ch_key and not entry["chapterKey"]:
                entry["chapterKey"] = ch_key
        for entry in seen_lessons.values():
            entry["titleFa"] = entry["titleFa"] or entry["titleEn"]
            entry["titleEn"] = entry["titleEn"] or entry["titleFa"]
            raw_items.append(entry)

    if not type_filter or type_filter in ("project", "projects"):
        for slug, info in _pair_titles(
            Project.objects.all().order_by("slug", "locale"), lambda r: r.slug
        ).items():
            raw_items.append(
                {
                    "targetType": TargetType.PROJECT,
                    "targetKey": slug,
                    "parentKey": "",
                    "chapterKey": None,
                    "titleFa": info["titleFa"] or info["titleEn"],
                    "titleEn": info["titleEn"] or info["titleFa"],
                }
            )

    if not type_filter or type_filter in ("book", "books"):
        for slug, info in _pair_titles(
            Book.objects.all().order_by("slug", "locale"), lambda r: r.slug
        ).items():
            raw_items.append(
                {
                    "targetType": TargetType.BOOK,
                    "targetKey": slug,
                    "parentKey": "",
                    "chapterKey": None,
                    "titleFa": info["titleFa"] or info["titleEn"],
                    "titleEn": info["titleEn"] or info["titleFa"],
                }
            )

    if not type_filter or type_filter in ("article", "articles"):
        for slug, info in _pair_titles(
            Article.objects.all().order_by("slug", "locale"), lambda r: r.slug
        ).items():
            raw_items.append(
                {
                    "targetType": TargetType.ARTICLE,
                    "targetKey": slug,
                    "parentKey": "",
                    "chapterKey": None,
                    "titleFa": info["titleFa"] or info["titleEn"],
                    "titleEn": info["titleEn"] or info["titleFa"],
                }
            )

    if query:
        raw_items = [
            it
            for it in raw_items
            if query in it["targetKey"].lower()
            or query in it["titleFa"].lower()
            or query in it["titleEn"].lower()
        ]

    # Dedupe chapters across locales
    deduped: list[dict] = []
    chap_seen: dict[str, dict] = {}
    for it in raw_items:
        if it["targetType"] == TargetType.CHAPTER:
            prev = chap_seen.get(it["targetKey"])
            if prev is not None:
                prev["titleFa"] = prev["titleFa"] or it["titleFa"]
                prev["titleEn"] = prev["titleEn"] or it["titleEn"]
                continue
            it["titleFa"] = it["titleFa"] or it["titleEn"]
            it["titleEn"] = it["titleEn"] or it["titleFa"]
            chap_seen[it["targetKey"]] = it
        deduped.append(it)

    decisions = evaluate_many(
        None,
        [
            AccessTarget(it["targetType"], it["targetKey"], chapter_key=it["chapterKey"])
            for it in deduped
        ],
    )
    out = []
    for it, dec in zip(deduped, decisions, strict=True):
        direct_pol = policies.get((it["targetType"], it["targetKey"]))
        counts = counts_by_scope.get((it["targetType"], it["targetKey"]), {"allow": 0, "deny": 0})
        out.append(
            {
                "targetType": it["targetType"],
                "targetKey": it["targetKey"],
                "parentKey": it["parentKey"],
                "titleFa": it["titleFa"] or it["titleEn"] or it["targetKey"],
                "titleEn": it["titleEn"] or it["titleFa"] or it["targetKey"],
                "effectiveAccessMode": dec.access_mode,
                "effectiveDeniedVisibility": dec.denied_visibility,
                "effectivePreviewMode": dec.preview_mode,
                "effectivePreviewBlocks": dec.preview_blocks,
                "inheritedFrom": dec.inherited_from,
                "directPolicy": _policy_out(direct_pol) if direct_pol else None,
                "allowCount": counts["allow"],
                "denyCount": counts["deny"],
            }
        )
    return {"items": out}


@admin_access_router.get(
    "/access/items/{target_type}/{path:target_key}",
    summary="Inspect effective access policy and all direct/inherited entitlements for one item",
)
def inspect_access_item(request, target_type: str, target_key: str):
    _require_admin_otp(request)
    if target_type not in TargetType.values:
        raise AdminError(400, VALIDATION, "Unknown targetType.")
    chapter_key = (request.GET.get("chapterKey") or "").strip() or None
    chain = candidate_chain(target_type, target_key, chapter_key=chapter_key)
    dec = evaluate_access(None, target_type, target_key, chapter_key=chapter_key)
    direct_pol = AccessPolicy.objects.filter(target_type=target_type, target_key=target_key).first()

    scope_q = Q()
    for c_type, c_key in chain:
        scope_q |= Q(scope_type=c_type, scope_key__in=(c_key, "*"))

    now = timezone.now()
    rows = list(
        Entitlement.objects.filter(scope_q, revoked_at__isnull=True, starts_at__lte=now)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .select_related("account", "account__user", "group", "plan")
        .order_by("scope_type", "effect", "-created_at")
    )

    grants = []
    for row in rows:
        owner_type = "account" if row.account_id is not None else "group"
        owner_id = row.account_id if row.account_id is not None else row.group_id
        owner_label = (
            (row.account.display_name or row.account.user.email or row.account.user.username)
            if row.account_id is not None
            else (row.group.name_fa or row.group.name_en or row.group.slug)
        )
        grants.append(
            {
                "id": row.pk,
                "ownerType": owner_type,
                "ownerId": owner_id,
                "ownerLabel": owner_label,
                "effect": row.effect,
                "scopeType": row.scope_type,
                "scopeKey": row.scope_key,
                "inherited": not (row.scope_type == target_type and row.scope_key == target_key),
                "expiresAt": row.expires_at.isoformat() if row.expires_at else None,
                "reason": row.reason,
            }
        )

    return {
        "targetType": target_type,
        "targetKey": target_key,
        "effectiveDecision": dec.to_dict(),
        "inheritanceChain": [{"targetType": t, "targetKey": k} for t, k in chain],
        "directPolicy": _policy_out(direct_pol) if direct_pol else None,
        "entitlements": grants,
    }


@admin_access_router.post(
    "/access/bulk-policy",
    summary="Bulk upsert access policy across multiple targets",
)
def bulk_upsert_policy(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    targets = payload.get("targets")
    if not isinstance(targets, list) or not targets or len(targets) > 100:
        raise AdminError(400, VALIDATION, "targets must be a non-empty list of at most 100 items.")
    mode = str(payload.get("accessMode") or AccessMode.PUBLIC).strip()
    denied_vis = str(payload.get("deniedVisibility") or DeniedVisibility.SHOW_LOCKED).strip()
    preview = str(payload.get("previewMode") or PreviewMode.SUMMARY).strip()
    preview_blocks = _parse_preview_blocks(payload.get("previewBlocks"), default=2)
    note = str(payload.get("note") or "")[:240]

    if mode not in AccessMode.values:
        raise AdminError(400, VALIDATION, "Unknown accessMode.")
    if denied_vis not in DeniedVisibility.values:
        raise AdminError(400, VALIDATION, "Unknown deniedVisibility.")
    if preview not in PreviewMode.values:
        raise AdminError(400, VALIDATION, "Unknown previewMode.")

    updated: list[dict] = []
    with transaction.atomic():
        for entry in targets:
            if not isinstance(entry, dict):
                raise AdminError(400, VALIDATION, "Each target must be an object.")
            t_type = str(entry.get("targetType") or "").strip()
            t_key = str(entry.get("targetKey") or "").strip()
            if t_type not in TargetType.values or not t_key or len(t_key) > 160:
                raise AdminError(400, VALIDATION, f"Invalid target: {t_type}:{t_key}")
            row, _created = AccessPolicy.objects.update_or_create(
                target_type=t_type,
                target_key=t_key,
                defaults={
                    "access_mode": mode,
                    "denied_visibility": denied_vis,
                    "preview_mode": preview,
                    "preview_blocks": preview_blocks,
                    "is_active": True,
                    "note": note,
                },
            )
            updated.append(_policy_out(row))

    _audit_log(
        request,
        action="access.policy_bulk_upsert",
        model_name="access.accesspolicy",
        object_id=f"count:{len(updated)}",
        detail=f"POST {request.path} -> 200 ({len(updated)} targets -> {mode}/{denied_vis})",
    )
    return {"policies": updated, "count": len(updated)}


@admin_access_router.post(
    "/access/bulk-entitlements",
    summary="Bulk grant or revoke allow/deny entitlements for accounts/groups across targets",
)
def bulk_entitlements(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    action = str(payload.get("action") or "grant").strip().lower()
    if action not in ("grant", "revoke"):
        raise AdminError(400, VALIDATION, "action must be 'grant' or 'revoke'.")
    effect = str(payload.get("effect") or EntitlementEffect.ALLOW).strip()
    if effect not in EntitlementEffect.values:
        raise AdminError(400, VALIDATION, "Invalid effect.")

    account_ids = payload.get("accountIds") or []
    group_ids = payload.get("groupIds") or []
    targets = payload.get("targets") or []
    if (
        not isinstance(account_ids, list)
        or not isinstance(group_ids, list)
        or not isinstance(targets, list)
    ):
        raise AdminError(400, VALIDATION, "accountIds, groupIds, and targets must be lists.")
    if not targets or (not account_ids and not group_ids):
        raise AdminError(
            400, VALIDATION, "At least one target and one account or group are required."
        )
    total_ops = (len(account_ids) + len(group_ids)) * len(targets)
    if total_ops > 200:
        raise AdminError(
            400, VALIDATION, "Bulk operation exceeds maximum of 200 grants/revocations."
        )

    expires_at = _parse_iso_dt(payload.get("expiresAt"), "expiresAt")
    reason = str(payload.get("reason") or "")[:240]

    validated_targets: list[tuple[str, str]] = []
    for entry in targets:
        if not isinstance(entry, dict):
            raise AdminError(400, VALIDATION, "Each target must be an object.")
        t_type = str(entry.get("targetType") or "").strip()
        t_key = str(entry.get("targetKey") or "").strip()
        if t_type not in {*TargetType.values, "plan"} or not t_key:
            raise AdminError(400, VALIDATION, f"Invalid target: {t_type}:{t_key}")
        validated_targets.append((t_type, t_key))

    accounts = (
        list(Account.objects.filter(pk__in=[int(i) for i in account_ids])) if account_ids else []
    )
    groups = (
        list(MemberGroup.objects.filter(pk__in=[int(i) for i in group_ids])) if group_ids else []
    )
    now = timezone.now()
    created_count = 0
    skipped_count = 0
    revoked_count = 0

    with transaction.atomic():
        for t_type, t_key in validated_targets:
            for acc in accounts:
                if action == "grant":
                    exists = (
                        Entitlement.objects.filter(
                            account=acc,
                            scope_type=t_type,
                            scope_key=t_key,
                            effect=effect,
                            revoked_at__isnull=True,
                        )
                        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
                        .exists()
                    )
                    if exists:
                        skipped_count += 1
                        continue
                    grant_entitlement(
                        account=acc,
                        scope_type=t_type,
                        scope_key=t_key,
                        effect=effect,
                        source=EntitlementSource.ADMIN,
                        expires_at=expires_at,
                        granted_by=request.user,
                        reason=reason,
                    )
                    created_count += 1
                else:
                    qs = Entitlement.objects.filter(
                        account=acc,
                        scope_type=t_type,
                        scope_key=t_key,
                        revoked_at__isnull=True,
                    )
                    if payload.get("effect") in EntitlementEffect.values:
                        qs = qs.filter(effect=effect)
                    revoked_count += qs.update(revoked_at=now, updated_at=now)
            for grp in groups:
                if action == "grant":
                    exists = (
                        Entitlement.objects.filter(
                            group=grp,
                            scope_type=t_type,
                            scope_key=t_key,
                            effect=effect,
                            revoked_at__isnull=True,
                        )
                        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
                        .exists()
                    )
                    if exists:
                        skipped_count += 1
                        continue
                    grant_entitlement(
                        group=grp,
                        scope_type=t_type,
                        scope_key=t_key,
                        effect=effect,
                        source=EntitlementSource.ADMIN,
                        expires_at=expires_at,
                        granted_by=request.user,
                        reason=reason,
                    )
                    created_count += 1
                else:
                    qs = Entitlement.objects.filter(
                        group=grp,
                        scope_type=t_type,
                        scope_key=t_key,
                        revoked_at__isnull=True,
                    )
                    if payload.get("effect") in EntitlementEffect.values:
                        qs = qs.filter(effect=effect)
                    revoked_count += qs.update(revoked_at=now, updated_at=now)

    _audit_log(
        request,
        action=f"access.entitlement_bulk_{action}",
        model_name="access.entitlement",
        object_id=f"ops:{total_ops}",
        detail=(
            f"POST {request.path} -> 200 "
            f"(created={created_count}, skipped={skipped_count}, revoked={revoked_count})"
        ),
    )
    return {
        "action": action,
        "created": created_count,
        "skipped": skipped_count,
        "revoked": revoked_count,
    }


@admin_access_router.get(
    "/access/groups/{int:group_id}/detail",
    summary="Detailed view of a group with members and active entitlements",
)
def group_detail(request, group_id: int):
    _require_admin_otp(request)
    group = MemberGroup.objects.filter(pk=group_id).first()
    if group is None:
        raise AdminError(404, NOT_FOUND, "No such group.")
    memberships = list(
        MemberGroupMembership.objects.filter(group=group)
        .select_related("account", "account__user")
        .order_by("account__user__email")
    )
    now = timezone.now()
    entitlements = list(
        Entitlement.objects.filter(group=group, revoked_at__isnull=True, starts_at__lte=now)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .select_related("plan", "group")
        .order_by("-created_at")
    )
    return {
        "group": _group_out(group, member_count=len(memberships)),
        "members": [
            {
                "accountId": m.account_id,
                "email": m.account.user.email,
                "displayName": m.account.display_name,
                "role": m.role,
                "joinedAt": m.joined_at.isoformat(),
            }
            for m in memberships
        ],
        "entitlements": [_entitlement_out(e) for e in entitlements],
    }
