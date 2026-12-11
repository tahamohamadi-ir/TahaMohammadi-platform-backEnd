from django.contrib import admin

from apps.access.models import AccessPolicy, Entitlement, MemberGroup, MemberGroupMembership, Plan


@admin.register(AccessPolicy)
class AccessPolicyAdmin(admin.ModelAdmin):
    list_display = ("target_type", "target_key", "access_mode", "is_active", "updated_at")
    list_filter = ("target_type", "access_mode", "is_active")
    search_fields = ("target_key", "note")


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ("slug", "title_en", "monthly_credit_grant", "duration_days", "is_active")
    list_filter = ("is_active",)
    search_fields = ("slug", "title_en", "title_fa")


@admin.register(MemberGroup)
class MemberGroupAdmin(admin.ModelAdmin):
    list_display = ("slug", "name_en", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("slug", "name_en", "name_fa")


@admin.register(MemberGroupMembership)
class MemberGroupMembershipAdmin(admin.ModelAdmin):
    list_display = ("group", "account", "role", "joined_at")
    list_filter = ("role",)


@admin.register(Entitlement)
class EntitlementAdmin(admin.ModelAdmin):
    list_display = (
        "scope_type",
        "scope_key",
        "account",
        "group",
        "source",
        "quota_used",
        "quota_total",
        "expires_at",
        "revoked_at",
    )
    list_filter = ("scope_type", "source")
    search_fields = ("scope_key", "reason")
