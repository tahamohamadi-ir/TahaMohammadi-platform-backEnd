"""Member account operations shared by the public and admin routers (ADR-0012).

Routers translate HTTP; this module owns the rules. Keeping registration,
verification, password handling and account closure here means the public
endpoint and the staff endpoint cannot drift into two different policies.
"""

from __future__ import annotations

from urllib.parse import quote

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone

from apps.content.models import Course, LifecycleStatus
from apps.membership import mailer, tokens
from apps.membership.models import (
    Account,
    AccountState,
    AccountToken,
    Enrollment,
    EnrollmentSource,
    EnrollmentState,
    MemberProgress,
    Membership,
    MembershipArea,
    MembershipRole,
    MembershipState,
    TokenPurpose,
)
from apps.membership.projection import project_account

User = get_user_model()

CONSENT_VERSION = "2026-12-03"
MAX_PROGRESS_BYTES = 64 * 1024


class ServiceError(Exception):
    """A rule the caller broke; the router maps ``code`` to a status."""

    def __init__(self, code: str, message: str, fields: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields or {}


def account_link(path: str, token: str, locale: str) -> str:
    """Absolute link into the public site's account pages.

    The trailing slash is deliberate: the public site is built with Astro's
    directory format, so ``/fa/account/verify/`` is the real page and the
    slashless form only works where the host happens to redirect.
    """
    base = getattr(settings, "MEMBER_ACCOUNT_BASE_URL", "").rstrip("/")
    locale = locale if locale in ("fa", "en") else "fa"
    return f"{base}/{locale}/account/{path}/?token={quote(token)}"


# ---------------------------------------------------------------------------
# Registration and verification
# ---------------------------------------------------------------------------


def _unique_username(email: str) -> str:
    """``User`` still carries ``username``; derive a stable, unique one."""
    base = email.split("@")[0][:120] or "member"
    candidate = base
    suffix = 1
    while User.objects.filter(username=candidate).exists():
        suffix += 1
        candidate = f"{base[:110]}-{suffix}"
    return candidate


def register(
    *,
    email: str,
    password: str,
    display_name: str,
    locale: str,
    consent: bool,
    referral_code: str = "",
    invite_code: str = "",
) -> tuple[Account | None, str | None]:
    """Create a pending account, or recognise an address that already has one.

    Returns ``(account, verification_token)``. For an address that already
    exists it returns ``(None, None)`` after mailing a password-reset link to
    the real owner, so the caller's answer is identical either way and the
    endpoint never reveals who is registered.
    """
    from apps.growth.services import (
        GrowthError,
        record_signup_codes,
        validate_signup_codes,
    )

    if not consent:
        raise ServiceError("CONSENT_REQUIRED", "Accepting the terms is required.")
    try:
        validate_signup_codes(referral_code=referral_code, invite_code=invite_code)
    except GrowthError as exc:
        raise ServiceError(exc.code, exc.message) from None

    email = email.strip().lower()
    existing = User.objects.filter(email__iexact=email).select_related("account").first()
    if existing is not None:
        _mail_existing_account(existing, locale)
        return None, None

    with transaction.atomic():
        user = User.objects.create_user(
            username=_unique_username(email),
            email=email,
            password=password,
            is_staff=False,
            is_superuser=False,
        )
        account = Account.objects.create(
            user=user,
            state=AccountState.PENDING,
            display_name=display_name.strip()[:80],
            locale=locale if locale in ("fa", "en") else "fa",
            consent_version=CONSENT_VERSION,
            consented_at=timezone.now(),
        )
        Membership.objects.create(
            account=account, area=MembershipArea.LEARNING, role=MembershipRole.LEARNER
        )
        MemberProgress.objects.create(account=account, data={}, rev=1)
        try:
            record_signup_codes(
                account, referral_code=referral_code, invite_code=invite_code
            )
        except GrowthError as exc:
            raise ServiceError(exc.code, exc.message) from None
    token = tokens.issue(account, TokenPurpose.VERIFY_EMAIL)
    return account, token


def discard_registration(account: Account) -> None:
    """Undo a registration whose verification mail never went out.

    Without this the reader is left with a pending account they were told was
    not created: a retry would then mail the real owner a reset link instead of
    registering them. Deleting the user cascades to the account, its membership
    and its tokens.
    """
    account.user.delete()


def _mail_existing_account(user, locale: str) -> None:
    """Tell the real owner, not the requester, that the address is taken."""
    account = getattr(user, "account", None)
    if account is None or account.state == AccountState.CLOSED:
        return
    try:
        token = tokens.issue(account, TokenPurpose.RESET_PASSWORD)
        mailer.send(
            "account_exists",
            user.email,
            locale=account.locale or locale,
            link=account_link("reset", token, account.locale or locale),
        )
    except mailer.EmailUnavailable:
        pass


def send_verification(account: Account) -> None:
    token = tokens.issue(account, TokenPurpose.VERIFY_EMAIL)
    mailer.send(
        "verify_email",
        account.user.email,
        locale=account.locale,
        link=account_link("verify", token, account.locale),
    )


def verify_email(raw_token: str) -> Account:
    from apps.growth.services import process_account_verified_growth

    row = tokens.consume(raw_token, TokenPurpose.VERIFY_EMAIL)
    if row is None:
        raise ServiceError("TOKEN_INVALID", "This link is not valid any more.")
    account = row.account
    if account.state == AccountState.CLOSED:
        raise ServiceError("ACCOUNT_CLOSED", "This account is closed.")
    account.mark_verified()
    process_account_verified_growth(account)
    return account


def manual_verify(account: Account) -> Account:
    """Staff-triggered email verification without an emailed token."""
    from apps.growth.services import process_account_verified_growth

    if account.state == AccountState.CLOSED:
        raise ServiceError("ACCOUNT_CLOSED", "This account is closed.")
    account.mark_verified()
    process_account_verified_growth(account)
    return account


# ---------------------------------------------------------------------------
# Password and email
# ---------------------------------------------------------------------------


def drop_other_sessions(user, keep_session_key: str | None = None) -> int:
    """End this user's other sessions after a credential change.

    Django keeps no user index on the session table, so the rows are scanned.
    Expired rows are skipped by the query, which keeps this proportional to
    live sessions rather than history.
    """
    dropped = 0
    for row in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if keep_session_key and row.session_key == keep_session_key:
            continue
        try:
            data = row.get_decoded()
        except Exception:
            continue
        if str(data.get("_auth_user_id")) == str(user.pk):
            row.delete()
            dropped += 1
    return dropped


def request_password_reset(email: str, locale: str) -> None:
    """Mail a reset link when the address has a usable account.

    Silent for an unknown or closed address: the endpoint's answer must not
    differ between the two.
    """
    user = (
        User.objects.filter(email__iexact=email.strip().lower()).select_related("account").first()
    )
    if user is None:
        return
    account = getattr(user, "account", None)
    if account is None or account.state in (AccountState.CLOSED, AccountState.SUSPENDED):
        return
    token = tokens.issue(account, TokenPurpose.RESET_PASSWORD)
    mailer.send(
        "reset_password",
        user.email,
        locale=account.locale or locale,
        link=account_link("reset", token, account.locale or locale),
    )


def confirm_password_reset(raw_token: str, new_password: str) -> Account:
    row = tokens.consume(raw_token, TokenPurpose.RESET_PASSWORD)
    if row is None:
        raise ServiceError("TOKEN_INVALID", "This link is not valid any more.")
    account = row.account
    if account.state == AccountState.CLOSED:
        raise ServiceError("ACCOUNT_CLOSED", "This account is closed.")
    user = account.user
    user.set_password(new_password)
    user.save(update_fields=["password"])
    # A reset is how someone locked out gets back in: verifying the address is
    # exactly what the mailed link proved.
    if not account.email_verified:
        account.mark_verified()
    drop_other_sessions(user)
    return account


def request_email_change(account: Account, new_email: str) -> None:
    new_email = new_email.strip().lower()
    if User.objects.filter(email__iexact=new_email).exclude(pk=account.user_id).exists():
        raise ServiceError("EMAIL_TAKEN", "This email address is not available.")
    token = tokens.issue(account, TokenPurpose.CHANGE_EMAIL, payload={"email": new_email})
    mailer.send(
        "change_email",
        new_email,
        locale=account.locale,
        link=account_link("email", token, account.locale),
    )


def confirm_email_change(raw_token: str) -> Account:
    row = tokens.consume(raw_token, TokenPurpose.CHANGE_EMAIL)
    if row is None:
        raise ServiceError("TOKEN_INVALID", "This link is not valid any more.")
    account = row.account
    new_email = (row.payload or {}).get("email", "")
    if not new_email:
        raise ServiceError("TOKEN_INVALID", "This link is not valid any more.")
    if User.objects.filter(email__iexact=new_email).exclude(pk=account.user_id).exists():
        raise ServiceError("EMAIL_TAKEN", "This email address is not available.")
    user = account.user
    user.email = new_email
    user.save(update_fields=["email"])
    account.mark_verified()
    return account


# ---------------------------------------------------------------------------
# Closure
# ---------------------------------------------------------------------------


@transaction.atomic
def close_account(account: Account) -> None:
    """Anonymize irreversibly (ADR-0012 §8 / membership contract §8).

    Enrollment rows survive so a course's own counts stay true, but they point
    at an account that no longer identifies anybody.
    """
    user = account.user
    user.email = f"closed+{account.pk}@invalid"
    user.username = f"closed-{account.pk}"
    user.first_name = ""
    user.last_name = ""
    user.is_active = False
    user.set_unusable_password()
    user.save()

    AccountToken.objects.filter(account=account).delete()
    MemberProgress.objects.filter(account=account).delete()
    account.state = AccountState.CLOSED
    account.display_name = ""
    account.handle = None
    account.bio = ""
    account.avatar = None
    account.public_profile = False
    account.marketing_opt_in = False
    account.staff_notes = ""
    account.closed_at = timezone.now()
    account.save()
    Membership.objects.filter(account=account).update(state=MembershipState.SUSPENDED)
    from apps.access.models import Entitlement
    from apps.growth.models import PendingSignupCode, PromoCode, ReferralCode

    now = timezone.now()
    Entitlement.objects.filter(account=account, revoked_at__isnull=True).update(revoked_at=now)
    ReferralCode.objects.filter(account=account).update(is_active=False)
    PromoCode.objects.filter(assigned_to_account=account).update(is_active=False)
    PendingSignupCode.objects.filter(account=account).delete()
    drop_other_sessions(user)


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------


def valid_progress(data: object) -> bool:
    """Same gate as the anonymous sync: a v1 or v2 progress object."""
    return isinstance(data, dict) and data.get("v") in (1, 2)


def write_progress(account: Account, data: dict, rev: int | None) -> MemberProgress:
    """Replace the progress document when ``rev`` matches, then reproject.

    A mismatch raises ``STALE_REVISION``; the router answers 409 with the
    stored copy so the client merges instead of overwriting.
    """
    if not valid_progress(data):
        raise ServiceError("INVALID_PROGRESS", "data must be a progress object.")
    row, _ = MemberProgress.objects.get_or_create(account=account)
    updated = MemberProgress.objects.filter(pk=row.pk, rev=rev).update(
        data=data, rev=row.rev + 1, updated_at=timezone.now()
    )
    if not updated:
        raise ServiceError("STALE_REVISION", "The stored progress is newer.")
    row.refresh_from_db()
    project_account(account)
    return row


def enroll(account: Account, *, course: Course, source: str = EnrollmentSource.SELF) -> Enrollment:
    total = course.lessons.filter(status=LifecycleStatus.PUBLISHED).count()
    row, created = Enrollment.objects.get_or_create(
        account=account,
        course=course,
        defaults={"source": source, "lessons_total": total},
    )
    if not created:
        if row.state == EnrollmentState.ARCHIVED:
            row.state = EnrollmentState.ACTIVE
            row.lessons_total = total
            row.save(update_fields=["state", "lessons_total"])
        else:
            raise ServiceError("ALREADY_ENROLLED", "You are already enrolled in this course.")
    return row


def unenroll(account: Account, course: Course) -> None:
    """Archive rather than delete: the member's progress is not thrown away."""
    Enrollment.objects.filter(account=account, course=course).update(
        state=EnrollmentState.ARCHIVED
    )


def claim_anonymous_code(account: Account, code: str) -> MemberProgress:
    """Merge an anonymous ``LearningSync`` document into this account, once.

    The merge keeps the most progress from each side, mirroring the client's
    own merge, and then the code row is deleted so it cannot be claimed twice.
    """
    from apps.api.public_learning_sync import normalize_code
    from apps.content.models import LearningSync

    normalized = normalize_code(code)
    row = LearningSync.objects.filter(code=normalized).first() if normalized else None
    if row is None:
        raise ServiceError("NOT_FOUND", "No progress is stored under this code.")
    progress, _ = MemberProgress.objects.get_or_create(account=account)
    merged = merge_documents(progress.data if valid_progress(progress.data) else {}, row.data)
    MemberProgress.objects.filter(pk=progress.pk).update(
        data=merged, rev=progress.rev + 1, updated_at=timezone.now()
    )
    row.delete()
    progress.refresh_from_db()
    project_account(account)
    return progress


def merge_documents(mine: dict, theirs: dict) -> dict:
    """Keep the most progress from two documents (the client's rule, P4-02).

    Deliberately narrow: lessons, cards, exams and the XP total. Anything this
    function does not understand is kept from ``mine`` untouched rather than
    guessed at.
    """
    if not valid_progress(theirs):
        return mine if valid_progress(mine) else {}
    if not valid_progress(mine):
        return theirs
    out = {**theirs, **mine, "v": 2}

    lessons: dict = {}
    for source in (theirs.get("lessons") or {}, mine.get("lessons") or {}):
        if not isinstance(source, dict):
            continue
        for key, entry in source.items():
            if not isinstance(entry, dict):
                continue
            current = lessons.setdefault(key, {"seen": [], "done": False, "quiz": {}})
            seen = entry.get("seen")
            if isinstance(seen, list):
                current["seen"] = sorted(
                    {n for n in [*current["seen"], *seen] if isinstance(n, int)}
                )
            current["done"] = bool(current["done"]) or entry.get("done") is True
            quiz = entry.get("quiz")
            if isinstance(quiz, dict):
                for qid, answer in quiz.items():
                    if not isinstance(answer, dict):
                        continue
                    held = current["quiz"].get(qid)
                    if held is None or (not held.get("ok") and answer.get("ok")):
                        current["quiz"][qid] = answer
    out["lessons"] = lessons

    cards: dict = {}
    for source in (theirs.get("cards") or {}, mine.get("cards") or {}):
        if not isinstance(source, dict):
            continue
        for key, card in source.items():
            if not isinstance(card, dict):
                continue
            held = cards.get(key)
            if held is None or (card.get("box") or 0) > (held.get("box") or 0):
                cards[key] = card
    out["cards"] = cards

    exams: dict = {}
    for source in (theirs.get("exams") or {}, mine.get("exams") or {}):
        if not isinstance(source, dict):
            continue
        for key, results in source.items():
            held = exams.setdefault(key, [])
            seen_at = {r.get("at") for r in held if isinstance(r, dict)}
            for result in results if isinstance(results, list) else []:
                if isinstance(result, dict) and result.get("at") not in seen_at:
                    held.append(result)
                    seen_at.add(result.get("at"))
            exams[key] = sorted(held, key=lambda r: r.get("at") or 0)[-20:]
    out["exams"] = exams

    mine_game = mine.get("game") if isinstance(mine.get("game"), dict) else {}
    theirs_game = theirs.get("game") if isinstance(theirs.get("game"), dict) else {}
    if mine_game or theirs_game:
        game = {**theirs_game, **mine_game}
        game["xp"] = max(mine_game.get("xp") or 0, theirs_game.get("xp") or 0)
        out["game"] = game
    return out


def learning_detail_for_account(account: Account) -> dict:
    """Detailed per-course progress, quiz results and next-lesson link."""
    from apps.content.models import Lesson

    enrollments = list(
        account.enrollments.select_related("course").order_by("-last_activity_at", "-enrolled_at")
    )
    completions = list(
        account.lesson_completions.select_related("lesson", "course").order_by(
            "lesson__chapter__position", "lesson__position", "lesson_id"
        )
    )
    by_course: dict[int, list[dict]] = {}
    completed_ids: set[int] = set()
    for comp in completions:
        completed_ids.add(comp.lesson_id)
        by_course.setdefault(comp.course_id, []).append(
            {
                "lessonId": comp.lesson_id,
                "lessonSlug": comp.lesson.slug,
                "lessonTitle": comp.lesson.title,
                "doneAt": comp.done_at.isoformat() if comp.done_at else None,
                "quizCorrect": comp.quiz_correct,
                "quizTotal": comp.quiz_total,
            }
        )

    courses_out = [
        {
            "courseId": e.course_id,
            "courseSlug": e.course.slug,
            "courseTitle": e.course.title,
            "locale": e.course.locale,
            "state": e.state,
            "lessonsDone": e.lessons_done,
            "lessonsTotal": e.lessons_total,
            "percentComplete": e.percent_complete,
            "lastActivityAt": e.last_activity_at.isoformat() if e.last_activity_at else None,
            "completedAt": e.completed_at.isoformat() if e.completed_at else None,
            "completedLessons": by_course.get(e.course_id, []),
        }
        for e in enrollments
    ]

    continue_lesson: dict | None = None
    target_enrollment = next(
        (e for e in enrollments if e.state == EnrollmentState.ACTIVE),
        enrollments[0] if enrollments else None,
    )
    if target_enrollment is not None:
        course = target_enrollment.course
        pub_lessons = list(
            Lesson.objects.filter(course=course, status=LifecycleStatus.PUBLISHED)
            .select_related("chapter")
            .order_by("chapter__position", "position", "id")
        )
        chosen = next((ls for ls in pub_lessons if ls.pk not in completed_ids), None)
        if chosen is None and pub_lessons:
            chosen = pub_lessons[-1]
        if chosen is not None:
            continue_lesson = {
                "courseSlug": course.slug,
                "courseTitle": course.title,
                "lessonSlug": chosen.slug,
                "lessonTitle": chosen.title,
                "locale": course.locale,
                "href": f"/{course.locale}/education/{course.slug}/lessons/{chosen.slug}/",
            }

    return {"courses": courses_out, "continueLesson": continue_lesson}
