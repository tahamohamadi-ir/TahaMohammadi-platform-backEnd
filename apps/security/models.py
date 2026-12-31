"""Audit log + MFA recovery code model (P3 admin-security)."""

from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
    )
    action = models.CharField(max_length=64)
    model_name = models.CharField(max_length=64, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    ip = models.CharField(max_length=45, blank=True)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Audit log"
        verbose_name_plural = "Audit logs"

    def __str__(self) -> str:
        return f"{self.action} ({self.created_at:%Y-%m-%d %H:%M:%S})"


class RecoveryCode(models.Model):
    """Hashed one-time MFA recovery token; plaintext exists only at issue time."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recovery_codes",
    )
    code_hash = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["user", "used_at"]),
        ]

    def __str__(self) -> str:
        state = "used" if self.used_at else "unused"
        return f"RecoveryCode({self.user_id}, {state})"


ADMIN_API_TOKEN_SCOPES: tuple[str, ...] = (
    "read",
    "draft_write",
    "media_upload",
    "publish",
    "members_admin",
)


class AdminApiToken(models.Model):
    """Scoped Bearer token for automated CMS tooling (MCP / CLI / harnesses).

    Only the SHA-256 hash and a short display prefix are stored; the raw token
    (``tm_adm_...``) is emitted once at creation time. Browser session, CSRF,
    and TOTP enforcement remain completely unchanged.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="admin_api_tokens",
    )
    name = models.CharField(max_length=120)
    prefix = models.CharField(max_length=16, unique=True, db_index=True)
    token_hash = models.CharField(max_length=64, unique=True)
    scopes = models.JSONField(default=list)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "revoked_at"]),
        ]
        verbose_name = "Admin API token"
        verbose_name_plural = "Admin API tokens"

    def __str__(self) -> str:
        state = "revoked" if self.revoked_at else "active"
        return f"AdminApiToken({self.prefix}..., {self.name}, {state})"

