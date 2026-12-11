"""Admin member management — ``/api/v1/admin/members/*`` (membership contract §4).

Staff session + verified OTP + CSRF on every mutation, and every mutation writes
an ``AuditLog`` row. Nothing here returns a password hash, a token, or a token
hash, and the only free-text field a staff user can write about a member is
``staff_notes``, which is never served back to the member.
"""

from __future__ import annotations

import datetime

from django.db.models import Count, Q
from django.utils import timezone
from ninja import Router

from apps.access.models import MemberGroup, MemberGroupMembership
from apps.api.admin_common import (
    NOT_FOUND,
    VALIDATION,
    AdminError,
    _audit_log,
    _check_csrf,
    _parse_positive_int,
    _require_admin_otp,
)
from apps.content.models import Course
from apps.media.public_urls import public_media_url
from apps.membership import mailer, services
from apps.membership.models import (
    Account,
    AccountState,
    Enrollment,
    EnrollmentSource,
    MemberProgress,
    Membership,
    MembershipArea,
    MembershipRole,
    MembershipState,
)

members_router = Router(tags=["members"])

MAX_PAGE_SIZE = 100
LIST_FIELDS = ("id", "state", "display_name", "handle", "locale")


def _account_row(account: Account) -> dict:
    avatar_url = (
        public_media_url(account.avatar)
        if account.avatar is not None and account.avatar.is_active
        else None
    )
    return {
        "id": account.pk,
        "email": account.user.email,
        "displayName": account.display_name,
        "handle": account.handle,
        "locale": account.locale,
        "avatarUrl": avatar_url,
        "state": account.state,
        "emailVerified": account.email_verified_at is not None,
        "createdAt": account.created_at.isoformat(),
        "lastSeenAt": account.last_seen_at.isoformat() if account.last_seen_at else None,
    }


def _enrollment_row(row: Enrollment) -> dict:
    return {
        "courseId": row.course_id,
        "courseSlug": row.course.slug,
        "courseTitle": row.course.title,
        "locale": row.course.locale,
        "state": row.state,
        "source": row.source,
        "lessonsDone": row.lessons_done,
        "lessonsTotal": row.lessons_total,
        "percentComplete": row.percent_complete,
        "enrolledAt": row.enrolled_at.isoformat(),
        "lastActivityAt": row.last_activity_at.isoformat() if row.last_activity_at else None,
        "completedAt": row.completed_at.isoformat() if row.completed_at else None,
    }


def _get_account(member_id: int) -> Account:
    account = (
        Account.objects.filter(pk=member_id).select_related("user").first()
    )
    if account is None:
        raise AdminError(404, NOT_FOUND, "No such member.")
    return account


@members_router.get("/members", summary="List member accounts")
def list_members(request):
    _require_admin_otp(request)
    params = request.GET
    page = _parse_positive_int(request, "page", params.get("page"), 1, 10_000)
    size = _parse_positive_int(request, "pageSize", params.get("pageSize"), 25, MAX_PAGE_SIZE)

    rows = Account.objects.select_related("user").all()
    query = (params.get("q") or "").strip()
    if query:
        rows = rows.filter(
            Q(user__email__icontains=query)
            | Q(display_name__icontains=query)
            | Q(handle__icontains=query)
        )
    state = params.get("state")
    if state:
        if state not in AccountState.values:
            raise AdminError(400, VALIDATION, "Unknown state.")
        rows = rows.filter(state=state)
    area = params.get("area")
    if area:
        if area not in MembershipArea.values:
            raise AdminError(400, VALIDATION, "Unknown area.")
        rows = rows.filter(memberships__area=area)
    role = params.get("role")
    if role:
        if role not in MembershipRole.values:
            raise AdminError(400, VALIDATION, "Unknown role.")
        rows = rows.filter(memberships__role=role)
    course = params.get("course")
    if course:
        rows = rows.filter(enrollments__course_id=_as_int(course, "course"))
    rows = rows.distinct()

    total = rows.count()
    start = (page - 1) * size
    items = list(rows[start : start + size])
    return {
        "items": [_account_row(a) for a in items],
        "page": page,
        "pageSize": size,
        "total": total,
    }


def _as_int(raw: str, name: str) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise AdminError(400, VALIDATION, f"Invalid {name}.") from None


@members_router.get("/members/stats", summary="Member counts for the admin dashboard")
def member_stats(request):
    _require_admin_otp(request)
    by_state = {
        row["state"]: row["n"]
        for row in Account.objects.values("state").annotate(n=Count("id")).order_by()
    }
    week_ago = timezone.now() - datetime.timedelta(days=7)
    return {
        "byState": {state: by_state.get(state, 0) for state in AccountState.values},
        "total": sum(by_state.values()),
        "newLast7Days": Account.objects.filter(created_at__gte=week_ago).count(),
        "activeLearners": Enrollment.objects.filter(last_activity_at__gte=week_ago)
        .values("account_id")
        .distinct()
        .count(),
        "enrollments": Enrollment.objects.count(),
        "coursesCompleted": Enrollment.objects.filter(completed_at__isnull=False).count(),
    }


@members_router.get("/members/{int:member_id}", summary="One member account in full")
def member_detail(request, member_id: int):
    _require_admin_otp(request)
    account = _get_account(member_id)
    progress = MemberProgress.objects.filter(account=account).first()
    return {
        "account": {
            **_account_row(account),
            "bio": account.bio,
            "timezone": account.timezone,
            "publicProfile": account.public_profile,
            "marketingOptIn": account.marketing_opt_in,
            "consentVersion": account.consent_version,
            "consentedAt": account.consented_at.isoformat() if account.consented_at else None,
            "staffNotes": account.staff_notes,
            "closedAt": account.closed_at.isoformat() if account.closed_at else None,
        },
        "memberships": [
            {
                "area": m.area,
                "role": m.role,
                "state": m.state,
                "grantedAt": m.granted_at.isoformat(),
            }
            for m in account.memberships.all()
        ],
        "enrollments": [
            _enrollment_row(r) for r in account.enrollments.select_related("course")
        ],
        "progress": {
            "rev": progress.rev,
            "updatedAt": progress.updated_at.isoformat(),
            "lessonsTracked": len((progress.data or {}).get("lessons") or {}),
            "xp": ((progress.data or {}).get("game") or {}).get("xp", 0),
        }
        if progress
        else None,
    }


@members_router.patch("/members/{int:member_id}", summary="Update a member's state or staff notes")
def member_update(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = _get_account(member_id)
    payload = _json_body(request)
    allowed = {"state", "staffNotes", "displayName"}
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise AdminError(400, VALIDATION, "Unknown fields.", {f: ["unknown"] for f in unknown})
    if account.state == AccountState.CLOSED:
        raise AdminError(409, "ACCOUNT_CLOSED", "A closed account cannot be changed.")

    if "state" in payload:
        state = payload["state"]
        if state not in (AccountState.ACTIVE, AccountState.SUSPENDED, AccountState.PENDING):
            raise AdminError(
                400,
                VALIDATION,
                "State must be pending, active or suspended; use anonymize to close.",
                {"state": ["invalid"]},
            )
        if state == AccountState.ACTIVE and account.email_verified_at is None:
            raise AdminError(
                409,
                "EMAIL_UNVERIFIED",
                "This address is not confirmed yet; re-send the verification instead.",
            )
        account.state = state
        if state == AccountState.SUSPENDED:
            services.drop_other_sessions(account.user)
    if "staffNotes" in payload:
        account.staff_notes = str(payload["staffNotes"] or "")[:4000]
    if "displayName" in payload:
        account.display_name = str(payload["displayName"] or "").strip()[:80]
    account.save()
    _audit_log(
        request,
        action="member.admin_update",
        model_name="membership.account",
        object_id=str(account.pk),
        detail=f"PATCH {request.path} -> 200 ({','.join(sorted(payload))})",
    )
    return member_detail(request, member_id)


@members_router.post(
    "/members/{int:member_id}/memberships",
    response={200: dict},
    summary="Grant or change an area role",
)
def member_grant(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = _get_account(member_id)
    payload = _json_body(request)
    area = payload.get("area")
    role = payload.get("role", MembershipRole.LEARNER)
    state = payload.get("state", MembershipState.ACTIVE)
    if area not in MembershipArea.values:
        raise AdminError(400, VALIDATION, "Unknown area.", {"area": ["invalid"]})
    if role not in MembershipRole.values:
        raise AdminError(400, VALIDATION, "Unknown role.", {"role": ["invalid"]})
    if state not in MembershipState.values:
        raise AdminError(400, VALIDATION, "Unknown state.", {"state": ["invalid"]})
    row, created = Membership.objects.update_or_create(
        account=account,
        area=area,
        defaults={"role": role, "state": state, "granted_by": request.user},
    )
    _audit_log(
        request,
        action="member.membership_grant",
        model_name="membership.membership",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> {201 if created else 200} ({area}:{role}:{state})",
    )
    return {"membership": {"area": row.area, "role": row.role, "state": row.state}}


@members_router.delete(
    "/members/{int:member_id}/memberships/{area}",
    response={204: None},
    summary="Revoke an area role",
)
def member_revoke(request, member_id: int, area: str):
    _require_admin_otp(request)
    _check_csrf(request)
    account = _get_account(member_id)
    deleted, _ = Membership.objects.filter(account=account, area=area).delete()
    if not deleted:
        raise AdminError(404, NOT_FOUND, "No such membership.")
    _audit_log(
        request,
        action="member.membership_revoke",
        model_name="membership.membership",
        object_id=str(account.pk),
        detail=f"DELETE {request.path} -> 204 ({area})",
    )
    return 204, None


@members_router.post(
    "/members/{int:member_id}/verification/resend",
    response={202: dict},
    summary="Re-send the verification mail",
)
def member_resend_verification(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = _get_account(member_id)
    if account.email_verified_at is not None:
        raise AdminError(409, VALIDATION, "This address is already confirmed.")
    try:
        services.send_verification(account)
    except mailer.EmailUnavailable:
        raise AdminError(503, "EMAIL_UNAVAILABLE", "Account mail is not configured.") from None
    _audit_log(
        request,
        action="member.verification_resend",
        model_name="membership.account",
        object_id=str(account.pk),
        detail=f"POST {request.path} -> 202",
    )
    return 202, {"status": "sent"}


@members_router.post(
    "/members/{int:member_id}/verify",
    summary="Manually verify a member's email address",
)
def member_manual_verify(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = _get_account(member_id)
    if account.state == AccountState.CLOSED:
        raise AdminError(409, "ACCOUNT_CLOSED", "A closed account cannot be verified.")
    services.manual_verify(account)
    _audit_log(
        request,
        action="member.manual_verify",
        model_name="membership.account",
        object_id=str(account.pk),
        detail=f"POST {request.path} -> 200",
    )
    return member_detail(request, member_id)


@members_router.post(
    "/members/{int:member_id}/groups",
    response={201: dict},
    summary="Add a member to a cohort group",
)
def member_add_group(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = _get_account(member_id)
    payload = _json_body(request)
    group_id = payload.get("groupId")
    group_slug = str(payload.get("groupSlug") or "").strip().lower()
    if group_id is not None:
        group = MemberGroup.objects.filter(pk=_as_int(str(group_id), "groupId")).first()
    elif group_slug:
        group = MemberGroup.objects.filter(slug=group_slug).first()
    else:
        group = None
    if group is None:
        raise AdminError(404, NOT_FOUND, "No such member group.")
    role = str(payload.get("role") or "member").strip()[:24] or "member"
    membership, _ = MemberGroupMembership.objects.update_or_create(
        group=group, account=account, defaults={"role": role}
    )
    _audit_log(
        request,
        action="member.group_add",
        model_name="access.membergroupmembership",
        object_id=str(membership.pk),
        detail=f"POST {request.path} -> 201 ({group.slug})",
    )
    return 201, {
        "group": {
            "id": group.pk,
            "slug": group.slug,
            "nameFa": group.name_fa,
            "nameEn": group.name_en,
            "role": membership.role,
        }
    }


@members_router.delete(
    "/members/{int:member_id}/groups/{int:group_id}",
    response={204: None},
    summary="Remove a member from a cohort group",
)
def member_remove_group(request, member_id: int, group_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    deleted, _ = MemberGroupMembership.objects.filter(
        account_id=member_id, group_id=group_id
    ).delete()
    if not deleted:
        raise AdminError(404, NOT_FOUND, "No such group membership.")
    _audit_log(
        request,
        action="member.group_remove",
        model_name="access.membergroupmembership",
        object_id=f"{member_id}:{group_id}",
        detail=f"DELETE {request.path} -> 204",
    )
    return 204, None


@members_router.get(
    "/members/{int:member_id}/learning-detail",
    summary="Per-course completed lessons and quiz scores for one member",
)
def member_learning_detail(request, member_id: int):
    _require_admin_otp(request)
    account = _get_account(member_id)
    return services.learning_detail_for_account(account)


@members_router.post(
    "/members/{int:member_id}/anonymize",
    response={204: None},
    summary="Close and anonymize a member",
)
def member_anonymize(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = _get_account(member_id)
    payload = _json_body(request)
    if payload.get("confirm") is not True:
        raise AdminError(
            400, VALIDATION, "This cannot be undone; send confirm: true.", {"confirm": ["required"]}
        )
    if account.state == AccountState.CLOSED:
        raise AdminError(409, "ACCOUNT_CLOSED", "This account is already closed.")
    services.close_account(account)
    _audit_log(
        request,
        action="member.anonymize",
        model_name="membership.account",
        object_id=str(account.pk),
        detail=f"POST {request.path} -> 204",
    )
    return 204, None


@members_router.get(
    "/members/{int:member_id}/progress", summary="The member's stored learning document"
)
def member_progress(request, member_id: int):
    _require_admin_otp(request)
    account = _get_account(member_id)
    row = MemberProgress.objects.filter(account=account).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "This member has no progress document.")
    return {"rev": row.rev, "updatedAt": row.updated_at.isoformat(), "data": row.data}


@members_router.post(
    "/members/{int:member_id}/enrollments",
    response={201: dict},
    summary="Enroll a member in a course by hand",
)
def member_enroll(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = _get_account(member_id)
    payload = _json_body(request)
    course = Course.objects.filter(pk=_as_int(payload.get("courseId"), "courseId")).first()
    if course is None:
        raise AdminError(404, NOT_FOUND, "No such course.")
    try:
        row = services.enroll(account, course=course, source=EnrollmentSource.ADMIN)
    except services.ServiceError as exc:
        raise AdminError(409, exc.code, exc.message) from None
    _audit_log(
        request,
        action="member.admin_enroll",
        model_name="membership.enrollment",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> 201 (course {course.pk})",
    )
    return 201, {"enrollment": _enrollment_row(row)}


@members_router.get(
    "/courses/{int:course_id}/enrollments", summary="Who is enrolled in one course"
)
def course_enrollments(request, course_id: int):
    _require_admin_otp(request)
    if not Course.objects.filter(pk=course_id).exists():
        raise AdminError(404, NOT_FOUND, "No such course.")
    rows = (
        Enrollment.objects.filter(course_id=course_id)
        .select_related("account__user", "course")
        .order_by("-last_activity_at", "-enrolled_at")
    )
    return {
        "courseId": course_id,
        "total": rows.count(),
        "completed": sum(1 for r in rows if r.completed_at is not None),
        "items": [
            {
                "memberId": r.account_id,
                "email": r.account.user.email,
                "displayName": r.account.display_name,
                **_enrollment_row(r),
            }
            for r in rows
        ],
    }


def _json_body(request) -> dict:
    import json

    try:
        parsed = json.loads(request.body or b"{}")
    except ValueError:
        raise AdminError(400, VALIDATION, "Invalid JSON body.") from None
    if not isinstance(parsed, dict):
        raise AdminError(400, VALIDATION, "A JSON object is required.")
    return parsed
