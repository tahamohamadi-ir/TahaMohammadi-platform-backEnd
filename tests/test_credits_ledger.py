"""Tests for apps.credits double-entry wallet, metering, caps and S2S endpoints."""

from __future__ import annotations

import datetime
import json
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from apps.credits.models import (
    CreditBucket,
    CreditLedgerEntry,
    CreditReservation,
    CreditValuation,
    CurrencyCode,
    FeatureRateCard,
    LedgerEntryType,
    ReservationStatus,
    RoundingMode,
    UnitType,
)
from apps.credits.services import (
    CreditError,
    calculate_feature_cost,
    credit_wallet,
    debit_wallet,
    expire_stale_reservations,
    get_or_create_wallet,
    release_reservation,
    reserve_for_feature,
    settle_reservation,
)
from apps.membership.models import Account, AccountState, Membership, MembershipArea
from apps.security.models import AuditLog

User = get_user_model()
STRONG = "correct-horse-battery-7"


def _make_member(email="wallet@example.com") -> Account:
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=STRONG)
    account = Account.objects.create(
        user=user, state=AccountState.ACTIVE, display_name="Wallet User", locale="fa"
    )
    account.mark_verified()
    Membership.objects.create(account=account, area=MembershipArea.LEARNING)
    return account


@pytest.fixture
def staff(db, admin_user) -> Client:
    from django_otp.plugins.otp_totp.models import TOTPDevice

    device = TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin_user)
    session = client.session
    session["otp_device_id"] = device.persistent_id
    session.save()
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    return client


def test_bucket_drain_order_and_idempotency(db):
    acc = _make_member("drain@example.com")
    credit_wallet(
        acc,
        amount=10,
        entry_type=LedgerEntryType.PROMO,
        idempotency_key="grant-promo",
        bucket=CreditBucket.PROMO,
    )
    credit_wallet(
        acc,
        amount=15,
        entry_type=LedgerEntryType.GRANT,
        idempotency_key="grant-monthly",
        bucket=CreditBucket.MONTHLY,
    )
    credit_wallet(
        acc,
        amount=20,
        entry_type=LedgerEntryType.PURCHASE,
        idempotency_key="grant-purchased",
        bucket=CreditBucket.PURCHASED,
    )
    # Duplicate idempotency_key must not double credit
    credit_wallet(
        acc,
        amount=20,
        entry_type=LedgerEntryType.PURCHASE,
        idempotency_key="grant-purchased",
        bucket=CreditBucket.PURCHASED,
    )

    wallet = get_or_create_wallet(acc)
    assert wallet.total_balance == 45

    # Debit 30 -> takes 10 promo + 15 monthly + 5 purchased
    entries = debit_wallet(
        acc,
        amount=30,
        entry_type=LedgerEntryType.CONSUME,
        idempotency_key="debit-30",
    )
    assert len(entries) == 3
    # Duplicate debit must be idempotent
    entries_repeat = debit_wallet(
        acc,
        amount=30,
        entry_type=LedgerEntryType.CONSUME,
        idempotency_key="debit-30",
    )
    assert [e.pk for e in entries_repeat] == [e.pk for e in entries]

    wallet.refresh_from_db()
    assert wallet.balance_promo == 0
    assert wallet.balance_monthly == 0
    assert wallet.balance_purchased == 15
    assert wallet.available_balance == 15

    with pytest.raises(CreditError) as exc_info:
        debit_wallet(
            acc,
            amount=16,
            entry_type=LedgerEntryType.CONSUME,
            idempotency_key="debit-too-much",
        )
    assert exc_info.value.code == "INSUFFICIENT_CREDITS"


def test_multi_unit_rate_card_and_two_phase_metering(db):
    acc = _make_member("stt@example.com")
    credit_wallet(
        acc,
        amount=50,
        entry_type=LedgerEntryType.PURCHASE,
        idempotency_key="stt-seed",
        bucket=CreditBucket.PURCHASED,
    )
    card = FeatureRateCard.objects.create(
        feature_key="stt.transcribe.hq",
        service_key="stt-gpu",
        title_fa="تبدیل گفتار باکیفیت",
        title_en="HQ Speech-to-Text",
        unit_type=UnitType.AUDIO_SECOND,
        unit_size=Decimal("60"),
        rounding_mode=RoundingMode.CEIL,
        base_cost=0,
        unit_cost=5,
        min_cost=0,
        free_daily_units=Decimal("0"),
    )
    assert calculate_feature_cost(card, Decimal("150")) == 15

    # Reserve 200 seconds -> ceil(200/60) * 5 = 20 credits held
    res = reserve_for_feature(
        acc,
        feature_key="stt.transcribe.hq",
        estimated_units=200,
        idempotency_key="stt-job-1",
    )
    wallet = get_or_create_wallet(acc)
    assert res.held_amount == 20
    assert wallet.reserved_cached == 20
    assert wallet.available_balance == 30

    # Settle actual 150 seconds -> 15 charged, 5 unheld
    settled = settle_reservation(res.pk, actual_units=150)
    wallet.refresh_from_db()
    assert settled.status == ReservationStatus.SETTLED
    assert settled.settled_amount == 15
    assert wallet.reserved_cached == 0
    assert wallet.total_balance == 35
    assert CreditLedgerEntry.objects.filter(
        wallet=wallet, feature_key="stt.transcribe.hq", units_consumed=Decimal("150.000")
    ).exists()

    # Reserve then release on worker failure
    res2 = reserve_for_feature(
        acc,
        feature_key="stt.transcribe.hq",
        estimated_units=120,
        idempotency_key="stt-job-2",
    )
    wallet.refresh_from_db()
    assert wallet.reserved_cached == 10
    assert wallet.available_balance == 25

    released = release_reservation(res2.pk, reason="Worker timeout")
    wallet.refresh_from_db()
    assert released.status == ReservationStatus.RELEASED
    assert wallet.reserved_cached == 0
    assert wallet.available_balance == 35


def test_free_quota_spend_cap_and_expiration(db):
    acc = _make_member("cap@example.com")
    credit_wallet(
        acc,
        amount=100,
        entry_type=LedgerEntryType.PURCHASE,
        idempotency_key="cap-seed",
        bucket=CreditBucket.PURCHASED,
    )
    FeatureRateCard.objects.create(
        feature_key="ai.lesson_tutor",
        service_key="ai-worker",
        title_fa="دستیار درس",
        title_en="Lesson Tutor",
        unit_type=UnitType.REQUEST,
        unit_size=Decimal("1"),
        rounding_mode=RoundingMode.CEIL,
        unit_cost=10,
        free_daily_units=Decimal("1"),
        max_daily_credits_per_user=15,
    )
    # Request 1 uses the 1 free daily unit -> 0 held
    r1 = reserve_for_feature(
        acc, feature_key="ai.lesson_tutor", estimated_units=1, idempotency_key="tutor-1"
    )
    assert r1.held_amount == 0
    settle_reservation(r1.pk, actual_units=1)

    # Request 2 costs 10 (within 15 daily cap)
    r2 = reserve_for_feature(
        acc, feature_key="ai.lesson_tutor", estimated_units=1, idempotency_key="tutor-2"
    )
    assert r2.held_amount == 10

    # Request 3 would push held+spent to 20 > 15 cap
    with pytest.raises(CreditError) as exc_info:
        reserve_for_feature(
            acc, feature_key="ai.lesson_tutor", estimated_units=1, idempotency_key="tutor-3"
        )
    assert exc_info.value.code == "DAILY_SPEND_CAP_EXCEEDED"

    # Expire stale hold on r2
    CreditReservation.objects.filter(pk=r2.pk).update(
        expires_at=timezone.now() - datetime.timedelta(minutes=1)
    )
    assert expire_stale_reservations() == 1
    wallet = get_or_create_wallet(acc)
    assert wallet.reserved_cached == 0
    assert wallet.available_balance == 100


def test_internal_s2s_metering_and_admin_endpoints(db, staff, settings):
    settings.INTERNAL_SERVICE_KEYS = "secret-stt-key"
    acc = _make_member("s2s@example.com")
    credit_wallet(
        acc,
        amount=30,
        entry_type=LedgerEntryType.PURCHASE,
        idempotency_key="s2s-seed",
        bucket=CreditBucket.PURCHASED,
    )
    FeatureRateCard.objects.create(
        feature_key="stt.transcribe.standard",
        service_key="stt-gpu",
        title_fa="گفتار استاندارد",
        title_en="Standard STT",
        unit_type=UnitType.AUDIO_SECOND,
        unit_size=Decimal("60"),
        unit_cost=2,
    )

    anon = Client()
    assert (
        anon.post(
            "/api/v1/internal/credits/reserve",
            data="{}",
            content_type="application/json",
        ).status_code
        == 401
    )
    assert (
        anon.post(
            "/api/v1/internal/credits/reserve",
            data="{}",
            content_type="application/json",
            HTTP_X_SERVICE_KEY="wrong-key",
        ).status_code
        == 403
    )

    res_r = anon.post(
        "/api/v1/internal/credits/reserve",
        data=json.dumps(
            {
                "accountId": acc.pk,
                "featureKey": "stt.transcribe.standard",
                "estimatedUnits": 120,
                "idempotencyKey": "s2s-job-1",
            }
        ),
        content_type="application/json",
        HTTP_X_SERVICE_KEY="secret-stt-key",
    )
    assert res_r.status_code == 200
    res_id = res_r.json()["reservationId"]
    assert res_r.json()["heldAmount"] == 4

    res_s = anon.post(
        "/api/v1/internal/credits/settle",
        data=json.dumps({"reservationId": res_id, "actualUnits": 55}),
        content_type="application/json",
        HTTP_X_SERVICE_KEY="secret-stt-key",
    )
    assert res_s.status_code == 200
    assert res_s.json()["settledAmount"] == 2
    assert res_s.json()["refundedAmount"] == 2
    assert res_s.json()["balanceAfter"] == 28

    # Admin valuation & credit adjustment + AuditLog
    res_val = staff.post(
        "/api/v1/admin/credits/valuations",
        data=json.dumps({"currency": CurrencyCode.IRT, "amountPerCredit": "1000"}),
        content_type="application/json",
    )
    assert res_val.status_code == 201
    assert CreditValuation.objects.filter(currency="IRT").exists()

    res_adj = staff.post(
        f"/api/v1/admin/members/{acc.pk}/credits/adjust",
        data=json.dumps({"delta": 12, "bucket": "promo", "reason": "Support bonus"}),
        content_type="application/json",
    )
    assert res_adj.status_code == 200
    assert res_adj.json()["wallet"]["available"] == 40
    assert AuditLog.objects.filter(action="member.credits_adjust").exists()

    # Member wallet API & admin boundary
    m_client = Client(enforce_csrf_checks=True)
    m_client.defaults["HTTP_X_CSRFTOKEN"] = m_client.get("/api/account/csrf").json()["csrfToken"]
    m_client.post(
        "/api/account/login",
        data=json.dumps({"email": acc.user.email, "password": STRONG}),
        content_type="application/json",
    )
    w_res = m_client.get("/api/account/wallet")
    assert w_res.status_code == 200
    assert w_res.headers["Cache-Control"] == "no-store"
    assert w_res.json()["wallet"]["available"] == 40
    assert w_res.json()["valuations"]["IRT"]["amountPerCredit"] == "1000.0000"

    assert m_client.get("/api/v1/admin/credits/ledger").status_code == 403
