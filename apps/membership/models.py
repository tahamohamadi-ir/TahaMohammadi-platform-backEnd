"""Member accounts, area membership and learning enrollment (ADR-0012).

``apps.users`` owns identity and credentials. This app owns the product
relationship: who a member is, which areas they belong to, and what they have
learned. A member is a ``users.User`` row with ``is_staff = False`` plus an
``Account``; there is no second user table.

Progress boundary (ADR-0012 decision 4): ``MemberProgress.data`` holds the
reader's own ``LxStore`` document verbatim and is the only write path for
progress. ``Enrollment`` and ``LessonCompletion`` are deterministic projections
of that document, rebuilt by ``apps.membership.projection``; nothing else
writes them.
"""

from __future__ import annotations

from django.conf import settings
from django.core.validators import MinLengthValidator
from django.db import models
from django.utils import timezone


class AccountState(models.TextChoices):
    """Lifecycle of a member account."""

    PENDING = "pending", "Pending email verification"
    ACTIVE = "active", "Active"
    SUSPENDED = "suspended", "Suspended"
    CLOSED = "closed", "Closed"


class MembershipArea(models.TextChoices):
    """A product section a member can belong to.

    ``learning`` is the only area in use. A later section adds a value here and
    its own router; accounts and the learning tables do not change (ADR-0012
    decision 3).
    """

    LEARNING = "learning", "Learning"


class MembershipRole(models.TextChoices):
    """Role inside one area. Never a staff privilege."""

    LEARNER = "learner", "Learner"
    MENTOR = "mentor", "Mentor"
    INSTRUCTOR = "instructor", "Instructor"
    MODERATOR = "moderator", "Moderator"


class MembershipState(models.TextChoices):
    ACTIVE = "active", "Active"
    SUSPENDED = "suspended", "Suspended"


class TokenPurpose(models.TextChoices):
    VERIFY_EMAIL = "verify_email", "Verify email"
    RESET_PASSWORD = "reset_password", "Reset password"
    CHANGE_EMAIL = "change_email", "Change email"
    VERIFY_PHONE = "verify_phone", "Verify phone OTP"
    LOGIN_OTP = "login_otp", "Login via phone OTP"


class EnrollmentState(models.TextChoices):
    ACTIVE = "active", "Active"
    COMPLETED = "completed", "Completed"
    ARCHIVED = "archived", "Archived"


class EnrollmentSource(models.TextChoices):
    SELF = "self", "Self-enrolled"
    PROGRESS = "progress", "Derived from progress"
    ADMIN = "admin", "Granted by staff"
    CLAIM = "claim", "Claimed anonymous code"


class AccountQuerySet(models.QuerySet):
    def active(self) -> AccountQuerySet:
        return self.filter(state=AccountState.ACTIVE)

    def signed_in_capable(self) -> AccountQuerySet:
        """States whose owner may hold a session."""
        return self.filter(state__in=(AccountState.PENDING, AccountState.ACTIVE))


class Account(models.Model):
    """A member's profile and lifecycle state, 1:1 with the identity row.

    Named ``Account`` and not ``Profile`` because ``apps.content.Profile`` is
    the owner's CV content entity and that name is taken.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="account",
    )
    state = models.CharField(
        max_length=16,
        choices=AccountState.choices,
        default=AccountState.PENDING,
        db_index=True,
    )
    display_name = models.CharField(max_length=80, blank=True)
    handle = models.SlugField(
        max_length=40,
        null=True,
        blank=True,
        unique=True,
        validators=[MinLengthValidator(3)],
        help_text="Optional public identifier; unique when set.",
    )
    locale = models.CharField(
        max_length=2,
        default="fa",
        help_text="Preferred interface locale (fa/en); independent of course language.",
    )
    timezone = models.CharField(max_length=64, default="Asia/Tehran")
    bio = models.TextField(blank=True, max_length=600)
    avatar = models.ForeignKey(
        "media.Media",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    public_profile = models.BooleanField(
        default=False, help_text="Opt-in; nothing about a member is public by default."
    )
    marketing_opt_in = models.BooleanField(default=False)
    consent_version = models.CharField(max_length=20, blank=True)
    consented_at = models.DateTimeField(null=True, blank=True)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    phone_number = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        unique=True,
        help_text="Optional E.164 mobile number for SMS/OTP auth (e.g. +989123456789).",
    )
    phone_verified_at = models.DateTimeField(null=True, blank=True)
    staff_notes = models.TextField(
        blank=True, help_text="Visible to staff only; never served to the member."
    )
    last_seen_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = models.Manager.from_queryset(AccountQuerySet)()

    class Meta:
        db_table = "membership_account"
        ordering = ["-created_at"]
        verbose_name = "Member account"
        verbose_name_plural = "Member accounts"
        indexes = [
            models.Index(fields=["state", "-created_at"], name="mship_acc_state_created_idx"),
        ]

    def __str__(self) -> str:
        return self.display_name or f"account #{self.pk}"

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None

    @property
    def phone_verified(self) -> bool:
        return self.phone_verified_at is not None

    @property
    def can_sign_in(self) -> bool:
        return self.state in (AccountState.PENDING, AccountState.ACTIVE)

    def mark_verified(self) -> None:
        """Verification is what turns a pending account active."""
        now = timezone.now()
        self.email_verified_at = now
        if self.state == AccountState.PENDING:
            self.state = AccountState.ACTIVE
        self.save(update_fields=["email_verified_at", "state", "updated_at"])


class Membership(models.Model):
    """One account's role in one area."""

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="memberships")
    area = models.CharField(max_length=24, choices=MembershipArea.choices)
    role = models.CharField(
        max_length=24, choices=MembershipRole.choices, default=MembershipRole.LEARNER
    )
    state = models.CharField(
        max_length=16, choices=MembershipState.choices, default=MembershipState.ACTIVE
    )
    granted_at = models.DateTimeField(auto_now_add=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="granted_memberships",
        help_text="Staff user when a role was granted by hand; null when self-served.",
    )

    class Meta:
        db_table = "membership_membership"
        ordering = ["area", "role"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "area"], name="membership_unique_account_area"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.account_id}:{self.area}:{self.role}"


class AccountToken(models.Model):
    """A single-use token for verification, password reset or email change.

    Only the SHA-256 hash is stored; the plaintext exists for the length of the
    request that mails it.
    """

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="tokens")
    purpose = models.CharField(max_length=24, choices=TokenPurpose.choices)
    token_hash = models.CharField(max_length=64, unique=True)
    payload = models.JSONField(
        default=dict, blank=True, help_text="Purpose data, e.g. the requested new email."
    )
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "membership_account_token"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["account", "purpose", "used_at"], name="mship_tok_acct_purp_idx"),
            models.Index(fields=["expires_at"], name="mship_tok_expires_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.purpose} for {self.account_id}"

    @property
    def is_usable(self) -> bool:
        return self.used_at is None and self.expires_at > timezone.now()


class MemberProgress(models.Model):
    """The member's own learning document — canonical, client-shaped.

    ``data`` is the ``LxStore`` object the reader's browser keeps
    (``Front-End/public-site/src/learning/progress.ts``). ``rev`` carries the
    same optimistic-concurrency contract as the anonymous code sync: a write
    from a stale revision is refused and the stored copy is returned so the
    client merges rather than overwrites.
    """

    account = models.OneToOneField(Account, on_delete=models.CASCADE, related_name="progress")
    data = models.JSONField(default=dict)
    rev = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "membership_member_progress"

    def __str__(self) -> str:
        return f"progress for {self.account_id} (rev {self.rev})"


class Enrollment(models.Model):
    """Projection of one account's relationship to one course.

    Written only by ``apps.membership.projection`` and by an explicit enroll or
    staff grant. Counters are snapshots taken at projection time; the progress
    document stays the source of truth. There is no per-course XP column: the
    document holds one global XP total and splitting it per course would be a
    number the product never computed.
    """

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="enrollments")
    course = models.ForeignKey(
        "content.Course", on_delete=models.CASCADE, related_name="enrollments"
    )
    state = models.CharField(
        max_length=16,
        choices=EnrollmentState.choices,
        default=EnrollmentState.ACTIVE,
        db_index=True,
    )
    source = models.CharField(
        max_length=16, choices=EnrollmentSource.choices, default=EnrollmentSource.SELF
    )
    lessons_done = models.PositiveIntegerField(default=0)
    lessons_total = models.PositiveIntegerField(
        default=0, help_text="Published lessons in the course when last projected."
    )
    enrolled_at = models.DateTimeField(auto_now_add=True)
    last_activity_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "membership_enrollment"
        ordering = ["-last_activity_at", "-enrolled_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "course"], name="membership_unique_account_course"
            ),
        ]
        indexes = [
            models.Index(fields=["course", "state"], name="mship_enr_course_state_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.account_id} -> {self.course_id} ({self.state})"

    @property
    def percent_complete(self) -> int:
        if not self.lessons_total:
            return 0
        return min(100, round(self.lessons_done * 100 / self.lessons_total))


class LessonCompletion(models.Model):
    """Projection of one finished lesson. Written only by the projection."""

    account = models.ForeignKey(
        Account, on_delete=models.CASCADE, related_name="lesson_completions"
    )
    lesson = models.ForeignKey(
        "content.Lesson", on_delete=models.CASCADE, related_name="completions"
    )
    course = models.ForeignKey(
        "content.Course", on_delete=models.CASCADE, related_name="lesson_completions"
    )
    done_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When the document itself dates the work (latest quiz answer). The "
            "progress document carries no per-lesson finish time, so this stays "
            "null for a lesson marked done without answering a quiz."
        ),
    )
    observed_at = models.DateTimeField(
        auto_now=True, help_text="When the projection last saw this completion."
    )
    quiz_correct = models.PositiveIntegerField(default=0)
    quiz_total = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "membership_lesson_completion"
        ordering = ["-done_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "lesson"], name="membership_unique_account_lesson"
            ),
        ]
        indexes = [
            models.Index(fields=["course", "-done_at"], name="mship_lc_course_done_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.account_id} finished {self.lesson_id}"
