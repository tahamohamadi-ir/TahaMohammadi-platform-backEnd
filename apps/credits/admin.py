from django.contrib import admin

from apps.credits.models import (
    CreditLedgerEntry,
    CreditReservation,
    CreditValuation,
    CreditWallet,
    FeatureRateCard,
)


@admin.register(CreditWallet)
class CreditWalletAdmin(admin.ModelAdmin):
    list_display = (
        "account",
        "balance_promo",
        "balance_monthly",
        "balance_purchased",
        "reserved_cached",
        "updated_at",
    )


@admin.register(CreditLedgerEntry)
class CreditLedgerEntryAdmin(admin.ModelAdmin):
    list_display = (
        "wallet",
        "entry_type",
        "bucket",
        "delta",
        "balance_after",
        "service_key",
        "feature_key",
        "created_at",
    )
    list_filter = ("entry_type", "bucket", "service_key")
    search_fields = ("idempotency_key", "feature_key", "note")


@admin.register(CreditReservation)
class CreditReservationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "wallet",
        "feature_key",
        "status",
        "held_amount",
        "settled_amount",
        "expires_at",
    )
    list_filter = ("status", "service_key")


@admin.register(CreditValuation)
class CreditValuationAdmin(admin.ModelAdmin):
    list_display = ("currency", "amount_per_credit", "effective_from", "is_active")
    list_filter = ("currency", "is_active")


@admin.register(FeatureRateCard)
class FeatureRateCardAdmin(admin.ModelAdmin):
    list_display = (
        "feature_key",
        "service_key",
        "unit_type",
        "unit_size",
        "unit_cost",
        "is_active",
    )
    list_filter = ("service_key", "unit_type", "is_active")
