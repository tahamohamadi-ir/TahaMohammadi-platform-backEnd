"""Read-only Django admin registration for AuditLog (P3 admin-security slice)."""

from django.contrib import admin

from apps.security.models import AdminApiToken, AuditLog


@admin.register(AdminApiToken)
class AdminApiTokenAdmin(admin.ModelAdmin):
    list_display = ("prefix", "name", "user", "scopes", "expires_at", "revoked_at", "last_used_at")
    list_filter = ("revoked_at",)
    search_fields = ("prefix", "name", "user__email")
    readonly_fields = ("prefix", "token_hash", "created_at", "last_used_at")
    exclude = ()

    def has_add_permission(self, request):
        # Issue tokens via ``manage.py create_admin_token`` so raw values aren't stored.
        return False


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "action", "user", "model_name", "object_id", "ip")
    list_filter = ("action", "model_name")
    search_fields = ("action", "model_name", "object_id", "ip", "detail")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    readonly_fields = tuple(field.name for field in AuditLog._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser
