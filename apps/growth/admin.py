from django.contrib import admin

from apps.growth.models import (
    PointRule,
    PromoCode,
    PromoRedemption,
    ReferralCode,
    ReferralConfig,
    ReferralEvent,
    RewardCatalogItem,
    RewardPointLedgerEntry,
    RewardPointWallet,
    RewardRedemption,
)

admin.site.register(PromoCode)
admin.site.register(PromoRedemption)
admin.site.register(ReferralConfig)
admin.site.register(ReferralCode)
admin.site.register(ReferralEvent)
admin.site.register(RewardPointWallet)
admin.site.register(RewardPointLedgerEntry)
admin.site.register(PointRule)
admin.site.register(RewardCatalogItem)
admin.site.register(RewardRedemption)
