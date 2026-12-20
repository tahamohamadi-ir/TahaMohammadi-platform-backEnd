"""Policy Decision Point (PDP) for hierarchical access & entitlements."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.access.models import (
    AccessMode,
    AccessPolicy,
    DeniedVisibility,
    Entitlement,
    EntitlementEffect,
    EntitlementSource,
    MemberGroupMembership,
    Plan,
    PreviewMode,
    TargetType,
)
from apps.membership.models import Account, AccountState


@dataclass(frozen=True)
class AccessTarget:
    target_type: str
    target_key: str
    chapter_key: str | None = None


@dataclass(frozen=True)
class AccessDecision:
    target_type: str
    target_key: str
    allowed: bool
    access_mode: str
    reason: str
    inherited_from: str
    preview_mode: str
    credit_cost: int | None
    matching_plan_slugs: list[str]
    matched_entitlement_id: int | None
    quota_remaining: int | None
    denied_visibility: str = DeniedVisibility.SHOW_LOCKED
    preview_blocks: int = 2

    def to_dict(self) -> dict:
        return {
            "targetType": self.target_type,
            "targetKey": self.target_key,
            "allowed": self.allowed,
            "accessMode": self.access_mode,
            "reason": self.reason,
            "inheritedFrom": self.inherited_from,
            "previewMode": self.preview_mode,
            "previewBlocks": self.preview_blocks,
            "deniedVisibility": self.denied_visibility,
            "creditCost": self.credit_cost,
            "matchingPlanSlugs": list(self.matching_plan_slugs),
            "matchedEntitlementId": self.matched_entitlement_id,
            "quotaRemaining": self.quota_remaining,
        }


class QuotaExhaustedError(Exception):
    """Raised when a matching entitlement exists but its finite quota is depleted."""


def candidate_chain(
    target_type: str, target_key: str, *, chapter_key: str | None = None
) -> list[tuple[str, str]]:
    """Return (target_type, target_key) lookup order from most specific to most general."""
    chain: list[tuple[str, str]] = [(target_type, target_key)]
    if target_type == TargetType.LESSON:
        course_slug, _, _lesson_slug = target_key.partition("/")
        if chapter_key:
            chain.append((TargetType.CHAPTER, chapter_key))
        if course_slug:
            chain.append((TargetType.COURSE, course_slug))
        chain.append((TargetType.SECTION, "learning"))
    elif target_type == TargetType.CHAPTER:
        course_slug, _, _chapter_slug = target_key.partition("/")
        if course_slug:
            chain.append((TargetType.COURSE, course_slug))
        chain.append((TargetType.SECTION, "learning"))
    elif target_type == TargetType.COURSE:
        chain.append((TargetType.SECTION, "learning"))
    elif target_type == TargetType.PROJECT:
        chain.append((TargetType.SECTION, "projects"))
    elif target_type == TargetType.BOOK:
        chain.append((TargetType.SECTION, "books"))
    elif target_type == TargetType.ARTICLE:
        chain.append((TargetType.SECTION, "writing"))
    elif target_type == TargetType.FEATURE:
        tool_slug, dot, _rest = target_key.partition(".")
        if dot and tool_slug:
            chain.append((TargetType.TOOL, tool_slug))
    return chain


def _scope_match_rank(
    scope_type: str,
    scope_key: str,
    chain: list[tuple[str, str]],
) -> tuple[int, int] | None:
    """Return ``(chain_index, key_exact)`` where lower values win specificity."""
    for idx, (candidate_type, candidate_key) in enumerate(chain):
        if scope_type == candidate_type:
            if scope_key == candidate_key:
                return (idx, 0)
            if scope_key == "*":
                return (idx, 1)
    return None


def _scope_matches(
    scope_type: str,
    scope_key: str,
    chain: list[tuple[str, str]],
) -> bool:
    return _scope_match_rank(scope_type, scope_key, chain) is not None


def _entitlement_match_rank(
    entitlement: Entitlement,
    chain: list[tuple[str, str]],
    required_plans: set[str],
    plans_by_slug: dict[str, Plan],
) -> tuple[int, int] | None:
    if entitlement.scope_type == "plan":
        plan = entitlement.plan or plans_by_slug.get(entitlement.scope_key)
        if plan is None or not plan.is_active:
            return None
        best: tuple[int, int] | None = None
        if required_plans and plan.slug in required_plans:
            best = (0, 1)
        for scope in plan.included_scopes or []:
            if not isinstance(scope, dict):
                continue
            s_type = str(scope.get("targetType") or scope.get("target_type") or "")
            s_key = str(scope.get("targetKey") or scope.get("target_key") or "")
            if s_type and s_key:
                rank = _scope_match_rank(s_type, s_key, chain)
                if rank is not None and (best is None or rank < best):
                    best = rank
        return best

    return _scope_match_rank(entitlement.scope_type, entitlement.scope_key, chain)


def _entitlement_matches(
    entitlement: Entitlement,
    chain: list[tuple[str, str]],
    required_plans: set[str],
    plans_by_slug: dict[str, Plan],
) -> bool:
    return (
        _entitlement_match_rank(entitlement, chain, required_plans, plans_by_slug) is not None
    )


def _load_active_entitlements(account: Account) -> tuple[list[Entitlement], dict[str, Plan]]:
    now = timezone.now()
    group_ids = list(
        MemberGroupMembership.objects.filter(
            account=account, group__is_active=True
        ).values_list("group_id", flat=True)
    )
    owner_q = Q(account=account)
    if group_ids:
        owner_q |= Q(group_id__in=group_ids)

    rows = list(
        Entitlement.objects.filter(
            owner_q,
            revoked_at__isnull=True,
            starts_at__lte=now,
        )
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .select_related("plan")
        .order_by("expires_at", "id")
    )
    plan_slugs = {
        r.scope_key for r in rows if r.scope_type == "plan" and r.plan is None and r.scope_key
    }
    plans_by_slug: dict[str, Plan] = {
        r.plan.slug: r.plan for r in rows if r.plan is not None
    }
    if plan_slugs:
        for plan in Plan.objects.filter(slug__in=plan_slugs):
            plans_by_slug[plan.slug] = plan
    return rows, plans_by_slug


def _decide_one(
    target: AccessTarget,
    policies: dict[tuple[str, str], AccessPolicy],
    entitlements: list[Entitlement],
    plans_by_slug: dict[str, Plan],
    *,
    account: Account | None,
    is_staff: bool,
) -> AccessDecision:
    chain = candidate_chain(
        target.target_type, target.target_key, chapter_key=target.chapter_key
    )
    policy: AccessPolicy | None = None
    inherited_from = "default"
    for idx, pair in enumerate(chain):
        found = policies.get(pair)
        if found is not None:
            policy = found
            inherited_from = "self" if idx == 0 else pair[0]
            break

    denied_visibility = (
        policy.denied_visibility if policy else DeniedVisibility.SHOW_LOCKED
    )
    preview_blocks = policy.preview_blocks if policy else 2
    required_plans = (
        {str(s) for s in (policy.required_plan_slugs or []) if s} if policy else set()
    )

    if is_staff:
        return AccessDecision(
            target_type=target.target_type,
            target_key=target.target_key,
            allowed=True,
            access_mode=policy.access_mode if policy else AccessMode.PUBLIC,
            reason="staff",
            inherited_from=inherited_from,
            preview_mode=policy.preview_mode if policy else PreviewMode.SUMMARY,
            credit_cost=policy.credit_cost if policy else None,
            matching_plan_slugs=sorted(required_plans),
            matched_entitlement_id=None,
            quota_remaining=None,
            denied_visibility=denied_visibility,
            preview_blocks=preview_blocks,
        )

    # Evaluate explicit entitlements with specificity precedence so a user-level
    # deny on a child (e.g. lesson) overrides a group-level allow on a parent (e.g. course).
    best_ent: tuple[tuple[int, int, int, int], Entitlement] | None = None
    exhausted_match = False
    if account is not None and account.state == AccountState.ACTIVE:
        for ent in entitlements:
            rank = _entitlement_match_rank(ent, chain, required_plans, plans_by_slug)
            if rank is None:
                continue
            is_allow = 0 if ent.effect == EntitlementEffect.DENY else 1
            if is_allow == 1 and ent.quota_total is not None and ent.quota_used >= ent.quota_total:
                exhausted_match = True
                continue
            is_group = 0 if ent.account_id is not None else 1
            score = (rank[0], rank[1], is_group, is_allow)
            if best_ent is None or score < best_ent[0]:
                best_ent = (score, ent)

    if best_ent is not None and best_ent[1].effect == EntitlementEffect.DENY:
        deny_ent = best_ent[1]
        return AccessDecision(
            target_type=target.target_type,
            target_key=target.target_key,
            allowed=False,
            access_mode=policy.access_mode if policy else AccessMode.ENTITLED,
            reason="explicit_deny",
            inherited_from=inherited_from,
            preview_mode=policy.preview_mode if policy else PreviewMode.SUMMARY,
            credit_cost=None,
            matching_plan_slugs=sorted(required_plans),
            matched_entitlement_id=deny_ent.pk,
            quota_remaining=None,
            denied_visibility=denied_visibility,
            preview_blocks=preview_blocks,
        )

    if policy is None or policy.access_mode == AccessMode.PUBLIC:
        return AccessDecision(
            target_type=target.target_type,
            target_key=target.target_key,
            allowed=True,
            access_mode=AccessMode.PUBLIC,
            reason="public",
            inherited_from=inherited_from,
            preview_mode=policy.preview_mode if policy else PreviewMode.SUMMARY,
            credit_cost=None,
            matching_plan_slugs=[],
            matched_entitlement_id=None,
            quota_remaining=None,
            denied_visibility=denied_visibility,
            preview_blocks=preview_blocks,
        )

    if policy.access_mode == AccessMode.STAFF_ONLY:
        return AccessDecision(
            target_type=target.target_type,
            target_key=target.target_key,
            allowed=False,
            access_mode=policy.access_mode,
            reason="staff_only",
            inherited_from=inherited_from,
            preview_mode=PreviewMode.NONE,
            credit_cost=None,
            matching_plan_slugs=[],
            matched_entitlement_id=None,
            quota_remaining=None,
            denied_visibility=denied_visibility,
            preview_blocks=preview_blocks,
        )

    if account is None or account.state != AccountState.ACTIVE:
        return AccessDecision(
            target_type=target.target_type,
            target_key=target.target_key,
            allowed=False,
            access_mode=policy.access_mode,
            reason="auth_required",
            inherited_from=inherited_from,
            preview_mode=policy.preview_mode,
            credit_cost=policy.credit_cost,
            matching_plan_slugs=sorted(required_plans),
            matched_entitlement_id=None,
            quota_remaining=None,
            denied_visibility=denied_visibility,
            preview_blocks=preview_blocks,
        )

    if policy.access_mode == AccessMode.AUTHENTICATED:
        return AccessDecision(
            target_type=target.target_type,
            target_key=target.target_key,
            allowed=True,
            access_mode=policy.access_mode,
            reason="authenticated",
            inherited_from=inherited_from,
            preview_mode=policy.preview_mode,
            credit_cost=None,
            matching_plan_slugs=[],
            matched_entitlement_id=None,
            quota_remaining=None,
            denied_visibility=denied_visibility,
            preview_blocks=preview_blocks,
        )

    if best_ent is not None and best_ent[1].effect == EntitlementEffect.ALLOW:
        ent = best_ent[1]
        return AccessDecision(
            target_type=target.target_type,
            target_key=target.target_key,
            allowed=True,
            access_mode=policy.access_mode,
            reason="entitled",
            inherited_from=inherited_from,
            preview_mode=policy.preview_mode,
            credit_cost=policy.credit_cost,
            matching_plan_slugs=sorted(required_plans),
            matched_entitlement_id=ent.pk,
            quota_remaining=ent.quota_remaining,
            denied_visibility=denied_visibility,
            preview_blocks=preview_blocks,
        )

    if exhausted_match:
        return AccessDecision(
            target_type=target.target_type,
            target_key=target.target_key,
            allowed=False,
            access_mode=policy.access_mode,
            reason="quota_exhausted",
            inherited_from=inherited_from,
            preview_mode=policy.preview_mode,
            credit_cost=policy.credit_cost,
            matching_plan_slugs=sorted(required_plans),
            matched_entitlement_id=None,
            quota_remaining=0,
            denied_visibility=denied_visibility,
            preview_blocks=preview_blocks,
        )

    deny_reason = (
        "credit_required"
        if policy.access_mode == AccessMode.CREDIT_GATED
        else "entitlement_required"
    )
    return AccessDecision(
        target_type=target.target_type,
        target_key=target.target_key,
        allowed=False,
        access_mode=policy.access_mode,
        reason=deny_reason,
        inherited_from=inherited_from,
        preview_mode=policy.preview_mode,
        credit_cost=policy.credit_cost,
        matching_plan_slugs=sorted(required_plans),
        matched_entitlement_id=None,
        quota_remaining=None,
        denied_visibility=denied_visibility,
        preview_blocks=preview_blocks,
    )


def evaluate_many(
    account: Account | None,
    targets: Iterable[AccessTarget],
    *,
    user=None,
) -> list[AccessDecision]:
    """Batch-evaluate access decisions with bounded queries (zero N+1)."""
    target_list = list(targets)
    if not target_list:
        return []

    is_staff = bool(
        user is not None
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_staff", False)
    )
    if user is None and account is not None and getattr(account.user, "is_staff", False):
        # Staff flag is never inferred from account alone unless caller passes user,
        # preserving privilege separation on member_session.
        is_staff = False

    needed_types: set[str] = set()
    needed_keys: set[str] = set()
    for target in target_list:
        for p_type, p_key in candidate_chain(
            target.target_type, target.target_key, chapter_key=target.chapter_key
        ):
            needed_types.add(p_type)
            needed_keys.add(p_key)

    policies: dict[tuple[str, str], AccessPolicy] = {
        (row.target_type, row.target_key): row
        for row in AccessPolicy.objects.filter(
            is_active=True, target_type__in=needed_types, target_key__in=needed_keys
        )
    }

    if account is not None and account.state == AccountState.ACTIVE and not is_staff:
        entitlements, plans_by_slug = _load_active_entitlements(account)
    else:
        entitlements, plans_by_slug = [], {}

    return [
        _decide_one(
            target,
            policies,
            entitlements,
            plans_by_slug,
            account=account,
            is_staff=is_staff,
        )
        for target in target_list
    ]


def evaluate_access(
    account: Account | None,
    target_type: str,
    target_key: str,
    *,
    user=None,
    chapter_key: str | None = None,
) -> AccessDecision:
    return evaluate_many(
        account,
        [AccessTarget(target_type=target_type, target_key=target_key, chapter_key=chapter_key)],
        user=user,
    )[0]


@transaction.atomic
def consume_entitlement_quota(entitlement_id: int, amount: int = 1) -> Entitlement:
    """Atomically increment ``quota_used`` on a finite-quota entitlement."""
    if amount <= 0:
        raise ValueError("amount must be positive")
    ent = Entitlement.objects.select_for_update().filter(pk=entitlement_id).first()
    if ent is None or not ent.is_currently_valid():
        raise QuotaExhaustedError("Entitlement is missing or inactive.")
    if ent.quota_total is None:
        return ent
    if ent.quota_used + amount > ent.quota_total:
        raise QuotaExhaustedError("Entitlement quota exhausted.")
    ent.quota_used += amount
    ent.save(update_fields=["quota_used", "updated_at"])
    return ent


def grant_entitlement(
    *,
    account: Account | None = None,
    group=None,
    plan: Plan | None = None,
    scope_type: str,
    scope_key: str,
    source: str = EntitlementSource.ADMIN,
    effect: str = EntitlementEffect.ALLOW,
    quota_total: int | None = None,
    duration_days: int | None = None,
    expires_at=None,
    granted_by=None,
    reason: str = "",
    metadata: dict | None = None,
) -> Entitlement:
    """Create a validated Entitlement for an account or a group."""
    if (account is None) == (group is None):
        raise ValueError("Provide exactly one of account or group.")
    if effect not in EntitlementEffect.values:
        raise ValueError(f"Invalid effect: {effect!r}")
    now = timezone.now()
    if expires_at is None and duration_days is not None:
        expires_at = now + timezone.timedelta(days=int(duration_days))
    elif expires_at is None and plan is not None and plan.duration_days:
        expires_at = now + timezone.timedelta(days=int(plan.duration_days))

    return Entitlement.objects.create(
        account=account,
        group=group,
        plan=plan,
        scope_type=scope_type,
        scope_key=scope_key,
        source=source,
        effect=effect,
        quota_total=quota_total,
        starts_at=now,
        expires_at=expires_at,
        granted_by=granted_by,
        reason=reason[:240],
        metadata=metadata or {},
    )


__all__ = [
    "AccessDecision",
    "AccessTarget",
    "QuotaExhaustedError",
    "asdict",
    "candidate_chain",
    "consume_entitlement_quota",
    "evaluate_access",
    "evaluate_many",
    "grant_entitlement",
]
