"""Default learning-game copy and rules (Learning v2 C4-01 / B4-01).

Human-readable copy: ``Docs/01-product/learning-2026-11/GAME-COPY.fa.md``.
Used by the seed migration and as the fallback of the public game endpoint.
"""

from __future__ import annotations

XP_KEYS = ("step", "quiz_first", "quiz_later", "exercise", "predict", "goal", "lesson", "card")

XP_RULES = {
    "step": 2,
    "quiz_first": 10,
    "quiz_later": 4,
    "exercise": 5,
    "predict": 3,
    "goal": 15,
    "lesson": 30,
    "card": 1,
}

LEVEL_STEP = 100

LEVEL_NAMES = {
    "fa": [
        "اسکالر",
        "بردار",
        "ترکیب خطی",
        "پایه",
        "ماتریس",
        "دترمینان",
        "فضای برداری",
        "بردار ویژه",
        "متعامد",
        "طیف",
    ],
    "en": [
        "Scalar",
        "Vector",
        "Linear combination",
        "Basis",
        "Matrix",
        "Determinant",
        "Vector space",
        "Eigenvector",
        "Orthogonal",
        "Spectrum",
    ],
}

CELEBRATION_KEYS = ("lesson", "badge", "level", "goal")

CELEBRATIONS = {
    "fa": {
        "lesson": "درس تمام شد! +{xp} XP",
        "badge": "نشان تازه: {title}",
        "level": "سطح {n}: {name}",
        "goal": "هدف امروز کامل شد!",
    },
    "en": {
        "lesson": "Lesson complete! +{xp} XP",
        "badge": "New badge: {title}",
        "level": "Level {n}: {name}",
        "goal": "Today's goal is done!",
    },
}

BADGE_ICONS = (
    "book",
    "stack",
    "crown",
    "target",
    "spark",
    "flame",
    "compass",
    "eye",
    "cards",
    "matrix",
    "trophy",
    "star",
)

# rule type -> {param: required?}. ``n``/``min`` are positive integers, ``chapter`` a slug.
RULE_TYPES = {
    "quiz_streak": {"n": True},
    "lessons_done": {"n": True},
    "chapter_mastered": {"chapter": True},
    "streak_days": {"n": True},
    "goals_reached": {"n": True},
    "spot_correct": {"n": True},
    "exam_score": {"min": True, "chapter": False},
    "cards_reviewed": {"n": True},
}

# slug, icon, rule, fa (title, description), en (title, description)
BADGES = [
    (
        "first-lesson",
        "book",
        {"type": "lessons_done", "n": 1},
        ("اولین درس", "یک درس را تا آخر خواندی."),
        ("First lesson", "You finished a lesson."),
    ),
    (
        "five-lessons",
        "stack",
        {"type": "lessons_done", "n": 5},
        ("پنج درس", "پنج درس را تمام کردی."),
        ("Five lessons", "You finished five lessons."),
    ),
    (
        "twenty-lessons",
        "crown",
        {"type": "lessons_done", "n": 20},
        ("بیست درس", "بیست درس را تمام کردی."),
        ("Twenty lessons", "You finished twenty lessons."),
    ),
    (
        "sharp-eye",
        "target",
        {"type": "quiz_streak", "n": 5},
        ("چشم تیز", "پنج آزمونک پشت سر هم درست."),
        ("Sharp eye", "Five quizzes right in a row."),
    ),
    (
        "unstoppable",
        "spark",
        {"type": "quiz_streak", "n": 15},
        ("بی‌وقفه", "پانزده آزمونک پشت سر هم درست."),
        ("Unstoppable", "Fifteen quizzes right in a row."),
    ),
    (
        "streak-3",
        "flame",
        {"type": "streak_days", "n": 3},
        ("سه روز پیاپی", "سه روز پشت سر هم درس خواندی."),
        ("Three-day streak", "Three days in a row."),
    ),
    (
        "streak-7",
        "flame",
        {"type": "streak_days", "n": 7},
        ("یک هفتهٔ کامل", "هفت روز پیاپی."),
        ("Full week", "Seven days in a row."),
    ),
    (
        "scene-solver",
        "compass",
        {"type": "goals_reached", "n": 3},
        ("حل‌کنندهٔ صحنه", "به هدف سه صحنهٔ تعاملی رسیدی."),
        ("Scene solver", "You reached the goal of three scenes."),
    ),
    (
        "error-hunter",
        "eye",
        {"type": "spot_correct", "n": 3},
        ("شکارچی خطا", "سه بار خطای یک حل را پیدا کردی."),
        ("Error hunter", "You found the mistake in three solutions."),
    ),
    (
        "card-keeper",
        "cards",
        {"type": "cards_reviewed", "n": 50},
        ("نگهبان کارت‌ها", "پنجاه کارت مرور کردی."),
        ("Card keeper", "You reviewed fifty cards."),
    ),
    (
        "det-master",
        "matrix",
        {"type": "chapter_mastered", "chapter": "ch3"},
        ("استاد دترمینان", "همهٔ آزمونک‌های فصل ۳ را در تلاش اول درست زدی."),
        ("Determinant master", "Every chapter 3 quiz right on the first try."),
    ),
    (
        "exam-ace",
        "trophy",
        {"type": "exam_score", "min": 80},
        ("آزمون عالی", "در یک آزمون فصل دست‌کم ۸۰٪ گرفتی."),
        ("Exam ace", "At least 80% in a chapter exam."),
    ),
]


def badge_rows(locale: str) -> list[dict]:
    """Default badges for one locale as model field dicts."""
    rows = []
    for pos, (slug, icon, rule, fa, en) in enumerate(BADGES):
        title, description = fa if locale == "fa" else en
        rows.append(
            {
                "locale": locale,
                "slug": slug,
                "icon": icon,
                "rule": dict(rule),
                "title": title,
                "description": description,
                "position": pos,
                "enabled": True,
            }
        )
    return rows


def check_rule(rule) -> str | None:
    """Return an error message for a bad badge rule, or None."""
    if not isinstance(rule, dict) or rule.get("type") not in RULE_TYPES:
        return f"rule.type must be one of {sorted(RULE_TYPES)}"
    params = RULE_TYPES[rule["type"]]
    for key in rule:
        if key != "type" and key not in params:
            return f"rule '{rule['type']}' has no field '{key}'"
    for key, required in params.items():
        value = rule.get(key)
        if value is None:
            if required:
                return f"rule '{rule['type']}' needs '{key}'"
            continue
        if key == "chapter":
            if not isinstance(value, str) or not value.strip():
                return "rule 'chapter' must be a chapter slug"
        elif isinstance(value, bool) or not isinstance(value, int) or value < 1:
            return f"rule '{key}' must be a positive integer"
    return None
