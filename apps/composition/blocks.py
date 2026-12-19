"""Typed block catalog + fail-closed validators (ADR-0026, ADM-3).

Landing pages keep the bilingual catalog. Story documents use a separate
single-locale catalog (figure/video/audio/math). Unknown types and unknown
setting keys are rejected rather than silently dropped (fail-closed).
"""

from __future__ import annotations

import re

from apps.media.models import Media
from apps.media.sniff import mime_family

KIND_LANDING = "landing"
KIND_STORY = "story"
KIND_PAGE = "page"
VALID_KINDS = (KIND_LANDING, KIND_STORY, KIND_PAGE)

LANDING_BLOCK_TYPES: list[str] = [
    "hero",
    "heading",
    "text",
    "quote",
    "cta",
    "gallery",
    "divider",
]
STORY_BLOCK_TYPES: list[str] = [
    "heading",
    "text",
    "quote",
    "cta",
    "figure",
    "gallery",
    "video",
    "audio",
    "math",
    "code",
    "table",
    "file",
    "references",
    "related",
    "accordion",
    "tabs",
    "timeline",
    "counters",
    "before_after",
    "slider",
    "divider",
    "lesson_text",
]
# Backward-compatible alias: landing catalog (existing admin tests).
BLOCK_TYPES: list[str] = list(LANDING_BLOCK_TYPES)

BLOCK_TYPE_LABELS_FA: dict[str, str] = {
    "hero": "هرا",
    "heading": "عنوان",
    "text": "متن",
    "quote": "نقلقول",
    "cta": "فراخوان",
    "gallery": "گالری",
    "divider": "جداکننده",
    "figure": "تصویر",
    "video": "ویدیو",
    "audio": "صوت",
    "math": "فرمول",
    "lesson_text": "متن درس",
    "code": "کد",
    "table": "جدول",
    "file": "فایل",
    "references": "مراجع",
    "related": "موارد مرتبط",
    "accordion": "آکاردئون",
    "tabs": "زبانه‌ها",
    "timeline": "خط زمانی",
    "counters": "شمارنده‌ها",
    "before_after": "قبل/بعد",
    "slider": "اسلایدر",
}

LANDING_BLOCK_FIELD_SPECS: list[dict] = [
    {
        "type": "hero",
        "required": ["titleFa", "titleEn", "leadFa", "leadEn"],
        "fields": [
            {"key": "titleFa", "label": "عنوان (فارسی)", "type": "text"},
            {"key": "titleEn", "label": "عنوان (انگلیسی)", "type": "text"},
            {"key": "leadFa", "label": "مقدمه (فارسی)", "type": "textarea"},
            {"key": "leadEn", "label": "مقدمه (انگلیسی)", "type": "textarea"},
            {
                "key": "align",
                "label": "تراز",
                "type": "select",
                "options": ["left", "center", "right"],
            },
            {"key": "mediaId", "label": "تصویر", "type": "media"},
        ],
    },
    {
        "type": "heading",
        "required": ["textFa", "textEn"],
        "fields": [
            {"key": "textFa", "label": "متن (فارسی)", "type": "text"},
            {"key": "textEn", "label": "متن (انگلیسی)", "type": "text"},
            {"key": "level", "label": "سطح", "type": "select", "options": ["h2", "h3", "h4"]},
        ],
    },
    {
        "type": "text",
        "required": ["bodyFa", "bodyEn"],
        "fields": [
            {"key": "bodyFa", "label": "متن (فارسی)", "type": "textarea"},
            {"key": "bodyEn", "label": "متن (انگلیسی)", "type": "textarea"},
        ],
    },
    {
        "type": "quote",
        "required": ["bodyFa", "bodyEn", "sourceFa", "sourceEn"],
        "fields": [
            {"key": "bodyFa", "label": "متن (فارسی)", "type": "textarea"},
            {"key": "bodyEn", "label": "متن (انگلیسی)", "type": "textarea"},
            {"key": "sourceFa", "label": "منبع (فارسی)", "type": "text"},
            {"key": "sourceEn", "label": "منبع (انگلیسی)", "type": "text"},
        ],
    },
    {
        "type": "cta",
        "required": ["labelFa", "labelEn"],
        "fields": [
            {"key": "labelFa", "label": "برچسب (فارسی)", "type": "text"},
            {"key": "labelEn", "label": "برچسب (انگلیسی)", "type": "text"},
            {"key": "url", "label": "پیوند", "type": "text"},
            {"key": "style", "label": "سبک", "type": "select", "options": ["primary", "secondary"]},
        ],
    },
    {
        "type": "gallery",
        "required": ["mediaIds"],
        "fields": [
            {"key": "mediaIds", "label": "تصاویر", "type": "mediaList"},
        ],
    },
    {
        "type": "divider",
        "required": [],
        "fields": [],
    },
]

STORY_BLOCK_FIELD_SPECS: list[dict] = [
    {
        "type": "heading",
        "required": ["text"],
        "fields": [
            {"key": "text", "label": "متن", "type": "text"},
            {"key": "level", "label": "سطح", "type": "select", "options": ["h2", "h3", "h4"]},
        ],
    },
    {
        "type": "text",
        "required": ["body"],
        "fields": [
            {"key": "body", "label": "متن", "type": "textarea"},
        ],
    },
    {
        "type": "quote",
        "required": ["body", "source"],
        "fields": [
            {"key": "body", "label": "متن", "type": "textarea"},
            {"key": "source", "label": "منبع", "type": "text"},
        ],
    },
    {
        "type": "cta",
        "required": ["label"],
        "fields": [
            {"key": "label", "label": "برچسب", "type": "text"},
            {"key": "url", "label": "پیوند", "type": "text"},
            {"key": "style", "label": "سبک", "type": "select", "options": ["primary", "secondary"]},
        ],
    },
    {
        "type": "figure",
        "required": ["mediaId"],
        "fields": [
            {"key": "mediaId", "label": "تصویر", "type": "media"},
            {"key": "caption", "label": "شرح", "type": "text"},
        ],
        "mediaFamily": "image",
    },
    {
        "type": "gallery",
        "required": ["mediaIds"],
        "fields": [
            {"key": "mediaIds", "label": "تصاویر", "type": "mediaList"},
        ],
        "mediaFamily": "image",
    },
    {
        "type": "video",
        "required": ["mediaId"],
        "fields": [
            {"key": "mediaId", "label": "ویدیو", "type": "media"},
            {"key": "caption", "label": "شرح", "type": "text"},
        ],
        "mediaFamily": "video",
    },
    {
        "type": "audio",
        "required": ["mediaId"],
        "fields": [
            {"key": "mediaId", "label": "صوت", "type": "media"},
            {"key": "caption", "label": "شرح", "type": "text"},
        ],
        "mediaFamily": "audio",
    },
    {
        "type": "lesson_text",
        "required": ["lmd"],
        "fields": [
            {"key": "lmd", "label": "متن درس (درس‌نویس: Markdown + LaTeX)", "type": "textarea"},
        ],
    },
    {
        "type": "math",
        "required": ["html"],
        "fields": [
            {"key": "html", "label": "MathML یا متن", "type": "textarea"},
        ],
    },
    {
        "type": "code",
        "required": ["code", "language"],
        "fields": [
            {"key": "code", "label": "کد", "type": "textarea"},
            {"key": "language", "label": "زبان", "type": "text"},
            {"key": "caption", "label": "شرح", "type": "text"},
        ],
    },
    {
        "type": "table",
        "required": ["columns", "rows"],
        "fields": [
            {"key": "caption", "label": "شرح", "type": "text"},
            {
                "key": "columns",
                "label": "ستون‌ها",
                "type": "columnList",
                "minItems": 1,
                "maxItems": 20,
            },
            {
                "key": "rows",
                "label": "سطرها",
                "type": "rowList",
                "minItems": 0,
                "maxItems": 500,
            },
        ],
    },
    {
        "type": "file",
        "required": ["downloadId"],
        "fields": [
            {"key": "downloadId", "label": "شناسه دانلود", "type": "download"},
            {"key": "label", "label": "برچسب", "type": "text"},
        ],
    },
    {
        "type": "references",
        "required": ["items"],
        "fields": [
            {
                "key": "items",
                "label": "مراجع",
                "type": "referenceList",
                "minItems": 1,
                "maxItems": 100,
                "itemFields": [
                    {"key": "label", "label": "عنوان مرجع", "type": "text", "required": True},
                    {"key": "url", "label": "پیوند", "type": "text", "required": False},
                ],
            },
        ],
    },
    {
        "type": "related",
        "required": ["records"],
        "fields": [
            {
                "key": "records",
                "label": "موارد مرتبط",
                "type": "relatedList",
                "minItems": 1,
                "maxItems": 24,
                "itemFields": [
                    {"key": "family", "label": "خانواده", "type": "text", "required": True},
                    {"key": "id", "label": "شناسه", "type": "text", "required": True},
                ],
            },
        ],
    },
    {
        "type": "accordion",
        "required": ["items"],
        "fields": [
            {
                "key": "items",
                "label": "آیتم‌ها",
                "type": "itemList",
                "minItems": 1,
                "maxItems": 12,
                "itemFields": [
                    {"key": "title", "label": "عنوان", "type": "text", "required": True},
                    {"key": "body", "label": "متن", "type": "textarea", "required": True},
                ],
            },
        ],
    },
    {
        "type": "tabs",
        "required": ["items"],
        "fields": [
            {
                "key": "items",
                "label": "زبانه‌ها",
                "type": "itemList",
                "minItems": 2,
                "maxItems": 8,
                "itemFields": [
                    {"key": "label", "label": "برچسب", "type": "text", "required": True},
                    {"key": "body", "label": "متن", "type": "textarea", "required": True},
                ],
            },
        ],
    },
    {
        "type": "timeline",
        "required": ["items"],
        "fields": [
            {
                "key": "items",
                "label": "رویدادها",
                "type": "itemList",
                "minItems": 1,
                "maxItems": 20,
                "itemFields": [
                    {"key": "date", "label": "تاریخ", "type": "text", "required": True},
                    {"key": "title", "label": "عنوان", "type": "text", "required": True},
                    {"key": "body", "label": "متن", "type": "textarea", "required": False},
                ],
            },
        ],
    },
    {
        "type": "counters",
        "required": ["items"],
        "fields": [
            {
                "key": "items",
                "label": "شمارنده‌ها",
                "type": "itemList",
                "minItems": 1,
                "maxItems": 6,
                "itemFields": [
                    {"key": "value", "label": "مقدار", "type": "text", "required": True},
                    {"key": "label", "label": "برچسب", "type": "text", "required": True},
                ],
            },
        ],
    },
    {
        "type": "before_after",
        "required": ["beforeMediaId", "afterMediaId"],
        "fields": [
            {"key": "beforeMediaId", "label": "تصویر قبل", "type": "media"},
            {"key": "afterMediaId", "label": "تصویر بعد", "type": "media"},
            {"key": "beforeLabel", "label": "برچسب قبل", "type": "text"},
            {"key": "afterLabel", "label": "برچسب بعد", "type": "text"},
            {"key": "beforeCaption", "label": "شرح قبل", "type": "text"},
            {"key": "afterCaption", "label": "شرح بعد", "type": "text"},
        ],
        "mediaFamily": "image",
    },
    {
        "type": "slider",
        "required": ["mediaIds"],
        "fields": [
            {"key": "mediaIds", "label": "تصاویر", "type": "mediaList"},
        ],
        "mediaFamily": "image",
    },
    {
        "type": "divider",
        "required": [],
        "fields": [],
    },
]

BLOCK_FIELD_SPECS: list[dict] = LANDING_BLOCK_FIELD_SPECS

# --- Page sections (kind="page") --------------------------------------------
# One visual section per CompositionSection, one block per section. The block
# type is the section type. Every visible string of a public page lives in
# these settings so the owner can edit it from the admin page builder.


def _t(key: str, label: str) -> dict:
    return {"key": key, "label": label, "type": "text"}


def _ta(key: str, label: str) -> dict:
    return {"key": key, "label": label, "type": "textarea"}


_MORE_FIELDS = [_t("moreLabel", "برچسب پیوند بیشتر"), _t("moreUrl", "پیوند بیشتر")]
_CTA_FIELDS = [
    _t("primaryLabel", "برچسب دکمهٔ اصلی"),
    _t("primaryUrl", "پیوند دکمهٔ اصلی"),
    _t("secondaryLabel", "برچسب دکمهٔ دوم"),
    _t("secondaryUrl", "پیوند دکمهٔ دوم"),
]

PAGE_BLOCK_TYPES: list[str] = [
    "page_meta",
    "page_hero",
    "featured_work",
    "domains",
    "focus_areas",
    "journey",
    "journey_path",
    "publications_list",
    "writing_list",
    "education_showcase",
    "rich_text",
    "pull_quote",
    "media_split",
    "cta_band",
    "contact_links",
]
# At most one of each per page (enforced by the admin API).
PAGE_SINGLETON_BLOCK_TYPES: tuple[str, ...] = ("page_meta", "page_hero")
PAGE_VIEW_KINDS: tuple[str, ...] = ("bars", "band", "gaps", "eeg", "arm")

PAGE_BLOCK_TYPE_LABELS_FA: dict[str, str] = {
    "page_meta": "متادیتای صفحه",
    "page_hero": "هیرو",
    "featured_work": "کارهای منتخب",
    "domains": "علاقه‌های پژوهشی",
    "focus_areas": "محورهای تمرکز",
    "journey": "مسیر حرفه‌ای",
    "journey_path": "مسیر من (داستان تعاملی)",
    "publications_list": "انتشارات",
    "writing_list": "نوشته‌ها",
    "education_showcase": "آموزش و دوره‌ها",
    "rich_text": "متن",
    "pull_quote": "نقل‌قول",
    "media_split": "تصویر و متن",
    "cta_band": "دعوت به اقدام",
    "contact_links": "راه‌های تماس",
}

PAGE_BLOCK_FIELD_SPECS: list[dict] = [
    {
        "type": "page_meta",
        "required": [],
        "fields": [
            _t("seoTitle", "عنوان برای موتور جست‌وجو"),
            _ta("seoDescription", "توضیح برای موتور جست‌وجو"),
            {"key": "socialImageId", "label": "تصویر اشتراک‌گذاری", "type": "media"},
        ],
        "mediaFamily": "image",
    },
    {
        "type": "page_hero",
        "required": ["title"],
        "fields": [
            _t("title", "تیتر اصلی"),
            _t("titleAccent", "عبارت برجسته (بخشی از تیتر)"),
            _ta("lead", "متن معرفی"),
            _t("statusLine", "خط وضعیت"),
            _t("identityName", "نام نمایشی کنار پرتره"),
            _t("identityRole", "عنوان کوتاه کنار پرتره"),
            *_CTA_FIELDS,
            _t("tertiaryLabel", "برچسب دکمهٔ سوم"),
            _t("tertiaryUrl", "پیوند دکمهٔ سوم"),
            {
                "key": "credentials",
                "label": "شواهد کوتاه",
                "type": "itemList",
                "minItems": 0,
                "maxItems": 4,
                "itemFields": [
                    {"key": "label", "label": "متن", "type": "text", "required": True},
                    {"key": "url", "label": "پیوند اختیاری", "type": "text"},
                ],
            },
            {"key": "mediaId", "label": "تصویر (پرتره)", "type": "media"},
            {
                "key": "variant",
                "label": "چیدمان",
                "type": "select",
                "options": ["statement", "portrait", "compact"],
            },
            _t("panelChecked", "برچسب اعتبارسنجی پنل"),
            _t("panelNote", "یادداشت پنل (مثلاً «دادهٔ نمایشی»)"),
            _t("labelReachable", "برچسب «قابل دسترس»"),
            _t("labelBlocked", "برچسب «مسدود»"),
            _t("labelOutOfReach", "برچسب «دور از دسترس»"),
            _t("labelLive", "برچسب «زنده»"),
            _t("labelNoData", "برچسب «بدون داده»"),
            _t("labelFlagged", "برچسب «علامت‌خورده»"),
            {
                "key": "views",
                "label": "نماهای پنل پرسش",
                "type": "itemList",
                "minItems": 1,
                "maxItems": 6,
                "itemFields": [
                    {"key": "tab", "label": "عنوان تب", "type": "text", "required": True},
                    {"key": "question", "label": "پرسش", "type": "text", "required": True},
                    {"key": "sql", "label": "پرس‌وجو", "type": "textarea", "required": True},
                    {
                        "key": "kind",
                        "label": "نوع نما (bars/band/gaps/eeg/arm)",
                        "type": "text",
                        "required": True,
                    },
                    {"key": "url", "label": "پیوند پروژه", "type": "text"},
                    {"key": "urlLabel", "label": "برچسب پیوند پروژه", "type": "text"},
                ],
            },
        ],
        "mediaFamily": "image",
    },
    {
        "type": "featured_work",
        "required": ["records"],
        "fields": [
            _t("sectionId", "شناسهٔ یکتای بخش"),
            _t("heading", "عنوان بخش"),
            _ta("lead", "توضیح کوتاه"),
            {"key": "records", "label": "رکوردها", "type": "relatedList"},
            {
                "key": "layout",
                "label": "چیدمان",
                "type": "select",
                "options": ["feature", "grid", "list"],
            },
            *_MORE_FIELDS,
            _t("filterAllLabel", "برچسب «همه» در فیلتر"),
            _t("filterCountTemplate", "متن شمارش (با {n} و {total})"),
            {
                "key": "filterAreas",
                "label": "حوزه‌های فیلتر",
                "type": "itemList",
                "minItems": 1,
                "maxItems": 8,
                "itemFields": [
                    {"key": "label", "label": "نام حوزه", "type": "text", "required": True},
                    {
                        "key": "slugs",
                        "label": "slug رکوردها (هر خط یکی)",
                        "type": "textarea",
                        "required": True,
                    },
                ],
            },
        ],
    },
    {
        "type": "domains",
        "required": ["items"],
        "fields": [
            _t("heading", "عنوان بخش"),
            {
                "key": "items",
                "label": "حوزه‌ها",
                "type": "itemList",
                "minItems": 2,
                "maxItems": 6,
                "itemFields": [
                    {"key": "title", "label": "عنوان", "type": "text", "required": True},
                    {"key": "body", "label": "موارد (هر خط یکی)", "type": "textarea"},
                    {"key": "url", "label": "پیوند", "type": "text"},
                ],
            },
        ],
    },
    {
        "type": "focus_areas",
        "required": ["items"],
        "fields": [
            _t("heading", "عنوان بخش"),
            {
                "key": "items",
                "label": "محورها",
                "type": "itemList",
                "minItems": 2,
                "maxItems": 8,
                "itemFields": [
                    {"key": "title", "label": "عنوان", "type": "text", "required": True},
                    {"key": "url", "label": "پیوند", "type": "text"},
                ],
            },
        ],
    },
    {
        "type": "journey",
        "required": [],
        "fields": [
            _t("heading", "عنوان بخش"),
            _ta("lead", "توضیح کوتاه"),
            {"key": "limit", "label": "حداکثر تعداد", "type": "number"},
            *_MORE_FIELDS,
        ],
    },
    {
        "type": "journey_path",
        "required": ["stages"],
        "fields": [
            _t("heading", "عنوان بخش"),
            _ta("lead", "توضیح کوتاه"),
            {
                "key": "stages",
                "label": "مرحله‌ها (از قدیم به جدید)",
                "type": "itemList",
                "minItems": 2,
                "maxItems": 8,
                "itemFields": [
                    {
                        "key": "label",
                        "label": "یک واژه برای مرحله (مثلاً فضا)",
                        "type": "text",
                        "required": True,
                    },
                    {"key": "period", "label": "بازهٔ زمانی", "type": "text", "required": True},
                    {"key": "title", "label": "عنوان", "type": "text", "required": True},
                    {"key": "org", "label": "سازمان یا دانشگاه", "type": "text"},
                    {"key": "body", "label": "آنچه انجام دادم", "type": "textarea"},
                    {"key": "carries", "label": "آنچه به مرحلهٔ بعد بردم", "type": "textarea"},
                ],
            },
            _ta("closing", "جملهٔ پایانی"),
        ],
    },
    {
        "type": "publications_list",
        "required": ["records"],
        "fields": [
            _t("heading", "عنوان بخش"),
            _ta("lead", "توضیح کوتاه"),
            {"key": "records", "label": "رکوردها", "type": "relatedList"},
            {"key": "spotlightBook", "label": "کتاب ویژه", "type": "relatedList"},
            _t("spotlightBadge", "برچسب کتاب ویژه"),
            *_MORE_FIELDS,
        ],
    },
    {
        "type": "writing_list",
        "required": [],
        "fields": [
            _t("heading", "عنوان بخش"),
            _ta("lead", "توضیح کوتاه"),
            {"key": "limit", "label": "حداکثر تعداد", "type": "number"},
            *_MORE_FIELDS,
        ],
    },
    {
        "type": "education_showcase",
        "required": ["heading"],
        "fields": [
            _t("heading", "عنوان بخش"),
            _ta("lead", "توضیح کوتاه"),
            _ta("labHighlight", "توضیح آزمایشگاه‌های تعاملی"),
            _t("coursesLabel", "برچسب دکمهٔ دوره‌ها"),
            _t("coursesUrl", "پیوند صفحهٔ دوره‌ها"),
            _t("roadmapsLabel", "برچسب دکمهٔ نقشه‌های راه"),
            _t("roadmapsUrl", "پیوند صفحهٔ نقشه‌های راه"),
            {"key": "maxCourses", "label": "حداکثر تعداد دوره", "type": "number"},
        ],
    },
    {
        "type": "rich_text",
        "required": ["body"],
        "fields": [
            _t("heading", "عنوان بخش"),
            _ta("body", "متن (Markdown)"),
            {"key": "width", "label": "عرض", "type": "select", "options": ["prose", "wide"]},
        ],
    },
    {
        "type": "pull_quote",
        "required": ["body"],
        "fields": [_ta("body", "متن"), _t("source", "منبع")],
    },
    {
        "type": "media_split",
        "required": ["mediaId"],
        "fields": [
            _t("heading", "عنوان بخش"),
            _ta("body", "متن"),
            {"key": "mediaId", "label": "تصویر", "type": "media"},
            _t("caption", "شرح تصویر"),
            {
                "key": "mediaSide",
                "label": "سمت تصویر",
                "type": "select",
                "options": ["start", "end"],
            },
        ],
        "mediaFamily": "image",
    },
    {
        "type": "cta_band",
        "required": ["title"],
        "fields": [
            _t("title", "تیتر"),
            _ta("body", "متن"),
            *_CTA_FIELDS,
            {
                "key": "paths",
                "label": "مسیرهای مخاطب (حداکثر ۳)",
                "type": "itemList",
                "minItems": 0,
                "maxItems": 3,
                "itemFields": [
                    {"key": "title", "label": "عنوان", "type": "text", "required": True},
                    {"key": "body", "label": "توضیح کوتاه", "type": "textarea"},
                    {"key": "label", "label": "برچسب پیوند", "type": "text", "required": True},
                    {"key": "url", "label": "پیوند", "type": "text", "required": True},
                ],
            },
        ],
    },
    {
        "type": "contact_links",
        "required": [],
        "fields": [_t("heading", "عنوان بخش"), _ta("lead", "توضیح کوتاه")],
    },
]
BLOCK_TYPE_LABELS_FA.update(PAGE_BLOCK_TYPE_LABELS_FA)


SECTION_LAYOUT_RATIOS: dict[str, list[str]] = {
    "1col": [""],
    "2col": ["1:1", "1:2", "2:1"],
    "3col": ["1:1:1"],
}

SECTION_LAYOUT_LABELS_FA: dict[str, str] = {
    "1col": "۱ ستون",
    "2col": "۲ ستون",
    "3col": "۳ ستون",
}

GALLERY_MAX_MEDIA = 8
SLIDER_MAX_MEDIA = 12
MATH_HTML_MAX_LENGTH = 8000
ITEM_BODY_MAX_LENGTH = 16000
CODE_MAX_LENGTH = 100_000
TABLE_MAX_COLUMNS = 20
TABLE_MAX_ROWS = 500
REFERENCES_MAX_ITEMS = 100
RELATED_MAX_RECORDS = 24

ALLOWED_RELATED_FAMILIES: set[str] = {
    "landing",
    "profile",
    "article",
    "series",
    "researchtopic",
    "researchstatement",
    "project",
    "publication",
    "book",
    "talk",
    "download",
    "course",
    "creativework",
}

# Canonical ASCII positive decimal ID within signed 64-bit BigAutoField range.
# Matches PRODUCT-INTERFACES-V2 §I04 R1 and apps/api/record_resolver.py.
_CANONICAL_ID_RE = re.compile(r"^[1-9][0-9]{0,18}$", re.ASCII)
MAX_CANONICAL_ID = 9223372036854775807


def _parse_canonical_pk(value) -> int:
    """Parse a canonical ASCII decimal PK string/int, or raise BlockValidationError.

    Rejects bools, floats, leading zeros, non-ASCII digits, zero/negative,
    overlong and out-of-range values before any int()/DB conversion so malformed
    input never becomes ValueError/internal error.
    """
    if isinstance(value, bool) or isinstance(value, float):
        raise BlockValidationError("must reference an existing id.")
    if isinstance(value, int):
        pk = value
        if not (1 <= pk <= MAX_CANONICAL_ID):
            raise BlockValidationError("must reference an existing id.")
        return pk
    if isinstance(value, str):
        # Exact canonical spelling: no whitespace trimming, no Unicode digits.
        if not _CANONICAL_ID_RE.fullmatch(value):
            raise BlockValidationError("must reference an existing id.")
        try:
            pk = int(value)
        except ValueError:
            raise BlockValidationError("must reference an existing id.") from None
        if pk > MAX_CANONICAL_ID:
            raise BlockValidationError("must reference an existing id.")
        return pk
    raise BlockValidationError("must reference an existing id.")


class BlockValidationError(Exception):
    """Raised by ``validate_block_settings`` for an invalid block document."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def allowed_block_types(kind: str) -> list[str]:
    """Block types accepted for a composition kind."""
    if kind == KIND_STORY:
        return list(STORY_BLOCK_TYPES)
    if kind == KIND_PAGE:
        return list(PAGE_BLOCK_TYPES)
    return list(LANDING_BLOCK_TYPES)


def _specs_for(kind: str) -> list[dict]:
    """Field specs of one composition kind (landing is the fallback)."""
    if kind == KIND_STORY:
        return STORY_BLOCK_FIELD_SPECS
    if kind == KIND_PAGE:
        return PAGE_BLOCK_FIELD_SPECS
    return LANDING_BLOCK_FIELD_SPECS


def _is_safe_link(value: str) -> bool:
    """Blank, site-relative (one leading slash) or absolute http(s) only."""
    url = value.strip()
    if not url:
        return True
    if url.startswith("/") and not url.startswith("//"):
        return True
    return url.lower().startswith(("http://", "https://"))


def _catalog(kind: str) -> tuple[dict[str, dict], dict[str, dict[str, dict]]]:
    specs = _specs_for(kind)
    spec_by_type = {spec["type"]: spec for spec in specs}
    field_by_type = {
        spec["type"]: {field["key"]: field for field in spec["fields"]} for spec in specs
    }
    return spec_by_type, field_by_type


def _check_media_pk(key: str, value, family: str | None = None) -> None:
    """Require ``value`` to be a real Media primary key.

    Canonical ASCII decimal string or int within signed 64-bit range.
    Rejects bools, floats, leading zeros, non-ASCII digits, zero/negative,
    overlong and out-of-range values with BlockValidationError (never ValueError).
    """
    try:
        pk = _parse_canonical_pk(value)
    except BlockValidationError:
        raise BlockValidationError(
            f"Setting '{key}' must reference an existing media id."
        ) from None
    media = Media.objects.filter(pk=pk).only("pk", "mime").first()
    if media is None:
        raise BlockValidationError(f"Setting '{key}' must reference an existing media id.")
    if family is not None and mime_family(media.mime) != family:
        raise BlockValidationError(f"Setting '{key}' must reference {family} media.")


def _check_download_pk(key: str, value) -> None:
    from apps.content.models import Download

    try:
        pk = _parse_canonical_pk(value)
    except BlockValidationError:
        raise BlockValidationError(
            f"Setting '{key}' must reference an existing download id."
        ) from None
    if not Download.objects.filter(pk=pk).exists():
        raise BlockValidationError(f"Setting '{key}' must reference an existing download id.")


def _validate_table_settings(settings: dict) -> None:
    caption = settings.get("caption")
    if caption is not None:
        if not isinstance(caption, str):
            raise BlockValidationError("Setting 'caption' must be a string.")
        if len(caption) > 500:
            raise BlockValidationError("Setting 'caption' must be at most 500 characters.")
    columns = settings.get("columns")
    if not isinstance(columns, list):
        raise BlockValidationError("Setting 'columns' must be a list.")
    if len(columns) > TABLE_MAX_COLUMNS:
        raise BlockValidationError(
            f"Setting 'columns' must contain at most {TABLE_MAX_COLUMNS} columns."
        )
    if len(columns) < 1:
        raise BlockValidationError("Setting 'columns' must contain at least 1 column.")
    seen_keys: set[str] = set()
    for idx, col in enumerate(columns):
        if not isinstance(col, dict):
            raise BlockValidationError(f"Setting 'columns[{idx}]' must be an object.")
        extra = sorted(k for k in col if k not in ("key", "label"))
        if extra:
            raise BlockValidationError(f"Unknown key(s) in 'columns[{idx}]': {', '.join(extra)}.")
        if "key" not in col:
            raise BlockValidationError(f"Missing required field 'key' in 'columns[{idx}]'.")
        if "label" not in col:
            raise BlockValidationError(f"Missing required field 'label' in 'columns[{idx}]'.")
        k = col["key"]
        lbl = col["label"]
        if not isinstance(k, str) or not k.strip():
            raise BlockValidationError(
                f"Column key in 'columns[{idx}]' must be a non-empty string."
            )
        if not isinstance(lbl, str) or not lbl.strip():
            raise BlockValidationError(
                f"Column label in 'columns[{idx}]' must be a non-empty string."
            )
        if k in seen_keys:
            raise BlockValidationError(f"Duplicate column key '{k}'.")
        seen_keys.add(k)

    rows = settings.get("rows")
    if not isinstance(rows, list):
        raise BlockValidationError("Setting 'rows' must be a list.")
    if len(rows) > TABLE_MAX_ROWS:
        raise BlockValidationError(f"Setting 'rows' must contain at most {TABLE_MAX_ROWS} rows.")
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BlockValidationError(f"Setting 'rows[{idx}]' must be an object.")
        for rk in row:
            if rk not in seen_keys:
                raise BlockValidationError(f"Unknown column key '{rk}' in row {idx}.")


def _validate_references_list(key: str, value) -> None:
    if not isinstance(value, list):
        raise BlockValidationError(f"Setting '{key}' must be a list.")
    if len(value) > REFERENCES_MAX_ITEMS:
        raise BlockValidationError(
            f"Setting '{key}' must contain at most {REFERENCES_MAX_ITEMS} items."
        )
    for idx, item in enumerate(value):
        if not isinstance(item, dict):
            raise BlockValidationError(f"Setting '{key}[{idx}]' must be an object.")
        extra = sorted(k for k in item if k not in ("label", "url"))
        if extra:
            raise BlockValidationError(
                f"Unknown item key(s) in '{key}[{idx}]': {', '.join(extra)}."
            )
        if "label" not in item:
            raise BlockValidationError(f"Missing required field 'label' in '{key}[{idx}]'.")
        label = item["label"]
        if not isinstance(label, str) or not label.strip():
            raise BlockValidationError(f"Item '{key}[{idx}].label' must be a non-empty string.")
        if len(label) > 500:
            raise BlockValidationError(f"Item '{key}[{idx}].label' must be at most 500 characters.")
        url = item.get("url")
        if url is not None:
            if not isinstance(url, str):
                raise BlockValidationError(f"Item '{key}[{idx}].url' must be a string.")
            url_trimmed = url.strip()
            if url_trimmed:
                lower = url_trimmed.lower()
                if (
                    lower.startswith("javascript:")
                    or lower.startswith("data:")
                    or lower.startswith("vbscript:")
                ):
                    raise BlockValidationError("Reference url has invalid scheme or protocol.")
                if ":" in lower and not (
                    lower.startswith("http://") or lower.startswith("https://")
                ):
                    raise BlockValidationError("Reference url has invalid scheme or protocol.")
                if not (
                    lower.startswith("http://")
                    or lower.startswith("https://")
                    or url_trimmed.startswith("/")
                ):
                    raise BlockValidationError("Reference url has invalid scheme or protocol.")


def _validate_related_list(key: str, value) -> None:
    if not isinstance(value, list):
        raise BlockValidationError(f"Setting '{key}' must be a list.")
    if len(value) > RELATED_MAX_RECORDS:
        raise BlockValidationError(
            f"Setting '{key}' must contain at most {RELATED_MAX_RECORDS} records."
        )
    for idx, item in enumerate(value):
        if not isinstance(item, dict):
            raise BlockValidationError(f"Setting '{key}[{idx}]' must be an object.")
        extra = sorted(k for k in item if k not in ("family", "id"))
        if extra:
            raise BlockValidationError(
                f"Unknown item key(s) in '{key}[{idx}]': {', '.join(extra)}."
            )
        if "family" not in item:
            raise BlockValidationError(f"Missing required field 'family' in '{key}[{idx}]'.")
        if "id" not in item:
            raise BlockValidationError(f"Missing required field 'id' in '{key}[{idx}]'.")
        family = item["family"]
        if family not in ALLOWED_RELATED_FAMILIES:
            raise BlockValidationError(f"Unknown family '{family}'.")
        rec_id = item["id"]
        # Bounded canonical ASCII validation aligned with signed 64-bit storage.
        if isinstance(rec_id, bool):
            raise BlockValidationError(
                f"Record id '{rec_id}' must be a canonical positive decimal string."
            )
        if isinstance(rec_id, str):
            if not _CANONICAL_ID_RE.fullmatch(rec_id):
                raise BlockValidationError(
                    f"Record id '{rec_id}' must be a canonical positive decimal string."
                )
            try:
                numeric = int(rec_id)
            except ValueError:
                raise BlockValidationError(
                    f"Record id '{rec_id}' must be a canonical positive decimal string."
                ) from None
            if numeric > MAX_CANONICAL_ID:
                raise BlockValidationError(
                    f"Record id '{rec_id}' must be a canonical positive decimal string."
                )
        elif isinstance(rec_id, int):
            if not (1 <= rec_id <= MAX_CANONICAL_ID):
                raise BlockValidationError(
                    f"Record id '{rec_id}' must be a canonical positive decimal string."
                )
        else:
            raise BlockValidationError(
                f"Record id '{rec_id}' must be a canonical positive decimal string."
            )


def _validate_item_list(key: str, value, field: dict) -> None:
    min_items = int(field.get("minItems", 1))
    max_items = int(field.get("maxItems", 12))
    item_fields: list[dict] = field.get("itemFields") or []
    if not isinstance(value, list):
        raise BlockValidationError(f"Setting '{key}' must be a list.")
    if not (min_items <= len(value) <= max_items):
        raise BlockValidationError(
            f"Setting '{key}' must contain {min_items} to {max_items} items."
        )
    allowed_item_keys = {item_field["key"] for item_field in item_fields}
    required_item_keys = [
        item_field["key"] for item_field in item_fields if item_field.get("required")
    ]
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise BlockValidationError(f"Setting '{key}[{index}]' must be an object.")
        extra = sorted(item_key for item_key in item if item_key not in allowed_item_keys)
        if extra:
            raise BlockValidationError(
                f"Unknown item key(s) in '{key}[{index}]': {', '.join(extra)}."
            )
        for item_key in required_item_keys:
            if item_key not in item:
                raise BlockValidationError(
                    f"Missing required item field '{key}[{index}].{item_key}'."
                )
        for item_field in item_fields:
            item_key = item_field["key"]
            if item_key not in item:
                continue
            item_value = item[item_key]
            item_type = item_field["type"]
            if item_type in ("text", "textarea"):
                if not isinstance(item_value, str):
                    raise BlockValidationError(
                        f"Item '{key}[{index}].{item_key}' must be a string."
                    )
                if item_field.get("required") and not item_value.strip():
                    raise BlockValidationError(
                        f"Item '{key}[{index}].{item_key}' must not be empty."
                    )
                if item_type == "textarea" and len(item_value) > ITEM_BODY_MAX_LENGTH:
                    raise BlockValidationError(
                        f"Item '{key}[{index}].{item_key}' must be at most "
                        f"{ITEM_BODY_MAX_LENGTH} characters."
                    )


def _validate_page_items(block_type: str, key: str, items: list) -> None:
    """Page-only item rules: safe links and a known hero view kind."""
    for index, item in enumerate(items):
        url = item.get("url")
        if isinstance(url, str) and not _is_safe_link(url):
            raise BlockValidationError(
                f"Item '{key}[{index}].url' must be a site-relative or http(s) URL."
            )
        if block_type == "page_hero" and key == "views" and item.get("kind") not in PAGE_VIEW_KINDS:
            raise BlockValidationError(
                f"Item '{key}[{index}].kind' must be one of: {', '.join(PAGE_VIEW_KINDS)}."
            )


def _validate_lesson_text(settings: dict) -> None:
    from apps.composition.lmd import validate_lmd

    value = settings.get("lmd")
    if not isinstance(value, str):
        raise BlockValidationError("Setting 'lmd' must be a string.")

    def media_exists(pk: int) -> bool:
        return Media.objects.filter(pk=pk).exists()

    issues = validate_lmd(value, media_exists=media_exists)
    if issues:
        shown = "; ".join(str(issue) for issue in issues[:5])
        more = f" (+{len(issues) - 5} more)" if len(issues) > 5 else ""
        raise BlockValidationError(f"Lesson text is invalid: {shown}{more}")


def validate_block_settings(block_type: str, settings, kind: str = KIND_LANDING) -> None:
    """Fail-closed validation of a block's ``settings`` dict (raises on error)."""
    if kind not in VALID_KINDS:
        raise BlockValidationError(f"Unknown composition kind '{kind}'.")
    spec_by_type, field_by_type = _catalog(kind)
    spec = spec_by_type.get(block_type)
    if spec is None:
        raise BlockValidationError(f"Unknown block type '{block_type}'.")
    if not isinstance(settings, dict):
        raise BlockValidationError("settings must be an object.")

    allowed_keys = set(field_by_type[block_type])
    extra = sorted(key for key in settings if key not in allowed_keys)
    if extra:
        raise BlockValidationError(f"Unknown setting key(s): {', '.join(extra)}.")

    for key in spec["required"]:
        if key not in settings:
            raise BlockValidationError(f"Missing required setting '{key}'.")

    if block_type == "table":
        _validate_table_settings(settings)

    if block_type == "lesson_text":
        _validate_lesson_text(settings)

    media_fam = spec.get("mediaFamily")
    for key, value in settings.items():
        field = field_by_type[block_type][key]
        ftype = field["type"]
        if ftype in ("text", "textarea"):
            if not isinstance(value, str):
                raise BlockValidationError(f"Setting '{key}' must be a string.")
            if key in spec["required"] and not value.strip():
                raise BlockValidationError(f"Setting '{key}' must not be empty.")
            if block_type == "math" and key == "html" and len(value) > MATH_HTML_MAX_LENGTH:
                raise BlockValidationError(
                    f"Setting '{key}' must be at most {MATH_HTML_MAX_LENGTH} characters."
                )
            if block_type == "code" and key == "code" and len(value) > CODE_MAX_LENGTH:
                raise BlockValidationError(
                    f"Setting '{key}' must be at most {CODE_MAX_LENGTH} characters."
                )
            if block_type == "code" and key == "language" and len(value) > 50:
                raise BlockValidationError(f"Setting '{key}' must be at most 50 characters.")
            if key == "caption" and len(value) > 500:
                raise BlockValidationError(f"Setting '{key}' must be at most 500 characters.")
            if key == "label" and len(value) > 200:
                raise BlockValidationError(f"Setting '{key}' must be at most 200 characters.")
            if kind == KIND_PAGE and key.endswith("Url") and not _is_safe_link(value):
                raise BlockValidationError(
                    f"Setting '{key}' must be a site-relative or http(s) URL."
                )
        elif ftype == "number":
            if isinstance(value, bool) or not isinstance(value, int):
                raise BlockValidationError(f"Setting '{key}' must be a number.")
        elif ftype == "select":
            if value not in field["options"]:
                raise BlockValidationError(
                    f"Setting '{key}' must be one of: {', '.join(field['options'])}."
                )
        elif ftype == "media":
            if value is not None:
                _check_media_pk(key, value, family=media_fam)
        elif ftype == "download":
            _check_download_pk(key, value)
        elif ftype == "mediaList":
            max_media = SLIDER_MAX_MEDIA if block_type == "slider" else GALLERY_MAX_MEDIA
            if not isinstance(value, list) or not (1 <= len(value) <= max_media):
                raise BlockValidationError(
                    f"Setting '{key}' must be a list of 1 to {max_media} media ids."
                )
            for pk in value:
                _check_media_pk(key, pk, family=media_fam)
        elif ftype == "itemList":
            _validate_item_list(key, value, field)
            if kind == KIND_PAGE:
                _validate_page_items(block_type, key, value)
        elif ftype == "referenceList":
            _validate_references_list(key, value)
        elif ftype == "relatedList":
            _validate_related_list(key, value)
        elif ftype in ("columnList", "rowList"):
            pass

    if block_type == "divider" and settings:
        raise BlockValidationError("divider block must have empty settings.")


def composition_schema(kind: str = KIND_LANDING) -> dict:
    """Schema metadata sent to the admin SPA (Persian labels)."""
    if kind not in VALID_KINDS:
        kind = KIND_LANDING
    specs = _specs_for(kind)
    return {
        "kind": kind,
        "blockTypes": [
            {
                "type": spec["type"],
                "labelFa": BLOCK_TYPE_LABELS_FA[spec["type"]],
                "required": list(spec["required"]),
                "fields": [dict(field) for field in spec["fields"]],
            }
            for spec in specs
        ],
        "sectionLayouts": [
            {
                "value": value,
                "label": SECTION_LAYOUT_LABELS_FA[value],
                "ratios": list(ratios),
            }
            for value, ratios in SECTION_LAYOUT_RATIOS.items()
        ],
    }
