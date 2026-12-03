"""Django admin for member accounts — read-mostly staff fallback.

The React admin SPA (``/api/v1/admin/members/*``) is the primary surface. This
registration exists so the owner can inspect and correct rows through the Django
staff UI when the SPA is unavailable. Projections are not editable here: they
are derived from the progress document and a hand edit would be overwritten by
the next write.
"""

from django.contrib import admin

from apps.membership.models import (
    Account,
    AccountToken,
    Enrollment,
    LessonCompletion,
    MemberProgress,
    Membership,
)


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "display_name", "state", "locale", "created_at")
    list_filter = ("state", "locale", "public_profile")
    search_fields = ("user__email", "display_name", "handle")
    readonly_fields = ("created_at", "updated_at", "email_verified_at", "closed_at", "last_seen_at")
    inlines = [MembershipInline]


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = (
        "account",
        "course",
        "state",
        "lessons_done",
        "lessons_total",
        "last_activity_at",
    )
    list_filter = ("state", "source")
    search_fields = ("account__user__email", "course__slug")
    readonly_fields = tuple(
        f.name for f in Enrollment._meta.fields if f.name not in ("id", "state")
    )


@admin.register(LessonCompletion)
class LessonCompletionAdmin(admin.ModelAdmin):
    list_display = ("account", "lesson", "course", "done_at", "quiz_correct", "quiz_total")
    search_fields = ("account__user__email", "lesson__slug")
    readonly_fields = tuple(f.name for f in LessonCompletion._meta.fields if f.name != "id")


@admin.register(MemberProgress)
class MemberProgressAdmin(admin.ModelAdmin):
    list_display = ("account", "rev", "updated_at")
    readonly_fields = ("rev", "created_at", "updated_at")


@admin.register(AccountToken)
class AccountTokenAdmin(admin.ModelAdmin):
    """Hashes only; a token's plaintext never reaches the database."""

    list_display = ("account", "purpose", "expires_at", "used_at", "created_at")
    list_filter = ("purpose",)
    readonly_fields = tuple(f.name for f in AccountToken._meta.fields)
