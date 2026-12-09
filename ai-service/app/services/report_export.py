"""Report Export Service (Markdown and Academic PDF via PyMuPDF Story)."""

from __future__ import annotations

import html
import io
import re
from typing import Any

import pymupdf


def export_report_markdown(
    *,
    title: str,
    markdown_content: str,
    version: int = 1,
    audit_score: float | None = None,
) -> bytes:
    """Serialize report to UTF-8 Markdown bytes with provenance header."""
    header_lines = [
        f"<!-- ResearchOS Report | Version: v{version} | Citation Audit Score: {audit_score if audit_score is not None else 'N/A'} -->",
        "",
    ]
    content = markdown_content.strip()
    if not content.startswith("#"):
        header_lines.append(f"# {title}\n")
    full_md = "\n".join(header_lines) + content + "\n"
    return full_md.encode("utf-8")


def _inline_md_to_html(text: str) -> str:
    escaped = html.escape(text)
    # Bold **text**
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    # Italic *text*
    escaped = re.sub(r"\*(.+?)\*", r"<i>\1</i>", escaped)
    # Inline code `text`
    escaped = re.sub(r"`(.+?)`", r"<code>\1</code>", escaped)
    # Links [label](url)
    escaped = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', escaped)
    return escaped


def _markdown_to_html(title: str, markdown_content: str) -> str:
    """Convert structured Markdown report into clean semantic HTML for PyMuPDF Story."""
    lines = markdown_content.splitlines()
    html_parts: list[str] = []
    in_list = False
    in_table = False

    def _close_blocks() -> None:
        nonlocal in_list, in_table
        if in_list:
            html_parts.append("</ul>")
            in_list = False
        if in_table:
            html_parts.append("</table>")
            in_table = False

    for raw in lines:
        line = raw.strip()
        if not line:
            _close_blocks()
            continue

        if line.startswith("### "):
            _close_blocks()
            html_parts.append(f"<h3>{_inline_md_to_html(line[4:])}</h3>")
        elif line.startswith("## "):
            _close_blocks()
            html_parts.append(f"<h2>{_inline_md_to_html(line[3:])}</h2>")
        elif line.startswith("# "):
            _close_blocks()
            html_parts.append(f"<h1>{_inline_md_to_html(line[2:])}</h1>")
        elif line.startswith("> "):
            _close_blocks()
            html_parts.append(f"<blockquote>{_inline_md_to_html(line[2:])}</blockquote>")
        elif line.startswith("- ") or line.startswith("* "):
            if in_table:
                html_parts.append("</table>")
                in_table = False
            if not in_list:
                html_parts.append("<ul>")
                in_list = True
            html_parts.append(f"<li>{_inline_md_to_html(line[2:])}</li>")
        elif line.startswith("|") and line.endswith("|"):
            if in_list:
                html_parts.append("</ul>")
                in_list = False
            # Skip separator row like | :--- | :--- |
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.match(r"^:?-+:?$", c) for c in cells if c):
                continue
            if not in_table:
                html_parts.append('<table border="1" cellspacing="0" cellpadding="4">')
                in_table = True
                row_html = "".join(f"<th>{_inline_md_to_html(c)}</th>" for c in cells)
                html_parts.append(f"<tr>{row_html}</tr>")
            else:
                row_html = "".join(f"<td>{_inline_md_to_html(c)}</td>" for c in cells)
                html_parts.append(f"<tr>{row_html}</tr>")
        elif line == "---":
            _close_blocks()
            html_parts.append("<hr/>")
        else:
            _close_blocks()
            html_parts.append(f"<p>{_inline_md_to_html(line)}</p>")

    _close_blocks()

    css = """
    body { font-family: sans-serif; font-size: 10pt; line-height: 1.45; color: #1e293b; }
    h1 { font-size: 18pt; color: #0f172a; margin-bottom: 10pt; border-bottom: 1px solid #cbd5e1; padding-bottom: 4pt; }
    h2 { font-size: 13pt; color: #1e3a8a; margin-top: 14pt; margin-bottom: 6pt; }
    h3 { font-size: 11pt; color: #334155; margin-top: 10pt; margin-bottom: 4pt; }
    p { margin-bottom: 6pt; }
    ul { margin-left: 16pt; margin-bottom: 8pt; }
    li { margin-bottom: 3pt; }
    blockquote { border-left: 3px solid #3b82f6; padding-left: 8pt; color: #334155; font-style: italic; margin: 6pt 0; }
    table { width: 100%; border-collapse: collapse; margin: 8pt 0; font-size: 9pt; }
    th { background-color: #f1f5f9; text-align: left; }
    code { font-family: monospace; background-color: #f1f5f9; padding: 1pt 3pt; }
    """
    body_html = "\n".join(html_parts)
    if not body_html:
        body_html = f"<h1>{html.escape(title)}</h1>"
    return f"<html><head><style>{css}</style></head><body>{body_html}</body></html>"


def export_report_pdf(
    *,
    title: str,
    markdown_content: str,
    citations: list[dict[str, Any]] | None = None,
) -> bytes:
    """Render an academic Markdown report into a multi-page A4 PDF using PyMuPDF."""
    full_html = _markdown_to_html(title, markdown_content)
    story = pymupdf.Story(html=full_html)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect("a4")
    content_rect = mediabox + (42, 48, -42, -48)

    more = True
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(content_rect)
        story.draw(device, None)
        writer.end_page()

    writer.close()
    return buf.getvalue()
