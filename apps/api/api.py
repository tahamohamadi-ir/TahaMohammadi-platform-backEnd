"""Public read-only CMS API (django-ninja) — published content only, no auth.

Only fields safe for public projection are exposed: no status, no internal
notes. Unknown resources raise 404 with a JSON body and no stack trace.

Public edge exposure of ``/api/`` remains deferred (DEFER-0017); this module is
for in-process and optional build-time ``CMS_API_BASE`` consumers only.
"""

import json
import re
import time
from datetime import date, datetime
from pathlib import PurePosixPath

from django.http import FileResponse, HttpResponse, HttpResponseNotModified
from ninja import Field, NinjaAPI, Schema
from ninja.errors import HttpError
from ninja.errors import ValidationError as NinjaValidationError
from ninja.pagination import PageNumberPagination, paginate

from apps.access.content_filter import (
    ContentAccessOut,
    access_out,
    attach_access,
    check_detail_access,
    filter_items_for_request,
    mark_private_response,
    truncate_markdown_blocks,
    truncate_story_dict,
)
from apps.access.models import AccessMode, PreviewMode, TargetType
from apps.api.admin_siteconfig import (
    LocalizedAudienceLinkOut,
    LocalizedFeaturedRecordOut,
    LocalizedNavLinkOut,
    LocalizedSceneOut,
    LocalizedSiteSeoOut,
)
from apps.api.record_resolver import (
    _ID_RE,
    MAX_ID,
    RESOLVER_FAMILIES,
    ROUTE_FAMILY_MAP,
    ErrorEnvelopeOut,
    WorkRefOut,
    _error_response,
    _extract_summary,
)
from apps.atlas.preview_tokens import (
    AtlasPreviewCapability,
    parse_atlas_preview_token,
)
from apps.atlas.projection import build_locale_projection, canonical_json, projection_etag
from apps.atlas.validation import FailedServingGate, validate_payload_contract
from apps.composition.blocks import KIND_PAGE
from apps.composition.models import CompositionPage
from apps.composition.projection import (
    page_key,
    public_page_document,
    public_story_document,
)
from apps.content.models import (
    AccessState,
    Article,
    ArticleSlugRedirect,
    Book,
    Chapter,
    Collection,
    Course,
    CreativeWork,
    Download,
    GlossaryTerm,
    GraphNode,
    GraphNodeRelated,
    GraphVersion,
    HomeModule,
    Landing,
    Lesson,
    Locale,
    Profile,
    Project,
    Publication,
    ResearchStatement,
    ResearchTopic,
    Series,
    Talk,
    TopicTag,
)
from apps.content.published import (
    FAMILY_TO_ENTITY_KEY,
    order_like,
    published_list_extras,
    resolve_published_detail,
    resolve_published_target,
)
from apps.content.services.public_projection import (
    published_for_locale,
    sanitize_public_richtext,
)
from apps.media.models import Media
from apps.media.public_urls import public_media_ref
from apps.siteconfig.models import LocalizedSiteSettings, SiteSettings

api = NinjaAPI(title="Taha CMS Public API", version="0.4.0")


_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class PublicDownloadOut(Schema):
    """One current CV/resume download from the media library (active only)."""

    kind: str
    title: str
    note: str
    href: str
    mime: str
    size_bytes: int
    updated_at: datetime | None


class PublicContactBlockOut(Schema):
    """Public contact details (owner-published; empty strings are omitted upstream).

    Phone numbers are deliberately NOT projected — they stay private in the
    admin settings (owner decision 2026-08-23).
    """

    email: str = ""
    location: str = ""
    linkedin: str = ""
    orcid: str = ""
    employer: str = ""
    employerUrl: str = ""
    formEnabled: bool = False


class PublicSiteSettingsOut(Schema):
    """Public site presentation used by Astro at build time.

    Only ``primaryColor``, active current-document downloads and the public
    contact block are projected. Inactive media slots are omitted
    (private-by-default).
    """

    primaryColor: str
    downloads: list[PublicDownloadOut] = Field(default_factory=list)
    contact: PublicContactBlockOut = Field(default_factory=PublicContactBlockOut)
    brandName: str = ""
    tagline: str = ""
    footerText: str = ""
    seoDefaultTitle: str = ""
    seoDefaultDescription: str = ""


def _public_media_href(media: Media) -> str:
    name = (media.file.name or "").lstrip("/")
    return f"/media/{name}"


def _public_download(kind: str, media: Media | None) -> PublicDownloadOut | None:
    if media is None or not media.is_active:
        return None
    return PublicDownloadOut(
        kind=kind,
        title=media.title,
        note=(media.alt_text or "").strip(),
        href=_public_media_href(media),
        mime=media.mime,
        size_bytes=media.size,
        updated_at=media.updated_at,
    )


class LandingOut(Schema):
    """Public projection of a published landing page."""

    locale: str
    slug: str
    title: str
    body: str
    seo_title: str
    seo_description: str
    published_at: datetime | None


class ProfileOut(Schema):
    """Public projection of a published profile page."""

    locale: str
    slug: str
    title: str
    body: str
    seo_title: str
    seo_description: str
    published_at: datetime | None


class TopicTagOut(Schema):
    """Public topic tag projection (P10-01 glossary)."""

    name: str
    slug: str
    locale: str
    description: str = ""
    synonyms: str = ""


class SeriesOut(Schema):
    """Public series projection (published series only)."""

    locale: str
    slug: str
    title: str
    description: str
    ordering: int
    published_at: datetime | None


class PublicMediaOut(Schema):
    """Active Media library projection (URL only when is_active)."""

    url: str
    alt: str
    mime: str = ""
    title: str = ""
    size: int = 0


def _obj_access_decision(obj):
    return getattr(obj, "_access_decision", None)


def _obj_is_locked(obj) -> bool:
    dec = _obj_access_decision(obj)
    return dec is not None and not dec.allowed


def _obj_access_out(obj) -> ContentAccessOut | None:
    dec = _obj_access_decision(obj)
    if dec is None:
        return None
    return access_out(dec, preview_truncated=bool(getattr(obj, "_access_preview_truncated", False)))


class ArticleListOut(Schema):
    """Public article list card (no full body)."""

    locale: str
    slug: str
    title: str
    excerpt: str
    license: str
    reading_time_minutes: int
    published_at: datetime | None
    updated_at: datetime | None
    topic_tags: list[TopicTagOut] = Field(default_factory=list)
    series: list[SeriesOut] = Field(default_factory=list)
    featured_image: PublicMediaOut | None = None
    access: ContentAccessOut | None = None

    @staticmethod
    def resolve_excerpt(obj: Article) -> str:
        dec = _obj_access_decision(obj)
        if dec is not None and not dec.allowed and dec.preview_mode == PreviewMode.NONE:
            return ""
        return str(obj.excerpt or "")

    @staticmethod
    def resolve_access(obj: Article) -> ContentAccessOut | None:
        return _obj_access_out(obj)

    @staticmethod
    def resolve_topic_tags(obj: Article) -> list[TopicTag]:
        return list(obj.topic_tags.filter(locale=obj.locale).order_by("name"))

    @staticmethod
    def resolve_series(obj: Article) -> list[Series]:
        return list(obj.series.public().order_by("ordering", "slug"))

    @staticmethod
    def resolve_featured_image(obj: Article, context) -> dict | None:
        request = context.get("request") if context else None
        return public_media_ref(
            getattr(obj, "featured_image", None),
            request,
            locale=obj.locale,
        )


class StoryBlockOut(Schema):
    blockType: str
    settings: dict = Field(default_factory=dict)


class StorySectionOut(Schema):
    layout: str
    ratio: str
    blocks: list[StoryBlockOut] = Field(default_factory=list)


class StoryDocumentOut(Schema):
    locale: str
    title: str
    sections: list[StorySectionOut] = Field(default_factory=list)


class PublicSeoOut(Schema):
    """Publication metadata SEO projection with title/description/image."""

    title: str
    description: str
    image: str | None = None


class AlternateLocaleOut(Schema):
    """Alternate locale route projection resolved via explicit translation key."""

    locale: str
    slug: str
    routeFamily: str
    courseSlug: str | None = None


def _resolve_public_seo(obj, context=None) -> PublicSeoOut:
    title = (getattr(obj, "seo_title", "") or "").strip()
    if not title:
        title = (getattr(obj, "title", "") or "").strip()

    description = (getattr(obj, "seo_description", "") or "").strip()
    if not description:
        family = obj.__class__.__name__.lower()
        if family == "collection":
            summary_raw = getattr(obj, "description", "") or getattr(obj, "title", "") or ""
            description = summary_raw.strip()
        else:
            description = _extract_summary(family, obj)

    image_url = None
    social_img = getattr(obj, "social_image", None)
    if not social_img:
        social_img = getattr(obj, "featured_image", None) or getattr(obj, "cover_media", None)
    if social_img:
        request = context.get("request") if context else None
        ref = public_media_ref(social_img, request, locale=getattr(obj, "locale", None))
        if isinstance(ref, dict):
            image_url = ref.get("url")
        elif hasattr(ref, "url"):
            image_url = ref.url

    return PublicSeoOut(
        title=title,
        description=description,
        image=image_url,
    )


PUBLIC_RESOLVER_FAMILIES: dict[str, type] = {
    **RESOLVER_FAMILIES,
    "lesson": Lesson,
    "collection": Collection,
}

PUBLIC_ROUTE_FAMILY_MAP: dict[str, str] = {
    **ROUTE_FAMILY_MAP,
    "lesson": "education",
    "collection": "collections",
}


def _entity_key_for_family(family_str: str) -> str:
    """Map a public family name to the snapshot entity key (A04)."""
    return FAMILY_TO_ENTITY_KEY.get(family_str, family_str)


def _resolve_public_alternates(obj) -> list[AlternateLocaleOut]:
    translation_key = getattr(obj, "translation_key", None)
    if not translation_key:
        return []

    model = obj.__class__
    public_mgr = getattr(model.objects, "public", None)
    if public_mgr is None:
        return []

    siblings = list(
        public_mgr().filter(translation_key=translation_key).exclude(pk=obj.pk).order_by("locale")
    )
    family = model.__name__.lower()
    route_family = PUBLIC_ROUTE_FAMILY_MAP.get(family, family)
    entity_key = _entity_key_for_family(family)

    alternates: list[AlternateLocaleOut] = []
    seen_locales: set[str] = set()

    def _append_alternate(sibling) -> None:
        if sibling.locale in seen_locales:
            return
        seen_locales.add(sibling.locale)
        course_slug = None
        if hasattr(sibling, "course"):
            course_slug = getattr(getattr(sibling, "course", None), "slug", None)
        alternates.append(
            AlternateLocaleOut(
                locale=sibling.locale,
                slug=sibling.slug,
                routeFamily=route_family,
                courseSlug=course_slug,
            )
        )

    for sibling in siblings:
        _append_alternate(sibling)
    # A04: still-published (snapshot-backed) translations stay linked.
    live_ids = {s.pk for s in siblings} | {obj.pk}
    for other_locale in ("fa", "en"):
        if other_locale == getattr(obj, "locale", None):
            continue
        for extra in published_list_extras(model, entity_key, other_locale, live_ids):
            if getattr(extra, "translation_key", None) == translation_key:
                _append_alternate(extra)
                live_ids.add(extra.pk)
    alternates.sort(key=lambda a: a.locale)
    return alternates


def _resolve_public_related_records(obj) -> list[WorkRefOut]:
    raw_refs = getattr(obj, "related_records", None)
    if not raw_refs or not isinstance(raw_refs, list):
        return []

    locale = getattr(obj, "locale", None)
    if not locale:
        return []

    results: list[WorkRefOut] = []
    for ref in raw_refs:
        if not isinstance(ref, dict):
            continue
        family = ref.get("family")
        raw_id = ref.get("id")
        if not family or not raw_id:
            continue
        family_str = str(family).lower()
        model = PUBLIC_RESOLVER_FAMILIES.get(family_str)
        if model is None:
            continue
        raw_id_str = str(raw_id)
        if not _ID_RE.match(raw_id_str):
            continue
        try:
            pk = int(raw_id_str)
            if pk > MAX_ID:
                continue
        except (TypeError, ValueError):
            continue

        public_mgr = getattr(model.objects, "public", None)
        if public_mgr is None:
            continue
        target = resolve_published_target(model, _entity_key_for_family(family_str), pk, locale)
        if target is None:
            continue

        route_family = PUBLIC_ROUTE_FAMILY_MAP.get(family_str, family_str)
        if family_str == "lesson":
            summary = (getattr(target, "summary", "") or getattr(target, "title", "") or "").strip()
            course_slug = getattr(getattr(target, "course", None), "slug", None)
        elif family_str == "collection":
            summary_raw = getattr(target, "description", "") or getattr(target, "title", "") or ""
            summary = summary_raw.strip()
            course_slug = None
        else:
            summary = _extract_summary(family_str, target)
            course_slug = None
        results.append(
            WorkRefOut(
                family=family_str,
                id=str(target.pk),
                locale=target.locale,
                slug=target.slug,
                title=target.title,
                summary=summary,
                routeFamily=route_family,
                courseSlug=course_slug,
            )
        )
    return results


class PublicPublicationMetadataMixinOut(Schema):
    """Shared publication metadata projection: SEO, translation alternates, related records."""

    seo: PublicSeoOut | None = None
    alternates: list[AlternateLocaleOut] = Field(default_factory=list)
    access: ContentAccessOut | None = None
    relatedRecords: list[WorkRefOut] = Field(default_factory=list)

    @staticmethod
    def resolve_seo(obj, context) -> PublicSeoOut:
        return _resolve_public_seo(obj, context)

    @staticmethod
    def resolve_alternates(obj) -> list[AlternateLocaleOut]:
        return _resolve_public_alternates(obj)

    @staticmethod
    def resolve_relatedRecords(obj) -> list[WorkRefOut]:
        return _resolve_public_related_records(obj)


class ArticleDetailOut(ArticleListOut, PublicPublicationMetadataMixinOut):
    """Public article detail including sanitized rich-text body and optional story."""

    body: str
    accessibility_notes: str
    story: StoryDocumentOut | None = None

    @staticmethod
    def resolve_body(obj: Article) -> str:
        dec = _obj_access_decision(obj)
        if dec is not None and not dec.allowed:
            if dec.preview_mode == PreviewMode.FIRST_N_BLOCKS:
                truncated, was_truncated = truncate_markdown_blocks(
                    str(obj.body or ""), dec.preview_blocks
                )
                if was_truncated:
                    attach_access(obj, dec, preview_truncated=True)
                return sanitize_public_richtext(truncated)
            return ""
        return sanitize_public_richtext(str(obj.body or ""))

    @staticmethod
    def resolve_story(obj: Article) -> dict | None:
        dec = _obj_access_decision(obj)
        if dec is not None and not dec.allowed:
            if dec.preview_mode == PreviewMode.FIRST_N_BLOCKS:
                raw_story = public_story_document(getattr(obj, "story", None), obj.locale)
                truncated, was_truncated = truncate_story_dict(raw_story, dec.preview_blocks)
                if was_truncated:
                    attach_access(obj, dec, preview_truncated=True)
                return truncated
            return None
        return public_story_document(getattr(obj, "story", None), obj.locale)


class ArticleSlugRedirectOut(Schema):
    """Public slug-redirect mapping for stable URLs after slug changes."""

    locale: str
    old_slug: str
    new_slug: str


@api.get(
    "/site",
    response=PublicSiteSettingsOut,
    summary="Public site settings (primaryColor + current CV/resume downloads)",
)
def get_public_site_settings(request) -> PublicSiteSettingsOut:
    settings = (
        SiteSettings.objects.select_related("current_cv_media", "current_resume_media")
        .filter(site_key="default")
        .first()
    )
    if settings is None:
        settings = SiteSettings.get_singleton()
    color = (settings.primary_color or "").strip()
    if not _HEX_COLOR_RE.fullmatch(color):
        color = "#1f2937"
    downloads: list[PublicDownloadOut] = []
    for kind, media in (
        ("academic_cv", settings.current_cv_media),
        ("industry_resume", settings.current_resume_media),
    ):
        item = _public_download(kind, media)
        if item is not None:
            downloads.append(item)
    return PublicSiteSettingsOut(
        primaryColor=color,
        downloads=downloads,
        contact=PublicContactBlockOut(
            email=(settings.contact_email or "").strip(),
            location=(settings.contact_location or "").strip(),
            linkedin=(settings.contact_linkedin or "").strip(),
            orcid=(settings.contact_orcid or "").strip(),
            employer=(settings.contact_employer or "").strip(),
            employerUrl=(settings.contact_employer_url or "").strip(),
            formEnabled=bool(settings.contact_form_enabled),
        ),
        brandName=(settings.brand_name or "").strip(),
        tagline=(settings.tagline or "").strip(),
        footerText=(settings.footer_text or "").strip(),
        seoDefaultTitle=(settings.seo_default_title or "").strip(),
        seoDefaultDescription=(settings.seo_default_description or "").strip(),
    )


class LocalizedSiteSettingsPublicOut(Schema):
    """Published localized site settings (PRODUCT-V2 §I04)."""

    locale: str
    revision: str
    brandName: str
    contentCopy: dict[str, str] = Field(default_factory=dict)
    featuredRecords: list[LocalizedFeaturedRecordOut] = Field(default_factory=list)
    brandMedia: PublicMediaOut | None = None
    tagline: str
    footerText: str
    seo: LocalizedSiteSeoOut
    navLinks: list[LocalizedNavLinkOut] = Field(default_factory=list)
    audienceLinks: list[LocalizedAudienceLinkOut] = Field(default_factory=list)
    scene: LocalizedSceneOut
    updatedAt: str


@api.get(
    "/v1/site/{locale}",
    response={200: LocalizedSiteSettingsPublicOut, 404: ErrorEnvelopeOut},
    summary="Published localized site settings for a locale (fail-closed, no fallback).",
)
def get_localized_site_settings(request, locale: str):
    """Serve published localized site settings for a locale (fail-closed, no fallback)."""
    if locale not in ("fa", "en"):
        return _error_response(request, 404, "NOT_FOUND", f"Locale '{locale}' not supported.")
    item = LocalizedSiteSettings.objects.filter(locale=locale).first()
    if item is None or item.status != "published" or not item.published_payload:
        return _error_response(
            request,
            404,
            "NOT_FOUND",
            f"Published site settings not found for locale '{locale}'.",
        )
    payload = dict(item.published_payload)
    # Revocation and locale changes apply even to old settings snapshots. Use
    # current public eligibility, not draft settings or a stored descriptor.
    references = payload.get("featuredRecords")
    public_references = []
    # Home renders three selected projects plus three selected publications
    # from one shared list; keep the public bound identical to the admin
    # update bound below.
    for reference in references[:6] if isinstance(references, list) else []:
        if not isinstance(reference, dict):
            continue
        family, record_id = reference.get("family"), reference.get("id")
        model = RESOLVER_FAMILIES.get(family) if isinstance(family, str) else None
        if (
            model is None
            or not isinstance(record_id, str)
            or not _ID_RE.fullmatch(record_id)
            or int(record_id) > MAX_ID
        ):
            continue
        if model.objects.public().filter(pk=int(record_id), locale=locale).exists():
            public_references.append({"family": family, "id": record_id})
    payload["featuredRecords"] = public_references
    media_id = payload.pop("brandMediaId", None)
    media = (
        Media.objects.filter(pk=media_id, is_active=True).exclude(file="").first()
        if type(media_id) is int and 0 < media_id <= MAX_ID
        else None
    )
    payload["brandMedia"] = public_media_ref(media, request, locale=locale)
    return payload


class JourneyMilestoneOut(Schema):
    """One timeline milestone projected from a published profile's entries."""

    kind: str
    title: str = ""
    subtitle: str = ""
    period: str = ""


class ProfileJourneyOut(Schema):
    """Published career timeline for a locale (fail-closed, no fallback)."""

    locale: str
    milestones: list[JourneyMilestoneOut] = Field(default_factory=list)


@api.get(
    "/v1/site/{locale}/journey",
    response={200: ProfileJourneyOut, 404: ErrorEnvelopeOut},
    summary="Published career timeline for a locale (fail-closed, no fallback).",
)
def get_profile_journey(request, locale: str):
    """Project the published about profile's experience/education entries.

    Only the live-published ``about`` profile exposes its child entries;
    entry rows carry no independent publication state, so snapshot fallback
    is deliberately not applied here (it could leak draft child rows).
    Family order is explicit ``ordering``; experience precedes education.
    Degree and field are comma-joined from real record fields.
    """
    if locale not in ("fa", "en"):
        return _error_response(request, 404, "NOT_FOUND", f"Locale '{locale}' not supported.")
    profile = (
        Profile.objects.public()
        .filter(locale=locale, slug="about")
        .prefetch_related("experience_entries", "education_entries")
        .first()
    )
    if profile is None:
        return _error_response(
            request, 404, "NOT_FOUND", f"Published journey not found for locale '{locale}'."
        )
    milestones = [
        {
            "kind": "experience",
            "title": entry.role,
            "subtitle": entry.organization,
            "period": entry.period,
        }
        for entry in profile.experience_entries.all()
    ]
    milestones.extend(
        {
            "kind": "education",
            "title": f"{entry.degree}, {entry.field}" if entry.field else entry.degree,
            "subtitle": entry.institution,
            "period": entry.period,
        }
        for entry in profile.education_entries.all()
    )
    return {"locale": locale, "milestones": milestones}


@api.get(
    "/landings/{locale}",
    response=list[LandingOut],
    summary="List published landing pages for a locale",
)
def list_landings(request, locale: str) -> list[Landing]:
    items = list(published_for_locale(Landing.objects, locale))
    items.extend(published_list_extras(Landing, "landing", locale, {o.pk for o in items}))
    return order_like(items, "slug")


@api.get(
    "/landings/{locale}/{slug}",
    response=LandingOut,
    summary="Get one published landing page by slug",
)
def get_landing(request, locale: str, slug: str) -> Landing:
    # A04: fall back to the publication snapshot while the row is a draft.
    landing = resolve_published_detail(Landing, "landing", locale, slug)
    if landing is None:
        raise HttpError(404, "landing not found")
    return landing


@api.get(
    "/profiles/{locale}",
    response=list[ProfileOut],
    summary="List published profile pages for a locale",
)
def list_profiles(request, locale: str) -> list[Profile]:
    items = list(published_for_locale(Profile.objects, locale))
    items.extend(published_list_extras(Profile, "profile", locale, {o.pk for o in items}))
    return order_like(items, "slug")


@api.get(
    "/profiles/{locale}/{slug}",
    response=ProfileOut,
    summary="Get one published profile page by slug",
)
def get_profile(request, locale: str, slug: str) -> Profile:
    # A04: fall back to the publication snapshot while the row is a draft.
    profile = resolve_published_detail(Profile, "profile", locale, slug)
    if profile is None:
        raise HttpError(404, "profile not found")
    return profile


@api.get(
    "/articles/{locale}",
    response=list[ArticleListOut],
    summary="List published articles for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_articles(
    request,
    response: HttpResponse,
    locale: str,
    tag: str | None = None,
    series: str | None = None,
):
    qs = (
        Article.objects.public()
        .filter(locale=locale)
        .select_related("featured_image")
        .prefetch_related("topic_tags", "series")
        .order_by("-published_at", "slug")
    )
    if tag:
        qs = qs.filter(topic_tags__slug=tag, topic_tags__locale=locale)
    if series:
        published_series = Series.objects.public().filter(locale=locale, slug=series)
        qs = qs.filter(series__in=published_series)
    items = list(qs.distinct())
    # A04: still-published (snapshot-backed) records stay listed.
    extras = published_list_extras(Article, "article", locale, {a.pk for a in items})
    if tag:
        extras = [e for e in extras if e.topic_tags.filter(locale=locale, slug=tag).exists()]
    if series:
        series_ids = set(
            Series.objects.public().filter(locale=locale, slug=series).values_list("pk", flat=True)
        )
        extras = [e for e in extras if set(e.series.values_list("pk", flat=True)) & series_ids]
    ordered = order_like(items + extras, "-published_at", "slug")
    visible, _decisions, restricted = filter_items_for_request(
        request, TargetType.ARTICLE, ordered, lambda a: a.slug
    )
    mark_private_response(request, response, restricted=restricted)
    return visible


@api.get(
    "/articles/{locale}/{slug}",
    response=ArticleDetailOut,
    summary="Get one published article by slug",
)
def get_article(request, response: HttpResponse, locale: str, slug: str) -> Article:
    # A04: fall back to the publication snapshot while the row is a draft.
    article = resolve_published_detail(
        Article,
        "article",
        locale,
        slug,
        base_qs=Article.objects.public()
        .select_related("story", "featured_image")
        .prefetch_related("topic_tags", "series", "story__sections__blocks"),
    )
    if article is None:
        raise HttpError(404, "article not found")
    decision = check_detail_access(
        request, TargetType.ARTICLE, article.slug, not_found_message="article not found"
    )
    preview_truncated = False
    if not decision.allowed and decision.preview_mode == PreviewMode.FIRST_N_BLOCKS:
        _, body_trunc = truncate_markdown_blocks(str(article.body or ""), decision.preview_blocks)
        raw_story = public_story_document(getattr(article, "story", None), article.locale)
        _, story_trunc = truncate_story_dict(raw_story, decision.preview_blocks)
        preview_truncated = body_trunc or story_trunc
    attach_access(article, decision, preview_truncated=preview_truncated)
    mark_private_response(
        request,
        response,
        restricted=(decision.access_mode != AccessMode.PUBLIC or not decision.allowed),
    )
    return article


@api.get(
    "/series/{locale}",
    response=list[SeriesOut],
    summary="List published series for a locale",
)
def list_series(request, locale: str) -> list[Series]:
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(Series.objects.public().filter(locale=locale).order_by("ordering", "slug"))
    items.extend(published_list_extras(Series, "series", locale, {o.pk for o in items}))
    return order_like(items, "ordering", "slug")


@api.get(
    "/tags/{locale}",
    response=list[TopicTagOut],
    summary="List topic tags for a locale",
)
def list_tags(request, locale: str) -> list[TopicTag]:
    return list(TopicTag.objects.filter(locale=locale).order_by("name"))


@api.get(
    "/article-redirects/{locale}",
    response=list[ArticleSlugRedirectOut],
    summary="List article slug redirects for a locale",
)
def list_article_redirects(request, locale: str) -> list[ArticleSlugRedirect]:
    """Only expose redirects whose target slug is currently public."""
    public_slugs = set(
        Article.objects.public().filter(locale=locale).values_list("slug", flat=True)
    )
    return [
        row
        for row in ArticleSlugRedirect.objects.filter(locale=locale).order_by("old_slug")
        if row.new_slug in public_slugs
    ]


class RelatedSlugOut(Schema):
    """Minimal related entity pointer for list/tree navigation."""

    slug: str
    title: str


class EvidenceOut(Schema):
    """Public evidence row (source required; restricted/internal omitted upstream)."""

    label: str
    value: str
    source: str
    last_verified: date | None


class CollaboratorOut(Schema):
    """Approved collaborator credit only."""

    name: str
    role: str


class FundingOut(Schema):
    """Approved funding disclosure only."""

    funder: str
    grant_id: str


class CaseStudyOut(Schema):
    """Public case study fields when extension exists."""

    depth: str
    problem: str
    constraints: str
    technical_decisions: str
    trade_offs: str
    outcomes_summary: str
    lessons_learned: str
    testing_summary: str

    @staticmethod
    def resolve_technical_decisions(obj) -> str:
        return sanitize_public_richtext(str(obj.technical_decisions or ""))


class DiagramOut(Schema):
    """Public diagram metadata with optional active Media URL."""

    title: str
    version: str
    diagram_date: date
    alt_text: str
    long_description: str
    image: PublicMediaOut | None = None


class ScreenshotOut(Schema):
    """Public screenshot metadata with optional active Media URL."""

    caption: str
    alt_text: str
    external_url: str = ""
    image: PublicMediaOut | None = None


class ResearchTopicListOut(Schema):
    """Public research topic list card."""

    locale: str
    slug: str
    title: str
    summary: str
    published_at: datetime | None
    updated_at: datetime | None


class ResearchTopicDetailOut(ResearchTopicListOut, PublicPublicationMetadataMixinOut):
    """Public research topic detail with related public projects/publications."""

    motivation: str
    problems: str
    research_questions: str
    methods: str
    future_directions: str
    story: StoryDocumentOut | None = None
    projects: list[RelatedSlugOut] = Field(default_factory=list)
    publications: list[RelatedSlugOut] = Field(default_factory=list)

    @staticmethod
    def resolve_story(obj: ResearchTopic) -> dict | None:
        return public_story_document(getattr(obj, "story", None), obj.locale)

    @staticmethod
    def _published_topic_projects(obj: ResearchTopic) -> list:
        # A04: still-published (snapshot-backed) projects stay linked.
        live = list(obj.projects.public().filter(locale=obj.locale))
        seen = {p.pk for p in live}
        extras = []
        for rel in obj.projects.filter(locale=obj.locale).only("pk"):
            if rel.pk in seen:
                continue
            target = resolve_published_target(Project, "project", rel.pk, obj.locale)
            if target is not None:
                extras.append(target)
                seen.add(rel.pk)
        return order_like(live + extras, "slug")

    @staticmethod
    def resolve_projects(obj: ResearchTopic) -> list[RelatedSlugOut]:
        return [
            RelatedSlugOut(slug=p.slug, title=p.title)
            for p in ResearchTopicDetailOut._published_topic_projects(obj)
        ]

    @staticmethod
    def resolve_publications(obj: ResearchTopic) -> list[RelatedSlugOut]:
        projects = ResearchTopicDetailOut._published_topic_projects(obj)
        pubs = (
            Publication.objects.public()
            .filter(
                projects__in=[p.pk for p in projects] or [0],
                locale=obj.locale,
            )
            .distinct()
            .order_by("slug")
        )
        return [RelatedSlugOut(slug=p.slug, title=p.title) for p in pubs]


class ResearchStatementOut(PublicPublicationMetadataMixinOut):
    """Public research statement (sanitized rich text + optional active PDF)."""

    locale: str
    slug: str
    title: str
    body: str
    statement_pdf: PublicMediaOut | None = None
    story: StoryDocumentOut | None = None
    published_at: datetime | None
    updated_at: datetime | None

    @staticmethod
    def resolve_body(obj: ResearchStatement) -> str:
        return sanitize_public_richtext(str(obj.body or ""))

    @staticmethod
    def resolve_statement_pdf(obj: ResearchStatement, context) -> dict | None:
        request = context.get("request") if context else None
        return public_media_ref(
            getattr(obj, "statement_pdf", None),
            request,
            locale=obj.locale,
        )

    @staticmethod
    def resolve_story(obj: ResearchStatement) -> dict | None:
        return public_story_document(getattr(obj, "story", None), obj.locale)


class ProjectListOut(Schema):
    """Public project list card with explicit availability/license."""

    locale: str
    slug: str
    title: str
    project_type: str
    objective: str
    license: str
    code_availability: str
    data_availability: str
    demo_availability: str
    published_at: datetime | None
    updated_at: datetime | None
    has_case_study: bool = False
    case_study_depth: str | None = None
    access: ContentAccessOut | None = None

    @staticmethod
    def resolve_objective(obj: Project) -> str:
        dec = _obj_access_decision(obj)
        if dec is not None and not dec.allowed and dec.preview_mode == PreviewMode.NONE:
            return ""
        return str(obj.objective or "")

    @staticmethod
    def resolve_access(obj: Project) -> ContentAccessOut | None:
        return _obj_access_out(obj)

    @staticmethod
    def resolve_has_case_study(obj: Project) -> bool:
        return obj.has_case_study

    @staticmethod
    def resolve_case_study_depth(obj: Project) -> str | None:
        try:
            return obj.case_study.depth
        except Exception:
            return None


class ProjectDetailOut(ProjectListOut, PublicPublicationMetadataMixinOut):
    """Public project detail with redacted evidence/collaborators/funding/URLs."""

    methods_summary: str
    role: str
    start_date: date | None
    end_date: date | None
    code_url: str
    data_url: str
    demo_url: str
    story: StoryDocumentOut | None = None
    topics: list[RelatedSlugOut] = Field(default_factory=list)
    publications: list[RelatedSlugOut] = Field(default_factory=list)
    evidence: list[EvidenceOut] = Field(default_factory=list)
    collaborators: list[CollaboratorOut] = Field(default_factory=list)
    funding: list[FundingOut] = Field(default_factory=list)
    case_study: CaseStudyOut | None = None
    diagrams: list[DiagramOut] = Field(default_factory=list)
    screenshots: list[ScreenshotOut] = Field(default_factory=list)

    @staticmethod
    def resolve_methods_summary(obj: Project) -> str:
        if _obj_is_locked(obj):
            return ""
        return str(obj.methods_summary or "")

    @staticmethod
    def resolve_story(obj: Project) -> dict | None:
        if _obj_is_locked(obj):
            return None
        return public_story_document(getattr(obj, "story", None), obj.locale)

    @staticmethod
    def resolve_code_url(obj: Project) -> str:
        if _obj_is_locked(obj):
            return ""
        return obj.public_code_url()

    @staticmethod
    def resolve_data_url(obj: Project) -> str:
        if _obj_is_locked(obj):
            return ""
        return obj.public_data_url()

    @staticmethod
    def resolve_demo_url(obj: Project) -> str:
        if _obj_is_locked(obj):
            return ""
        return obj.public_demo_url()

    @staticmethod
    def resolve_topics(obj: Project) -> list[RelatedSlugOut]:
        # A04: still-published (snapshot-backed) topics stay linked.
        live = list(obj.topics.public().filter(locale=obj.locale))
        seen = {t.pk for t in live}
        extras = []
        for rel in obj.topics.filter(locale=obj.locale).only("pk"):
            if rel.pk in seen:
                continue
            target = resolve_published_target(ResearchTopic, "research-topic", rel.pk, obj.locale)
            if target is not None:
                extras.append(target)
                seen.add(rel.pk)
        return [
            RelatedSlugOut(slug=t.slug, title=t.title) for t in order_like(live + extras, "slug")
        ]

    @staticmethod
    def resolve_publications(obj: Project) -> list[RelatedSlugOut]:
        # A04: still-published (snapshot-backed) publications stay linked.
        live = list(obj.publications.public().filter(locale=obj.locale))
        seen = {p.pk for p in live}
        extras = []
        for rel in obj.publications.filter(locale=obj.locale).only("pk"):
            if rel.pk in seen:
                continue
            target = resolve_published_target(Publication, "publication", rel.pk, obj.locale)
            if target is not None:
                extras.append(target)
                seen.add(rel.pk)
        return [
            RelatedSlugOut(slug=p.slug, title=p.title) for p in order_like(live + extras, "slug")
        ]

    @staticmethod
    def resolve_evidence(obj: Project) -> list[EvidenceOut]:
        if _obj_is_locked(obj):
            return []
        # A04: when materialized from a publication snapshot, serve frozen
        # approved relations instead of live draft managers.
        pcs = getattr(obj, "_published_project_case_study", None)
        if isinstance(pcs, dict):
            rows = pcs.get("evidence") or []
            result: list[EvidenceOut] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                if str(row.get("visibility", "") or "") != "public":
                    continue
                if not str(row.get("source", "") or "").strip():
                    continue
                raw_verified = row.get("last_verified", row.get("lastVerified", None))
                parsed = None
                if isinstance(raw_verified, str) and raw_verified.strip():
                    try:
                        parsed = date.fromisoformat(raw_verified.strip()[:10])
                    except ValueError:
                        parsed = None
                elif isinstance(raw_verified, date) and not isinstance(raw_verified, datetime):
                    parsed = raw_verified
                result.append(
                    EvidenceOut(
                        label=str(row.get("label", "") or ""),
                        value=str(row.get("value", "") or ""),
                        source=str(row.get("source", "") or ""),
                        last_verified=parsed,
                    )
                )
            return result
        return [
            EvidenceOut(
                label=row.label,
                value=row.value,
                source=row.source,
                last_verified=row.last_verified,
            )
            for row in obj.evidence_items.all()
            if row.is_publicly_projectable()
        ]

    @staticmethod
    def resolve_collaborators(obj: Project) -> list[CollaboratorOut]:
        pcs = getattr(obj, "_published_project_case_study", None)
        if isinstance(pcs, dict):
            rows = pcs.get("collaborators") or []
            return [
                CollaboratorOut(
                    name=str(row.get("name", "") or ""),
                    role=str(row.get("role", "") or ""),
                )
                for row in rows
                if isinstance(row, dict)
                and bool(row.get("publication_approved", row.get("publicationApproved", False)))
                and str(row.get("name", "") or "").strip()
            ]
        return [
            CollaboratorOut(name=row.name, role=row.role)
            for row in obj.collaborators.filter(publication_approved=True)
        ]

    @staticmethod
    def resolve_funding(obj: Project) -> list[FundingOut]:
        pcs = getattr(obj, "_published_project_case_study", None)
        if isinstance(pcs, dict):
            rows = pcs.get("funding") or []
            return [
                FundingOut(
                    funder=str(row.get("funder", "") or ""),
                    grant_id=str(row.get("grant_id", row.get("grantId", "") or "") or ""),
                )
                for row in rows
                if isinstance(row, dict)
                and bool(row.get("publication_approved", row.get("publicationApproved", False)))
                and str(row.get("funder", "") or "").strip()
            ]
        return [
            FundingOut(funder=row.funder, grant_id=row.grant_id)
            for row in obj.funding_items.filter(publication_approved=True)
        ]

    @staticmethod
    def resolve_case_study(obj: Project):
        if _obj_is_locked(obj):
            return None
        pcs = getattr(obj, "_published_project_case_study", None)
        if isinstance(pcs, dict):
            details = pcs.get("details")
            if not isinstance(details, dict):
                return None
            from types import SimpleNamespace

            def _pick(snake: str, camel: str) -> str:
                value = details.get(snake, None)
                if value is None:
                    value = details.get(camel, None)
                return str(value) if value is not None else ""

            return SimpleNamespace(
                depth=str(details.get("depth", "") or "standard"),
                problem=_pick("problem", "problem"),
                constraints=_pick("constraints", "constraints"),
                technical_decisions=_pick("technical_decisions", "technicalDecisions"),
                trade_offs=_pick("trade_offs", "tradeOffs"),
                outcomes_summary=_pick("outcomes_summary", "outcomesSummary"),
                lessons_learned=_pick("lessons_learned", "lessonsLearned"),
                testing_summary=_pick("testing_summary", "testingSummary"),
            )
        try:
            return obj.case_study
        except Exception:
            return None

    @staticmethod
    def resolve_diagrams(obj: Project, context) -> list[DiagramOut]:
        if _obj_is_locked(obj):
            return []
        request = context.get("request") if context else None
        return [
            DiagramOut(
                title=row.title,
                version=row.version,
                diagram_date=row.diagram_date,
                alt_text=row.alt_text,
                long_description=row.long_description,
                image=public_media_ref(
                    getattr(row, "diagram_image", None),
                    request,
                    locale=obj.locale,
                ),
            )
            for row in obj.diagrams.all()
            if row.is_publicly_projectable()
        ]

    @staticmethod
    def resolve_screenshots(obj: Project, context) -> list[ScreenshotOut]:
        if _obj_is_locked(obj):
            return []
        request = context.get("request") if context else None
        return [
            ScreenshotOut(
                caption=row.caption,
                alt_text=row.alt_text,
                external_url=row.public_external_url(),
                image=public_media_ref(
                    getattr(row, "screenshot_image", None),
                    request,
                    locale=obj.locale,
                ),
            )
            for row in obj.screenshots.all()
            if row.is_publicly_projectable()
        ]


def _project_detail_queryset():
    return (
        Project.objects.public()
        .select_related("story")
        .prefetch_related(
            "topics",
            "publications",
            "evidence_items",
            "collaborators",
            "funding_items",
            "diagrams__diagram_image",
            "screenshots__screenshot_image",
            "case_study",
            "story__sections__blocks",
        )
    )


def _get_public_project(locale: str, slug: str) -> Project:
    # A04: fall back to the publication snapshot while the row is a draft.
    project = resolve_published_detail(
        Project, "project", locale, slug, base_qs=_project_detail_queryset()
    )
    if project is None:
        raise HttpError(404, "project not found")
    return project


class PublicationListOut(Schema):
    """Public publication list card (P5 core + P8 type/stage)."""

    locale: str
    slug: str
    title: str
    authors: str
    venue: str
    date: date | None
    doi: str
    license: str
    publication_type: str
    academic_stage: str
    access_state: str
    published_at: datetime | None
    updated_at: datetime | None


class PublicationDetailOut(PublicationListOut, PublicPublicationMetadataMixinOut):
    """Public publication detail with citation and access gates."""

    url: str
    pdf_url: str
    abstract: str
    isbn: str
    preprint_url: str
    code_url: str
    dataset_url: str
    accessibility_notes: str
    citation_count: int | None
    citation_text: str | None
    pdf: dict | None = None
    story: StoryDocumentOut | None = None

    @staticmethod
    def resolve_story(obj: Publication) -> dict | None:
        return public_story_document(getattr(obj, "story", None), obj.locale)

    @staticmethod
    def resolve_url(obj: Publication) -> str:
        return obj.public_external_url()

    @staticmethod
    def resolve_pdf_url(obj: Publication) -> str:
        return obj.public_pdf_url()

    @staticmethod
    def resolve_citation_count(obj: Publication) -> int | None:
        return obj.public_citation_count()

    @staticmethod
    def resolve_citation_text(obj: Publication) -> str | None:
        return obj.public_citation_text()

    @staticmethod
    def resolve_pdf(obj: Publication, context) -> dict | None:
        if not obj.allows_public_file():
            return None
        request = context.get("request") if context else None
        return public_media_ref(obj.pdf_media, request, locale=obj.locale)


class BookListOut(Schema):
    locale: str
    slug: str
    title: str
    authors: str
    isbn: str
    publisher: str
    publication_date: date | None
    license: str
    access_state: str
    published_at: datetime | None
    updated_at: datetime | None
    access: ContentAccessOut | None = None

    @staticmethod
    def resolve_access(obj: Book) -> ContentAccessOut | None:
        return _obj_access_out(obj)


class BookDetailOut(BookListOut, PublicPublicationMetadataMixinOut):
    description: str
    url: str
    accessibility_notes: str
    cover: dict | None = None
    story: StoryDocumentOut | None = None

    @staticmethod
    def resolve_description(obj: Book) -> str:
        dec = _obj_access_decision(obj)
        if dec is not None and not dec.allowed and dec.preview_mode == PreviewMode.NONE:
            return ""
        return str(obj.description or "")

    @staticmethod
    def resolve_url(obj: Book) -> str:
        if _obj_is_locked(obj):
            return ""
        return str(obj.url or "")

    @staticmethod
    def resolve_story(obj: Book) -> dict | None:
        if _obj_is_locked(obj):
            return None
        return public_story_document(getattr(obj, "story", None), obj.locale)

    @staticmethod
    def resolve_cover(obj: Book, context) -> dict | None:
        if not obj.allows_public_file():
            return None
        request = context.get("request") if context else None
        return public_media_ref(obj.cover_media, request, locale=obj.locale)


class TalkListOut(Schema):
    locale: str
    slug: str
    title: str
    speakers: str
    event_name: str
    event_date: date | None
    location: str
    license: str
    access_state: str
    published_at: datetime | None
    updated_at: datetime | None


class TalkDetailOut(TalkListOut, PublicPublicationMetadataMixinOut):
    abstract: str
    video_url: str
    slides_url: str
    accessibility_notes: str
    slides: dict | None = None
    story: StoryDocumentOut | None = None

    @staticmethod
    def resolve_story(obj: Talk) -> dict | None:
        return public_story_document(getattr(obj, "story", None), obj.locale)

    @staticmethod
    def resolve_video_url(obj: Talk) -> str:
        return obj.public_video_url()

    @staticmethod
    def resolve_slides_url(obj: Talk) -> str:
        return obj.public_slides_url()

    @staticmethod
    def resolve_slides(obj: Talk, context) -> dict | None:
        if not obj.allows_public_file():
            return None
        request = context.get("request") if context else None
        return public_media_ref(obj.slides_media, request, locale=obj.locale)


class DownloadListOut(Schema):
    locale: str
    slug: str
    title: str
    description: str
    download_type: str
    language: str
    license: str
    access_state: str
    published_at: datetime | None
    updated_at: datetime | None


class DownloadDetailOut(DownloadListOut, PublicPublicationMetadataMixinOut):
    accessibility_notes: str
    file: dict | None = None
    mime: str | None = None
    size_bytes: int | None = None
    story: StoryDocumentOut | None = None

    @staticmethod
    def resolve_story(obj: Download) -> dict | None:
        return public_story_document(getattr(obj, "story", None), obj.locale)

    @staticmethod
    def resolve_file(obj: Download, context) -> dict | None:
        if not obj.public_media_is_downloadable():
            return None
        request = context.get("request") if context else None
        return public_media_ref(obj.media, request, locale=obj.locale)

    @staticmethod
    def resolve_mime(obj: Download) -> str | None:
        if not obj.public_media_is_downloadable():
            return None
        return obj.media.mime or None

    @staticmethod
    def resolve_size_bytes(obj: Download) -> int | None:
        if not obj.public_media_is_downloadable():
            return None
        return obj.media.size


class CourseListOut(Schema):
    locale: str
    slug: str
    title: str
    description: str
    course_kind: str = "teaching"
    source_title: str = ""
    source_authors: str = ""
    source_edition: str = ""
    institution: str = ""
    term: str = ""
    lesson_count: int = 0
    chapter_count: int = 0
    level: str
    course_format: str
    course_language: str
    availability: str
    license: str
    last_updated: date | None
    published_at: datetime | None
    updated_at: datetime | None
    access: ContentAccessOut | None = None

    @staticmethod
    def resolve_access(obj: Course) -> ContentAccessOut | None:
        return _obj_access_out(obj)

    @staticmethod
    def resolve_lesson_count(obj: Course) -> int:
        return sum(len(ch["lessons"]) for ch in _course_outline(obj))

    @staticmethod
    def resolve_chapter_count(obj: Course) -> int:
        return sum(1 for ch in _course_outline(obj) if ch["slug"])


class LessonCardOut(Schema):
    """Public lesson card projection for course lesson list (§I05)."""

    locale: str
    slug: str
    title: str
    summary: str
    courseSlug: str
    position: int
    lessonKind: str = "lesson"
    minutes: int | None = None
    chapterSlug: str = ""
    access: ContentAccessOut | None = None


class ChapterOut(Schema):
    """Course chapter with its published lessons (Learning plan B-L03)."""

    slug: str
    title: str
    summary: str = ""
    source_ref: str = ""
    position: int = 0
    lessons: list[LessonCardOut] = Field(default_factory=list)


class GlossaryTermOut(Schema):
    slug: str
    term: str
    term_alt: str = ""
    definition: str = ""


class ChapterRefOut(Schema):
    slug: str
    title: str
    position: int = 0


def lesson_order_key(item) -> tuple:
    """Course order: chapter position first, then lesson position, then id.

    Lessons without a chapter come after every chaptered lesson.
    """
    chapter = getattr(item, "chapter", None)
    return (
        chapter.position if chapter is not None else 10**6,
        getattr(item, "position", 0) or 0,
        getattr(item, "pk", 0) or 0,
    )


def _lesson_card(item, course_slug: str, *, decision=None) -> LessonCardOut:
    chapter = getattr(item, "chapter", None)
    eff_dec = decision if decision is not None else _obj_access_decision(item)
    return LessonCardOut(
        locale=item.locale,
        slug=item.slug,
        title=item.title,
        summary=(
            ""
            if eff_dec is not None
            and not eff_dec.allowed
            and eff_dec.preview_mode == PreviewMode.NONE
            else (item.summary or "")
        ),
        courseSlug=course_slug,
        position=item.position,
        lessonKind=getattr(item, "lesson_kind", "") or "lesson",
        minutes=getattr(item, "minutes", None),
        chapterSlug=chapter.slug if chapter is not None else "",
        access=access_out(eff_dec) if eff_dec is not None else None,
    )


def _published_course_lessons(course: Course) -> list:
    lessons = list(
        Lesson.objects.public()
        .filter(course_id=course.pk, locale=course.locale)
        .select_related("chapter")
        .order_by("position", "id")
    )
    for extra in published_list_extras(Lesson, "lesson", course.locale, {i.pk for i in lessons}):
        if getattr(extra, "course_id", None) == course.pk:
            lessons.append(extra)
    return sorted(lessons, key=lesson_order_key)


def _course_outline(course: Course, request=None) -> list[dict]:
    """Chapters (in order) holding published lessons; chapterless lessons last."""
    cache = getattr(course, "_outline_cache", None)
    if cache is not None and request is None:
        return cache
    lessons = _published_course_lessons(course)
    if request is not None:
        lessons, _decisions, _restricted = filter_items_for_request(
            request,
            TargetType.LESSON,
            lessons,
            lambda item: f"{course.slug}/{item.slug}",
            chapter_key_fn=lambda item: (
                f"{course.slug}/{item.chapter.slug}"
                if getattr(item, "chapter", None) is not None
                else None
            ),
        )
    chapters = list(Chapter.objects.filter(course_id=course.pk).order_by("position", "slug"))
    by_chapter: dict[int | None, list] = {}
    for lesson in lessons:
        by_chapter.setdefault(getattr(lesson, "chapter_id", None), []).append(lesson)
    outline = [
        {
            "slug": ch.slug,
            "title": ch.title,
            "summary": ch.summary or "",
            "source_ref": ch.source_ref or "",
            "position": ch.position,
            "lessons": [_lesson_card(item, course.slug) for item in by_chapter[ch.pk]],
        }
        for ch in chapters
        if by_chapter.get(ch.pk)
    ]
    known = {ch.pk for ch in chapters}
    loose = [item for key, items in by_chapter.items() if key not in known for item in items]
    if loose:
        loose = order_like(loose, "position", "id")
        outline.append(
            {
                "slug": "",
                "title": "",
                "summary": "",
                "source_ref": "",
                "position": len(outline),
                "lessons": [_lesson_card(item, course.slug) for item in loose],
            }
        )
    try:
        course._outline_cache = outline
    except AttributeError:
        pass
    return outline


class CourseDetailOut(CourseListOut, PublicPublicationMetadataMixinOut):
    body: str
    prerequisites: str
    outcomes: str
    accessibility_notes: str
    cover: dict | None = None
    story: StoryDocumentOut | None = None
    chapters: list[ChapterOut] = Field(default_factory=list)
    glossary: list[GlossaryTermOut] = Field(default_factory=list)

    @staticmethod
    def resolve_chapters(obj: Course) -> list[dict]:
        return _course_outline(obj)

    @staticmethod
    def resolve_glossary(obj: Course) -> list[dict]:
        if _obj_is_locked(obj) or not getattr(obj, "pk", None):
            return []
        return [
            {"slug": t.slug, "term": t.term, "term_alt": t.term_alt, "definition": t.definition}
            for t in GlossaryTerm.objects.filter(course_id=obj.pk).order_by("term")
        ]

    @staticmethod
    def resolve_story(obj: Course) -> dict | None:
        if _obj_is_locked(obj):
            return None
        return public_story_document(getattr(obj, "story", None), obj.locale)

    @staticmethod
    def resolve_body(obj: Course) -> str:
        if _obj_is_locked(obj):
            return ""
        return sanitize_public_richtext(str(obj.body or ""))

    @staticmethod
    def resolve_prerequisites(obj: Course) -> str:
        return obj.public_prerequisites_display()

    @staticmethod
    def resolve_cover(obj: Course, context) -> dict | None:
        request = context.get("request") if context else None
        return public_media_ref(getattr(obj, "cover_media", None), request, locale=obj.locale)


class LessonListOut(Schema):
    """Paginated/counted lesson list for a course (§I05)."""

    count: int
    items: list[LessonCardOut]


class LessonDetailOut(Schema):
    """Independent course lesson detail projection with ordered neighbors (§I05)."""

    locale: str
    slug: str
    title: str
    summary: str
    courseSlug: str
    position: int
    lessonKind: str = "lesson"
    minutes: int | None = None
    sourceRef: str = ""
    objectives: list[str] = Field(default_factory=list)
    concepts: list[str] = Field(default_factory=list)
    requires: list[str] = Field(default_factory=list)
    chapter: ChapterRefOut | None = None
    story: StoryDocumentOut | None = None
    resources: list[WorkRefOut] = Field(default_factory=list)
    previous: WorkRefOut | None = None
    next: WorkRefOut | None = None
    seo: PublicSeoOut | None = None
    alternates: list[AlternateLocaleOut] = Field(default_factory=list)
    access: ContentAccessOut | None = None


class GalleryImageOut(Schema):
    url: str
    alt: str
    caption: str = ""
    mime: str = ""
    title: str = ""
    size: int = 0


class CreativeWorkListOut(Schema):
    locale: str
    slug: str
    title: str
    description: str
    work_type: str
    creator_name: str
    creator_role: str
    creation_date: date | None
    license: str
    access_state: str
    published_at: datetime | None
    updated_at: datetime | None


class CreativeWorkDetailOut(CreativeWorkListOut, PublicPublicationMetadataMixinOut):
    body: str
    rights_statement: str
    accessibility_notes: str
    cover: dict | None = None
    gallery: list[GalleryImageOut] = Field(default_factory=list)
    story: StoryDocumentOut | None = None

    @staticmethod
    def resolve_story(obj: CreativeWork) -> dict | None:
        return public_story_document(getattr(obj, "story", None), obj.locale)

    @staticmethod
    def resolve_body(obj: CreativeWork) -> str:
        return sanitize_public_richtext(str(obj.body or ""))

    @staticmethod
    def resolve_rights_statement(obj: CreativeWork) -> str:
        # No student PII — rights text is editor-curated; empty when not public.
        if obj.access_state != AccessState.PUBLIC and not (obj.rights_statement or "").strip():
            return ""
        return (obj.rights_statement or "").strip()

    @staticmethod
    def resolve_cover(obj: CreativeWork, context) -> dict | None:
        if not obj.allows_public_file():
            return None
        request = context.get("request") if context else None
        return public_media_ref(getattr(obj, "cover_media", None), request, locale=obj.locale)

    @staticmethod
    def resolve_gallery(obj: CreativeWork, context) -> list[GalleryImageOut]:
        if not obj.allows_public_file():
            return []
        request = context.get("request") if context else None
        images = getattr(obj, "gallery_images", None)
        if images is None:
            return []
        result: list[GalleryImageOut] = []
        for row in images.all().select_related("media"):
            if not row.is_publicly_projectable():
                continue
            ref = public_media_ref(row.media, request, locale=obj.locale)
            if ref is None:
                continue
            result.append(
                GalleryImageOut(
                    url=ref.get("url", ""),
                    alt=ref.get("alt", "") or (row.alt_text or "").strip(),
                    caption=(row.caption or "").strip(),
                    mime=ref.get("mime", "") or "",
                    title=ref.get("title", "") or "",
                    size=ref.get("size", 0) or 0,
                )
            )
        return result


@api.get(
    "/research/topics/{locale}",
    response=list[ResearchTopicListOut],
    summary="List published research topics for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_research_topics(request, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(ResearchTopic.objects.public().filter(locale=locale).order_by("slug"))
    items.extend(
        published_list_extras(ResearchTopic, "research-topic", locale, {o.pk for o in items})
    )
    return order_like(items, "slug")


@api.get(
    "/research/topics/{locale}/{slug}",
    response=ResearchTopicDetailOut,
    summary="Get one published research topic by slug",
)
def get_research_topic(request, locale: str, slug: str) -> ResearchTopic:
    # A04: fall back to the publication snapshot while the row is a draft.
    topic = resolve_published_detail(
        ResearchTopic,
        "research-topic",
        locale,
        slug,
        base_qs=ResearchTopic.objects.public()
        .select_related("story")
        .prefetch_related("projects", "story__sections__blocks"),
    )
    if topic is None:
        raise HttpError(404, "research topic not found")
    return topic


@api.get(
    "/research/statements/{locale}",
    response=list[ResearchStatementOut],
    summary="List published research statements for a locale",
)
def list_research_statements(request, locale: str) -> list[ResearchStatement]:
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(
        ResearchStatement.objects.public()
        .filter(locale=locale)
        .select_related("story", "statement_pdf")
        .prefetch_related("story__sections__blocks")
        .order_by("slug")
    )
    items.extend(
        published_list_extras(
            ResearchStatement, "research-statement", locale, {o.pk for o in items}
        )
    )
    return order_like(items, "slug")


@api.get(
    "/research/statements/{locale}/{slug}",
    response=ResearchStatementOut,
    summary="Get one published research statement by slug",
)
def get_research_statement(request, locale: str, slug: str) -> ResearchStatement:
    # A04: fall back to the publication snapshot while the row is a draft.
    statement = resolve_published_detail(
        ResearchStatement,
        "research-statement",
        locale,
        slug,
        base_qs=ResearchStatement.objects.public()
        .select_related("story", "statement_pdf")
        .prefetch_related("story__sections__blocks"),
    )
    if statement is None:
        raise HttpError(404, "research statement not found")
    return statement


@api.get(
    "/projects/{locale}",
    response=list[ProjectListOut],
    summary="List published projects shown on /projects/ (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_projects(request, response: HttpResponse, locale: str, has_case_study: bool = False):
    # A04: still-published (snapshot-backed) records stay listed.
    qs = (
        Project.objects.public()
        .filter(locale=locale, show_on_projects=True)
        .order_by("-published_at", "slug")
    )
    if has_case_study:
        qs = qs.filter(case_study__isnull=False).select_related("case_study")
    items = list(qs)
    for extra in published_list_extras(Project, "project", locale, {o.pk for o in items}):
        if not getattr(extra, "show_on_projects", False):
            continue
        if has_case_study:
            try:
                has_cs = extra.case_study is not None
            except Project.case_study.RelatedObjectDoesNotExist:
                has_cs = False
            if not has_cs:
                continue
        items.append(extra)
    ordered = order_like(items, "-published_at", "slug")
    visible, _decisions, restricted = filter_items_for_request(
        request, TargetType.PROJECT, ordered, lambda p: p.slug
    )
    mark_private_response(request, response, restricted=restricted)
    return visible


@api.get(
    "/projects/{locale}/{slug}",
    response=ProjectDetailOut,
    summary="Get one published project listed on /projects/ by slug",
)
def get_project(request, response: HttpResponse, locale: str, slug: str) -> Project:
    project = _get_public_project(locale, slug)
    if not project.show_on_projects:
        raise HttpError(404, "project not found")
    decision = check_detail_access(
        request, TargetType.PROJECT, project.slug, not_found_message="project not found"
    )
    attach_access(project, decision)
    mark_private_response(
        request,
        response,
        restricted=(decision.access_mode != AccessMode.PUBLIC or not decision.allowed),
    )
    return project


@api.get(
    "/research/projects/{locale}",
    response=list[ProjectListOut],
    summary="List published projects for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_research_projects(request, response: HttpResponse, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(
        Project.objects.public()
        .filter(locale=locale)
        .select_related("case_study")
        .order_by("-published_at", "slug")
    )
    items.extend(published_list_extras(Project, "project", locale, {o.pk for o in items}))
    ordered = order_like(items, "-published_at", "slug")
    visible, _decisions, restricted = filter_items_for_request(
        request, TargetType.PROJECT, ordered, lambda p: p.slug
    )
    mark_private_response(request, response, restricted=restricted)
    return visible


@api.get(
    "/research/projects/{locale}/{slug}",
    response=ProjectDetailOut,
    summary="Get one published project by slug",
)
def get_research_project(request, response: HttpResponse, locale: str, slug: str) -> Project:
    project = _get_public_project(locale, slug)
    decision = check_detail_access(
        request, TargetType.PROJECT, project.slug, not_found_message="project not found"
    )
    attach_access(project, decision)
    mark_private_response(
        request,
        response,
        restricted=(decision.access_mode != AccessMode.PUBLIC or not decision.allowed),
    )
    return project


@api.get(
    "/research/publications/{locale}",
    response=list[PublicationListOut],
    summary="List published publications for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_research_publications(request, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(Publication.objects.public().filter(locale=locale).order_by("-date", "slug"))
    items.extend(published_list_extras(Publication, "publication", locale, {o.pk for o in items}))
    return order_like(items, "-date", "slug")


@api.get(
    "/research/publications/{locale}/{slug}",
    response=PublicationDetailOut,
    summary="Get one published publication by slug",
)
def get_research_publication(request, locale: str, slug: str) -> Publication:
    # A04: fall back to the publication snapshot while the row is a draft.
    publication = resolve_published_detail(
        Publication,
        "publication",
        locale,
        slug,
        base_qs=Publication.objects.public().select_related("pdf_media"),
    )
    if publication is None:
        raise HttpError(404, "publication not found")
    return publication


@api.get(
    "/publications/{locale}",
    response=list[PublicationListOut],
    summary="List published publications for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_publications(request, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(Publication.objects.public().filter(locale=locale).order_by("-date", "slug"))
    items.extend(published_list_extras(Publication, "publication", locale, {o.pk for o in items}))
    return order_like(items, "-date", "slug")


@api.get(
    "/publications/{locale}/{slug}",
    response=PublicationDetailOut,
    summary="Get one published publication by slug (canonical)",
)
def get_publication(request, locale: str, slug: str) -> Publication:
    return get_research_publication(request, locale, slug)


@api.get(
    "/books/{locale}",
    response=list[BookListOut],
    summary="List published books for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_books(request, response: HttpResponse, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(Book.objects.public().filter(locale=locale).order_by("-publication_date", "slug"))
    items.extend(published_list_extras(Book, "book", locale, {o.pk for o in items}))
    ordered = order_like(items, "-publication_date", "slug")
    visible, _decisions, restricted = filter_items_for_request(
        request, TargetType.BOOK, ordered, lambda b: b.slug
    )
    mark_private_response(request, response, restricted=restricted)
    return visible


@api.get(
    "/books/{locale}/{slug}",
    response=BookDetailOut,
    summary="Get one published book by slug",
)
def get_book(request, response: HttpResponse, locale: str, slug: str) -> Book:
    # A04: fall back to the publication snapshot while the row is a draft.
    book = resolve_published_detail(
        Book,
        "book",
        locale,
        slug,
        base_qs=Book.objects.public().select_related("cover_media", "story", "social_image"),
    )
    if book is None:
        raise HttpError(404, "book not found")
    decision = check_detail_access(
        request, TargetType.BOOK, book.slug, not_found_message="book not found"
    )
    attach_access(book, decision)
    mark_private_response(
        request,
        response,
        restricted=(decision.access_mode != AccessMode.PUBLIC or not decision.allowed),
    )
    return book


@api.get(
    "/talks/{locale}",
    response=list[TalkListOut],
    summary="List published talks for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_talks(request, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(Talk.objects.public().filter(locale=locale).order_by("-event_date", "slug"))
    items.extend(published_list_extras(Talk, "talk", locale, {o.pk for o in items}))
    return order_like(items, "-event_date", "slug")


@api.get(
    "/talks/{locale}/{slug}",
    response=TalkDetailOut,
    summary="Get one published talk by slug",
)
def get_talk(request, locale: str, slug: str) -> Talk:
    # A04: fall back to the publication snapshot while the row is a draft.
    talk = resolve_published_detail(
        Talk,
        "talk",
        locale,
        slug,
        base_qs=Talk.objects.public().select_related("slides_media", "story", "social_image"),
    )
    if talk is None:
        raise HttpError(404, "talk not found")
    return talk


@api.get(
    "/downloads/{locale}",
    response=list[DownloadListOut],
    summary="List published downloads for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_downloads(request, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(Download.objects.public().filter(locale=locale).order_by("-published_at", "slug"))
    items.extend(published_list_extras(Download, "download", locale, {o.pk for o in items}))
    return order_like(items, "-published_at", "slug")


@api.get(
    "/downloads/{locale}/{slug}",
    response=DownloadDetailOut,
    summary="Get one published download by slug",
)
def get_download(request, locale: str, slug: str) -> Download:
    # A04: fall back to the publication snapshot while the row is a draft.
    download = resolve_published_detail(
        Download,
        "download",
        locale,
        slug,
        base_qs=Download.objects.public().select_related("media", "story", "social_image"),
    )
    if download is None:
        raise HttpError(404, "download not found")
    return download


@api.get(
    "/downloads/{locale}/{slug}/file",
    summary="Stream a published public download file (active media only)",
)
def download_file(request, locale: str, slug: str):
    # A04: the published file stays downloadable while the row is a draft.
    download = resolve_published_detail(
        Download,
        "download",
        locale,
        slug,
        base_qs=Download.objects.public().select_related("media"),
    )
    if download is None or not download.public_media_is_downloadable():
        raise HttpError(404, "download not found")
    media = download.media
    filename = PurePosixPath(media.file.name).name or "download"
    response = FileResponse(
        media.file.open("rb"),
        as_attachment=True,
        filename=filename,
        content_type=media.mime or "application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@api.get(
    "/courses/{locale}",
    response=list[CourseListOut],
    summary="List published courses for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_courses(request, response: HttpResponse, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(Course.objects.public().filter(locale=locale).order_by("slug"))
    items.extend(published_list_extras(Course, "course", locale, {o.pk for o in items}))
    ordered = order_like(items, "slug")
    visible, _decisions, restricted = filter_items_for_request(
        request, TargetType.COURSE, ordered, lambda c: c.slug
    )
    mark_private_response(request, response, restricted=restricted)
    return visible


@api.get(
    "/courses/{locale}/{slug}",
    response=CourseDetailOut,
    summary="Get one published course by slug",
)
def get_course(request, response: HttpResponse, locale: str, slug: str) -> Course:
    # A04: fall back to the publication snapshot while the row is a draft.
    course = resolve_published_detail(
        Course,
        "course",
        locale,
        slug,
        base_qs=Course.objects.public().select_related("cover_media"),
    )
    if course is None:
        raise HttpError(404, "course not found")
    decision = check_detail_access(
        request, TargetType.COURSE, course.slug, not_found_message="course not found"
    )
    attach_access(course, decision)
    # Pre-filter lesson outline for this caller so hidden lessons never leak.
    outline = _course_outline(course, request=request)
    try:
        course._outline_cache = outline
    except AttributeError:
        pass
    has_restricted_lesson = any(
        card.access is not None
        and (card.access.accessMode != AccessMode.PUBLIC or card.access.locked)
        for ch in outline
        for card in ch.get("lessons", [])
    )
    mark_private_response(
        request,
        response,
        restricted=(
            decision.access_mode != AccessMode.PUBLIC
            or not decision.allowed
            or has_restricted_lesson
        ),
    )
    return course


# Alias for IA canonical /{locale}/teaching/ — same queryset as /courses/.
@api.get(
    "/teaching/{locale}",
    response=list[CourseListOut],
    summary="List published teaching courses for a locale (alias of /courses/)",
)
@paginate(PageNumberPagination, page_size=10)
def list_teaching(request, response: HttpResponse, locale: str):
    return list_courses(request, response, locale)


@api.get(
    "/teaching/{locale}/{slug}",
    response=CourseDetailOut,
    summary="Get one published teaching course by slug (alias)",
)
def get_teaching_course(request, response: HttpResponse, locale: str, slug: str) -> Course:
    return get_course(request, response, locale, slug)


class RoadmapLinkOut(Schema):
    kind: str
    ref: str
    title: str
    href: str | None = None
    published: bool
    lessonKeys: list[str] = Field(default_factory=list)


class RoadmapResourceOut(Schema):
    url: str
    kind: str
    lang: str
    free: bool
    title: str


class RoadmapNodeOut(Schema):
    id: str
    importance: str
    choice: str | None = None
    label: str
    summary: str = ""
    requires: list[str] = Field(default_factory=list)
    contentState: str
    links: list[RoadmapLinkOut] = Field(default_factory=list)
    resources: list[RoadmapResourceOut] = Field(default_factory=list)


class RoadmapStageOut(Schema):
    id: str
    title: str
    nodes: list[RoadmapNodeOut]


class RoadmapReferenceOut(Schema):
    title: str
    url: str
    note: str = ""


class RoadmapListOut(Schema):
    slug: str
    kind: str
    domain: str
    position: int
    version: int
    title: str
    summary: str = ""
    audience: str = ""
    alternateAvailable: bool
    stageCount: int
    nodeCount: int
    onSiteCount: int
    updatedAt: str | None = None


class RoadmapDetailOut(RoadmapListOut):
    reference: list[RoadmapReferenceOut] = Field(default_factory=list)
    stages: list[RoadmapStageOut]


@api.get(
    "/roadmaps/{locale}",
    response=list[RoadmapListOut],
    summary="List published learning roadmaps for a locale (ROADMAP-V1)",
)
def list_roadmaps(request, locale: str) -> list[dict]:
    from apps.content.roadmaps import public_list

    if locale not in ("fa", "en"):
        raise HttpError(404, "unknown locale")
    return public_list(locale)


@api.get(
    "/roadmaps/{locale}/{slug}",
    response=RoadmapDetailOut,
    summary="Get one published learning roadmap with links resolved for the locale",
)
def get_roadmap(request, locale: str, slug: str) -> dict:
    from apps.content.roadmaps import public_detail

    if locale not in ("fa", "en"):
        raise HttpError(404, "unknown locale")
    item = public_detail(locale, slug)
    if item is None:
        raise HttpError(404, "roadmap not found")
    return item


class GameBadgeOut(Schema):
    slug: str
    title: str
    description: str = ""
    icon: str = "star"
    rule: dict = Field(default_factory=dict)


class LearningGameOut(Schema):
    locale: str
    rules: dict[str, int] = Field(default_factory=dict)
    level_step: int = 100
    levels: list[str] = Field(default_factory=list)
    celebrations: dict[str, str] = Field(default_factory=dict)
    badges: list[GameBadgeOut] = Field(default_factory=list)


@api.get(
    "/learning/game/{locale}",
    response=LearningGameOut,
    summary="Learning game rules, levels and enabled badges for a locale (Learning v2 B4-01)",
)
def get_learning_game(request, locale: str) -> dict:
    from apps.content import game_defaults as d
    from apps.content.models import LearningBadge, LearningGameSettings

    if locale not in ("fa", "en"):
        raise HttpError(404, "unknown locale")
    row = LearningGameSettings.objects.filter(locale=locale).first()
    rules = {**d.XP_RULES, **((row.xp_rules if row else None) or {})}
    return {
        "locale": locale,
        "rules": {k: int(rules.get(k, 0)) for k in d.XP_KEYS},
        "level_step": (row.level_step if row else 0) or d.LEVEL_STEP,
        "levels": (row.level_names if row else None) or d.LEVEL_NAMES[locale],
        "celebrations": {
            **d.CELEBRATIONS[locale],
            **((row.celebrations if row else None) or {}),
        },
        "badges": [
            {
                "slug": b.slug,
                "title": b.title,
                "description": b.description,
                "icon": b.icon,
                "rule": b.rule,
            }
            for b in LearningBadge.objects.filter(locale=locale, enabled=True)
        ],
    }


@api.get(
    "/v1/lessons/{locale}",
    response=LessonListOut,
    summary="List published course lessons for a locale",
)
def list_lessons(
    request, response: HttpResponse, locale: str, course: str | None = None
) -> LessonListOut:
    """List published lessons for a course ordered by position, id.

    Guard: Both parent course and lesson must be published in the requested locale.
    If parent course is not published or does not exist, returns count 0.
    """
    if not course:
        return LessonListOut(count=0, items=[])

    # A04: the published parent keeps serving while it is a draft.
    parent_course = resolve_published_detail(Course, "course", locale, course)
    if parent_course is None:
        return LessonListOut(count=0, items=[])

    try:
        course_dec = check_detail_access(
            request, TargetType.COURSE, parent_course.slug, not_found_message="Course not found"
        )
    except HttpError:
        mark_private_response(request, response, restricted=True)
        return LessonListOut(count=0, items=[])

    lessons = list(
        Lesson.objects.public()
        .filter(course_id=parent_course.pk, locale=locale)
        .select_related("chapter")
        .order_by("position", "id")
    )
    # A04: still-published lessons stay listed under a published parent.
    for extra in published_list_extras(Lesson, "lesson", locale, {item.pk for item in lessons}):
        if getattr(extra, "course_id", None) != parent_course.pk:
            continue
        lessons.append(extra)
    lessons = sorted(lessons, key=lesson_order_key)
    visible, decisions, restricted = filter_items_for_request(
        request,
        TargetType.LESSON,
        lessons,
        lambda item: f"{parent_course.slug}/{item.slug}",
        chapter_key_fn=lambda item: (
            f"{parent_course.slug}/{item.chapter.slug}"
            if getattr(item, "chapter", None) is not None
            else None
        ),
    )
    items = [
        _lesson_card(
            item,
            parent_course.slug,
            decision=decisions.get(f"{parent_course.slug}/{item.slug}"),
        )
        for item in visible
    ]
    mark_private_response(
        request,
        response,
        restricted=(
            restricted or course_dec.access_mode != AccessMode.PUBLIC or not course_dec.allowed
        ),
    )
    return LessonListOut(count=len(items), items=items)


@api.get(
    "/v1/lessons/{locale}/{courseSlug}/{lessonSlug}",
    response=LessonDetailOut,
    summary="Get one published course lesson with ordered neighbors",
)
def get_lesson_detail(
    request, response: HttpResponse, locale: str, courseSlug: str, lessonSlug: str
) -> LessonDetailOut:
    """Get published lesson detail with previous/next neighbors.

    Guards:
    - Parent course must exist and be published in locale (or 404).
    - Lesson must exist and be published in locale and belong to course (or 404).
    - Draft lessons and unauthorized hidden lessons are excluded from neighbors.
    """
    parent_course = resolve_published_detail(Course, "course", locale, courseSlug)
    if parent_course is None:
        raise HttpError(404, "Course not found")

    check_detail_access(
        request, TargetType.COURSE, parent_course.slug, not_found_message="Course not found"
    )

    # A04: the published lesson keeps serving while it is a draft.
    lesson = resolve_published_detail(
        Lesson,
        "lesson",
        locale,
        lessonSlug,
        base_qs=Lesson.objects.public()
        .filter(course_id=parent_course.pk)
        .select_related("course", "story", "social_image", "chapter"),
    )
    if lesson is None or getattr(lesson, "course_id", None) != parent_course.pk:
        raise HttpError(404, "Lesson not found")

    chapter_key = (
        f"{parent_course.slug}/{lesson.chapter.slug}"
        if getattr(lesson, "chapter", None) is not None
        else None
    )
    decision = check_detail_access(
        request,
        TargetType.LESSON,
        f"{parent_course.slug}/{lesson.slug}",
        chapter_key=chapter_key,
        not_found_message="Lesson not found",
    )

    published_siblings = list(
        Lesson.objects.public()
        .filter(course_id=parent_course.pk, locale=locale)
        .select_related("chapter")
        .order_by("position", "id")
    )
    for extra in published_list_extras(
        Lesson, "lesson", locale, {sib.pk for sib in published_siblings}
    ):
        if getattr(extra, "course_id", None) != parent_course.pk:
            continue
        published_siblings.append(extra)
    published_siblings = sorted(published_siblings, key=lesson_order_key)
    visible_siblings, _sib_decisions, sib_restricted = filter_items_for_request(
        request,
        TargetType.LESSON,
        published_siblings,
        lambda item: f"{parent_course.slug}/{item.slug}",
        chapter_key_fn=lambda item: (
            f"{parent_course.slug}/{item.chapter.slug}"
            if getattr(item, "chapter", None) is not None
            else None
        ),
    )
    current_idx = -1
    for idx, sib in enumerate(visible_siblings):
        if sib.pk == lesson.pk:
            current_idx = idx
            break

    prev_ref = None
    next_ref = None
    if current_idx > 0:
        prev_item = visible_siblings[current_idx - 1]
        prev_ref = WorkRefOut(
            family="lesson",
            id=str(prev_item.pk),
            locale=prev_item.locale,
            slug=prev_item.slug,
            title=prev_item.title,
            summary=(prev_item.summary or prev_item.title or "").strip(),
            routeFamily="education",
            courseSlug=parent_course.slug,
        )
    if current_idx >= 0 and current_idx < len(visible_siblings) - 1:
        next_item = visible_siblings[current_idx + 1]
        next_ref = WorkRefOut(
            family="lesson",
            id=str(next_item.pk),
            locale=next_item.locale,
            slug=next_item.slug,
            title=next_item.title,
            summary=(next_item.summary or next_item.title or "").strip(),
            routeFamily="education",
            courseSlug=parent_course.slug,
        )

    preview_truncated = False
    if decision.allowed:
        story_doc = public_story_document(getattr(lesson, "story", None), lesson.locale)
        summary_text = lesson.summary or ""
        objectives_list = [
            line.strip()
            for line in (getattr(lesson, "objectives", "") or "").splitlines()
            if line.strip()
        ]
        resources = _resolve_public_related_records(lesson)
    elif decision.preview_mode == PreviewMode.FIRST_N_BLOCKS:
        raw_story = public_story_document(getattr(lesson, "story", None), lesson.locale)
        story_doc, preview_truncated = truncate_story_dict(raw_story, decision.preview_blocks)
        summary_text = lesson.summary or ""
        objectives_list = [
            line.strip()
            for line in (getattr(lesson, "objectives", "") or "").splitlines()
            if line.strip()
        ]
        resources = []
    elif decision.preview_mode == PreviewMode.NONE:
        story_doc = None
        summary_text = ""
        objectives_list = []
        resources = []
    else:
        story_doc = None
        summary_text = lesson.summary or ""
        objectives_list = [
            line.strip()
            for line in (getattr(lesson, "objectives", "") or "").splitlines()
            if line.strip()
        ]
        resources = []

    seo = _resolve_public_seo(lesson, context={"request": request})
    alternates = _resolve_public_alternates(lesson)
    mark_private_response(
        request,
        response,
        restricted=(
            sib_restricted or decision.access_mode != AccessMode.PUBLIC or not decision.allowed
        ),
    )

    return LessonDetailOut(
        locale=lesson.locale,
        slug=lesson.slug,
        title=lesson.title,
        summary=summary_text,
        courseSlug=parent_course.slug,
        position=lesson.position,
        lessonKind=getattr(lesson, "lesson_kind", "") or "lesson",
        minutes=getattr(lesson, "minutes", None),
        sourceRef=getattr(lesson, "source_ref", "") or "",
        objectives=objectives_list,
        concepts=[str(c) for c in (getattr(lesson, "concepts", None) or []) if isinstance(c, str)],
        requires=sorted(
            Lesson.objects.public()
            .filter(required_by=lesson.pk, course_id=parent_course.pk, locale=lesson.locale)
            .values_list("slug", flat=True)
        ),
        chapter=(
            ChapterRefOut(
                slug=lesson.chapter.slug,
                title=lesson.chapter.title,
                position=lesson.chapter.position,
            )
            if getattr(lesson, "chapter", None) is not None
            else None
        ),
        story=story_doc,
        resources=resources,
        previous=prev_ref,
        next=next_ref,
        seo=seo,
        alternates=alternates,
        access=access_out(decision, preview_truncated=preview_truncated),
    )


def _resolve_collection_items(collection: Collection) -> list[WorkRefOut]:
    raw_members = getattr(collection, "members", None)
    if not raw_members or not isinstance(raw_members, list):
        return []
    locale = collection.locale
    sorted_members = sorted(
        [m for m in raw_members if isinstance(m, dict)],
        key=lambda m: (m.get("position", 0), str(m.get("id", ""))),
    )
    resolved: list[WorkRefOut] = []
    for m in sorted_members:
        family = m.get("family")
        raw_id = m.get("id")
        if not family or not raw_id:
            continue
        family_str = str(family).lower()
        model = PUBLIC_RESOLVER_FAMILIES.get(family_str)
        if model is None:
            continue
        try:
            pk = int(raw_id)
        except (TypeError, ValueError):
            continue
        public_mgr = getattr(model.objects, "public", None)
        if public_mgr is None:
            continue
        target = resolve_published_target(model, _entity_key_for_family(family_str), pk, locale)
        if target is None:
            continue
        route_family = PUBLIC_ROUTE_FAMILY_MAP.get(family_str, family_str)
        if family_str == "lesson":
            summary = (getattr(target, "summary", "") or getattr(target, "title", "") or "").strip()
            course_slug = getattr(getattr(target, "course", None), "slug", None)
        elif family_str == "collection":
            summary_raw = getattr(target, "description", "") or getattr(target, "title", "") or ""
            summary = summary_raw.strip()
            course_slug = None
        else:
            summary = _extract_summary(family_str, target)
            course_slug = None
        resolved.append(
            WorkRefOut(
                family=family_str,
                id=str(target.pk),
                locale=target.locale,
                slug=target.slug,
                title=target.title,
                summary=summary,
                routeFamily=route_family,
                courseSlug=course_slug,
            )
        )
    return resolved


class CollectionCardOut(Schema):
    locale: str
    slug: str
    title: str
    description: str
    curatorName: str
    criteria: str
    curatedDate: date | None = None
    curatorTitle: str | None = None
    cover: dict | None = None
    seo: PublicSeoOut | None = None
    alternates: list[AlternateLocaleOut] = Field(default_factory=list)
    access: ContentAccessOut | None = None


class CollectionListOut(Schema):
    count: int
    items: list[CollectionCardOut] = Field(default_factory=list)


class CollectionDetailOut(CollectionCardOut):
    story: StoryDocumentOut | None = None
    items: list[WorkRefOut] = Field(default_factory=list)


@api.get(
    "/v1/collections/{locale}",
    response=CollectionListOut,
    summary="List published collections for a locale (paginated)",
)
def list_collections(request, locale: str, page: int = 1, pageSize: int = 20) -> CollectionListOut:
    """List published collections with pagination (1-based, default 20, max 50)."""
    if locale not in Locale.values:
        raise HttpError(404, "collection not found")
    page_num = max(1, page)
    page_size = max(1, min(50, pageSize))
    live = list(
        Collection.objects.public()
        .filter(locale=locale)
        .select_related("cover_media", "social_image")
        .order_by("-published_at", "slug")
    )
    # A04: still-published (snapshot-backed) records stay listed.
    live.extend(published_list_extras(Collection, "collection", locale, {c.pk for c in live}))
    merged = order_like(live, "-published_at", "slug")
    total = len(merged)
    collections = merged[(page_num - 1) * page_size : page_num * page_size]
    items = [
        CollectionCardOut(
            locale=c.locale,
            slug=c.slug,
            title=c.title,
            description=c.description or "",
            curatorName=(c.curator_name or "").strip(),
            curatorTitle=(c.curator_title or "").strip() or None,
            criteria=(c.criteria or "").strip(),
            curatedDate=c.curated_date,
            cover=public_media_ref(getattr(c, "cover_media", None), request, locale=c.locale),
            seo=_resolve_public_seo(c, context={"request": request}),
            alternates=_resolve_public_alternates(c),
        )
        for c in collections
    ]
    return CollectionListOut(count=total, items=items)


@api.get(
    "/v1/collections/{locale}/{slug}",
    response=CollectionDetailOut,
    summary="Get one published collection by slug with ordered items",
)
def get_collection_detail(request, locale: str, slug: str) -> CollectionDetailOut:
    """Get published collection detail with ordered members and story."""
    if locale not in Locale.values:
        raise HttpError(404, "collection not found")
    # A04: fall back to the publication snapshot while the row is a draft.
    collection = resolve_published_detail(
        Collection,
        "collection",
        locale,
        slug,
        base_qs=Collection.objects.public().select_related("cover_media", "story", "social_image"),
    )
    if collection is None:
        raise HttpError(404, "collection not found")

    story_doc = public_story_document(getattr(collection, "story", None), collection.locale)
    items = _resolve_collection_items(collection)
    seo = _resolve_public_seo(collection, context={"request": request})
    alternates = _resolve_public_alternates(collection)
    cover = public_media_ref(
        getattr(collection, "cover_media", None), request, locale=collection.locale
    )

    return CollectionDetailOut(
        locale=collection.locale,
        slug=collection.slug,
        title=collection.title,
        description=collection.description or "",
        curatorName=(collection.curator_name or "").strip(),
        curatorTitle=(collection.curator_title or "").strip() or None,
        criteria=(collection.criteria or "").strip(),
        curatedDate=collection.curated_date,
        cover=cover,
        story=story_doc,
        items=items,
        seo=seo,
        alternates=alternates,
    )


def _resolve_series_items(series: Series) -> list[WorkRefOut]:
    raw_members = getattr(series, "members", None)
    locale = series.locale
    resolved: list[WorkRefOut] = []

    if raw_members and isinstance(raw_members, list):
        sorted_members = sorted(
            [m for m in raw_members if isinstance(m, dict)],
            key=lambda m: (m.get("position", 0), str(m.get("id", ""))),
        )
        for m in sorted_members:
            family = m.get("family")
            raw_id = m.get("id")
            if not family or not raw_id or str(family).lower() != "article":
                continue
            try:
                pk = int(raw_id)
            except (TypeError, ValueError):
                continue
            art = resolve_published_target(Article, "article", pk, locale)
            if art is None:
                continue
            resolved.append(
                WorkRefOut(
                    family="article",
                    id=str(art.pk),
                    locale=art.locale,
                    slug=art.slug,
                    title=art.title,
                    summary=_extract_summary("article", art),
                    routeFamily=PUBLIC_ROUTE_FAMILY_MAP.get("article", "blog"),
                    courseSlug=None,
                )
            )
    else:
        candidates = list(series.articles.filter(locale=locale).order_by("published_at", "id"))
        targets = []
        for art in candidates:
            target = resolve_published_target(Article, "article", art.pk, locale)
            if target is None:
                continue
            targets.append(target)
        for art in order_like(targets, "published_at", "id"):
            resolved.append(
                WorkRefOut(
                    family="article",
                    id=str(art.pk),
                    locale=art.locale,
                    slug=art.slug,
                    title=art.title,
                    summary=_extract_summary("article", art),
                    routeFamily=PUBLIC_ROUTE_FAMILY_MAP.get("article", "blog"),
                    courseSlug=None,
                )
            )
    return resolved


class SeriesDetailOut(Schema):
    """Public series detail projection with ordered article items and story."""

    locale: str
    slug: str
    title: str
    description: str = ""
    story: StoryDocumentOut | None = None
    items: list[WorkRefOut] = Field(default_factory=list)
    seo: PublicSeoOut | None = None
    alternates: list[AlternateLocaleOut] = Field(default_factory=list)
    access: ContentAccessOut | None = None


@api.get(
    "/v1/series/{locale}/{slug}",
    response=SeriesDetailOut,
    summary="Get one published series by slug with ordered article items",
)
def get_series_detail(request, locale: str, slug: str) -> SeriesDetailOut:
    """Get published series detail with ordered article members and story."""
    if locale not in Locale.values:
        raise HttpError(404, "series not found")
    # A04: fall back to the publication snapshot while the row is a draft.
    series = resolve_published_detail(
        Series,
        "series",
        locale,
        slug,
        base_qs=Series.objects.public().select_related("story", "social_image"),
    )
    if series is None:
        raise HttpError(404, "series not found")

    story_doc = public_story_document(getattr(series, "story", None), series.locale)
    items = _resolve_series_items(series)
    seo = _resolve_public_seo(series, context={"request": request})
    alternates = _resolve_public_alternates(series)

    return SeriesDetailOut(
        locale=series.locale,
        slug=series.slug,
        title=series.title,
        description=series.description or "",
        story=story_doc,
        items=items,
        seo=seo,
        alternates=alternates,
    )


@api.get(
    "/creative-works/{locale}",
    response=list[CreativeWorkListOut],
    summary="List published creative works for a locale (paginated)",
)
@paginate(PageNumberPagination, page_size=10)
def list_creative_works(request, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(CreativeWork.objects.public().filter(locale=locale).order_by("slug"))
    items.extend(
        published_list_extras(CreativeWork, "creative-work", locale, {o.pk for o in items})
    )
    return order_like(items, "slug")


@api.get(
    "/creative-works/{locale}/{slug}",
    response=CreativeWorkDetailOut,
    summary="Get one published creative work by slug",
)
def get_creative_work(request, locale: str, slug: str) -> CreativeWork:
    # A04: fall back to the publication snapshot while the row is a draft.
    work = resolve_published_detail(
        CreativeWork,
        "creative-work",
        locale,
        slug,
        base_qs=CreativeWork.objects.public()
        .select_related("cover_media")
        .prefetch_related("gallery_images__media"),
    )
    if work is None:
        raise HttpError(404, "creative work not found")
    return work


@api.get(
    "/creative/{locale}",
    response=list[CreativeWorkListOut],
    summary="List published creative works for a locale (alias of /creative-works/)",
)
@paginate(PageNumberPagination, page_size=10)
def list_creative(request, locale: str):
    # A04: still-published (snapshot-backed) records stay listed.
    items = list(CreativeWork.objects.public().filter(locale=locale).order_by("slug"))
    items.extend(
        published_list_extras(CreativeWork, "creative-work", locale, {o.pk for o in items})
    )
    return order_like(items, "slug")


@api.get(
    "/creative/{locale}/{slug}",
    response=CreativeWorkDetailOut,
    summary="Get one published creative work by slug (alias)",
)
def get_creative(request, locale: str, slug: str) -> CreativeWork:
    return get_creative_work(request, locale, slug)


class HomeModuleOut(Schema):
    """One visible home composition slot: key + order only (BK-01)."""

    key: str
    order: int


class HomeCompositionOut(Schema):
    """Public home composition (published+visible rows only, fail-closed)."""

    revision: str
    modules: list[HomeModuleOut] = Field(default_factory=list)


@api.get(
    "/home-composition/{locale}",
    response=HomeCompositionOut,
    summary="Home composition for a locale (published+visible rows, ordered)",
)
def get_home_composition(request, locale: str) -> HomeCompositionOut:
    """Fail-closed: 404 unless locale is fa/en and at least one row projects."""
    if locale not in Locale.values:
        raise HttpError(404, "home composition not found")
    rows = list(HomeModule.objects.visible_for_locale(locale))
    if not rows:
        raise HttpError(404, "home composition not found")
    return HomeCompositionOut(
        revision=max(row.updated_at for row in rows).isoformat(),
        modules=[HomeModuleOut(key=row.key, order=row.order) for row in rows],
    )


# --- [PUBLIC-API] Pages (kind="page" compositions) ---------------------------
# A page is an ordered list of sections the owner arranges in the admin page
# builder. Only published pages project; drafts and other locales are 404.

_PAGE_SLUG_RE = re.compile(r"^[a-z0-9-]+$", re.ASCII)


class PageSectionOut(Schema):
    """One visual section: its type and the public projection of its settings."""

    type: str
    settings: dict = Field(default_factory=dict)


class PageMetaOut(Schema):
    """Head metadata lifted from the page's ``page_meta`` block."""

    seoTitle: str = ""
    seoDescription: str = ""
    socialImage: dict | None = None


class PageDocumentOut(Schema):
    """Published page document."""

    slug: str
    locale: str
    title: str
    updatedAt: str
    meta: PageMetaOut
    sections: list[PageSectionOut] = Field(default_factory=list)


class PageListItemOut(Schema):
    """One published page of a locale."""

    slug: str
    title: str
    updatedAt: str


def _page_queryset(locale: str):
    return CompositionPage.objects.filter(kind=KIND_PAGE, locale=locale).prefetch_related(
        "sections__blocks"
    )


@api.get(
    "/v1/pages/{locale}",
    response=list[PageListItemOut],
    summary="Published pages of a locale",
)
def list_pages(request, locale: str) -> list[PageListItemOut]:
    """Fail-closed: 404 for an unknown locale; drafts never appear."""
    if locale not in Locale.values:
        raise HttpError(404, "pages not found")
    items: list[PageListItemOut] = []
    for page in _page_queryset(locale).order_by("key"):
        document = public_page_document(page, locale)
        if document is None:
            continue
        items.append(
            PageListItemOut(
                slug=document["slug"],
                title=document["title"],
                updatedAt=document["updatedAt"],
            )
        )
    return items


@api.get(
    "/v1/pages/{locale}/{slug}",
    response=PageDocumentOut,
    summary="One published page as ordered sections",
)
def get_page(request, locale: str, slug: str) -> PageDocumentOut:
    """Fail-closed: 404 unless the page exists, matches the locale and is published."""
    if locale not in Locale.values or not _PAGE_SLUG_RE.fullmatch(slug):
        raise HttpError(404, "page not found")
    page = _page_queryset(locale).filter(key=page_key(slug, locale)).first()
    document = public_page_document(page, locale)
    if document is None:
        raise HttpError(404, "page not found")
    return PageDocumentOut(**document)


# --- [PUBLIC-API] Graph (BK-05) ---------------------------------------------
# Target contract: GraphNodePublic/GraphEdgePublic of
# Assets/site-redesign/implementation-reference/AGENT-COORDINATION.md §4.
# Groups (GraphGroup) are editor-side only and never projected (phase 1).


class GraphRelatedRecordOut(Schema):
    """One published linked record behind a node (family from ContentType)."""

    family: str
    id: str


class GraphNodePositionOut(Schema):
    """Pinned node position; ``z`` is omitted when unpinned."""

    x: float
    y: float
    z: float | None = None


class GraphNodePublicOut(Schema):
    """Public node - camelCase mapping of GraphNode.

    ``summary``/``colorRole``/``iconRole`` and ``position`` are omitted when
    blank/unpinned (response serialized with ``exclude_none``).
    """

    id: str
    type: str
    label: str
    accessibleLabel: str
    weight: int
    summary: str | None = None
    colorRole: str | None = None
    iconRole: str | None = None
    position: GraphNodePositionOut | None = None
    relatedRecords: list[GraphRelatedRecordOut] = Field(default_factory=list)


class GraphEdgePublicOut(Schema):
    """Public edge - camelCase mapping of GraphEdge (blank explanation omitted)."""

    id: str
    source: str
    target: str
    relationType: str
    directed: bool
    weight: int
    explanation: str | None = None


class GraphPayloadOut(Schema):
    """One active graph version: nodes + edges only (no groups in phase 1)."""

    nodes: list[GraphNodePublicOut] = Field(default_factory=list)
    edges: list[GraphEdgePublicOut] = Field(default_factory=list)


def _graph_public_related(
    nodes: list[GraphNode],
) -> dict[int, list[GraphRelatedRecordOut]]:
    """Batch-resolve node related targets; only publicly readable rows survive.

    Dangling references (deleted rows), unpublished objects and models without
    a ``public()`` gate are omitted fail-closed - re-checked at read time,
    never trusted from authoring-time validation alone.
    """
    by_node: dict[int, list[GraphRelatedRecordOut]] = {node.pk: [] for node in nodes}
    if not by_node:
        return by_node
    rows = GraphNodeRelated.objects.filter(node__in=by_node).select_related("content_type")
    by_content_type: dict[int, list[GraphNodeRelated]] = {}
    for row in rows:
        by_content_type.setdefault(row.content_type_id, []).append(row)
    visible: set[tuple[int, int]] = set()
    for content_type_id, group in by_content_type.items():
        model = group[0].content_type.model_class()
        public = getattr(getattr(model, "objects", None), "public", None)
        if public is None:
            continue
        ids = public().filter(pk__in=[row.object_id for row in group]).values_list("pk", flat=True)
        visible.update((content_type_id, pk) for pk in ids)
    for row in rows:
        if (row.content_type_id, row.object_id) in visible:
            by_node[row.node_id].append(
                GraphRelatedRecordOut(family=row.content_type.model, id=str(row.object_id))
            )
    return by_node


def public_graph_payload(locale: str) -> GraphPayloadOut | None:
    """Public projection of the ACTIVE graph version for one locale (BK-05).

    Business rules live here (doctrine 8.1): fail-closed active-version gate,
    camelCase shape mapping, blank-value omission and the stable edge id
    composition ``{sourceNodeId}->{targetNodeId}:{relationType}``. Returns
    ``None`` when no active version exists (the view raises 404).
    """
    version = GraphVersion.objects.latest_active(locale)
    if version is None:
        return None
    nodes = list(version.nodes.order_by("node_id"))
    edges = list(version.edges.select_related("source", "target").order_by("id"))
    related = _graph_public_related(nodes)
    out_nodes: list[GraphNodePublicOut] = []
    for node in nodes:
        position = None
        if node.pos_x is not None and node.pos_y is not None:
            position = GraphNodePositionOut(x=node.pos_x, y=node.pos_y, z=node.pos_z)
        out_nodes.append(
            GraphNodePublicOut(
                id=node.node_id,
                type=node.type,
                label=node.label,
                accessibleLabel=(node.accessible_label or "").strip(),
                summary=(node.summary or "").strip() or None,
                colorRole=(node.color_role or "").strip() or None,
                iconRole=(node.icon_role or "").strip() or None,
                weight=node.weight,
                position=position,
                relatedRecords=related.get(node.pk, []),
            )
        )
    out_edges = [
        GraphEdgePublicOut(
            id=f"{edge.source.node_id}->{edge.target.node_id}:{edge.relation_type}",
            source=edge.source.node_id,
            target=edge.target.node_id,
            relationType=edge.relation_type,
            directed=edge.directed,
            weight=edge.weight,
            explanation=(edge.explanation or "").strip() or None,
        )
        for edge in edges
    ]
    return GraphPayloadOut(nodes=out_nodes, edges=out_edges)


@api.get(
    "/graph/{locale}",
    response=GraphPayloadOut,
    exclude_none=True,
    summary="Active research graph for a locale (nodes + edges, no groups)",
)
def get_graph(request, locale: str) -> GraphPayloadOut:
    """Fail-closed: 404 unless locale is fa/en and an active version exists."""
    if locale not in Locale.values:
        raise HttpError(404, "graph not found")
    payload = public_graph_payload(locale)
    if payload is None:
        raise HttpError(404, "graph not found")
    return payload


# ---------------------------------------------------------------------------
# Knowledge Atlas — public projection (S-01.k, plan Task 15). The active route
# is permanently draft-free; the preview endpoint is the only place draft data
# is served, and only behind a Bearer credential (spec §10.10.1).
# ---------------------------------------------------------------------------


#: The public Atlas cache policy (plan Task 16): short-lived CDN/browser reuse.
ATLAS_CACHE_CONTROL = "public, max-age=60"


def _atlas_header_candidates(header: str) -> list[str]:
    """The ``If-None-Match`` candidate validators, deliberately minimal.

    The header is a comma list of quoted entity-tags; a client may weaken one
    with a ``W/`` prefix. Comparison treats the validator as the literal
    (spec §10.5), so each candidate is stripped of its optional ``W/`` and its
    surrounding quotes and compared to the bare unquoted internal validator.
    Malformed input can only produce candidates that cannot equal that literal,
    so garbage never earns a 304; no fuller RFC-7232 parser is added.
    """
    candidates: list[str] = []
    if not header or not header.strip():
        return candidates
    if "*" in header:
        candidates.append(header.strip())
    for chunk in header.split(","):
        candidate = chunk.strip()
        if candidate.startswith("W/"):
            candidate = candidate[2:].strip()
        if len(candidate) >= 2 and candidate.startswith('"') and candidate.endswith('"'):
            candidate = candidate[1:-1]
        candidates.append(candidate)
    return candidates


def _if_none_match_matches(header: str, validator: str) -> bool:
    """True only when one candidate equals the current, freshly computed validator."""
    if not header or not header.strip():
        return False
    candidates = _atlas_header_candidates(header)
    return any(candidate == validator for candidate in candidates)


def _atlas_error_response(request, status: int, code: str, message: str):
    """The I08 error envelope for the Atlas routes (``atlas_not_found``/``atlas_inval``)."""
    return _error_response(request, status, code, message)


def _atlas_gate_failure(request, issues):
    """Fail closed on an unservable active version: 500, no partial payload."""
    codes = ", ".join(sorted({issue.code for issue in issues})) or "unknown"
    return _atlas_error_response(
        request, 500, "atlas_inval", f"Atlas payload failed its contract check: {codes}"
    )


def public_atlas_payload(locale: str) -> dict | None:
    """The ACTIVE version's §10.2 payload for one locale — ``None`` when absent.

    Fail-closed serving gate (plan Task 15): the active row is read fresh from
    the database per request, the draft is unreachable by construction (the
    queryset filters ``status="active"``), and the freshly built projection is
    validated against its own contract (spec §20.1/§11.4) **before** it is
    returned. A payload that fails its contract check raises
    :class:`apps.atlas.validation.FailedServingGate` — the view turns that into
    the fail-closed 500 and no partial body ever reaches the wire. Plan B's
    preview minting imports this function for its own validation, which is why
    the gate lives here and not inside the view.
    """
    from apps.atlas.validation import FailedServingGate

    if locale not in ("en", "fa"):
        return None
    version = AtlasVersion.objects.filter(status="active").first()
    if version is None:
        return None
    projection = build_locale_projection(version, locale)
    issues = validate_payload_contract(projection)
    if issues:
        raise FailedServingGate(issues)
    return projection


from apps.atlas.models import AtlasVersion  # noqa: E402  (real import, not a re-import)


def _atlas_preview_response(request, capability: AtlasPreviewCapability):
    """Build the draft projection for a *verified* preview capability."""
    from django.http import HttpResponse

    from apps.atlas.validation import validate_payload_contract

    try:
        version = AtlasVersion.objects.get(pk=capability.version_id)
    except AtlasVersion.DoesNotExist:
        return None  # unknown version → 403 (never 404 — a probe must not learn)
    projection = build_locale_projection(version, capability.locale)
    issues = validate_payload_contract(projection)
    if issues:
        return _atlas_gate_failure(request, issues)
    body = json.dumps(projection, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    response = HttpResponse(body, content_type="application/json", charset="utf-8", status=200)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@api.get(
    "/atlas/preview",
    response={
        200: dict,
        401: ErrorEnvelopeOut,
        403: ErrorEnvelopeOut,
        404: ErrorEnvelopeOut,
        500: ErrorEnvelopeOut,
    },
    summary="The draft Knowledge Atlas projection behind a Bearer capability",
)
def get_atlas_preview(request, locale: str = "en"):
    """``GET /api/atlas/preview?locale=<en|fa>`` with ``Authorization: Bearer …``.

    The credential travels only in the ``Authorization`` header — never in a
    path segment or the query string, and a probe never learns that a draft
    exists: bad credentials answer 401 (absent/unparseable) or 403
    (expired/wrong purpose/wrong locale/unknown version), never 404. The signing
    secret stays backend-only (settings); the payload is the exact-locale,
    fail-closed draft projection of the token's version.
    """
    if locale not in ("en", "fa"):
        return _atlas_error_response(request, 404, "atlas_not_found", "Unknown Atlas locale.")
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return _atlas_error_response(
            request, 401, "atlas_unauthorized", "Bearer credential required."
        )
    capability = parse_atlas_preview_token(token.strip())
    if capability is None:
        return _atlas_error_response(request, 401, "atlas_unauthorized", "Credential is invalid.")
    if capability.purpose != "atlas-preview":
        return _atlas_error_response(
            request, 403, "atlas_forbidden", "Credential scope does not match."
        )
    if capability.exp < int(time.time()):
        return _atlas_error_response(request, 403, "atlas_forbidden", "Credential expired.")
    if capability.locale not in ("en", "fa") or capability.locale != locale:
        return _atlas_error_response(
            request, 403, "atlas_forbidden", "Credential scope does not match."
        )
    response = _atlas_preview_response(request, capability)
    if isinstance(response, HttpResponse):
        return response
    return _atlas_error_response(
        request, 403, "atlas_forbidden", "Referenced version does not exist."
    )


@api.get(
    "/atlas/{locale}",
    response={200: dict, 404: ErrorEnvelopeOut, 500: ErrorEnvelopeOut},
    summary="The active Knowledge Atlas payload for a locale (spec §10.2)",
)
def get_atlas(request, locale: str):
    """Fail-closed serving of the ACTIVE version's projection only.

    404 ``atlas_not_found`` for an unsupported locale or no active version; 500
    ``atlas_inval`` with no partial body when the active version fails its own
    contract check. Draft rows are unreachable by construction — the serving
    path reads nothing but the ``status="active"`` row. Conditional GET
    (plan Task 16): a matching ``If-None-Match`` answers 304 with no body and a
    public ``max-age=60`` cache header, while an active version that fails its
    contract check never earns a 304 — the short-circuit fires only after the
    freshly computed validator proves the current payload is still servable.
    """
    if locale not in ("en", "fa"):
        return _atlas_error_response(request, 404, "atlas_not_found", "Unknown Atlas locale.")
    try:
        payload = public_atlas_payload(locale)
    except FailedServingGate as exc:
        return _atlas_gate_failure(request, exc.issues)
    if payload is None:
        return _atlas_error_response(request, 404, "atlas_not_found", "No active Atlas version.")

    validator = projection_etag(payload)
    if _if_none_match_matches(request.headers.get("If-None-Match", ""), validator):
        response = HttpResponseNotModified()
        response.headers["ETag"] = f'"{validator}"'
        response.headers["Cache-Control"] = ATLAS_CACHE_CONTROL
        return response

    body = canonical_json(payload)
    response = HttpResponse(
        body, content_type="application/json", charset="utf-8", status=200
    )
    response.headers["ETag"] = f'"{validator}"'
    response.headers["Cache-Control"] = ATLAS_CACHE_CONTROL
    return response


from apps.analytics.api import (  # noqa: E402
    analytics_public_router,
    analytics_validation_envelope,
)
from apps.api.admin_common import AdminError, _api_error_handler  # noqa: E402
from apps.api.public_access import public_access_router  # noqa: E402
from apps.api.public_account import account_router  # noqa: E402
from apps.api.public_contact import contact_router  # noqa: E402
from apps.api.public_credits import public_credits_router  # noqa: E402
from apps.api.public_growth import public_growth_router  # noqa: E402
from apps.api.public_learning_sync import sync_router  # noqa: E402
from apps.api.public_resume import public_resume_router  # noqa: E402
from apps.api.record_resolver import record_resolver_router  # noqa: E402

api.add_router("", contact_router)
api.add_router("", record_resolver_router)
api.add_router("", analytics_public_router)
api.add_router("", sync_router)
# ADR-0012: the member account surface. Registering the shared envelope handler
# here is what makes ``AdminError`` (auth, CSRF, oversized body) answer with
# ``{"code", "message", "field_errors"}`` on the public API too.
api.add_router("", account_router)
api.add_router("", public_access_router)
api.add_router("", public_credits_router)
api.add_router("", public_growth_router)
api.add_router("", public_resume_router)
api.exception_handler(AdminError)(_api_error_handler)


@api.exception_handler(NinjaValidationError)
def _analytics_scoped_validation_error(request, exc):
    """A09: I08 envelope for analytics schema-shape (422) rejections only.

    Every other path keeps ninja's default 422 shape untouched
    (ERROR-COMPATIBILITY until explicitly migrated).
    """
    if (getattr(request, "path", "") or "").startswith("/api/v1/analytics/"):
        return api.create_response(
            request, analytics_validation_envelope(request, exc.errors), status=422
        )
    return api.create_response(request, {"detail": exc.errors}, status=422)
