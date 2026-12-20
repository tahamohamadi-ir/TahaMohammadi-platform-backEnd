"""Access policies, plans, cohorts/groups and entitlements (ADR-0013).

Policies are keyed by language-independent slugs or feature keys so ``fa`` and
``en`` locales share one access rule. Entitlements may belong directly to an
``Account`` or to a ``MemberGroup`` (cohort), and optionally carry a finite
quota (e.g. mentoring sessions) and an expiry timestamp.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class TargetType(models.TextChoices):
    SECTION = "section", "Section"
    COURSE = "course", "Course"
    CHAPTER = "chapter", "Chapter"
    LESSON = "lesson", "Lesson"
    PROJECT = "project", "Project"
    BOOK = "book", "Book"
    ARTICLE = "article", "Article"
    TOOL = "tool", "Tool"
    SERVICE = "service", "Service"
    FEATURE = "feature", "Feature"


class DeniedVisibility(models.TextChoices):
    SHOW_LOCKED = "show_locked", "Show locked"
    HIDE = "hide", "Hide completely"


class EntitlementEffect(models.TextChoices):
    ALLOW = "allow", "Allow"
    DENY = "deny", "Deny"


class AccessMode(models.TextChoices):
    PUBLIC = "public", "Public"
    AUTHENTICATED = "authenticated", "Authenticated member"
    ENTITLED = "entitled", "Requires entitlement or plan"
    CREDIT_GATED = "credit_gated", "Requires credits or entitlement"
    STAFF_ONLY = "staff_only", "Staff only"


class PreviewMode(models.TextChoices):
    NONE = "none", "No preview"
    SUMMARY = "summary", "Summary & objectives only"
    FIRST_N_BLOCKS = "first_n_blocks", "First N blocks"


class EntitlementSource(models.TextChoices):
    ADMIN = "admin", "Granted by staff"
    PLAN = "plan", "Plan subscription"
    ORDER = "order", "Order purchase"
    VOUCHER = "voucher", "Promo or voucher code"
    REFERRAL = "referral", "Referral reward"
    REWARD = "reward", "Points reward"
    TRIAL = "trial", "Trial grant"
    CREDIT_UNLOCK = "credit_unlock", "Unlocked with credits"


class AccessPolicy(models.Model):
    """Access rule for a section, course, chapter, lesson, tool, service or feature."""

    target_type = models.CharField(max_length=24, choices=TargetType.choices)
    target_key = models.CharField(max_length=160)
    access_mode = models.CharField(
        max_length=24, choices=AccessMode.choices, default=AccessMode.PUBLIC, db_index=True
    )
    preview_mode = models.CharField(
        max_length=24, choices=PreviewMode.choices, default=PreviewMode.SUMMARY
    )
    preview_blocks = models.PositiveSmallIntegerField(default=2)
    denied_visibility = models.CharField(
        max_length=16,
        choices=DeniedVisibility.choices,
        default=DeniedVisibility.SHOW_LOCKED,
        db_index=True,
    )
    credit_cost = models.PositiveIntegerField(null=True, blank=True)
    required_plan_slugs = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    note = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "access_policy"
        ordering = ["target_type", "target_key"]
        constraints = [
            models.UniqueConstraint(
                fields=["target_type", "target_key"],
                name="access_policy_unique_target",
            ),
        ]
        indexes = [
            models.Index(
                fields=["target_type", "target_key", "is_active"],
                name="access_pol_type_key_act_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.target_type}:{self.target_key} -> {self.access_mode}"


class Plan(models.Model):
    """Reusable bundle of access scopes and optional monthly credit grant."""

    slug = models.SlugField(max_length=64, unique=True)
    title_fa = models.CharField(max_length=120)
    title_en = models.CharField(max_length=120)
    description_fa = models.TextField(blank=True)
    description_en = models.TextField(blank=True)
    included_scopes = models.JSONField(
        default=list,
        blank=True,
        help_text='List of {"targetType": "...", "targetKey": "..."} entries.',
    )
    monthly_credit_grant = models.PositiveIntegerField(default=0)
    duration_days = models.PositiveIntegerField(null=True, blank=True)
    price_irt = models.PositiveBigIntegerField(null=True, blank=True)
    price_usd_cents = models.PositiveIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "access_plan"
        ordering = ["sort_order", "slug"]

    def __str__(self) -> str:
        return self.slug


class MemberGroup(models.Model):
    """Cohort, university class, or organization group holding shared entitlements."""

    slug = models.SlugField(max_length=64, unique=True)
    name_fa = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "access_member_group"
        ordering = ["slug"]

    def __str__(self) -> str:
        return self.slug


class MemberGroupMembership(models.Model):
    """Membership of an account inside a cohort/group."""

    group = models.ForeignKey(
        MemberGroup, on_delete=models.CASCADE, related_name="memberships"
    )
    account = models.ForeignKey(
        "membership.Account",
        on_delete=models.CASCADE,
        related_name="group_memberships",
    )
    role = models.CharField(max_length=24, default="member")
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "access_member_group_membership"
        ordering = ["-joined_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["group", "account"], name="access_unique_group_account"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.group.slug}:{self.account_id}"


class Entitlement(models.Model):
    """Active, scheduled, expired, or revoked access grant for an account or group."""

    account = models.ForeignKey(
        "membership.Account",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="entitlements",
    )
    group = models.ForeignKey(
        MemberGroup,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="entitlements",
    )
    plan = models.ForeignKey(
        Plan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="entitlements",
    )
    scope_type = models.CharField(max_length=24)
    scope_key = models.CharField(max_length=160)
    source = models.CharField(
        max_length=24, choices=EntitlementSource.choices, default=EntitlementSource.ADMIN
    )
    effect = models.CharField(
        max_length=12,
        choices=EntitlementEffect.choices,
        default=EntitlementEffect.ALLOW,
        db_index=True,
    )
    quota_total = models.PositiveIntegerField(null=True, blank=True)
    quota_used = models.PositiveIntegerField(default=0)
    starts_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="granted_entitlements",
    )
    reason = models.CharField(max_length=240, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "access_entitlement"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(account__isnull=False, group__isnull=True)
                    | Q(account__isnull=True, group__isnull=False)
                ),
                name="access_entitlement_account_xor_group",
            ),
        ]
        indexes = [
            models.Index(
                fields=["account", "revoked_at", "expires_at"],
                name="access_ent_acct_active_idx",
            ),
            models.Index(
                fields=["group", "revoked_at", "expires_at"],
                name="access_ent_grp_active_idx",
            ),
            models.Index(
                fields=["scope_type", "scope_key"],
                name="access_ent_scope_idx",
            ),
        ]

    def __str__(self) -> str:
        owner = f"acct:{self.account_id}" if self.account_id else f"grp:{self.group_id}"
        return f"{owner} -> {self.scope_type}:{self.scope_key}"

    def is_currently_valid(self, now=None) -> bool:
        now = now or timezone.now()
        if self.revoked_at is not None:
            return False
        if self.starts_at and self.starts_at > now:
            return False
        if self.expires_at and self.expires_at <= now:
            return False
        return True

    @property
    def quota_remaining(self) -> int | None:
        if self.quota_total is None:
            return None
        return max(0, self.quota_total - self.quota_used)
