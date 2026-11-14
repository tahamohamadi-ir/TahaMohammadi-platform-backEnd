"""Seed the starter public pages (home, about, contact) as drafts.

Pages are created as ``draft`` and never published here: the owner reviews
and publishes them from the admin page builder. Existing pages are left
untouched unless ``--force`` is passed. Records are written as
``{family, slug}`` in the seed file and resolved to ids per locale; a slug
that does not resolve is dropped, and a section whose required records all
vanish is skipped, so the command never writes an invalid page.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.composition.blocks import KIND_PAGE, BlockValidationError, validate_block_settings
from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection

SEED_PATH = Path(__file__).resolve().parents[2] / "seeds" / "pages.json"
RECORD_FIELDS = ("records",)


def _resolve_records(records: list[dict], locale: str) -> list[dict]:
    """``[{family, slug}]`` -> ``[{family, id}]`` for rows that exist in this locale."""
    resolved: list[dict] = []
    for record in records:
        family, slug = record.get("family", ""), record.get("slug", "")
        model = apps.get_model("content", family) if family else None
        row = model.objects.filter(locale=locale, slug=slug).first() if model and slug else None
        if row is not None:
            resolved.append({"family": family, "id": str(row.pk)})
    return resolved


def _prepare_settings(block_type: str, settings: dict, locale: str) -> dict | None:
    """Resolve record slugs; return ``None`` when the block would be empty."""
    prepared = dict(settings)
    for field in RECORD_FIELDS:
        if field in prepared:
            prepared[field] = _resolve_records(prepared[field], locale)
            if not prepared[field]:
                return None
    # Filter areas only make sense when their records exist.
    if block_type == "featured_work" and "filterAreas" in prepared and not prepared.get("records"):
        prepared.pop("filterAreas")
    return prepared


class Command(BaseCommand):
    help = "Create the starter public pages as drafts. Existing pages are kept."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--force", action="store_true", help="Replace the sections of existing pages."
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Report what would change, then roll back."
        )
        parser.add_argument(
            "--file", default=str(SEED_PATH), help="Seed file (default: bundled pages.json)."
        )

    def handle(self, *args, **options) -> None:
        path = Path(options["file"])
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CommandError(f"Cannot read seed file {path}: {exc}") from exc
        created = skipped = replaced = 0
        try:
            with transaction.atomic():
                for entry in data["pages"]:
                    outcome = self._seed_page(entry, force=options["force"])
                    created += outcome == "created"
                    replaced += outcome == "replaced"
                    skipped += outcome == "skipped"
                if options["dry_run"]:
                    transaction.set_rollback(True)
        except BlockValidationError as exc:
            raise CommandError(f"Seed page is invalid: {exc.message}") from exc
        mode = " (dry run, nothing saved)" if options["dry_run"] else ""
        self.stdout.write(f"pages: {created} created, {replaced} replaced, {skipped} kept{mode}")

    def _seed_page(self, entry: dict, *, force: bool) -> str:
        existing = CompositionPage.objects.filter(key=entry["key"]).first()
        if existing is not None and not force:
            return "skipped"
        if existing is not None and existing.kind != KIND_PAGE:
            raise CommandError(
                f"{entry['key']} exists with kind {existing.kind!r}; refusing to replace it."
            )
        locale = entry["locale"]
        blocks = []
        for block in entry["sections"]:
            settings = _prepare_settings(block["blockType"], block["settings"], locale)
            if settings is None:
                continue
            validate_block_settings(block["blockType"], settings, kind=KIND_PAGE)
            blocks.append((block["blockType"], settings))
        page = existing or CompositionPage.objects.create(
            key=entry["key"], kind=KIND_PAGE, locale=locale, title=entry["title"], status="draft"
        )
        if existing is not None:
            page.sections.all().delete()
            page.status = "draft"
            page.save()
        for position, (block_type, settings) in enumerate(blocks):
            section = CompositionSection.objects.create(
                page=page, position=position, layout="1col", ratio=""
            )
            CompositionBlock.objects.create(
                section=section, position=0, block_type=block_type, settings=settings
            )
        return "replaced" if existing is not None else "created"
