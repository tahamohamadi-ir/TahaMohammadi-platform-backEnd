"""Zero-dependency renderers for structured ``ResumeDocument`` records.

Exports:
- ``render_resume_markdown``: clean Markdown CV for GitHub / plain-text sharing.
- ``render_resume_html``: print-ready A4 HTML document with native RTL/LTR
  typography and optional ``window.print()`` auto-trigger for crisp browser PDF export.
"""

from __future__ import annotations

import html
from typing import Any


def _str(val: Any) -> str:
    return str(val).strip() if isinstance(val, (str, int, float)) else ""


def _list(val: Any) -> list[Any]:
    return val if isinstance(val, list) else []


def _esc(val: Any) -> str:
    return html.escape(_str(val), quote=True)


def _safe_url(val: Any) -> str:
    raw = _str(val)
    if raw.startswith(("https://", "http://", "mailto:", "/")):
        return raw
    return ""


def render_resume_markdown(data: dict[str, Any], *, title: str = "", locale: str = "en") -> str:
    header = data.get("header") if isinstance(data.get("header"), dict) else {}
    name = _str(header.get("fullName")) or title or "Curriculum Vitae"
    lines: list[str] = [f"# {name}"]

    headline = _str(header.get("headline"))
    if headline:
        lines.append(f"*{headline}*")

    contact_parts = [
        _str(header.get("location")),
        _str(header.get("email")),
    ]
    for link in _list(header.get("links")):
        if isinstance(link, dict) and _str(link.get("url")):
            label = _str(link.get("label")) or _str(link.get("url"))
            contact_parts.append(f"[{label}]({_str(link.get('url'))})")
    contact_line = " | ".join(p for p in contact_parts if p)
    if contact_line:
        lines.extend(["", contact_line])

    is_fa = locale == "fa"
    summary = _str(data.get("summary"))
    if summary:
        lines.extend(["", f"## {'خلاصه' if is_fa else 'Summary'}", "", summary])

    interests = [_str(i) for i in _list(data.get("researchInterests")) if _str(i)]
    if interests:
        lines.extend(["", f"## {'علایق پژوهشی' if is_fa else 'Research Interests'}", ""])
        lines.extend(f"- {item}" for item in interests)

    education = _list(data.get("education"))
    if education:
        lines.extend(["", f"## {'تحصیلات' if is_fa else 'Education'}", ""])
        for item in education:
            if not isinstance(item, dict):
                continue
            deg = _str(item.get("degree"))
            inst = _str(item.get("institution"))
            period = _str(item.get("period"))
            gpa = _str(item.get("gpa"))
            lines.append(f"### {deg}" + (f" — {inst}" if inst else ""))
            meta = " | ".join(p for p in [period, gpa] if p)
            if meta:
                lines.append(meta)
            details = _str(item.get("details"))
            if details:
                lines.append(details)
            lines.append("")

    experience = _list(data.get("experience"))
    if experience:
        lines.extend(["", f"## {'سوابق حرفه‌ای' if is_fa else 'Experience'}", ""])
        for item in experience:
            if not isinstance(item, dict):
                continue
            role = _str(item.get("role"))
            org = _str(item.get("organization"))
            period = _str(item.get("period"))
            lines.append(f"### {role}" + (f" — {org}" if org else ""))
            if period:
                lines.append(period)
            for bullet in _list(item.get("highlights")):
                b = _str(bullet)
                if b:
                    lines.append(f"- {b}")
            lines.append("")

    projects = _list(data.get("projects"))
    if projects:
        lines.extend(
            ["", f"## {'پروژه‌های پژوهشی و مهندسی' if is_fa else 'Selected Projects'}", ""]
        )
        for item in projects:
            if not isinstance(item, dict):
                continue
            ptitle = _str(item.get("title"))
            period = _str(item.get("period"))
            url = _safe_url(item.get("url"))
            head = f"### {ptitle}" + (f" ({period})" if period else "")
            lines.append(head)
            if _str(item.get("summary")):
                lines.append(_str(item.get("summary")))
            if _str(item.get("caveat")):
                lines.append(f"*{_str(item.get('caveat'))}*")
            if url:
                lines.append(url)
            lines.append("")

    publications = _list(data.get("publications"))
    if publications:
        lines.extend(
            ["", f"## {'آثار و دست‌نوشته‌ها' if is_fa else 'Publications & Manuscripts'}", ""]
        )
        for item in publications:
            if isinstance(item, dict):
                t = _str(item.get("title"))
                status = _str(item.get("status"))
                lines.append(f"- {t}" + (f" ({status})" if status else ""))
            elif _str(item):
                lines.append(f"- {_str(item)}")

    skills = _list(data.get("skills"))
    if skills:
        lines.extend(["", f"## {'مهارت‌ها و روش‌ها' if is_fa else 'Skills & Methods'}", ""])
        for group in skills:
            if isinstance(group, dict):
                cat = _str(group.get("category"))
                vals = _str(group.get("items"))
                if cat and vals:
                    lines.append(f"- **{cat}:** {vals}")
                elif vals:
                    lines.append(f"- {vals}")

    certs = _list(data.get("certificates"))
    if certs:
        lines.extend(
            ["", f"## {'گواهی‌ها و دوره‌ها' if is_fa else 'Certificates & Courses'}", ""]
        )
        for item in certs:
            if isinstance(item, dict):
                t = _str(item.get("title"))
                issuer = _str(item.get("issuer"))
                hours = _str(item.get("hours"))
                lines.append("- " + " | ".join(p for p in [t, issuer, hours] if p))

    languages = _list(data.get("languages"))
    if languages:
        lines.extend(["", f"## {'زبان‌ها' if is_fa else 'Languages'}", ""])
        for lang in languages:
            if isinstance(lang, dict):
                lines.append(f"- **{_str(lang.get('name'))}:** {_str(lang.get('level'))}")
            elif _str(lang):
                lines.append(f"- {_str(lang)}")

    return "\n".join(lines).strip() + "\n"


def render_resume_html(
    data: dict[str, Any],
    *,
    title: str = "",
    locale: str = "en",
    auto_print: bool = False,
) -> str:
    is_fa = locale == "fa"
    direction = "rtl" if is_fa else "ltr"
    header = data.get("header") if isinstance(data.get("header"), dict) else {}
    full_name = _esc(header.get("fullName")) or _esc(title) or "Curriculum Vitae"
    headline = _esc(header.get("headline"))
    updated = _esc(header.get("updatedAt"))

    contacts: list[str] = []
    if _str(header.get("location")):
        contacts.append(f"<span>{_esc(header.get('location'))}</span>")
    email = _str(header.get("email"))
    if email:
        contacts.append(
            f'<a href="mailto:{_esc(email)}">{_esc(email)}</a>'
        )
    for link in _list(header.get("links")):
        if isinstance(link, dict):
            url = _safe_url(link.get("url"))
            if url:
                label = _esc(link.get("label") or url)
                contacts.append(f'<a href="{_esc(url)}">{label}</a>')

    sections: list[str] = []

    if _str(data.get("summary")):
        sections.append(
            f"<section><h2>{'خلاصه' if is_fa else 'Summary'}</h2>"
            f"<p>{_esc(data.get('summary'))}</p></section>"
        )

    interests = [_esc(i) for i in _list(data.get("researchInterests")) if _str(i)]
    if interests:
        items_html = "".join(f"<li>{i}</li>" for i in interests)
        sections.append(
            f"<section><h2>{'علایق پژوهشی' if is_fa else 'Research Interests'}</h2>"
            f"<ul class='chips'>{items_html}</ul></section>"
        )

    education = [e for e in _list(data.get("education")) if isinstance(e, dict)]
    if education:
        rows = []
        for e in education:
            meta = " · ".join(p for p in [_esc(e.get("period")), _esc(e.get("gpa"))] if p)
            detail = _esc(e.get("details"))
            details = f"<p class='detail'>{detail}</p>" if _str(e.get("details")) else ""
            rows.append(
                f"<article class='item'>"
                f"<div class='item-head'><strong>{_esc(e.get('degree'))}</strong>"
                f"<span class='meta'>{meta}</span></div>"
                f"<div class='org'>{_esc(e.get('institution'))}</div>{details}</article>"
            )
        sections.append(
            f"<section><h2>{'تحصیلات' if is_fa else 'Education'}</h2>{''.join(rows)}</section>"
        )

    experience = [e for e in _list(data.get("experience")) if isinstance(e, dict)]
    if experience:
        rows = []
        for e in experience:
            bullets = "".join(
                f"<li>{_esc(b)}</li>" for b in _list(e.get("highlights")) if _str(b)
            )
            ul = f"<ul>{bullets}</ul>" if bullets else ""
            rows.append(
                f"<article class='item'>"
                f"<div class='item-head'><strong>{_esc(e.get('role'))}</strong>"
                f"<span class='meta'>{_esc(e.get('period'))}</span></div>"
                f"<div class='org'>{_esc(e.get('organization'))}</div>{ul}</article>"
            )
        exp_title = "سوابق حرفه‌ای" if is_fa else "Experience"
        sections.append(f"<section><h2>{exp_title}</h2>{''.join(rows)}</section>")

    projects = [p for p in _list(data.get("projects")) if isinstance(p, dict)]
    if projects:
        rows = []
        for p in projects:
            url = _safe_url(p.get("url"))
            link_html = (
                f" <a class='proj-link' href='{_esc(url)}'>{_esc(url)}</a>" if url else ""
            )
            caveat = (
                f"<p class='caveat'>{_esc(p.get('caveat'))}</p>" if _str(p.get("caveat")) else ""
            )
            rows.append(
                f"<article class='item'>"
                f"<div class='item-head'><strong>{_esc(p.get('title'))}</strong>"
                f"<span class='meta'>{_esc(p.get('period'))}</span></div>"
                f"<p class='detail'>{_esc(p.get('summary'))}{link_html}</p>{caveat}</article>"
            )
        title_text = "پروژه‌های پژوهشی و مهندسی" if is_fa else "Selected Projects"
        sections.append(f"<section><h2>{title_text}</h2>{''.join(rows)}</section>")

    pubs = _list(data.get("publications"))
    if pubs:
        items_html = ""
        for p in pubs:
            if isinstance(p, dict):
                status_text = _esc(p.get("status"))
                status = f" <span class='meta'>({status_text})</span>" if status_text else ""
                items_html += f"<li><strong>{_esc(p.get('title'))}</strong>{status}</li>"
            elif _str(p):
                items_html += f"<li>{_esc(p)}</li>"
        title_text = "آثار و دست‌نوشته‌ها" if is_fa else "Publications & Manuscripts"
        sections.append(f"<section><h2>{title_text}</h2><ul>{items_html}</ul></section>")

    skills = [s for s in _list(data.get("skills")) if isinstance(s, dict)]
    if skills:
        rows = "".join(
            f"<div class='skill'><strong>{_esc(s.get('category'))}:</strong> "
            f"<span>{_esc(s.get('items'))}</span></div>"
            for s in skills
            if _str(s.get("items"))
        )
        title_text = "مهارت‌ها و روش‌ها" if is_fa else "Skills & Methods"
        sections.append(f"<section><h2>{title_text}</h2><div class='skills'>{rows}</div></section>")

    certs = [c for c in _list(data.get("certificates")) if isinstance(c, dict)]
    if certs:
        def _cert_line(c: dict[str, Any]) -> str:
            parts = [_str(c.get("title")), _str(c.get("issuer")), _str(c.get("hours"))]
            return _esc(" · ".join(p for p in parts if p))

        items_html = "".join(f"<li>{_cert_line(c)}</li>" for c in certs)
        title_text = "گواهی‌ها و دوره‌ها" if is_fa else "Certificates & Courses"
        sections.append(f"<section><h2>{title_text}</h2><ul>{items_html}</ul></section>")

    languages = _list(data.get("languages"))
    if languages:
        parts = []
        for item in languages:
            if isinstance(item, dict):
                label = _esc(item.get("name"))
                level = _esc(item.get("level"))
                parts.append(f"<strong>{label}</strong>: {level}")
            elif _str(item):
                parts.append(_esc(item))
        sections.append(
            f"<section><h2>{'زبان‌ها' if is_fa else 'Languages'}</h2>"
            f"<p>{' · '.join(parts)}</p></section>"
        )

    print_script = (
        "<script>window.addEventListener('load',function(){setTimeout(function(){window.print()},180)})</script>"
        if auto_print
        else ""
    )
    font_stack = (
        "'Vazirmatn', 'Vazirmatn Variable', Tahoma, sans-serif"
        if is_fa
        else "'Inter', 'Inter Variable', system-ui, -apple-system, 'Segoe UI', sans-serif"
    )
    print_btn_label = "چاپ / ذخیره PDF" if is_fa else "Print / Save as PDF"
    updated_html = f"<div class='updated'>{updated}</div>" if updated else ""

    return f"""<!doctype html>
<html lang="{_esc(locale)}" dir="{direction}">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{full_name} — {_esc(title)}</title>
<style>
  @page {{ size: A4; margin: 13mm 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px; background: #f4f6f8; color: #111827;
    font-family: {font_stack}; font-size: 10pt; line-height: {'1.75' if is_fa else '1.45'};
  }}
  .sheet {{
    max-width: 210mm; margin: 0 auto; background: #fff; padding: 14mm 15mm;
    border: 1px solid #e2e8f0; border-radius: 6px;
  }}
  .toolbar {{
    max-width: 210mm; margin: 0 auto 12px; display: flex; justify-content: flex-end; gap: 8px;
  }}
  .toolbar button {{
    padding: 8px 16px; border: 0; border-radius: 6px; background: #097b69; color: #fff;
    font: inherit; font-weight: 600; cursor: pointer;
  }}
  header {{ border-bottom: 2px solid #097b69; padding-bottom: 10px; margin-bottom: 14px; }}
  h1 {{ margin: 0; font-size: 20pt; line-height: 1.2; color: #0f172a; }}
  .headline {{ margin: 4px 0 8px; color: #097b69; font-weight: 600; font-size: 10.5pt; }}
  .contacts {{ display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: 9pt; color: #475569; }}
  .contacts a {{ color: #0f172a; text-decoration: none; }}
  .updated {{ margin-top: 4px; font-size: 8pt; color: #64748b; }}
  section {{ margin-bottom: 12px; break-inside: auto; }}
  h2 {{
    margin: 0 0 6px; font-size: 11pt; color: #097b69;
    border-bottom: 1px solid #e2e8f0; padding-bottom: 3px;
    text-transform: {'none' if is_fa else 'uppercase'};
    letter-spacing: {'0' if is_fa else '0.04em'};
  }}
  .item {{ margin-bottom: 8px; break-inside: avoid; }}
  .item-head {{ display: flex; justify-content: space-between; gap: 12px; align-items: baseline; }}
  .org {{ font-size: 9.2pt; color: #334155; font-weight: 500; }}
  .meta {{ font-size: 8.8pt; color: #64748b; white-space: nowrap; }}
  .detail {{ margin: 2px 0 0; }}
  .caveat {{ margin: 2px 0 0; font-size: 8.6pt; color: #64748b; font-style: italic; }}
  .proj-link {{ font-size: 8.5pt; color: #097b69; word-break: break-all; }}
  ul {{ margin: 4px 0 0; padding-inline-start: 18px; }}
  li {{ margin-bottom: 2px; }}
  .chips {{ list-style: none; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; }}
  .chips li {{ border: 1px solid #cbd5e1; border-radius: 4px; padding: 2px 8px; font-size: 9pt; }}
  .skills {{ display: grid; gap: 4px; font-size: 9.4pt; }}
  @media print {{
    body {{ padding: 0; background: #fff; }}
    .sheet {{ border: 0; padding: 0; max-width: none; border-radius: 0; }}
    .toolbar {{ display: none; }}
    a {{ color: inherit; }}
  }}
</style>
</head>
<body>
  <div class="toolbar">
    <button type="button" onclick="window.print()">{print_btn_label}</button>
  </div>
  <main class="sheet">
    <header>
      <h1>{full_name}</h1>
      {f"<p class='headline'>{headline}</p>" if headline else ""}
      <div class="contacts">{"".join(contacts)}</div>
      {updated_html}
    </header>
    {"".join(sections)}
  </main>
  {print_script}
</body>
</html>
"""
