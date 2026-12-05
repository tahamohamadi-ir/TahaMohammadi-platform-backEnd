"""Learning plan B-L01..B-L03: chapters, lesson fields, LMD validation and API."""

from __future__ import annotations

from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.composition.blocks import KIND_STORY, BlockValidationError, validate_block_settings
from apps.composition.lmd import extract_media_ids, validate_lmd
from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection
from apps.content.models import Chapter, Course, GlossaryTerm, Lesson, LifecycleStatus

SEED = Path(__file__).resolve().parent / "fixtures" / "learning" / "linear-combinations.fa.lmd"


@pytest.fixture(autouse=True)
def db_access(db):
    pass


def _codes(body: str) -> list[str]:
    return [issue.code for issue in validate_lmd(body)]


# ---------------------------------------------------------------- validator


def test_pilot_lesson_is_valid_lmd():
    assert validate_lmd(SEED.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("# Title\n", "heading-h1"),
        (":::definitio\ntext\n:::\n", "unknown-directive"),
        (":::definition\ntext\n", "unbalanced-container"),
        ("text\n:::\n", "unbalanced-container"),
        ("```quiz\nid: q\ntype: mcq\nprompt: p\n```\n", "quiz-missing-field"),
        ("```quiz\nid: q\ntype: essay\nprompt: p\n```\n", "quiz-bad-type"),
        ("```quiz\nid: [\n```\n", "yaml-error"),
        ("```widget bogus\nid: w\n```\n", "unknown-widget"),
        ("```widget vectors\nu: [1, 0]\n```\n", "widget-missing-id"),
        ("```cards\n- id: c\n  q: no answer\n```\n", "card-missing-field"),
        ("$$x\n", "math-unbalanced"),
        ("::figure{caption=x}\n", "media-missing"),
        ("::chart{x=1}\n", "unknown-directive"),
        ("see :foo[bar]\n", "unknown-directive"),
        (
            "```quiz\nid: a\ntype: tf\nprompt: p\nanswer: true\n```\n```quiz\nid: a\ntype: tf\nprompt: p\nanswer: false\n```\n",  # noqa: E501
            "duplicate-id",
        ),
        ("```quiz\nid: q\n", "unclosed-fence"),
    ],
)
def test_invalid_lmd_reports_code(body, code):
    assert code in _codes(body)


def test_validator_ignores_math_and_code_text():
    body = "inline $f:A[x]$ and `a:b[c]` and :en[Span] and :term[span]{#span}\n```python\n# not a heading\n```\n"  # noqa: E501
    assert validate_lmd(body) == []


def test_cloze_card_needs_no_answer_and_media_ids_are_extracted():
    assert _codes("```cards\n- id: c\n  q: a {{gap}} here\n```\n") == []
    assert extract_media_ids('::figure{media=12 caption="x"}\n::figure{media="7"}\n') == {7, 12}


def test_lesson_text_block_validation_is_fail_closed():
    validate_block_settings("lesson_text", {"lmd": "## Step\n\ntext\n"}, kind=KIND_STORY)
    with pytest.raises(BlockValidationError, match="heading-h1"):
        validate_block_settings("lesson_text", {"lmd": "# no\n"}, kind=KIND_STORY)
    with pytest.raises(BlockValidationError, match="media-missing"):
        validate_block_settings("lesson_text", {"lmd": "::figure{media=999999}\n"}, kind=KIND_STORY)


# ---------------------------------------------------------------- models


def _course(slug="la", status=LifecycleStatus.PUBLISHED, **extra) -> Course:
    return Course.objects.create(
        locale="fa",
        slug=slug,
        title=f"Course {slug}",
        status=status,
        published_at=timezone.now() if status == LifecycleStatus.PUBLISHED else None,
        **extra,
    )


def _lesson(course, slug, position, chapter=None, status=LifecycleStatus.PUBLISHED, **extra):
    return Lesson.objects.create(
        course=course,
        chapter=chapter,
        locale="fa",
        slug=slug,
        title=f"L {slug}",
        position=position,
        status=status,
        published_at=timezone.now() if status == LifecycleStatus.PUBLISHED else None,
        **extra,
    )


def test_chapter_must_belong_to_lesson_course():
    a, b = _course("a"), _course("b")
    ch = Chapter.objects.create(course=b, slug="ch1", title="One")
    lesson = Lesson(course=a, chapter=ch, locale="fa", slug="x", title="x")
    with pytest.raises(ValidationError):
        lesson.clean()


# ---------------------------------------------------------------- public API


def test_course_detail_groups_published_lessons_by_chapter():
    course = _course(course_kind="study", source_title="Elementary Linear Algebra")
    ch4 = Chapter.objects.create(course=course, slug="ch4", title="Vector spaces", position=4)
    ch3 = Chapter.objects.create(course=course, slug="ch3", title="Determinants", position=3)
    Chapter.objects.create(course=course, slug="empty", title="Empty", position=5)
    _lesson(course, "l2", 2, ch4, lesson_kind="review", minutes=30)
    _lesson(course, "l1", 1, ch4)
    _lesson(course, "d1", 1, ch3)
    _lesson(course, "draft", 0, ch4, status=LifecycleStatus.DRAFT)
    _lesson(course, "loose", 9)
    GlossaryTerm.objects.create(course=course, slug="span", term="Span", term_alt="اسپن")

    data = Client().get("/api/courses/fa/la").json()
    assert data["course_kind"] == "study"
    assert data["source_title"] == "Elementary Linear Algebra"
    assert [c["slug"] for c in data["chapters"]] == ["ch3", "ch4", ""]
    ch4_out = data["chapters"][1]
    assert [lesson["slug"] for lesson in ch4_out["lessons"]] == ["l1", "l2"]
    assert ch4_out["lessons"][1]["lessonKind"] == "review"
    assert ch4_out["lessons"][1]["minutes"] == 30
    assert ch4_out["lessons"][1]["chapterSlug"] == "ch4"
    assert data["chapters"][2]["lessons"][0]["slug"] == "loose"
    assert data["glossary"][0]["term_alt"] == "اسپن"

    listing = Client().get("/api/courses/fa").json()["items"][0]
    assert listing["lesson_count"] == 4
    assert listing["chapter_count"] == 2


def test_lesson_detail_exposes_chapter_kind_and_objectives():
    course = _course()
    ch = Chapter.objects.create(course=course, slug="ch4", title="Vector spaces")
    _lesson(course, "lc", 3, ch, minutes=20, source_ref="§4.1", objectives="first\n\n second ")
    data = Client().get("/api/v1/lessons/fa/la/lc").json()
    assert data["chapter"] == {"slug": "ch4", "title": "Vector spaces", "position": 0}
    assert data["lessonKind"] == "lesson"
    assert data["minutes"] == 20
    assert data["sourceRef"] == "§4.1"
    assert data["objectives"] == ["first", "second"]


def test_lesson_text_story_passes_raw_lmd_through():
    course = _course()
    story = CompositionPage.objects.create(
        key="s-lc", kind="story", locale="fa", title="t", status="published"
    )
    section = CompositionSection.objects.create(page=story, position=0)
    lmd = "## Step\n\n$a<b$ and <script>x</script>\n"
    CompositionBlock.objects.create(
        section=section, position=0, block_type="lesson_text", settings={"lmd": lmd}
    )
    _lesson(course, "lc", 0, story=story)
    data = Client().get("/api/v1/lessons/fa/la/lc").json()
    block = data["story"]["sections"][0]["blocks"][0]
    assert block["blockType"] == "lesson_text"
    assert block["settings"]["lmd"] == lmd
    assert block["settings"]["media"] == {}


# ---------------------------------------------------------------- admin


@pytest.fixture
def admin_api_client(db, admin_user):
    device = TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin_user)
    session = client.session
    session["otp_device_id"] = device.persistent_id
    session["django_otp_device_id"] = device.persistent_id
    session.save()
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    return client


def test_admin_chapter_crud_and_reorder(admin_api_client):
    course = _course()
    base = f"/api/v1/admin/learning/courses/{course.pk}/chapters"
    r1 = admin_api_client.post(
        base, {"slug": "ch3", "title": "Three"}, content_type="application/json"
    )
    r2 = admin_api_client.post(
        base, {"slug": "ch4", "title": "Four"}, content_type="application/json"
    )
    assert r1.status_code == 201 and r2.status_code == 201
    assert r2.json()["position"] == 1
    dup = admin_api_client.post(
        base, {"slug": "ch4", "title": "x"}, content_type="application/json"
    )
    assert dup.status_code == 409
    bad = admin_api_client.post(
        base, {"slug": "Bad Slug", "title": "x"}, content_type="application/json"
    )
    assert bad.status_code == 400
    ids = [r2.json()["id"], r1.json()["id"]]
    order = admin_api_client.post(f"{base}/reorder", {"ids": ids}, content_type="application/json")
    assert [c["slug"] for c in order.json()] == ["ch4", "ch3"]
    _lesson(course, "x", 0, Chapter.objects.get(slug="ch4"))
    blocked = admin_api_client.delete(f"/api/v1/admin/learning/chapters/{ids[0]}")
    assert blocked.status_code == 409
    assert admin_api_client.delete(f"/api/v1/admin/learning/chapters/{ids[1]}").status_code == 204


def test_admin_glossary_rejects_invalid_lmd(admin_api_client):
    course = _course()
    base = f"/api/v1/admin/learning/courses/{course.pk}/glossary"
    ok = admin_api_client.post(
        base,
        {"slug": "span", "term": "Span", "definition": "all $c_1u$"},
        content_type="application/json",
    )
    assert ok.status_code == 201
    bad = admin_api_client.post(
        base,
        {"slug": "x", "term": "X", "definition": ":::definitio\n"},
        content_type="application/json",
    )
    assert bad.status_code == 400


def test_admin_requires_otp():
    course = _course()
    assert Client().get(f"/api/v1/admin/learning/courses/{course.pk}/chapters").status_code in (
        401,
        403,
    )


# ---------------------------------------------------------------- seed


def test_seed_learning_creates_drafts_once():
    call_command("seed_learning")
    call_command("seed_learning")
    course = Course.objects.get(slug="elementary-linear-algebra")
    assert course.status == "draft"
    lesson = Lesson.objects.get(course=course, slug="linear-combinations")
    assert lesson.status == "draft"
    assert lesson.chapter.slug == "ch4"
    block = lesson.story.sections.get().blocks.get()
    assert block.block_type == "lesson_text"
    assert Lesson.objects.count() == 13
    assert list(
        Lesson.objects.filter(chapter__slug="ch1")
        .order_by("position")
        .values_list("slug", flat=True)
    ) == ["linear-systems", "elimination", "gauss-jordan"]


def test_seed_learning_publish_and_course_order():
    call_command("seed_learning", "--publish")
    data = Client().get("/api/courses/fa/elementary-linear-algebra").json()
    assert [c["slug"] for c in data["chapters"]] == ["ch1", "ch2", "ch3", "ch4"]
    assert [lesson["slug"] for lesson in data["chapters"][0]["lessons"]] == [
        "linear-systems",
        "elimination",
        "gauss-jordan",
    ]
    detail = Client().get("/api/v1/lessons/fa/elementary-linear-algebra/gauss-jordan").json()
    assert detail["previous"]["slug"] == "elimination"
    assert detail["next"]["slug"] == "matrix-operations"
    assert detail["chapter"]["position"] == 1


def test_seed_learning_english_drafts_are_idempotent_and_locale_scoped():
    call_command("seed_learning", "--locale", "en")
    call_command("seed_learning", "--locale", "en")

    course = Course.objects.get(slug="elementary-linear-algebra", locale="en")
    assert course.title == "Elementary Linear Algebra"
    assert course.course_language == "en"
    assert course.status == "draft"
    assert not Course.objects.filter(locale="fa").exists()
    chapters = list(Chapter.objects.filter(course=course).order_by("position"))
    assert [chapter.position for chapter in chapters] == [1, 2, 3, 4]
    lessons = list(Lesson.objects.filter(course=course).select_related("story"))
    assert len(lessons) == 13
    for lesson in lessons:
        assert lesson.locale == lesson.story.locale == "en"
        assert lesson.status == "draft"
        block = lesson.story.sections.get().blocks.get()
        assert block.block_type == "lesson_text"
        assert validate_lmd(block.settings["lmd"]) == []


def test_seed_learning_can_publish_english_without_changing_persian():
    call_command("seed_learning")
    call_command("seed_learning", "--locale", "en", "--publish")

    course = Course.objects.get(slug="elementary-linear-algebra", locale="fa")
    assert course.status == "draft"
    assert not Lesson.objects.filter(course=course, status="published").exists()
    client = Client()
    response = client.get("/api/courses/en/elementary-linear-algebra")
    assert response.status_code == 200
    chapters = response.json()["chapters"]
    assert [chapter["title"] for chapter in chapters] == [
        "Systems of Linear Equations",
        "Matrices",
        "Determinants",
        "Vector Spaces",
    ]
    assert [lesson["slug"] for chapter in chapters for lesson in chapter["lessons"]] == [
        "linear-systems",
        "elimination",
        "gauss-jordan",
        "matrix-operations",
        "matrix-properties",
        "matrix-inverse",
        "elementary-matrices",
        "det-2x2",
        "cofactor-expansion",
        "det-row-operations",
        "det-properties",
        "det-applications",
        "linear-combinations",
    ]
    detail = client.get("/api/v1/lessons/en/elementary-linear-algebra/gauss-jordan").json()
    assert detail["previous"]["slug"] == "elimination"
    assert detail["next"]["slug"] == "matrix-operations"


def test_seed_learning_links_both_locales_to_existing_published_lessons():
    call_command("seed_learning", "--publish")
    Course.objects.filter(locale="fa").update(translation_key=None)
    Lesson.objects.filter(locale="fa").update(translation_key=None)

    client = Client()
    persian_url = "/api/v1/lessons/fa/elementary-linear-algebra/linear-systems"
    persian_before = client.get(persian_url).json()
    call_command("seed_learning", "--locale", "en")
    assert client.get(persian_url).json() == persian_before

    call_command("seed_learning", "--locale", "en", "--publish")
    for locale, alternate in [("en", "fa"), ("fa", "en")]:
        for lesson in Lesson.objects.filter(locale=locale):
            url = f"/api/v1/lessons/{locale}/elementary-linear-algebra/{lesson.slug}"
            detail = client.get(url).json()
            assert [
                (ref["locale"], ref["slug"], ref["courseSlug"]) for ref in detail["alternates"]
            ] == [(alternate, lesson.slug, "elementary-linear-algebra")]
            if locale == "fa" and lesson.slug == "linear-systems":
                assert detail["story"] == persian_before["story"]


def test_every_lesson_has_an_english_entry_and_file():
    from apps.content.management.commands import seed_learning as seed

    for spec in seed.LESSONS:
        assert spec["slug"] in seed.EN_LESSONS, spec["slug"]
        assert (seed.SEEDS / f"{spec['slug']}.en.lmd").exists(), spec["slug"]
    for chapter in seed.CHAPTERS:
        assert chapter["slug"] in seed.EN_CHAPTER_TITLES, chapter["slug"]


def _fence(kind: str, *lines: str) -> str:
    return "\n".join([f"```{kind}", *lines, "```", ""])


FILL_TEX = 'tex: "\\\\begin{bmatrix}1&\\\\square\\\\\\\\0&1\\\\end{bmatrix}"'

VALID_V2_QUIZZES = {
    "order": ["items: [a, b, c]", "answer: [2, 0, 1]"],
    "match": ["left: [a, b]", "right: [x, y]", "answer: [[0, 1], [1, 0]]"],
    "sort": ["bins: [even, odd]", "items: ['2', '3']", "answer: [0, 1]"],
    "spot": ["lines: [a, b, c]", "answer: 2"],
    "fill": [FILL_TEX, "answer: [-2]"],
}


@pytest.mark.parametrize("qtype", sorted(VALID_V2_QUIZZES))
def test_learning_v2_quiz_types_validate(qtype):
    body = _fence("quiz", "id: q", f"type: {qtype}", "prompt: p", *VALID_V2_QUIZZES[qtype])
    assert _codes(body) == []


@pytest.mark.parametrize(
    ("qtype", "fields"),
    [
        ("order", ["items: [a, b]", "answer: [0, 0]"]),
        ("match", ["left: [a]", "right: [x]", "answer: [[0, 3]]"]),
        ("sort", ["bins: [x]", "items: [a]", "answer: [2]"]),
        ("spot", ["lines: [a, b]", "answer: 5"]),
        ("fill", ['tex: "x"', "answer: [1]"]),
    ],
)
def test_learning_v2_quiz_shapes_are_checked(qtype, fields):
    body = _fence("quiz", "id: q", f"type: {qtype}", "prompt: p", *fields)
    assert "quiz-bad-shape" in _codes(body)


def test_predict_box_needs_one_quiz_and_one_reveal():
    good = "\n".join(
        [
            ":::predict[What happens?]",
            _fence("quiz", "id: p", "type: tf", "answer: true"),
            ":::reveal",
            "It flips.",
            ":::",
            ":::",
            "",
        ]
    )
    assert _codes(good) == []
    assert "predict-shape" in _codes(":::predict[Q]\ntext\n:::\n")
    assert "predict-shape" in _codes(":::reveal\nx\n:::\n")


def test_diagram_and_derive_fences_validate():
    assert _codes(_fence("diagram", "id: d", "items:", "  - {grid: 1}")) == []
    assert "yaml-error" in _codes(_fence("diagram", "id: d", "items: []"))
    assert _codes(_fence("derive", "id: e", "steps:", '  - tex: "a=b"')) == []
    assert "yaml-error" in _codes(_fence("derive", "id: e", "steps: [1]"))


def test_chart_fence_validates():
    good = _fence("chart", "id: c", "kind: bar", "x: [a, b]", "series:", "  - {values: [1, 2]}")
    assert _codes(good) == []
    assert "yaml-error" in _codes(_fence("chart", "id: c", "series: []"))
    assert "yaml-error" in _codes(_fence("chart", "id: c", "series:", "  - {values: [a]}"))
    assert "yaml-error" in _codes(
        _fence("chart", "id: c", "kind: pie", "series:", "  - {values: [1]}")
    )
