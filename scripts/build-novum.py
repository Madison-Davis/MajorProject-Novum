#!/usr/bin/env python3
"""Build the Novum notes site from the Christian - Novum Obsidian folder."""

from __future__ import annotations

import argparse
import html
import hashlib
import json
import re
import shutil
from pathlib import Path
from urllib.parse import quote
from markdown_it.token import Token

from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin


def stylesheet_version() -> str:
    assets = Path(__file__).resolve().parents[1]
    stylesheets = (assets / "styles.css", assets / "shared-compaulo.css", assets / "globe-explorer.css")
    return hashlib.sha256(b"".join(stylesheet.read_bytes() for stylesheet in stylesheets)).hexdigest()[:12]


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def strip_frontmatter(raw: str) -> str:
    match = re.match(r"\A---\s*\n.*?\n---[ \t]*(?:\n|$)", raw, re.DOTALL)
    return raw[match.end() :] if match else raw


def render_math(content, options):
    opening, closing = (r'\[', r'\]') if options['display_mode'] else (r'\(', r'\)')
    return opening + html.escape(content) + closing


markdown = MarkdownIt('commonmark', {'html': False, 'breaks': True}).enable('table')
markdown.use(dollarmath_plugin, renderer=render_math, allow_labels=False)


def strip_editing_separators(body):
    # Inspect source ranges before cleaning so literal code and math are preserved.
    protected = set()
    for token in markdown.parse(body):
        if token.type in ('fence', 'code_block', 'math_block', 'math_block_label') and token.map:
            protected.update(range(*token.map))
    marker = re.compile(r'(?:##\s*<wbr\s*/?>|(?:\.\s*)+|-{2,})', re.IGNORECASE)
    return '\n'.join(
        '' if i not in protected and marker.fullmatch(line.strip()) else line
        for i, line in enumerate(body.splitlines())
    )


def parse_chapters(body, title="Notes"):
    # Parse before splitting so headings inside code/math blocks stay untouched.
    tokens = markdown.parse(strip_editing_separators(body))
    starts = [i for i, token in enumerate(tokens)
              if token.type == 'heading_open' and token.tag == 'h4' and token.level == 0]
    chapters = []
    for number, start in enumerate(starts):
        end = starts[number + 1] if number + 1 < len(starts) else len(tokens)
        chapters.append({'title': tokens[start + 1].content, 'tokens': tokens[start + 3:end]})
    if not chapters:
        chapters = [{'title': title, 'tokens': tokens}]
    return chapters


def split_sections(tokens):
    starts = [i for i, token in enumerate(tokens)
              if token.type == 'heading_open' and token.tag in ('h3', 'h5') and token.level == 0]
    sections = []
    if not starts:
        return [{'title': 'Overview', 'tokens': tokens}]
    if starts[0]:
        sections.append({'title': 'Overview', 'tokens': tokens[:starts[0]]})
    for number, start in enumerate(starts):
        end = starts[number + 1] if number + 1 < len(starts) else len(tokens)
        sections.append({'title': tokens[start + 1].content, 'tokens': tokens[start + 3:end]})
    return sections


def render_body(tokens):
    for token in tokens:
        if token.type in ('heading_open', 'heading_close') and token.tag == 'h5':
            token.tag = 'h3'
            if token.type == 'heading_open':
                token.attrSet('class', 'tpl-chapter-subtitle')
        # Unpublished Obsidian references display their label without broken links.
        if token.children:
            expanded = []
            for child in token.children:
                if child.type != 'text' or not re.search(r'<u>(.*?)</u>', child.content, re.IGNORECASE | re.DOTALL):
                    expanded.append(child)
                    continue
                cursor = 0
                pattern = re.compile(r'<u>(.*?)</u>', re.IGNORECASE | re.DOTALL)
                for match in pattern.finditer(child.content):
                    if match.start() > cursor:
                        text_token = Token('text', '', 0)
                        text_token.content = child.content[cursor:match.start()]
                        expanded.append(text_token)
                    opening = Token('html_inline', '', 0)
                    opening.content = '<u>'
                    underlined = Token('text', '', 0)
                    underlined.content = match.group(1)
                    closing = Token('html_inline', '', 0)
                    closing.content = '</u>'
                    expanded.extend((opening, underlined, closing))
                    cursor = match.end()
                if cursor < len(child.content):
                    text_token = Token('text', '', 0)
                    text_token.content = child.content[cursor:]
                    expanded.append(text_token)
            token.children = expanded
        for child in token.children or []:
            if child.type == 'text':
                child.content = re.sub(r'\[\[([^]\n]+)\]\]',
                                       lambda m: m.group(1).split('|')[-1], child.content)
    return markdown.renderer.render(tokens, markdown.options, {})


def univer_value(cell):
    if not isinstance(cell, dict):
        return cell
    value = cell.get('v', '')
    return value.get('v', '') if isinstance(value, dict) else value


def render_univer(raw: str, title: str) -> str:
    """Render a Univer workbook snapshot as a compact, monochrome HTML sheet."""
    try:
        workbook = json.loads(raw)
    except json.JSONDecodeError:
        return '<p class="sheet-empty">This sheet file could not be read.</p>'
    if isinstance(workbook, dict) and isinstance(workbook.get('snapshot'), dict):
        workbook = workbook['snapshot']
    styles = workbook.get('styles', {}) if isinstance(workbook, dict) else {}
    sheets = workbook.get('sheets', {}) if isinstance(workbook, dict) else {}
    if isinstance(sheets, list):
        sheet_items = [(str(sheet.get('id', i)), sheet) for i, sheet in enumerate(sheets) if isinstance(sheet, dict)]
    elif isinstance(sheets, dict):
        order = workbook.get('sheetOrder', list(sheets))
        sheet_items = [(str(key), sheets[key]) for key in order if key in sheets]
        sheet_items.extend((str(key), sheet) for key, sheet in sheets.items() if key not in order)
    else:
        sheet_items = []
    if not sheet_items:
        return '<p class="sheet-empty">This workbook has no sheets.</p>'

    sections = []
    tabs = []
    for number, (sheet_id, sheet) in enumerate(sheet_items, 1):
        name = str(sheet.get('name') or f'Sheet {number}')
        cell_data = sheet.get('cellData', {})
        rows = {}
        if isinstance(cell_data, dict):
            for row_key, row in cell_data.items():
                try:
                    row_index = int(row_key)
                except (TypeError, ValueError):
                    continue
                if isinstance(row, dict):
                    rows[row_index] = row
        title_cell = rows.get(2, {}).get('1', rows.get(2, {}).get(1, {}))
        chapter_title = str(univer_value(title_cell) or name)
        if not rows:
            grid = '<p class="sheet-empty">No cell data in this sheet.</p>'
        else:
            populated_cells = [(r, int(c)) for r, row in rows.items() for c, cell in row.items()
                               if str(c).isdigit() and univer_value(cell) not in ('', None) and r != 2]
            populated_rows = sorted({r for r, _ in populated_cells if r <= 499})
            min_col = min((c for _, c in populated_cells), default=0)
            max_col = min(max((c for _, c in populated_cells), default=0), 59)
            table_rows = []
            col_widths = sheet.get('columnData', {})
            measured_widths = [
                max(40, int(col_widths.get(str(c), {}).get('w', 120)))
                if isinstance(col_widths, dict) else 120
                for c in range(min_col, max_col + 1)
            ]
            width_total = sum(measured_widths) or 1
            colgroup = '<colgroup>' + ''.join(
                f'<col style="width:{width / width_total * 100:.2f}%">'
                for width in measured_widths
            ) + '</colgroup>'
            for r in populated_rows:
                row_data = rows.get(r, {})
                def cell_style(cell):
                    if not isinstance(cell, dict):
                        return {}
                    style = cell.get('s', {})
                    if isinstance(style, (int, str)):
                        return styles.get(str(style), styles.get(style, {})) if isinstance(styles, dict) else {}
                    return style if isinstance(style, dict) else {}

                has_bold_text = any(
                    univer_value(cell) not in ('', None)
                    and cell_style(cell).get('bl')
                    for cell in row_data.values() if isinstance(cell, dict)
                )
                cells = []
                for c in range(min_col, max_col + 1):
                    cell = rows.get(r, {}).get(str(c), rows.get(r, {}).get(c, {}))
                    value = univer_value(cell)
                    content = html.escape(str(value)) if value is not None else ''
                    style = cell_style(cell)
                    css = []
                    if isinstance(style, dict):
                        if style.get('bl'):
                            css.append('font-weight:700')
                        if style.get('it'):
                            css.append('font-style:italic')
                        if style.get('fs'):
                            try: css.append(f"font-size:{max(13, min(round(int(style['fs']) * 1.3), 32))}px")
                            except (ValueError, TypeError): pass
                        if style.get('ht') in (1, 'center'):
                            css.append('text-align:center')
                    classes = 'sheet-cell' if content else 'sheet-empty-cell'
                    cells.append(f'<td class="{classes}" style="{html.escape(";".join(css), quote=True)}">{content}</td>')
                row_meta = sheet.get('rowData', {})
                row_height = row_meta.get(str(r), {}).get('ah') if isinstance(row_meta, dict) else None
                row_style = f' style="height:{max(20, min(int(row_height), 300))}px"' if row_height else ''
                table_rows.append('<tr class="sheet-banner"' + row_style + '>' + ''.join(cells) + '</tr>' if has_bold_text else '<tr' + row_style + '>' + ''.join(cells) + '</tr>')
            grid = '<div class="sheet-grid-wrap"><table class="sheet-grid">' + colgroup + '<tbody>' + ''.join(table_rows) + '</tbody></table></div>'
        chapter_id = f'ch-{number}'
        active = ' is-active' if number == 1 else ''
        tabs.append(f'<button class="toc-link{active}" data-target="{chapter_id}" aria-controls="{chapter_id}" aria-expanded="{str(number == 1).lower()}"><span class="toc-num">{number}</span><span>{html.escape(chapter_title)}</span><span class="toc-chevron" aria-hidden="true">›</span></button>')
        sections.append(f'<div class="tpl-chapter{active}" id="{chapter_id}"><div class="tpl-chapter-header"><p class="kicker">CHAPTER {number}</p><h2 class="tpl-chapter-title">{html.escape(chapter_title)}</h2></div><div class="tpl-chapter-body">{grid}</div></div>')
    return ''.join(tabs), ''.join(sections)


def render_sheet_page(title: str, workbook: dict) -> str:
    title_html = html.escape(title)
    tabs, chapters = render_univer(json.dumps(workbook), title)
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="theme-color" content="#090909"><title>{title_html} — Novum</title><link rel="stylesheet" href="../../styles.css?v={stylesheet_version()}"></head><body><header class="site-header"><div class="container nav-wrap"><a class="brand" href="../../index.html">NOVUM</a><nav class="nav-pill" aria-label="Site navigation"><a class="nav-pill-link" href="../../index.html">LIBRARY</a></nav></div></header><div class="tpl-layout"><aside class="tpl-toc"><a class="tpl-back-btn" href="../../index.html">← Back</a><p class="tpl-toc-label">CHAPTERS</p><nav>{tabs}</nav></aside><main class="tpl-content"><div class="tpl-content-header"><h1>NOVUM</h1><h3 class="tpl-content-title">{title_html}</h3></div>{chapters}</main></div><script>document.querySelectorAll('.toc-link').forEach(button=>button.addEventListener('click',()=>{{document.querySelectorAll('.toc-link').forEach(link=>{{const active=link===button;link.classList.toggle('is-active',active);link.setAttribute('aria-expanded',String(active))}});document.querySelectorAll('.tpl-chapter').forEach(chapter=>chapter.classList.toggle('is-active',chapter.id===button.dataset.target))}}));const target=document.querySelector(location.hash);if(target&&target.classList.contains('tpl-chapter')){{const link=document.querySelector('[data-target="'+target.id+'"]');if(link)link.click()}}</script></body></html>'''



def render_page(title: str, chapters: list[dict[str, object]]) -> str:
    toc = []
    rendered_chapters = []

    for index, chapter in enumerate(chapters, start=1):
        active = " is-active" if index == 1 else ""
        chapter_title = str(chapter["title"])
        chapter_id = f'ch-{index}'
        expanded = str(index == 1).lower()
        hidden = '' if index == 1 else ' hidden'
        section_links = []
        body = []
        for section_index, section in enumerate(split_sections(chapter.get('tokens', [])), start=1):
            section_id = f'{chapter_id}-section-{section_index}'
            opened = index == 1 and section_index == 1
            section_title = html.escape(section['title'])
            section_links.append(
                f'<button class="toc-section-link" data-section="{section_id}" '
                f'aria-controls="{section_id}" aria-expanded="{str(opened).lower()}">'
                f'{section_title}</button>'
            )
            body.append(
                f'<details class="tpl-section" id="{section_id}"' + (' open' if opened else '') + '>'
                f'<summary><h3 class="tpl-chapter-subtitle">{section_title}</h3></summary>'
                f'<div class="tpl-section-body">{render_body(section["tokens"])}</div></details>'
            )
        toc.append(
            f'<button class="toc-link{active}" data-target="{chapter_id}" '
            f'aria-controls="{chapter_id}-subsections" aria-expanded="{expanded}">'
            f'<span class="toc-num">{index}</span><span>{html.escape(chapter_title)}</span>'
            f'<span class="toc-chevron" aria-hidden="true">›</span></button>'
            f'<div class="toc-subsections" id="{chapter_id}-subsections"{hidden}>'
            + ''.join(section_links) + '</div>'
        )

        rendered_chapters.append(
            f'<div class="tpl-chapter{active}" id="ch-{index}">'
            f'<div class="tpl-chapter-header"><p class="kicker">CHAPTER {index}</p>'
            f'<h2 class="tpl-chapter-title">{html.escape(chapter_title)}</h2></div>'
            f'<div class="tpl-chapter-body">{"".join(body) or "<p>This chapter is empty.</p>"}</div>'
            "</div>"
        )

    title_html = html.escape(title)
    return f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#090909">
  <title>{title_html} — Novum</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Manrope:wght@200;400;500;700;800&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="../../styles.css?v={stylesheet_version()}">
  <script>
    window.MathJax = {{
      tex: {{ inlineMath: [['\\\\(', '\\\\)']], displayMath: [['\\\\[', '\\\\]']] }},
      options: {{ skipHtmlTags: ['script', 'noscript', 'style', 'textarea', 'pre', 'code'] }}
    }};
  </script>
  <script defer src="https://cdn.jsdelivr.net/npm/mathjax@3.2.2/es5/tex-chtml.js"></script>
</head>
<body>
    <header class="site-header"><div class="container nav-wrap">
        <a class="brand" href="../../index.html">NOVUM</a>
        <nav class="nav-pill" aria-label="Site navigation"><a class="nav-pill-link" href="../../index.html">LIBRARY</a></nav>
    </div></header>
    <div class="tpl-layout">
        <aside class="tpl-toc"><a class="tpl-back-btn" href="../../index.html">← Back</a>
            <p class="tpl-toc-label">CHAPTERS</p><nav>{"".join(toc)}</nav>
    </aside>
        <main class="tpl-content"><div class="tpl-content-header">
            <h1>NOVUM</h1><h3 class="tpl-content-title">{title_html}</h3>
        </div>{"".join(rendered_chapters)}</main>
  </div>
  <script src="../../chapter-viewer.js?v={stylesheet_version()}"></script>
</body>
</html>
'''


def render_ephesians_page() -> str:
    script_root = Path(__file__).resolve().parent
    bsb_chapters = json.loads((script_root / 'data-novum' / 'ephesians-bsb.json').read_text(encoding='utf-8'))
    analysis_notes = json.loads((script_root / 'data-novum' / 'ephesians-1-analysis.json').read_text(encoding='utf-8'))
    analysis_notes.extend(json.loads((script_root / 'data-novum' / 'ephesians-2-6-analysis.json').read_text(encoding='utf-8')))
    roadmap = json.loads((script_root / 'data-codex' / 'ephesians-roadmap.json').read_text(encoding='utf-8'))
    chapter_buttons = ''.join(
        f'<button class="toc-section-link ephesians-chapter-link" data-chapter="{index}" aria-current="{"page" if index == 1 else "false"}">Chapter {index}</button>'
        for index in range(1, 7)
    )
    roadmap_cards = ''.join(
        f'<article class="ephesians-roadmap-stop ephesians-roadmap-stop-{index}"><span class="ephesians-roadmap-node" aria-hidden="true"></span>'
        f'<p class="ephesians-roadmap-number">{index:02d}</p><h3>{html.escape(str(item["title"]))}</h3>'
        f'<p>{html.escape(str(item["summary"]))}</p><button class="ephesians-roadmap-open" data-chapter="{index}">Open chapter →</button></article>'
        for index, item in enumerate(roadmap['chapters'], 1)
    )
    trail_height = len(roadmap['chapters']) * 180
    trail_segments = ['M 50 0 C 50 35, 50 55, 50 90']
    for index in range(len(roadmap['chapters']) - 1):
        y = (index + 1) * 180 + 90
        side = 42 if index % 2 == 0 else -42
        trail_segments.append(f'C {50 + side} {y - 115}, {50 + side} {y - 65}, 50 {y}')
    roadmap_markup = (
        '<section class="ephesians-overview is-active" data-chapter-panel="0">'
        '<p class="kicker">THE LETTER AT A GLANCE</p>'
        f'<div class="ephesians-overview-intro"><p>{html.escape(str(roadmap["intro"]))}</p></div>'
        '<div class="ephesians-roadmap" aria-label="Ephesians chapter roadmap">'
        f'<svg class="ephesians-roadmap-trail" viewBox="0 0 100 {trail_height}" preserveAspectRatio="none" aria-hidden="true"><path d="{" ".join(trail_segments)}"/></svg>'
        f'{roadmap_cards}</div></section>'
    )
    cards_by_chapter = {index: {'left': [], 'right': []} for index in range(1, 7)}
    for note in analysis_notes:
        chapter = int(note.get('chapter', 1))
        side = note.get('side') if note.get('side') in ('left', 'right') else 'left'
        sources = ''.join(
            f'<a href="{html.escape(str(source["url"]), quote=True)}" target="_blank" rel="noopener">{html.escape(str(source["label"]))} ↗</a>'
            for source in note.get('sources', [])
        )
        category = html.escape(str(note['category']), quote=True)
        source_markup = f'<div class="ephesians-note-sources">{sources}</div>' if sources else ''
        cards_by_chapter[chapter][side].append(
            f'<article class="ephesians-note ephesians-analysis-note" data-analysis-category="{category}" '
            f'data-note-verse="{int(note["verse"])}">'
            f'<span class="ephesians-note-ref">{chapter}:{int(note["verse"])} · {html.escape(str(note["category"]).replace("-", " "))}</span>'
            f'<p>{html.escape(str(note["text"]))}</p>{source_markup}</article>'
        )
    notes_by_chapter = {
        index: [
            f'<aside class="ephesians-notes ephesians-notes-{side}" aria-label="Analysis for Ephesians {index}">{"".join(cards_by_chapter[index][side])}</aside>'
            for side in ('left', 'right')
        ]
        for index in range(1, 7)
    }
    rendered_chapters = []
    for index, chapter in enumerate(bsb_chapters, 1):
        verse_markup = ''.join(
            f'<h3 class="ephesians-passage-heading">{html.escape(str(item["heading"]))}</h3>' if 'heading' in item else
            f'<p class="ephesians-verse" id="ephesians-{index}-{item["verse"]}"><sup>{item["verse"]}</sup>{html.escape(str(item["text"]))}</p>'
            for item in chapter
        )
        chapter_nav = (
            '<div class="ephesians-page-nav">'
            f'<button class="ephesians-page-button" data-page-direction="-1"{" disabled" if index == 1 else ""}>← Previous chapter</button>'
            f'<span>Chapter {index} of 6</span>'
            f'<button class="ephesians-page-button" data-page-direction="1"{" disabled" if index == 6 else ""}>Next chapter →</button>'
            '</div>'
        )
        analysis_controls = (
            f'<section class="ephesians-analysis" aria-label="Chapter {index} analysis">'
            f'<p class="ephesians-analysis-label">ANALYSIS · EPHESIANS {index}</p>'
            '<div class="ephesians-analysis-controls" role="group" aria-label="Toggle analysis notes">'
            '<button class="ephesians-analysis-button" data-analysis-toggle="all" aria-pressed="true">All</button>'
            '<button class="ephesians-analysis-button" data-analysis-toggle="etymology" aria-pressed="false">Etymology</button>'
            '<button class="ephesians-analysis-button" data-analysis-toggle="doctrine" aria-pressed="false">Doctrine</button>'
            '<button class="ephesians-analysis-button" data-analysis-toggle="context" aria-pressed="false">Context</button>'
            '<button class="ephesians-analysis-button" data-analysis-toggle="cross-references" aria-pressed="false">Cross-references</button>'
            '</div></section>'
        )
        rendered_chapters.append(
            f'<section class="ephesians-reader-chapter" data-chapter-panel="{index}" hidden>'
            f'<div class="ephesians-reader-grid">{notes_by_chapter[index][0]}'
            f'<main class="ephesians-scripture"><p class="kicker">CHAPTER {index} · BSB</p><h2>Ephesians {index}</h2>'
            f'{chapter_nav}{analysis_controls}<div class="ephesians-scripture-text">{verse_markup}</div>'
            f'<p class="ephesians-bsb-credit">Berean Standard Bible (BSB). This text is dedicated to the public domain. '
            f'<a href="https://berean.bible/terms.htm" target="_blank" rel="noopener">Source and terms ↗</a></p>'
            f'</main>{notes_by_chapter[index][1]}</div></section>'
        )
    chapters_markup = roadmap_markup + ''.join(rendered_chapters)
    title = 'BIBLIOLOGY - BOOK OF EPHESIANS'
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="theme-color" content="#090909"><title>Book of Ephesians — Novum</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=Manrope:wght@200;400;500;700;800&display=swap" rel="stylesheet"><link rel="stylesheet" href="../../styles.css?v={stylesheet_version()}"></head><body>
<header class="site-header"><div class="container nav-wrap"><a class="brand" href="../../index.html">NOVUM</a><nav class="nav-pill" aria-label="Site navigation"><a class="nav-pill-link" href="../../index.html">LIBRARY</a></nav></div></header>
<div class="tpl-layout"><aside class="tpl-toc"><a class="tpl-back-btn" href="../../index.html">← Back</a><p class="tpl-toc-label">CHAPTERS</p><nav><button class="toc-link is-active" aria-expanded="true"><span class="toc-num">1</span><span>Chapters</span><span class="toc-chevron" aria-hidden="true">›</span></button><div class="toc-subsections"><button class="toc-section-link ephesians-overview-link" data-chapter="0" aria-current="page">Overview</button>{chapter_buttons}</div></nav></aside>
<main class="tpl-content"><div class="tpl-content-header"><h1>NOVUM</h1><h3 class="tpl-content-title">{title}</h3></div>{chapters_markup}</main></div>
<script>
let current=0;
function positionNotes() {{
  if(current===0)return;
  const panel=document.querySelector('[data-chapter-panel="'+current+'"]');
  if(!panel||panel.hidden)return;
  const grid=panel.querySelector('.ephesians-reader-grid');
  const gridTop=grid.getBoundingClientRect().top;
  ['left','right'].forEach(side=>{{
    const aside=panel.querySelector('.ephesians-notes-'+side);
    let lastBottom=0;
    Array.from(aside.querySelectorAll('.ephesians-note:not([hidden])')).sort((a,b)=>Number(a.dataset.noteVerse)-Number(b.dataset.noteVerse)).forEach(note=>{{
      const verse=panel.querySelector('#ephesians-'+current+'-'+note.dataset.noteVerse);
      if(!verse)return;
      const verseTop=verse.getBoundingClientRect().top-gridTop;
      const noteTop=Math.max(verseTop,lastBottom+24);
      note.style.top=noteTop+'px';
      lastBottom=noteTop+note.offsetHeight;
    }});
  }});
}}
function showChapter(number) {{
  current=Math.max(0,Math.min(6,number));
  document.querySelectorAll('[data-chapter-panel]').forEach(panel=>{{const active=Number(panel.dataset.chapterPanel)===current;panel.hidden=!active;panel.classList.toggle('is-active',active)}});
  document.querySelectorAll('.ephesians-chapter-link').forEach(link=>link.setAttribute('aria-current',String(Number(link.dataset.chapter)===current?'page':'false')));
  document.querySelector('.ephesians-overview-link').setAttribute('aria-current',String(current===0?'page':'false'));
  document.querySelectorAll('.ephesians-page-button').forEach(button=>{{const direction=Number(button.dataset.pageDirection);button.disabled=(direction<0&&current===1)||(direction>0&&current===6)}});
  requestAnimationFrame(positionNotes);
}}
document.querySelectorAll('.ephesians-chapter-link').forEach(link=>link.addEventListener('click',()=>showChapter(Number(link.dataset.chapter))));
document.querySelectorAll('.ephesians-overview-link,.ephesians-roadmap-open').forEach(link=>link.addEventListener('click',()=>showChapter(Number(link.dataset.chapter))));
document.querySelectorAll('.ephesians-page-button').forEach(button=>button.addEventListener('click',()=>showChapter(current+Number(button.dataset.pageDirection))));
document.querySelectorAll('.ephesians-analysis-button').forEach(button=>button.addEventListener('click',()=>{{
  const panel=button.closest('[data-chapter-panel]');
  const category=button.dataset.analysisToggle;
  if(category==='all'){{
    const active=button.getAttribute('aria-pressed')!=='true';
    panel.querySelectorAll('.ephesians-analysis-button').forEach(control=>control.setAttribute('aria-pressed',String(control===button&&active)));
    panel.querySelectorAll('.ephesians-analysis-note').forEach(note=>note.hidden=!active);
  }}else{{
    const active=button.getAttribute('aria-pressed')!=='true';
    panel.querySelectorAll('.ephesians-analysis-button[data-analysis-toggle="all"]').forEach(control=>control.setAttribute('aria-pressed','false'));
    panel.querySelectorAll('.ephesians-analysis-button:not([data-analysis-toggle="all"])').forEach(control=>control.setAttribute('aria-pressed',String(control===button&&active)));
    panel.querySelectorAll('.ephesians-analysis-note').forEach(note=>note.hidden=!active||note.dataset.analysisCategory!==category);
  }}
  requestAnimationFrame(positionNotes);
}}));
window.addEventListener('resize',positionNotes);
if(document.fonts&&document.fonts.ready)document.fonts.ready.then(positionNotes);
showChapter(0);
</script></body></html>'''


def render_bible_book_page(book: dict[str, object]) -> str:
    script_root = Path(__file__).resolve().parent
    data_path = script_root / 'data-novum' / str(book['file'])
    book_data = json.loads(data_path.read_text(encoding='utf-8'))
    chapters = book_data['chapters']
    chapter_links = ''.join(
        f'<button class="toc-section-link bible-chapter-link" data-chapter="{number}" aria-current="{"page" if number == 1 else "false"}">Chapter {number}</button>'
        for number in range(1, len(chapters) + 1)
    )
    rendered = []
    for number, verses in enumerate(chapters, 1):
        verse_markup = ''.join(
            f'<p class="bible-verse"><sup>{int(verse["verse"])}</sup>{html.escape(str(verse["text"]))}</p>'
            for verse in verses
        )
        navigation = (
            '<div class="ephesians-page-nav">'
            f'<button class="bible-page-button" data-direction="-1"{" disabled" if number == 1 else ""}>← Previous chapter</button>'
            f'<span>Chapter {number} of {len(chapters)}</span>'
            f'<button class="bible-page-button" data-direction="1"{" disabled" if number == len(chapters) else ""}>Next chapter →</button>'
            '</div>'
        )
        rendered.append(
            f'<section class="bible-reader-chapter" data-bible-chapter="{number}"{"" if number == 1 else " hidden"}>'
            '<div class="ephesians-reader-grid"><aside class="ephesians-notes" aria-hidden="true"></aside>'
            f'<main class="ephesians-scripture"><p class="kicker">{html.escape(str(book["testament"]))} · BSB</p>'
            f'<h2>{html.escape(str(book["name"]))} {number}</h2>{navigation}'
            f'<div class="bible-scripture-text">{verse_markup}</div>'
            '<p class="ephesians-bsb-credit">Berean Standard Bible (BSB), public domain. '
            '<a href="https://berean.bible/terms.htm" target="_blank" rel="noopener">Source and terms ↗</a></p>'
            '</main><aside class="ephesians-notes" aria-hidden="true"></aside></div></section>'
        )
    title = html.escape(str(book['name']))
    title_upper = html.escape(f"{book['testament']} · {book['type']}")
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="theme-color" content="#090909"><title>{title} — Novum</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=Manrope:wght@200;400;500;700;800&display=swap" rel="stylesheet"><link rel="stylesheet" href="../../styles.css?v={stylesheet_version()}"></head><body>
<header class="site-header"><div class="container nav-wrap"><a class="brand" href="../../index.html">NOVUM</a><nav class="nav-pill" aria-label="Site navigation"><a class="nav-pill-link" href="../../index.html">LIBRARY</a></nav></div></header>
<div class="tpl-layout"><aside class="tpl-toc"><a class="tpl-back-btn" href="../../index.html">← Back</a><p class="tpl-toc-label">CHAPTERS</p><nav class="bible-toc-nav"><button class="toc-link is-active" aria-expanded="true"><span class="toc-num">1</span><span>CHAPTERS</span><span class="toc-chevron" aria-hidden="true">›</span></button><div class="toc-subsections">{chapter_links}</div></nav></aside>
<main class="tpl-content"><div class="tpl-content-header"><h1>NOVUM</h1><h3 class="tpl-content-title">BIBLIOLOGY - BOOK OF {title.upper()}</h3><p class="bible-book-type">{title_upper}</p></div>{''.join(rendered)}</main></div>
<script>
let currentChapter=1;
function showBibleChapter(number){{
  currentChapter=Math.max(1,Math.min({len(chapters)},number));
  document.querySelectorAll('[data-bible-chapter]').forEach(panel=>panel.hidden=Number(panel.dataset.bibleChapter)!==currentChapter);
  document.querySelectorAll('.bible-chapter-link').forEach(link=>link.setAttribute('aria-current',String(Number(link.dataset.chapter)===currentChapter?'page':'false')));
  document.querySelectorAll('.bible-page-button').forEach(button=>{{const direction=Number(button.dataset.direction);button.disabled=(direction<0&&currentChapter===1)||(direction>0&&currentChapter==={len(chapters)})}});
  window.scrollTo({{top:0,behavior:'smooth'}});
}}
document.querySelectorAll('.bible-chapter-link').forEach(link=>link.addEventListener('click',()=>showBibleChapter(Number(link.dataset.chapter))));
document.querySelectorAll('.bible-page-button').forEach(button=>button.addEventListener('click',()=>showBibleChapter(currentChapter+Number(button.dataset.direction))));
</script></body></html>'''


def build(source_root: Path, output_root: Path) -> int:
    if not source_root.is_dir():
        raise SystemExit(f"Source folder not found: {source_root}")

    if output_root.exists():
        shutil.rmtree(output_root)
    output_root.mkdir(parents=True)
    assets = Path(__file__).resolve().parents[1]
    bible_books = json.loads((assets / 'scripts' / 'data-novum' / 'bible-books.json').read_text(encoding='utf-8'))
    output_scripts = output_root / 'scripts'
    output_scripts.mkdir()
    for name in ('styles.css', 'shared-compaulo.css'):
        shutil.copy2(assets / name, output_root / name)
    shutil.copy2(assets / 'scripts' / 'chapter-viewer.js', output_root / 'chapter-viewer.js')
    shutil.copy2(assets / 'globe-explorer.css', output_root / 'globe-explorer.css')
    for name in ('globe.js', 'globe-explorer.js'):
        shutil.copy2(assets / 'scripts' / name, output_scripts / name)
    shutil.copy2(assets / 'scripts' / 'data-novum' / 'novum-globe-data.js', output_scripts / 'novum-globe-data.js')
    shutil.copytree(assets / 'globe-assets', output_root / 'globe-assets')

    categories = {}
    for path in source_root.iterdir():
        if path.is_dir() and path.name.startswith("Novum - "):
            category = path.name.removeprefix("Novum - ").strip()
            categories[category.casefold()] = (category, path)
    categories = sorted(categories.values(), key=lambda item: item[0].casefold())
    if not categories:
        raise SystemExit(f"No 'Novum - X' category folders found under: {source_root}")

    accordions = []
    total_pages = 0
    for category_index, (category, category_dir) in enumerate(categories, start=1):
        category_slug = slugify(category)
        note_files = sorted(
            category_dir.rglob("*.md"),
            key=lambda path: path.as_posix().casefold(),
        )
        cards = []
        book_sheet_cards = []
        general_cards = []
        sheet_cards = []

        for note_path in note_files:
            stem = note_path.stem
            card_title = re.sub(r"^[^-]+\s*-\s*", "", stem, count=1).strip() or stem
            if card_title.casefold() == "template":
                continue
            relative_stem = note_path.relative_to(category_dir).with_suffix("")
            note_slug = "-".join(slugify(part) for part in relative_stem.parts).strip("-")
            if not note_slug:
                continue
            output_path = output_root / "pages" / category_slug / f"{note_slug}.html"
            output_path.parent.mkdir(parents=True, exist_ok=True)

            chapters = parse_chapters(strip_frontmatter(note_path.read_text(encoding="utf-8")), card_title)
            is_ephesians_note = category.casefold() == 'bibliology' and card_title.casefold() == 'book of ephesians'
            output_path.write_text(render_ephesians_page() if is_ephesians_note else render_page(stem.upper(), chapters), encoding="utf-8")

            href = quote(f"pages/{category_slug}/{note_slug}.html", safe="/-")
            if category.casefold() == 'bibliology':
                book_match = re.match(r'^books? of\s+(.+)$', card_title, re.IGNORECASE)
                if not book_match:
                    general_cards.append(f'<a class="course-card" href="{html.escape(href, quote=True)}"><h3>{html.escape(card_title)}</h3></a>')
            else:
                cards.append(
                    f'<a class="course-card" href="{html.escape(href, quote=True)}">'
                    f'<h3>{html.escape(card_title)}</h3></a>'
                )
            total_pages += 1

        univer_files = sorted(category_dir.rglob('*.univer'), key=lambda path: path.as_posix().casefold())
        for sheet_path in univer_files:
            relative_stem = sheet_path.relative_to(category_dir).with_suffix('')
            sheet_slug = '-'.join(slugify(part) for part in relative_stem.parts).strip('-')
            if not sheet_slug:
                continue
            try:
                workbook = json.loads(sheet_path.read_text(encoding='utf-8'))
            except (OSError, json.JSONDecodeError):
                workbook = {}
            output_path = output_root / 'pages' / category_slug / f'{sheet_slug}-sheet.html'
            output_path.parent.mkdir(parents=True, exist_ok=True)
            sheet_title = re.sub(r'^[^-]+\s*-\s*', '', sheet_path.stem, count=1).strip() or sheet_path.stem
            output_path.write_text(render_sheet_page(sheet_title.upper(), workbook), encoding='utf-8')
            href = quote(f'pages/{category_slug}/{sheet_slug}-sheet.html', safe='/-')
            linked_book_tabs = []
            if category.casefold() == 'bibliology' and isinstance(workbook, dict):
                sheets = workbook.get('sheets', {})
                order = workbook.get('sheetOrder', list(sheets) if isinstance(sheets, dict) else [])
                for tab_index, tab_id in enumerate(order, 1):
                    tab = sheets.get(tab_id, {}) if isinstance(sheets, dict) else {}
                    tab_name = str(tab.get('name', ''))
                    prefix = 'Bibliology - Book of '
                    if tab_name.casefold().startswith(prefix.casefold()):
                        book_title = tab_name[len(prefix):].strip()
                        if book_title:
                            book_href = f'{href}#sheet-{tab_index}'
                            book_sheet_cards.append(f'<a class="course-card sheet-card" href="{html.escape(book_href, quote=True)}"><h3>{html.escape(book_title)} Sheet</h3></a>')
                            linked_book_tabs.append(tab_index)
            sheet_book_match = re.match(r'^Bibliology\s*-\s*Books? of\s+(.+)$', sheet_title, re.IGNORECASE)
            if category.casefold() == 'bibliology' and sheet_book_match:
                book_title = sheet_book_match.group(1).strip()
                book_sheet_cards.append(f'<a class="course-card sheet-card" href="{html.escape(href, quote=True)}"><h3>{html.escape(book_title)} Sheet</h3></a>')
            elif not linked_book_tabs:
                sheet_cards.append(f'<a class="course-card sheet-card" href="{html.escape(href, quote=True)}"><h3>{html.escape(sheet_title)}</h3></a>')

        if category.casefold() == 'bibliology':
            testament_groups = []
            for testament in ('Old Testament', 'New Testament'):
                type_groups = []
                testament_books = [book for book in bible_books if book['testament'] == testament]
                for book_type in dict.fromkeys(book['type'] for book in testament_books):
                    type_books = [book for book in testament_books if book['type'] == book_type]
                    type_cards = []
                    for book in type_books:
                        if book['name'] == 'Ephesians':
                            filename = 'bibliology-book-of-ephesians.html'
                            page = output_root / 'pages' / category_slug / filename
                            page.parent.mkdir(parents=True, exist_ok=True)
                            page.write_text(render_ephesians_page(), encoding='utf-8')
                        else:
                            filename = f"bible-{book['slug']}.html"
                            page = output_root / 'pages' / category_slug / filename
                            page.parent.mkdir(parents=True, exist_ok=True)
                            page.write_text(render_bible_book_page(book), encoding='utf-8')
                        href = quote(f'pages/{category_slug}/{filename}', safe='/-')
                        type_cards.append(f'<a class="bible-book-link" href="{html.escape(href, quote=True)}">{html.escape(book["name"])}</a>')
                    type_groups.append(
                        f'<section class="bible-type-group"><h4>{html.escape(book_type)}</h4>'
                        f'<div class="course-grid bible-book-grid">{"".join(type_cards)}</div></section>'
                    )
                testament_code = 'ot' if testament == 'Old Testament' else 'nt'
                testament_groups.append(
                    f'<div class="bible-testament-panel" id="bible-books-{testament_code}" hidden>'
                    f'<div class="bible-type-grid">{"".join(type_groups)}</div></div>'
                )
            content_groups = [
                '<section class="library-subsection bible-library-subsection"><h3 class="library-subsection-title">Bible Books</h3>'
                '<div class="bible-testament-buttons" role="group" aria-label="Choose testament">'
                '<button class="course-card bible-testament-button" aria-expanded="false" aria-controls="bible-books-ot"><h3>OT</h3></button>'
                '<button class="course-card bible-testament-button" aria-expanded="false" aria-controls="bible-books-nt"><h3>NT</h3></button>'
                '</div>' + ''.join(testament_groups) + '</section>'
            ]
            content_groups.append(f'<section class="library-subsection"><h3 class="library-subsection-title">General</h3><div class="course-grid lab-accord-grid">{"".join(general_cards) or "<p class=\'course-empty\'>No General items yet.</p>"}</div></section>')
            groups = content_groups
            if sheet_cards:
                groups.append(f'<section class="library-subsection"><h3 class="library-subsection-title">Sheets</h3><div class="course-grid lab-accord-grid">{"".join(sheet_cards)}</div></section>')
            if book_sheet_cards:
                groups.append(f'<section class="library-subsection"><h3 class="library-subsection-title">Book Sheets</h3><div class="course-grid lab-accord-grid">{"".join(book_sheet_cards)}</div></section>')
            content = ''.join(groups)
        elif sheet_cards:
            content = f'<section class="library-subsection"><h3 class="library-subsection-title">Notes</h3><div class="course-grid lab-accord-grid">{"".join(cards) or "<p class=\'course-empty\'>No notes yet.</p>"}</div></section><section class="library-subsection"><h3 class="library-subsection-title">Sheets</h3><div class="course-grid lab-accord-grid">{"".join(sheet_cards)}</div></section>'
        else:
            content = f'<div class="course-grid lab-accord-grid">{"".join(cards) or f"<p class=\'course-empty\'>No {html.escape(category)} notes yet.</p>"}</div>'

        accordions.append(
            f'<div class="lab-accord-item"><button class="lab-accord-header" aria-expanded="false">'
            f'<span class="lab-accord-num">{category_index:02d}</span>'
            f'<span class="lab-accord-title">{html.escape(category.upper())}</span>'
            f'<span class="lab-accord-chevron" aria-hidden="true">›</span></button>'
            f'<div class="lab-accord-body"><div class="lab-accord-inner">'
            f'{content}'
            f'</div></div></div>'
        )

    index = f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#090909">
  <meta name="description" content="A living library of Christian theology notes and chapter summaries.">
  <title>Novum — Christian Studies</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Manrope:wght@200;400;500;700;800&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="styles.css?v={stylesheet_version()}">
  <link rel="stylesheet" href="globe-explorer.css?v={stylesheet_version()}">
</head>
<body>
    <header class="site-header"><div class="container nav-wrap">
        <a class="brand" href="#top">NOVUM</a>
        <nav class="nav-pill" aria-label="Site navigation"><a class="nav-pill-link" href="#top">LIBRARY</a></nav>
    </div></header>
    <main id="top"><section class="section reveal" style="padding-top:12rem;">
        <div class="container">
            <p class="kicker">CHRISTIAN STUDIES EXPLORER</p>
            <h1>NOVUM</h1>
            <p class="lead" style="margin-bottom:3.5rem;">A growing collection of notes across Christian theology. Pick a category to explore.</p>
            <div class="lab-accordion">{''.join(accordions)}</div>
        </div>
    </section></main>
    <section id="come-to-life" class="section novum-atlas-section reveal">
        <div class="container">
            <p class="kicker">NOVUM ATLAS</p>
            <h2 class="section-title">COME TO LIFE</h2>
            <p class="section-intro">Explore the people, places, and journeys behind biblical history.</p>
        </div>
        <div id="globe-section" aria-label="Interactive globe">
            <div id="globe-wrap"></div>
        </div>
        <div class="novum-globe-action">
            <a class="cortex-fullscreen-link" href="index.html#globe-fullscreen" target="_blank" rel="noopener">Explore the atlas ↗</a>
        </div>
    </section>
  <script>
        document.addEventListener('click', function(e) {{
            const link = e.target.closest('a[href]');
            if (!link) return;
            const href = link.getAttribute('href');
            if (!href || href.charAt(0) === '#' || link.target === '_blank' || href.indexOf('://') !== -1) return;
            e.preventDefault();
            document.body.classList.add('page-transitioning');
            setTimeout(function() {{ window.location.href = href; }}, 300);
        }}, true);

        document.querySelectorAll('.lab-accord-header').forEach((button) => {{
            button.addEventListener('click', () => {{
                const item = button.closest('.lab-accord-item');
                const open = item.classList.contains('is-open');
                item.classList.toggle('is-open', !open);
                button.setAttribute('aria-expanded', String(!open));
            }});
        }});

        document.querySelectorAll('.bible-testament-button').forEach((button) => {{
            button.addEventListener('click', () => {{
                const opening = button.getAttribute('aria-expanded') !== 'true';
                document.querySelectorAll('.bible-testament-button').forEach((control) => control.setAttribute('aria-expanded', 'false'));
                document.querySelectorAll('.bible-testament-panel').forEach((panel) => panel.hidden = true);
                if (opening) {{
                    button.setAttribute('aria-expanded', 'true');
                    document.getElementById(button.getAttribute('aria-controls')).hidden = false;
                }}
            }});
        }});

        const observer = new IntersectionObserver((entries) => entries.forEach((entry) => {{
            entry.isIntersecting
                ? entry.target.classList.add('is-visible')
                : entry.target.classList.remove('is-visible');
        }}), {{ threshold: 0.1, rootMargin: '0px 0px -40px 0px' }});
        document.querySelectorAll('.reveal').forEach((element) => observer.observe(element));
  </script>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/106/three.min.js"></script>
  <script src="https://d3js.org/d3-geo.v1.min.js"></script>
  <script src="globe-assets/libs/THREE.MeshLine.js"></script>
  <script src="globe-assets/libs/orbit-controls.js"></script>
  <script src="scripts/novum-globe-data.js"></script>
  <script src="scripts/globe-explorer.js"></script>
  <script src="scripts/globe.js"></script>
</body>
</html>
'''
    (output_root / "index.html").write_text(index, encoding="utf-8")
    print(f"Built {total_pages} note page(s) in {len(categories)} category/categories: {output_root}")
    return total_pages


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_folder", type=Path)
    parser.add_argument("output_folder", type=Path)
    args = parser.parse_args()
    build(args.source_folder, args.output_folder)
