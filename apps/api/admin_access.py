"""Admin access policies, plans, cohorts and entitlements — ``/api/v1/admin/*`` (ADR-0013)."""

from __future__ import annotations

import datetime
import json

from django.db.models import Count, Q
from django.utils import timezone
from ninja import Router

from apps.access.evaluator import evaluate_access, grant_entitlement
from apps.access.models import (
    AccessMode,
    AccessPolicy,
    Entitlement,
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
from apps.content.models import Course, Lesson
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

    if t_type not in TargetType.values:
        raise AdminError(400, VALIDATION, "Unknown targetType.", {"targetType": ["invalid"]})
    if not t_key or len(t_key) > 160:
        raise AdminError(400, VALIDATION, "targetKey is required.", {"targetKey": ["invalid"]})
    if mode not in AccessMode.values:
        raise AdminError(400, VALIDATION, "Unknown accessMode.", {"accessMode": ["invalid"]})
    if preview not in PreviewMode.values:
        raise AdminError(400, VALIDATION, "Unknown previewMode.", {"previewMode": ["invalid"]})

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
        (p.target_type, p.target_key): p
        for p in AccessPolicy.objects.filter(is_active=True)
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
                    _entitlement_out(e)
                    for e in g.entitlements.select_related("plan", "group")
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

    return grant_entitlement(
        account=account,
        group=group,
        plan=plan,
        scope_type=scope_type,
        scope_key=scope_key,
        source=EntitlementSource.ADMIN,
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
        Entitlement.objects.filter(owner_q)
        .select_related("plan", "group")
        .order_by("-created_at")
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
