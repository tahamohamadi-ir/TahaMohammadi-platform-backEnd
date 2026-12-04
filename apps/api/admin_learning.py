"""Admin learning router — course chapters and glossary (Learning plan B-L01/A-L01).

Endpoints (mounted at ``/api/v1/admin/learning``):
- GET    /courses/{course_id}/chapters           -> ordered chapters with lesson counts
- POST   /courses/{course_id}/chapters           -> create a chapter
- POST   /courses/{course_id}/chapters/reorder   -> set the chapter order
- PATCH  /chapters/{chapter_id}                   -> edit a chapter
- DELETE /chapters/{chapter_id}                   -> delete an empty chapter
- GET    /courses/{course_id}/glossary           -> glossary terms
- POST   /courses/{course_id}/glossary           -> create a term
- PATCH  /glossary/{term_id}                      -> edit a term
- DELETE /glossary/{term_id}                      -> delete a term
- POST   /courses/{course_id}/import/preview     -> check an LMD bundle v2 (no writes)
- POST   /courses/{course_id}/import/commit      -> write a clean bundle as drafts
- GET    /game/{locale}                         -> XP rules, level names, celebrations
- PUT    /game/{locale}                         -> edit them
- GET    /game/{locale}/badges                  -> badges of a locale
- POST   /game/{locale}/badges                  -> create a badge
- PATCH  /badges/{badge_id}                     -> edit a badge
- DELETE /badges/{badge_id}                     -> delete a badge
- POST   /parity                                -> compare fa and en lesson text (no writes)
- GET    /courses/{course_id}/translation        -> the other-language course, or candidates
- POST   /courses/{course_id}/link-translation   -> link an existing other-language course
- POST   /courses/{course_id}/sibling            -> create the other-language course draft
- GET    /lessons/{lesson_id}/translation        -> the other-language lesson, or candidates
- POST   /lessons/{lesson_id}/link-translation   -> link an existing other-language lesson
- POST   /lessons/{lesson_id}/sibling            -> create the other-language lesson draft

Import contract: ``Docs/03-contracts/LMD-BUNDLE-V2.md``. Commit answers 422 with
the check result when the bundle has errors or blocked (published) lessons, and
409 when it has lint warnings and ``acceptWarnings`` is false.
"""

from __future__ import annotations

import re

from django.db import IntegrityError, transaction
from ninja import Field, Router, Schema

from apps.api.admin_common import NOT_FOUND, AdminError, _check_csrf, _require_admin_otp
from apps.composition.lmd import validate_lmd
from apps.content.learning_import import commit_import, plan_import
from apps.content.models import Chapter, Course, GlossaryTerm, Lesson

learning_router = Router(tags=["learning"])

_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class ChapterAdminOut(Schema):
    id: int
    courseId: int
    slug: str
    title: str
    summary: str
    sourceRef: str
    position: int
    lessonCount: int


class ChapterIn(Schema):
    slug: str
    title: str
    summary: str = ""
    sourceRef: str = ""
    position: int | None = None


class ChapterPatchIn(Schema):
    slug: str | None = None
    title: str | None = None
    summary: str | None = None
    sourceRef: str | None = None


class ReorderIn(Schema):
    ids: list[int] = Field(default_factory=list)


class TermOut(Schema):
    id: int
    courseId: int
    slug: str
    term: str
    termAlt: str
    definition: str


class TermIn(Schema):
    slug: str
    term: str
    termAlt: str = ""
    definition: str = ""


class TermPatchIn(Schema):
    slug: str | None = None
    term: str | None = None
    termAlt: str | None = None
    definition: str | None = None


def _course(course_id: int) -> Course:
    course = Course.objects.filter(pk=course_id).first()
    if course is None:
        raise AdminError(404, NOT_FOUND, f"Course {course_id} not found")
    return course


def _check_slug(slug: str) -> str:
    value = (slug or "").strip()
    if not _SLUG.match(value) or len(value) > 120:
        raise AdminError(
            400,
            "VALIDATION",
            "slug must be lowercase latin words joined by '-'.",
            fields={"fields": ["slug"]},
        )
    return value


def _check_title(value: str, key: str = "title", limit: int = 300) -> str:
    text = (value or "").strip()
    if not text or len(text) > limit:
        raise AdminError(
            400, "VALIDATION", f"{key} must be 1 to {limit} characters.", fields={"fields": [key]}
        )
    return text


def _check_lmd(value: str, key: str) -> str:
    issues = validate_lmd(value or "")
    if issues:
        raise AdminError(
            400, "VALIDATION", "; ".join(str(i) for i in issues[:5]), fields={"fields": [key]}
        )
    return value or ""


def _chapter_out(ch: Chapter) -> ChapterAdminOut:
    return ChapterAdminOut(
        id=ch.pk,
        courseId=ch.course_id,
        slug=ch.slug,
        title=ch.title,
        summary=ch.summary,
        sourceRef=ch.source_ref,
        position=ch.position,
        lessonCount=ch.lessons.count(),
    )


def _term_out(t: GlossaryTerm) -> TermOut:
    return TermOut(
        id=t.pk,
        courseId=t.course_id,
        slug=t.slug,
        term=t.term,
        termAlt=t.term_alt,
        definition=t.definition,
    )


@learning_router.get("/courses/{course_id}/chapters", response=list[ChapterAdminOut])
def list_chapters(request, course_id: int):
    _require_admin_otp(request)
    course = _course(course_id)
    return [_chapter_out(ch) for ch in course.chapters.order_by("position", "slug")]


@learning_router.post("/courses/{course_id}/chapters", response={201: ChapterAdminOut})
def create_chapter(request, course_id: int, body: ChapterIn):
    _require_admin_otp(request)
    _check_csrf(request)
    course = _course(course_id)
    position = body.position
    if position is None:
        last = course.chapters.order_by("-position").first()
        position = (last.position + 1) if last else 0
    try:
        with transaction.atomic():
            ch = Chapter.objects.create(
                course=course,
                slug=_check_slug(body.slug),
                title=_check_title(body.title),
                summary=_check_lmd(body.summary, "summary"),
                source_ref=(body.sourceRef or "").strip()[:200],
                position=max(0, position),
            )
    except IntegrityError:
        raise AdminError(
            409, "DUPLICATE", "A chapter with this slug exists in the course."
        ) from None
    return 201, _chapter_out(ch)


@learning_router.post("/courses/{course_id}/chapters/reorder", response=list[ChapterAdminOut])
def reorder_chapters(request, course_id: int, body: ReorderIn):
    _require_admin_otp(request)
    _check_csrf(request)
    course = _course(course_id)
    chapters = {ch.pk: ch for ch in course.chapters.all()}
    if sorted(body.ids) != sorted(chapters):
        raise AdminError(400, "VALIDATION", "ids must list every chapter of the course once.")
    with transaction.atomic():
        for index, pk in enumerate(body.ids):
            ch = chapters[pk]
            if ch.position != index:
                ch.position = index
                ch.save(update_fields=["position"])
    return [_chapter_out(ch) for ch in course.chapters.order_by("position", "slug")]


def _chapter(chapter_id: int) -> Chapter:
    ch = Chapter.objects.filter(pk=chapter_id).first()
    if ch is None:
        raise AdminError(404, NOT_FOUND, f"Chapter {chapter_id} not found")
    return ch


@learning_router.patch("/chapters/{chapter_id}", response=ChapterAdminOut)
def update_chapter(request, chapter_id: int, body: ChapterPatchIn):
    _require_admin_otp(request)
    _check_csrf(request)
    ch = _chapter(chapter_id)
    if body.slug is not None:
        ch.slug = _check_slug(body.slug)
    if body.title is not None:
        ch.title = _check_title(body.title)
    if body.summary is not None:
        ch.summary = _check_lmd(body.summary, "summary")
    if body.sourceRef is not None:
        ch.source_ref = body.sourceRef.strip()[:200]
    try:
        with transaction.atomic():
            ch.save()
    except IntegrityError:
        raise AdminError(
            409, "DUPLICATE", "A chapter with this slug exists in the course."
        ) from None
    return _chapter_out(ch)


@learning_router.delete("/chapters/{chapter_id}", response={204: None})
def delete_chapter(request, chapter_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    ch = _chapter(chapter_id)
    if ch.lessons.exists():
        raise AdminError(409, "IN_USE", "Move or delete the chapter's lessons first.")
    ch.delete()
    return 204, None


@learning_router.get("/courses/{course_id}/glossary", response=list[TermOut])
def list_terms(request, course_id: int):
    _require_admin_otp(request)
    course = _course(course_id)
    return [_term_out(t) for t in course.glossary.order_by("term")]


@learning_router.post("/courses/{course_id}/glossary", response={201: TermOut})
def create_term(request, course_id: int, body: TermIn):
    _require_admin_otp(request)
    _check_csrf(request)
    course = _course(course_id)
    try:
        with transaction.atomic():
            t = GlossaryTerm.objects.create(
                course=course,
                slug=_check_slug(body.slug),
                term=_check_title(body.term, "term", 200),
                term_alt=(body.termAlt or "").strip()[:200],
                definition=_check_lmd(body.definition, "definition"),
            )
    except IntegrityError:
        raise AdminError(409, "DUPLICATE", "A term with this slug exists in the course.") from None
    return 201, _term_out(t)


def _term(term_id: int) -> GlossaryTerm:
    t = GlossaryTerm.objects.filter(pk=term_id).first()
    if t is None:
        raise AdminError(404, NOT_FOUND, f"Term {term_id} not found")
    return t


@learning_router.patch("/glossary/{term_id}", response=TermOut)
def update_term(request, term_id: int, body: TermPatchIn):
    _require_admin_otp(request)
    _check_csrf(request)
    t = _term(term_id)
    if body.slug is not None:
        t.slug = _check_slug(body.slug)
    if body.term is not None:
        t.term = _check_title(body.term, "term", 200)
    if body.termAlt is not None:
        t.term_alt = body.termAlt.strip()[:200]
    if body.definition is not None:
        t.definition = _check_lmd(body.definition, "definition")
    try:
        with transaction.atomic():
            t.save()
    except IntegrityError:
        raise AdminError(409, "DUPLICATE", "A term with this slug exists in the course.") from None
    return _term_out(t)


@learning_router.delete("/glossary/{term_id}", response={204: None})
def delete_term(request, term_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    _term(term_id).delete()
    return 204, None


IMPORT_MAX_CHARS = 1_000_000


class ImportIn(Schema):
    text: str
    acceptWarnings: bool = False


class ImportReportOut(Schema):
    ok: bool
    chapters: list[dict]
    lessons: list[dict]
    errors: list[dict]
    glossary: list[str] = []
    committed: dict | None = None


def _import_plan(course_id: int, body: ImportIn):
    course = _course(course_id)
    if len(body.text or "") > IMPORT_MAX_CHARS:
        raise AdminError(
            400,
            "VALIDATION",
            f"text is longer than {IMPORT_MAX_CHARS} characters.",
            fields={"fields": ["text"]},
        )
    return course, plan_import(course, body.text or "")


@learning_router.post("/courses/{course_id}/import/preview", response={200: ImportReportOut})
def import_preview(request, course_id: int, body: ImportIn):
    _require_admin_otp(request)
    _check_csrf(request)
    _, plan = _import_plan(course_id, body)
    return 200, plan.report()


@learning_router.post(
    "/courses/{course_id}/import/commit",
    response={200: ImportReportOut, 409: ImportReportOut, 422: ImportReportOut},
)
def import_commit(request, course_id: int, body: ImportIn):
    _require_admin_otp(request)
    _check_csrf(request)
    course, plan = _import_plan(course_id, body)
    report = plan.report()
    if not report["ok"] or plan.blocked:
        report["ok"] = False
        return 422, report
    if plan.has_warnings and not body.acceptWarnings:
        return 409, report
    report["committed"] = commit_import(course, plan)
    return 200, report


# ------------------------------------------------------- review and paired publish

REVIEW_KEYS = ("solutions", "answers", "translation")


class ReviewChecksIn(Schema):
    solutions: bool | None = None
    answers: bool | None = None
    translation: bool | None = None


class PairMemberOut(Schema):
    id: int
    locale: str
    status: str
    publishedAt: str | None
    reviewChecks: dict


class PublishPairIn(Schema):
    confirmSingle: bool = False


class PublishPairOut(Schema):
    lessons: list[PairMemberOut]


def _lesson_row(lesson_id: int) -> Lesson:
    row = Lesson.objects.filter(pk=lesson_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, f"Lesson {lesson_id} not found")
    return row


def _checks(row: Lesson) -> dict:
    data = row.review_checks if isinstance(row.review_checks, dict) else {}
    return {key: bool(data.get(key)) for key in REVIEW_KEYS}


def _member(row: Lesson) -> PairMemberOut:
    return PairMemberOut(
        id=row.pk,
        locale=row.locale,
        status=row.status,
        publishedAt=row.published_at.isoformat() if row.published_at else None,
        reviewChecks=_checks(row),
    )


def _twin(row: Lesson) -> Lesson | None:
    if not row.translation_key:
        return None
    return (
        Lesson.objects.filter(translation_key=row.translation_key)
        .exclude(pk=row.pk)
        .exclude(locale=row.locale)
        .first()
    )


@learning_router.patch("/lessons/{lesson_id}/review-checks", response=PairMemberOut)
def update_review_checks(request, lesson_id: int, body: ReviewChecksIn):
    _require_admin_otp(request)
    _check_csrf(request)
    row = _lesson_row(lesson_id)
    checks = _checks(row)
    for key in REVIEW_KEYS:
        value = getattr(body, key)
        if value is not None:
            checks[key] = value
    row.review_checks = checks
    row.save(update_fields=["review_checks", "updated_at"])
    return _member(row)


def _story_issues(row: Lesson) -> list[str]:
    from apps.content.learning_import import _lesson_body

    body = _lesson_body(row)
    if body is None:
        return ["no lesson text"]
    return [str(i) for i in validate_lmd(body)]


@learning_router.post("/lessons/{lesson_id}/publish-pair", response=PublishPairOut)
def publish_pair(request, lesson_id: int, body: PublishPairIn):
    """Publish a lesson and its other-language twin together (Learning v2 B1-05)."""
    from apps.api.admin_common import _client_ip
    from apps.api.admin_content import _enforce_publication_gate, _lifecycle_admin_error
    from apps.content.learning_import import publish_lesson
    from apps.content.services.lifecycle import LifecycleError

    _require_admin_otp(request)
    _check_csrf(request)
    row = _lesson_row(lesson_id)
    twin = _twin(row)
    problem = ""
    if twin is None:
        problem = "This lesson has no other-language version."
    elif twin.status != "published" and _story_issues(twin):
        problem = f"The {twin.locale} version is not valid: {_story_issues(twin)[0]}"
    if problem and not body.confirmSingle:
        raise AdminError(409, "PAIR_INCOMPLETE", problem)
    if problem:
        twin = None
    with transaction.atomic():
        rows = [Lesson.objects.select_for_update().get(pk=row.pk)]
        if twin is not None:
            rows.append(Lesson.objects.select_for_update().get(pk=twin.pk))
        for item in rows:
            if item.status == "published":
                continue
            _enforce_publication_gate(item, Lesson)
            try:
                publish_lesson(item, user=request.user, ip=_client_ip(request))
            except LifecycleError as exc:
                raise _lifecycle_admin_error(exc) from None
    return PublishPairOut(lessons=[_member(item) for item in rows])


class BuildRunOut(Schema):
    status: str | None = None
    conclusion: str | None = None
    createdAt: str | None = None
    htmlUrl: str | None = None
    event: str | None = None


class BuildStatusOut(Schema):
    configured: bool
    error: bool = False
    runs: list[BuildRunOut] = Field(default_factory=list)


@learning_router.get("/build-status", response=BuildStatusOut)
def build_status(request):
    """Latest public-site production builds (Learning v2 B1-07)."""
    from apps.rebuild.github_dispatch import recent_site_builds

    _require_admin_otp(request)
    return recent_site_builds()


# ------------------------------------------------ lesson learning state (A1-02, A1-03)


class TwinOut(Schema):
    id: int
    locale: str
    status: str


class CourseLessonOut(Schema):
    slug: str
    title: str


class LessonLearningOut(Schema):
    id: int
    locale: str
    status: str
    reviewChecks: dict
    concepts: list[str]
    requires: list[str]
    twin: TwinOut | None = None
    courseLessons: list[CourseLessonOut]
    # Where the lesson text is maintained (courses repo sync); empty = here.
    contentRepo: str = ""


class LessonLearningIn(Schema):
    concepts: list[str] | None = None
    requires: list[str] | None = None


def _learning_out(row: Lesson) -> LessonLearningOut:
    twin = _twin(row)
    return LessonLearningOut(
        id=row.pk,
        locale=row.locale,
        status=row.status,
        reviewChecks=_checks(row),
        concepts=[str(c) for c in (row.concepts or [])],
        requires=sorted(row.requires.values_list("slug", flat=True)),
        twin=TwinOut(id=twin.pk, locale=twin.locale, status=twin.status) if twin else None,
        contentRepo=row.course.content_repo if row.course_id else "",
        courseLessons=[
            CourseLessonOut(slug=r.slug, title=r.title)
            for r in Lesson.objects.filter(course_id=row.course_id, locale=row.locale)
            .exclude(pk=row.pk)
            .order_by("chapter__position", "position", "slug")
        ],
    )


@learning_router.get("/lessons/{lesson_id}/learning", response=LessonLearningOut)
def get_lesson_learning(request, lesson_id: int):
    _require_admin_otp(request)
    return _learning_out(_lesson_row(lesson_id))


@learning_router.put("/lessons/{lesson_id}/learning", response=LessonLearningOut)
def put_lesson_learning(request, lesson_id: int, body: LessonLearningIn):
    """Set a lesson's concepts and prerequisites (same course and locale)."""
    _require_admin_otp(request)
    _check_csrf(request)
    row = _lesson_row(lesson_id)
    if body.concepts is not None:
        concepts = [c.strip() for c in body.concepts if c.strip()]
        if any(not _SLUG.match(c) or len(c) > 120 for c in concepts) or len(concepts) > 50:
            raise AdminError(
                400, "VALIDATION", "concepts must be slugs.", fields={"fields": ["concepts"]}
            )
        row.concepts = list(dict.fromkeys(concepts))
        row.save(update_fields=["concepts", "updated_at"])
    if body.requires is not None:
        wanted = set(body.requires) - {row.slug}
        found = Lesson.objects.filter(course_id=row.course_id, locale=row.locale, slug__in=wanted)
        if found.count() != len(wanted):
            raise AdminError(
                400,
                "VALIDATION",
                "requires must list lessons of the same course.",
                fields={"fields": ["requires"]},
            )
        row.requires.set(found)
    return _learning_out(row)


# --- Learning game (Learning v2 B4-01 / A4-01) ------------------------------


class GameSettingsOut(Schema):
    locale: str
    xpRules: dict[str, int]
    levelNames: list[str]
    levelStep: int
    celebrations: dict[str, str]


class GameSettingsIn(Schema):
    xpRules: dict[str, int] | None = None
    levelNames: list[str] | None = None
    levelStep: int | None = None
    celebrations: dict[str, str] | None = None


class BadgeOut(Schema):
    id: int
    locale: str
    slug: str
    title: str
    description: str
    icon: str
    rule: dict
    position: int
    enabled: bool


class BadgeIn(Schema):
    slug: str
    title: str
    description: str = ""
    icon: str = "star"
    rule: dict = Field(default_factory=dict)
    position: int | None = None
    enabled: bool = True


class BadgePatchIn(Schema):
    slug: str | None = None
    title: str | None = None
    description: str | None = None
    icon: str | None = None
    rule: dict | None = None
    position: int | None = None
    enabled: bool | None = None


def _game_locale(locale: str) -> str:
    if locale not in ("fa", "en"):
        raise AdminError(404, NOT_FOUND, f"Unknown locale '{locale}'")
    return locale


def _game_settings(locale: str):
    from apps.content import game_defaults as d
    from apps.content.models import LearningGameSettings

    row, _ = LearningGameSettings.objects.get_or_create(
        locale=locale,
        defaults={
            "xp_rules": dict(d.XP_RULES),
            "level_names": list(d.LEVEL_NAMES[locale]),
            "level_step": d.LEVEL_STEP,
            "celebrations": dict(d.CELEBRATIONS[locale]),
        },
    )
    return row


def _settings_out(row) -> dict:
    from apps.content import game_defaults as d

    rules = {**d.XP_RULES, **(row.xp_rules or {})}
    return {
        "locale": row.locale,
        "xpRules": {k: int(rules.get(k, 0)) for k in d.XP_KEYS},
        "levelNames": list(row.level_names or []),
        "levelStep": row.level_step,
        "celebrations": {**d.CELEBRATIONS[row.locale], **(row.celebrations or {})},
    }


def _badge_out(b) -> dict:
    return {
        "id": b.pk,
        "locale": b.locale,
        "slug": b.slug,
        "title": b.title,
        "description": b.description,
        "icon": b.icon,
        "rule": b.rule,
        "position": b.position,
        "enabled": b.enabled,
    }


def _check_icon(icon: str) -> str:
    from apps.content.game_defaults import BADGE_ICONS

    if icon not in BADGE_ICONS:
        raise AdminError(400, "VALIDATION", f"icon must be one of {list(BADGE_ICONS)}")
    return icon


def _check_badge_rule(rule) -> dict:
    from apps.content.game_defaults import check_rule

    error = check_rule(rule)
    if error:
        raise AdminError(400, "VALIDATION", error)
    return dict(rule)


@learning_router.get("/game/{locale}", response=GameSettingsOut)
def get_game_settings(request, locale: str):
    _require_admin_otp(request)
    return _settings_out(_game_settings(_game_locale(locale)))


@learning_router.put("/game/{locale}", response=GameSettingsOut)
def update_game_settings(request, locale: str, body: GameSettingsIn):
    from apps.content import game_defaults as d

    _require_admin_otp(request)
    _check_csrf(request)
    row = _game_settings(_game_locale(locale))
    if body.xpRules is not None:
        unknown = sorted(set(body.xpRules) - set(d.XP_KEYS))
        if unknown:
            raise AdminError(400, "VALIDATION", f"unknown XP rules: {unknown}")
        if any(v < 0 or v > 1000 for v in body.xpRules.values()):
            raise AdminError(400, "VALIDATION", "XP values must be between 0 and 1000")
        row.xp_rules = {**d.XP_RULES, **(row.xp_rules or {}), **body.xpRules}
    if body.levelNames is not None:
        names = [n.strip()[:60] for n in body.levelNames if n and n.strip()]
        if not names or len(names) > 50:
            raise AdminError(400, "VALIDATION", "give 1-50 level names")
        row.level_names = names
    if body.levelStep is not None:
        if not 10 <= body.levelStep <= 100000:
            raise AdminError(400, "VALIDATION", "levelStep must be between 10 and 100000")
        row.level_step = body.levelStep
    if body.celebrations is not None:
        unknown = sorted(set(body.celebrations) - set(d.CELEBRATION_KEYS))
        if unknown:
            raise AdminError(400, "VALIDATION", f"unknown celebration keys: {unknown}")
        row.celebrations = {
            **(row.celebrations or {}),
            **{k: v.strip()[:200] for k, v in body.celebrations.items()},
        }
    row.save()
    return _settings_out(row)


@learning_router.get("/game/{locale}/badges", response=list[BadgeOut])
def list_badges(request, locale: str):
    from apps.content.models import LearningBadge

    _require_admin_otp(request)
    return [_badge_out(b) for b in LearningBadge.objects.filter(locale=_game_locale(locale))]


@learning_router.post("/game/{locale}/badges", response={201: BadgeOut})
def create_badge(request, locale: str, body: BadgeIn):
    from apps.content.models import LearningBadge

    _require_admin_otp(request)
    _check_csrf(request)
    locale = _game_locale(locale)
    position = body.position
    if position is None:
        last = LearningBadge.objects.filter(locale=locale).order_by("-position").first()
        position = (last.position + 1) if last else 0
    try:
        with transaction.atomic():
            b = LearningBadge.objects.create(
                locale=locale,
                slug=_check_slug(body.slug),
                title=_check_title(body.title, "title", 120),
                description=(body.description or "").strip()[:300],
                icon=_check_icon(body.icon),
                rule=_check_badge_rule(body.rule),
                position=max(0, position),
                enabled=body.enabled,
            )
    except IntegrityError:
        raise AdminError(409, "DUPLICATE", "A badge with this slug exists.") from None
    return 201, _badge_out(b)


def _badge(badge_id: int):
    from apps.content.models import LearningBadge

    b = LearningBadge.objects.filter(pk=badge_id).first()
    if b is None:
        raise AdminError(404, NOT_FOUND, f"Badge {badge_id} not found")
    return b


@learning_router.patch("/badges/{badge_id}", response=BadgeOut)
def update_badge(request, badge_id: int, body: BadgePatchIn):
    _require_admin_otp(request)
    _check_csrf(request)
    b = _badge(badge_id)
    if body.slug is not None:
        b.slug = _check_slug(body.slug)
    if body.title is not None:
        b.title = _check_title(body.title, "title", 120)
    if body.description is not None:
        b.description = body.description.strip()[:300]
    if body.icon is not None:
        b.icon = _check_icon(body.icon)
    if body.rule is not None:
        b.rule = _check_badge_rule(body.rule)
    if body.position is not None:
        b.position = max(0, body.position)
    if body.enabled is not None:
        b.enabled = body.enabled
    try:
        with transaction.atomic():
            b.save()
    except IntegrityError:
        raise AdminError(409, "DUPLICATE", "A badge with this slug exists.") from None
    return _badge_out(b)


@learning_router.delete("/badges/{badge_id}", response={204: None})
def delete_badge(request, badge_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    _badge(badge_id).delete()
    return 204, None


# --- Language versions and parity (Learning v2 phase 2, B2-02/B2-03) --------


class ParityIn(Schema):
    fa: str = ""
    en: str = ""


class ParityIssueOut(Schema):
    code: str
    message: str
    locale: str | None = None
    line: int | None = None


class ParityOut(Schema):
    ok: bool
    issues: list[ParityIssueOut]


@learning_router.post("/parity", response=ParityOut)
def check_lesson_parity(request, body: ParityIn):
    """Compare the fa and en text of one lesson without saving anything.

    Reports each side's LMD errors, then whether both sides have the same
    steps, boxes and quizzes/widgets in the same order (the bundle rules).
    """
    from apps.composition.lmd_bundle import check_parity

    _require_admin_otp(request)
    _check_csrf(request)
    if len(body.fa) > 200_000 or len(body.en) > 200_000:
        raise AdminError(400, "VALIDATION", "Text is too long.")
    issues: list[ParityIssueOut] = []
    for locale, text in (("fa", body.fa), ("en", body.en)):
        for i in validate_lmd(text)[:20]:
            issues.append(
                ParityIssueOut(
                    code=i.code, message=i.message, locale=locale, line=getattr(i, "line", None)
                )
            )
    if body.fa.strip() and body.en.strip():
        for i in check_parity(body.fa, body.en):
            issues.append(
                ParityIssueOut(code=i.code, message=i.message, locale=i.locale, line=i.line)
            )
    return ParityOut(ok=not issues, issues=issues)


class VersionOut(Schema):
    id: int
    locale: str
    slug: str
    title: str
    status: str


class TranslationOut(Schema):
    """The other-language version of a course or lesson, and what it could link to."""

    id: int
    locale: str
    twin: VersionOut | None
    candidates: list[VersionOut]


class LinkIn(Schema):
    targetId: int


def _version(row) -> VersionOut:
    return VersionOut(
        id=row.pk, locale=row.locale, slug=row.slug, title=row.title, status=row.status
    )


def _other(locale: str) -> str:
    return "en" if locale == "fa" else "fa"


def _course_twin(course: Course) -> Course | None:
    from apps.content.learning_import import course_pair

    return course_pair(course).get(_other(course.locale))


@learning_router.get("/courses/{course_id}/translation", response=TranslationOut)
def course_translation(request, course_id: int):
    _require_admin_otp(request)
    course = _course(course_id)
    twin = _course_twin(course)
    candidates = []
    if twin is None:
        candidates = [
            _version(c)
            for c in Course.objects.filter(locale=_other(course.locale)).order_by("slug")[:200]
            if _course_twin(c) is None
        ]
    return TranslationOut(
        id=course.pk,
        locale=course.locale,
        twin=_version(twin) if twin else None,
        candidates=candidates,
    )


@learning_router.post("/courses/{course_id}/link-translation", response=TranslationOut)
def link_course_translation(request, course_id: int, body: LinkIn):
    """Mark an existing other-language course as this course's translation."""
    from uuid import uuid4

    _require_admin_otp(request)
    _check_csrf(request)
    course = _course(course_id)
    target = _course(body.targetId)
    if target.locale != _other(course.locale):
        raise AdminError(400, "VALIDATION", "Pick a course in the other language.")
    if _course_twin(course) is not None or _course_twin(target) is not None:
        raise AdminError(409, "DUPLICATE", "One of the courses already has a translation.")
    key = course.translation_key or target.translation_key or uuid4()
    for row in (course, target):
        row.translation_key = key
        row.save(update_fields=["translation_key"])
    return course_translation(request, course_id)


@learning_router.post("/courses/{course_id}/sibling", response={201: VersionOut})
def create_course_sibling(request, course_id: int):
    """Create the other-language course as an empty draft (same slug)."""
    from apps.content.learning_import import _sibling

    _require_admin_otp(request)
    _check_csrf(request)
    course = _course(course_id)
    locale = _other(course.locale)
    if _course_twin(course) is not None:
        raise AdminError(409, "DUPLICATE", "This course already has a translation.")
    if Course.objects.filter(locale=locale, slug=course.slug).exists():
        raise AdminError(
            409, "DUPLICATE", f"A {locale} course already uses the slug {course.slug}; link it."
        )
    with transaction.atomic():
        created = _sibling(course, locale)
    return 201, _version(created)


@learning_router.get("/lessons/{lesson_id}/translation", response=TranslationOut)
def lesson_translation(request, lesson_id: int):
    _require_admin_otp(request)
    row = _lesson_row(lesson_id)
    twin = _twin(row)
    candidates = []
    other_course = _course_twin(row.course)
    if twin is None and other_course is not None:
        candidates = [
            _version(c)
            for c in other_course.lessons.filter(locale=other_course.locale).order_by(
                "position", "slug"
            )[:300]
            if _twin(c) is None
        ]
    return TranslationOut(
        id=row.pk,
        locale=row.locale,
        twin=_version(twin) if twin else None,
        candidates=candidates,
    )


@learning_router.post("/lessons/{lesson_id}/link-translation", response=TranslationOut)
def link_lesson_translation(request, lesson_id: int, body: LinkIn):
    """Mark an existing lesson of the translated course as this lesson's translation."""
    from uuid import uuid4

    _require_admin_otp(request)
    _check_csrf(request)
    row = _lesson_row(lesson_id)
    target = _lesson_row(body.targetId)
    other_course = _course_twin(row.course)
    if other_course is None or target.course_id != other_course.pk:
        raise AdminError(
            400, "VALIDATION", "Pick a lesson of this course's other-language version."
        )
    if target.locale == row.locale:
        raise AdminError(400, "VALIDATION", "Pick a lesson in the other language.")
    if _twin(row) is not None or _twin(target) is not None:
        raise AdminError(409, "DUPLICATE", "One of the lessons already has a translation.")
    key = row.translation_key or target.translation_key or uuid4()
    for item in (row, target):
        item.translation_key = key
        item.save(update_fields=["translation_key", "updated_at"])
    return lesson_translation(request, lesson_id)


@learning_router.post("/lessons/{lesson_id}/sibling", response={201: VersionOut})
def create_lesson_sibling(request, lesson_id: int):
    """Create the other-language lesson as a draft that starts from this text.

    The new lesson goes into the translated course (created as a draft when
    missing) and the chapter with the same slug (created when missing), so
    the author only has to translate the words.
    """
    from uuid import NAMESPACE_URL, uuid5

    from apps.content.learning_import import _lesson_body, _sibling, _story, _write_story

    _require_admin_otp(request)
    _check_csrf(request)
    row = _lesson_row(lesson_id)
    if _twin(row) is not None:
        raise AdminError(409, "DUPLICATE", "This lesson already has a translation.")
    locale = _other(row.locale)
    with transaction.atomic():
        course = _course_twin(row.course)
        if course is None:
            if Course.objects.filter(locale=locale, slug=row.course.slug).exists():
                raise AdminError(
                    409,
                    "DUPLICATE",
                    f"A {locale} course with this slug exists; link the courses first.",
                )
            course = _sibling(row.course, locale)
        if course.lessons.filter(locale=locale, slug=row.slug).exists():
            raise AdminError(
                409, "DUPLICATE", f"The {locale} course already has a lesson {row.slug}; link it."
            )
        chapter = None
        if row.chapter_id is not None:
            src = row.chapter
            chapter, _ = Chapter.objects.get_or_create(
                course=course,
                slug=src.slug,
                defaults={
                    "title": src.title,
                    "summary": src.summary,
                    "position": src.position,
                    "source_ref": src.source_ref,
                },
            )
        if not row.translation_key:
            row.translation_key = uuid5(
                NAMESPACE_URL,
                f"https://tahamohamadi.ir/education/{row.course.slug}/lessons/{row.slug}/",
            )
            row.save(update_fields=["translation_key", "updated_at"])
        story = _story(course, row.slug, locale, row.title)
        created = Lesson.objects.create(
            course=course,
            chapter=chapter,
            locale=locale,
            slug=row.slug,
            title=row.title,
            summary=row.summary,
            objectives=row.objectives,
            position=row.position,
            lesson_kind=row.lesson_kind,
            minutes=row.minutes,
            source_ref=row.source_ref,
            concepts=list(row.concepts or []),
            story=story,
            status="draft",
            translation_key=row.translation_key,
        )
        _write_story(story, _lesson_body(row) or "")
    return 201, _version(created)
