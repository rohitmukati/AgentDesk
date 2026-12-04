"""Turn a finished answer (markdown + sources) into a downloadable PDF / DOCX / PPTX / CSV / MD file."""
from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

FORMATS = ("pdf", "docx", "pptx", "csv", "md")
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "csv": "text/csv; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
}

# ── What did the user ask for? ────────────────────────────────────────────────
_FORMAT_PATTERNS = {
    "pdf": re.compile(r"\bpdf\b", re.I),
    "docx": re.compile(r"\b(docx|word(?:\s+(?:document|file|format))?|microsoft\s+word)\b", re.I),
    "pptx": re.compile(r"\b(pptx?|powerpoint|power\s*point|slides?|slide\s*deck|presentation|deck)\b", re.I),
    "csv": re.compile(r"\b(csv|excel|spreadsheet)\b", re.I),
    "md": re.compile(r"\b(md|markdown)\b", re.I),
}

# Mentioning a format is not enough (for example, "what is a PDF?"). Require
# an output action close to the format, or wording such as "in PDF format".
_REQUEST_ACTION_BEFORE = re.compile(
    r"\b(make|create|generate|export|download|attach|provide|give|send|deliver|prepare|save|write|produce|convert|output|need|want|bana\w*|banakar|chahiye|taiyar\w*)\b",
    re.I,
)
_REQUEST_ACTION_AFTER = re.compile(
    r"\b(bana\w*|banakar|de|do|dedo|chahiye|bhej\w*|nikal\w*|taiyar\w*|download|export|generate|create|make|please)\b",
    re.I,
)
_TOPIC_GAP = re.compile(r"\b(about|regarding|definition|meaning|versus|vs|of|between)\b|[.!?;\n]", re.I)
_EXPLICIT_FORMAT_PHRASE = re.compile(
    r"\b(?:in|as|into|to)\s+(?:a\s+)?(?:pdf|docx|word(?:\s+(?:document|file|format))?|microsoft\s+word|pptx?|powerpoint|power\s*point|slides?|slide\s*deck|presentation|deck|csv|excel|spreadsheet|md|markdown)\b",
    re.I,
)


def _format_was_requested(text: str, pattern: re.Pattern[str]) -> bool:
    if _EXPLICIT_FORMAT_PHRASE.search(text):
        # Only count the phrase if it points at this format, not some other format.
        phrase_match = _EXPLICIT_FORMAT_PHRASE.search(text)
        if phrase_match and pattern.search(phrase_match.group(0)):
            return True

    for format_match in pattern.finditer(text):
        prefix = text[max(0, format_match.start() - 90):format_match.start()]
        for action in _REQUEST_ACTION_BEFORE.finditer(prefix):
            gap = prefix[action.end():]
            if len(gap.split()) <= 6 and not _TOPIC_GAP.search(gap):
                return True

        suffix = text[format_match.end():format_match.end() + 60]
        for action in _REQUEST_ACTION_AFTER.finditer(suffix):
            gap = suffix[:action.start()]
            if len(gap.split()) <= 5 and not _TOPIC_GAP.search(gap):
                return True

    return False


# A file name such as "squares.csv" or "report.pdf" is not a request for that export format.
_FILENAME = re.compile(r"[\w\-\\/]+\.(?:pdf|docx?|pptx?|csv|xlsx?|md)\b", re.I)


def detect_export_formats(query: str) -> list[str]:
    text = _FILENAME.sub(" ", query or "")
    return [fmt for fmt, pattern in _FORMAT_PATTERNS.items() if _format_was_requested(text, pattern)]


_FORMAT_ONLY_STOP_WORDS = {
    "a", "an", "and", "as", "also", "can", "could", "do", "for", "from", "give", "i", "in", "you", "your", "would",
    "it", "just", "me", "my", "now", "of", "please", "same", "then", "the", "this", "that",
    "to", "into", "convert", "converted", "make", "made", "create", "generate", "reformat", "change", "turn",
    "export", "download", "provide", "send", "need", "want", "prepare", "deliver",
    "attach", "save", "format", "file", "document", "report", "answer", "content", "response", "text",
    "result", "copy", "one", "version", "previous", "prior",
    "earlier", "above", "existing", "word", "docx", "pdf", "ppt", "pptx", "powerpoint", "slides",
    "deck", "csv", "excel", "spreadsheet", "md", "markdown", "bana", "de", "do", "dedo",
}


def is_format_only_request(query: str) -> bool:
    """True only when a message asks to re-export existing work, not to research a new topic."""
    text = (query or "").strip().lower()
    if not detect_export_formats(text):
        return False
    # A new research/content request must continue through the agent even if it names a format.
    if re.search(r"\b(research|search|browse|look\s+up|find|explain|describe|compare|analy[sz]e|summari[sz]e|" 
                 r"investigate|fact[- ]?check|what\s+is|who\s+is|tell\s+me\s+about|write\s+about)\b", text, re.I):
        return False
    # Remove format names and ordinary conversion wording. Any remaining topic words mean this is
    # not a pure conversion request (e.g. "research AI engineering and give me a PDF").
    residual = re.sub(
        r"\b(?:microsoft\s+word|word(?:\s+(?:document|file|format))?|docx|pdf|pptx?|powerpoint|power\s*point|"
        r"slides?|slide\s*deck|presentation|deck|csv|excel|spreadsheet|md|markdown)\b", " ", text, flags=re.I,
    )
    words = re.findall(r"[a-z]+", residual)
    return not [word for word in words if word not in _FORMAT_ONLY_STOP_WORDS]


def infer_export_title(query: str, markdown: str) -> str:
    """Prefer the report's heading over a follow-up instruction such as 'give me in DOCX'."""
    for block in parse_markdown(markdown):
        if block.kind == "h" and block.level == 1:
            candidate = plain(block.text)
            if candidate:
                return candidate[:80]
    return (plain(query).strip() or "Research report")[:80]


# A file with one of these extensions means the user's request for that export format was already met by the agent itself.
_FORMAT_EXTENSIONS = {"pdf": (".pdf",), "docx": (".docx",), "pptx": (".pptx",), "csv": (".csv", ".xlsx", ".xls"), "md": (".md",)}


def remaining_export_formats(formats: list[str], created_files: list[str] | None) -> list[str]:
    """Drop the formats the agent already delivered as a real file (so no second, redundant export card is offered)."""
    made = [str(path).lower() for path in (created_files or [])]
    return [fmt for fmt in formats if not any(path.endswith(_FORMAT_EXTENSIONS.get(fmt, ("\0",))) for path in made)]


# Formats the code sandbox can build as a real file (Excel for "csv"/"excel", PowerPoint, Word). PDF and Markdown it cannot.
_CODE_BUILDABLE = {"csv", "pptx", "docx"}


def export_hint(formats: list[str], code_tools: bool = False) -> str:
    if not formats:
        return ""
    if code_tools and _CODE_BUILDABLE & set(formats):
        # The agent can make the real file itself; telling it "just write the content, the app makes the file" made it
        # answer in chat with a table (and, for "Excel", give no .xlsx at all).
        return (
            "\n\n[Output note: the user wants a file. You have code tools, so build the real file with them (Excel -> .xlsx, "
            "PowerPoint -> .pptx, Word -> .docx; CSV -> .csv) and tell the user its file name. "
            "Only if the tools fail, write the full content as a clear answer instead; the app can export that.]"
        )
    lines = [
        "",
        "",
        "[Output note: the app turns your answer into the requested file automatically, so just write the "
        "full content and never say you cannot create files.",
    ]
    if "csv" in formats:
        lines.append("Include the key data as clear markdown table(s): consistent columns, one fact per row.")
    if "pptx" in formats:
        lines.append("Structure it for slides: short '## ' sections, each with 3-6 concise bullet points.")
    return " ".join(lines) + "]"


# ── Markdown → blocks ─────────────────────────────────────────────────────────
@dataclass
class Block:
    kind: str  # h, p, ul, ol, table, code, hr
    level: int = 0
    text: str = ""
    items: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [cell.strip() for cell in line.split("|")]


def parse_markdown(text: str) -> list[Block]:
    lines = (text or "").replace("\r\n", "\n").split("\n")
    blocks: list[Block] = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            blocks.append(Block("p", text=" ".join(part.strip() for part in paragraph)))
            paragraph.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            blocks.append(Block("code", text="\n".join(code)))
        elif not stripped:
            flush()
        elif re.match(r"^#{1,6}\s+", stripped):
            flush()
            level = len(stripped) - len(stripped.lstrip("#"))
            blocks.append(Block("h", level=level, text=stripped[level:].strip().rstrip("#").strip()))
        elif re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            flush()
            blocks.append(Block("hr"))
        elif "|" in stripped and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            flush()
            rows = [_split_row(stripped)]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_split_row(lines[i]))
                i += 1
            width = len(rows[0])
            blocks.append(Block("table", rows=[(r + [""] * width)[:width] for r in rows]))
            continue
        elif re.match(r"^([-*+•])\s+", stripped) or re.match(r"^\d+[.)]\s+", stripped):
            flush()
            ordered = bool(re.match(r"^\d+[.)]\s+", stripped))
            items: list[str] = []
            while i < len(lines):
                current = lines[i].strip()
                match = re.match(r"^(?:[-*+•]|\d+[.)])\s+(.*)$", current)
                if match:
                    items.append(match.group(1))
                elif current and items and lines[i].startswith((" ", "\t")):
                    items[-1] += " " + current
                else:
                    break
                i += 1
            blocks.append(Block("ol" if ordered else "ul", items=items))
            continue
        elif stripped.startswith(">"):
            paragraph.append(stripped.lstrip("> ").strip())
        else:
            paragraph.append(stripped)
        i += 1
    flush()
    return blocks


_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def plain(text: str) -> str:
    """Strip inline markdown for formats without rich text."""
    text = _LINK.sub(r"\1", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(?<![\w*])[*_](?!\s)(.+?)(?<!\s)[*_](?![\w*])", r"\1", text)
    return re.sub(r"`([^`]*)`", r"\1", text).strip()


def _title_heading_matches(heading: str, title: str) -> bool:
    candidate = plain(heading).strip().lower()
    desired = plain(title).strip().lower()
    return candidate == desired or (len(desired) >= 80 and candidate.startswith(desired))


def _rich(text: str) -> str:
    """Inline markdown -> reportlab paragraph markup."""
    placeholders: list[str] = []

    def keep(markup: str) -> str:
        placeholders.append(markup)
        return f"\x00{len(placeholders) - 1}\x00"

    text = _LINK.sub(lambda m: keep(f'<link href="{escape(m.group(2), {chr(34): "&quot;"})}" color="#1a5fb4">{escape(m.group(1))}</link>'), text)
    text = re.sub(r"`([^`]*)`", lambda m: keep(f'<font face="Courier">{escape(m.group(1))}</font>'), text)
    text = escape(text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"<b>\2</b>", text)
    text = re.sub(r"(?<![\w*])[*_](?!\s)(.+?)(?<!\s)[*_](?![\w*])", r"<i>\1</i>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: placeholders[int(m.group(1))], text)


def _has_sources_heading(blocks: list[Block]) -> bool:
    return any(b.kind == "h" and re.match(r"(sources?|references?)\b", b.text, re.I) for b in blocks)


# ── MD ────────────────────────────────────────────────────────────────────────
def build_md(title: str, markdown: str, sources: list[dict]) -> bytes:
    out = markdown.strip()
    if not out.lstrip().startswith("# "):
        out = f"# {title}\n\n{out}"
    if sources and not _has_sources_heading(parse_markdown(markdown)):
        out += "\n\n## Sources\n\n" + "\n".join(
            f"{n}. [{s['title']}]({s['url']})" for n, s in enumerate(sources, 1)
        )
    return (out + "\n").encode("utf-8")


# ── CSV ───────────────────────────────────────────────────────────────────────
_NUMBER = re.compile(r"^[+-]?[\d.,]+%?$")


def _safe_cell(value: str) -> str:
    value = plain(value)
    if value[:1] in ("=", "+", "-", "@") and not _NUMBER.match(value):
        return "'" + value  # stop spreadsheet formula injection
    return value


def build_csv(title: str, markdown: str, sources: list[dict]) -> bytes:
    blocks = parse_markdown(markdown)
    tables = [b for b in blocks if b.kind == "table"]
    buffer = io.StringIO()
    writer = csv.writer(buffer)

    if tables:
        heading = title
        last_heading = {}
        current = title
        for b in blocks:
            if b.kind == "h":
                current = plain(b.text)
            elif b.kind == "table":
                last_heading[id(b)] = current
        for position, table in enumerate(tables):
            if position:
                writer.writerow([])
            if len(tables) > 1:
                writer.writerow([_safe_cell(last_heading.get(id(table), heading))])
            for row in table.rows:
                writer.writerow([_safe_cell(cell) for cell in row])
    else:
        writer.writerow(["Section", "Point"])
        section = title
        for b in blocks:
            if b.kind == "h":
                section = plain(b.text)
            elif b.kind == "p":
                writer.writerow([_safe_cell(section), _safe_cell(b.text)])
            elif b.kind in ("ul", "ol"):
                for item in b.items:
                    writer.writerow([_safe_cell(section), _safe_cell(item)])
            elif b.kind == "code":
                writer.writerow([_safe_cell(section), _safe_cell(b.text)])

    if sources:
        writer.writerow([])
        writer.writerow(["#", "Source title", "URL"])
        for n, s in enumerate(sources, 1):
            writer.writerow([n, _safe_cell(s["title"]), s["url"]])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")  # BOM so Excel reads UTF-8


# ── PDF ───────────────────────────────────────────────────────────────────────
_FONT_CANDIDATES = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf"),
    ("C:/Windows/Fonts/Nirmala.ttf", "C:/Windows/Fonts/NirmalaB.ttf", "C:/Windows/Fonts/Nirmala.ttf"),  # Latin + Devanagari
    ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/segoeuii.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/ariali.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf", "/Library/Fonts/Arial Italic.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
     "/System/Library/Fonts/Supplemental/Arial Italic.ttf"),
]


def _register_fonts() -> tuple[str, bool]:
    """Returns (font family name, unicode_ok). Falls back to built-in Helvetica (Latin-1 only)."""
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "RA-Body" in pdfmetrics.getRegisteredFontNames():
        return "RA-Body", True
    for regular, bold, italic in _FONT_CANDIDATES:
        if os.path.exists(regular) and os.path.exists(bold):
            italic = italic if os.path.exists(italic) else regular
            pdfmetrics.registerFont(TTFont("RA-Body", regular))
            pdfmetrics.registerFont(TTFont("RA-Body-Bold", bold))
            pdfmetrics.registerFont(TTFont("RA-Body-Italic", italic))
            addMapping("RA-Body", 0, 0, "RA-Body")
            addMapping("RA-Body", 1, 0, "RA-Body-Bold")
            addMapping("RA-Body", 0, 1, "RA-Body-Italic")
            addMapping("RA-Body", 1, 1, "RA-Body-Bold")
            return "RA-Body", True
    return "Helvetica", False


def build_pdf(title: str, markdown: str, sources: list[dict]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, ListFlowable, ListItem, Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle

    family, unicode_ok = _register_fonts()
    bold = "RA-Body-Bold" if unicode_ok else "Helvetica-Bold"
    ink, muted, line = colors.HexColor("#292824"), colors.HexColor("#77746e"), colors.HexColor("#d9d5cc")

    def fix(text: str) -> str:
        return text if unicode_ok else text.encode("latin-1", "replace").decode("latin-1")

    body = ParagraphStyle("body", fontName=family, fontSize=10, leading=15, textColor=ink, alignment=TA_LEFT, spaceAfter=6)
    h = {
        1: ParagraphStyle("h1", parent=body, fontName=bold, fontSize=19, leading=24, spaceBefore=10, spaceAfter=8),
        2: ParagraphStyle("h2", parent=body, fontName=bold, fontSize=14.5, leading=19, spaceBefore=12, spaceAfter=6),
        3: ParagraphStyle("h3", parent=body, fontName=bold, fontSize=12, leading=16, spaceBefore=9, spaceAfter=4),
    }
    cell = ParagraphStyle("cell", parent=body, fontSize=8.5, leading=11.5, spaceAfter=0)
    cell_head = ParagraphStyle("cellh", parent=cell, fontName=bold)

    def para(text: str, style=body) -> Paragraph:
        return Paragraph(fix(_rich(text)), style)

    story: list = [Paragraph(fix(escape(title)), ParagraphStyle("title", parent=h[1], fontSize=22, leading=27, spaceAfter=4)),
                   Paragraph("Research report", ParagraphStyle("sub", parent=body, textColor=muted, fontSize=9)),
                   HRFlowable(width="100%", thickness=0.6, color=line, spaceBefore=2, spaceAfter=10)]
    blocks = parse_markdown(markdown)
    if blocks and blocks[0].kind == "h" and blocks[0].level == 1 and _title_heading_matches(blocks[0].text, title):
        blocks = blocks[1:]

    for b in blocks:
        if b.kind == "h":
            story.append(para(b.text, h[min(b.level, 3)]))
        elif b.kind == "p":
            story.append(para(b.text))
        elif b.kind in ("ul", "ol"):
            story.append(ListFlowable(
                [ListItem(para(item, ParagraphStyle("li", parent=body, spaceAfter=2)), leftIndent=14) for item in b.items],
                bulletType="1" if b.kind == "ol" else "bullet", bulletFontName=family, bulletFontSize=9,
                start=None if b.kind == "ol" else "•", leftIndent=14,
            ))
            story.append(Spacer(1, 4))
        elif b.kind == "table":
            width = A4[0] - 40 * mm
            data = [[para(c, cell_head if r == 0 else cell) for c in row] for r, row in enumerate(b.rows)]
            table = Table(data, colWidths=[width / len(b.rows[0])] * len(b.rows[0]), repeatRows=1)
            table.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, line), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f2ee")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            story += [table, Spacer(1, 8)]
        elif b.kind == "code":
            story.append(Preformatted(fix(b.text), ParagraphStyle("code", parent=body, fontName="Courier", fontSize=8.5, leading=11,
                                                                  backColor=colors.HexColor("#f5f3ee"), borderPadding=5)))
            story.append(Spacer(1, 6))
        elif b.kind == "hr":
            story.append(HRFlowable(width="100%", thickness=0.5, color=line, spaceBefore=4, spaceAfter=6))

    if sources and not _has_sources_heading(blocks):
        story.append(para("Sources", h[2]))
        for n, s in enumerate(sources, 1):
            story.append(para(f"{n}. [{s['title']}]({s['url']})", ParagraphStyle("src", parent=body, fontSize=9, spaceAfter=3)))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(family, 8)
        canvas.setFillColor(muted)
        canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                      title=title[:200], author="Research Agent").build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()


# ── DOCX ──────────────────────────────────────────────────────────────────────
def _add_docx_inline(paragraph, text: str) -> None:
    """Append a conservative subset of Markdown inline formatting to a Word paragraph."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    token = re.compile(
        r"(\[[^\]]+\]\(https?://[^)\s]+\)|\*\*.+?\*\*|__.{1,}?__|`[^`]+`|"
        r"(?<!\*)\*[^*\n]+\*(?!\*)|(?<!_)_[^_\n]+_(?!_))"
    )
    for part in token.split(text or ""):
        if not part:
            continue
        link = _LINK.fullmatch(part)
        if link:
            relation_id = paragraph.part.relate_to(link.group(2), RT.HYPERLINK, is_external=True)
            hyperlink = OxmlElement("w:hyperlink")
            hyperlink.set(qn("r:id"), relation_id)
            run = OxmlElement("w:r")
            r_pr = OxmlElement("w:rPr")
            color = OxmlElement("w:color")
            color.set(qn("w:val"), "2563EB")
            r_pr.append(color)
            underline = OxmlElement("w:u")
            underline.set(qn("w:val"), "single")
            r_pr.append(underline)
            run.append(r_pr)
            text_node = OxmlElement("w:t")
            text_node.text = link.group(1)
            run.append(text_node)
            hyperlink.append(run)
            paragraph._p.append(hyperlink)
            continue
        if part.startswith(("**", "__")) and part.endswith(part[:2]):
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        elif part.startswith("`") and part.endswith("`"):
            run = paragraph.add_run(part[1:-1])
            run.font.name = "Consolas"
        elif (part.startswith("*") and part.endswith("*") and not part.startswith("**")) or (part.startswith("_") and part.endswith("_") and not part.startswith("__")):
            run = paragraph.add_run(part[1:-1])
            run.italic = True
        else:
            paragraph.add_run(part)


def build_docx(title: str, markdown: str, sources: list[dict]) -> bytes:
    """Build an editable, styled Word document from Markdown and source metadata."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
    from docx.enum.style import WD_STYLE_TYPE
    from docx.shared import Inches, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.68)
        section.bottom_margin = Inches(0.68)
        section.left_margin = Inches(0.78)
        section.right_margin = Inches(0.78)

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = "Aptos"
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor(44, 48, 56)
    normal.paragraph_format.space_after = Pt(6)
    for style_name, size in (("Title", 24), ("Heading 1", 17), ("Heading 2", 13), ("Heading 3", 11)):
        style = styles[style_name]
        style.font.name = "Aptos Display" if style_name in ("Title", "Heading 1") else "Aptos"
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor(28, 56, 92)
        style.paragraph_format.keep_with_next = True
        if style_name != "Title":
            style.paragraph_format.space_before = Pt(10 if style_name == "Heading 1" else 7)
            style.paragraph_format.space_after = Pt(4)

    if "Code Block" not in styles:
        code_style = styles.add_style("Code Block", WD_STYLE_TYPE.PARAGRAPH)
        code_style.font.name = "Consolas"
        code_style.font.size = Pt(8.5)
        code_style.font.color.rgb = RGBColor(55, 65, 81)
        code_style.paragraph_format.left_indent = Inches(0.18)
        code_style.paragraph_format.space_before = Pt(3)
        code_style.paragraph_format.space_after = Pt(7)

    title_paragraph = doc.add_paragraph(style="Title")
    title_paragraph.paragraph_format.space_after = Pt(5)
    title_paragraph.add_run(plain(title).strip() or "Research report")
    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = subtitle.add_run("Research report")
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(110, 117, 127)
    border_p = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "7")
    bottom.set(qn("w:color"), "D7DEE8")
    border_p.append(bottom)
    subtitle._p.get_or_add_pPr().append(border_p)

    blocks = parse_markdown(markdown)
    if blocks and blocks[0].kind == "h" and blocks[0].level == 1 and _title_heading_matches(blocks[0].text, title):
        blocks = blocks[1:]

    def shade(cell, fill: str) -> None:
        tc_pr = cell._tc.get_or_add_tcPr()
        shd = tc_pr.find(qn("w:shd"))
        if shd is None:
            shd = OxmlElement("w:shd")
            tc_pr.append(shd)
        shd.set(qn("w:fill"), fill)

    for block in blocks:
        if block.kind == "h":
            heading_level = min(max(block.level, 1), 3)
            para = doc.add_paragraph(style=f"Heading {heading_level}")
            _add_docx_inline(para, block.text)
        elif block.kind == "p":
            para = doc.add_paragraph()
            _add_docx_inline(para, block.text)
        elif block.kind in ("ul", "ol"):
            style_name = "List Bullet" if block.kind == "ul" else "List Number"
            for item in block.items:
                para = doc.add_paragraph(style=style_name)
                para.paragraph_format.space_after = Pt(2)
                _add_docx_inline(para, item)
        elif block.kind == "table" and block.rows:
            col_count = max(1, max(len(row) for row in block.rows))
            table = doc.add_table(rows=len(block.rows), cols=col_count)
            table.style = "Table Grid"
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            table.autofit = True
            for r_index, row in enumerate(block.rows):
                for c_index in range(col_count):
                    cell = table.cell(r_index, c_index)
                    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
                    if r_index == 0:
                        shade(cell, "EAF0F7")
                    para = cell.paragraphs[0]
                    para.paragraph_format.space_after = Pt(1)
                    _add_docx_inline(para, row[c_index] if c_index < len(row) else "")
                    for run in para.runs:
                        run.font.size = Pt(8.5)
                        if r_index == 0:
                            run.bold = True
                if r_index == 0:
                    tr_pr = table.rows[0]._tr.get_or_add_trPr()
                    header_repeat = OxmlElement("w:tblHeader")
                    header_repeat.set(qn("w:val"), "true")
                    tr_pr.append(header_repeat)
            doc.add_paragraph().paragraph_format.space_after = Pt(1)
        elif block.kind == "code":
            para = doc.add_paragraph(style="Code Block")
            para.add_run(block.text)
            p_pr = para._p.get_or_add_pPr()
            shading = OxmlElement("w:shd")
            shading.set(qn("w:fill"), "F3F5F8")
            p_pr.append(shading)
        elif block.kind == "hr":
            para = doc.add_paragraph()
            p_bdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "4")
            bottom.set(qn("w:space"), "1")
            bottom.set(qn("w:color"), "D7DEE8")
            p_bdr.append(bottom)
            para._p.get_or_add_pPr().append(p_bdr)

    if sources and not _has_sources_heading(blocks):
        doc.add_heading("Sources", level=1)
        for source in sources:
            para = doc.add_paragraph(style="List Number")
            _add_docx_inline(para, f"[{source.get('title') or source.get('url', 'Source')}]({source.get('url', '')})")
            if source.get("snippet"):
                snippet = para.add_run(f" — {plain(str(source['snippet']))}")
                snippet.font.size = Pt(9)
                snippet.font.color.rgb = RGBColor(90, 98, 108)

    for section in doc.sections:
        footer = section.footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        footer_run = footer.add_run("Research Agent  ·  Page ")
        footer_run.font.size = Pt(8)
        footer_run.font.color.rgb = RGBColor(110, 117, 127)
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), "PAGE")
        footer._p.append(field)

    doc.core_properties.title = (plain(title).strip() or "Research report")[:200]
    doc.core_properties.author = "Research Agent"
    doc.core_properties.subject = "Research report"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ── PPTX ──────────────────────────────────────────────────────────────────────
def _shorten(text: str, limit: int = 190) -> str:
    text = plain(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sentence_end = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[: sentence_end + 1] if sentence_end > limit * 0.5 else cut.rsplit(" ", 1)[0] + "…")


def build_pptx(title: str, markdown: str, sources: list[dict]) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Emu, Inches, Pt

    ink, accent, muted = RGBColor(0x29, 0x28, 0x24), RGBColor(0xC4, 0x6B, 0x4D), RGBColor(0x77, 0x74, 0x6E)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]
    MAX_BULLETS = 6

    def textbox(slide, left, top, width, height, size=18):
        frame = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height)).text_frame
        frame.word_wrap = True
        return frame

    def add_text(frame, text, size, bold=False, color=ink, first=False, space=10):
        p = frame.paragraphs[0] if first else frame.add_paragraph()
        run = p.add_run()
        run.text = text
        run.font.size, run.font.bold, run.font.color.rgb = Pt(size), bold, color
        p.space_after = Pt(space)
        return p

    def slide_with_title(text, number_suffix=""):
        slide = prs.slides.add_slide(blank)
        bar = slide.shapes.add_shape(1, 0, 0, Inches(0.25), prs.slide_height)
        bar.fill.solid(); bar.fill.fore_color.rgb = accent; bar.line.fill.background()
        add_text(textbox(slide, 0.8, 0.5, 11.7, 1.1, 30), _shorten(text, 90) + number_suffix, 30, True, first=True)
        return slide

    # title slide
    slide = prs.slides.add_slide(blank)
    bar = slide.shapes.add_shape(1, 0, 0, Inches(0.45), prs.slide_height)
    bar.fill.solid(); bar.fill.fore_color.rgb = accent; bar.line.fill.background()
    add_text(textbox(slide, 1.1, 2.4, 11, 2), plain(title)[:140], 40, True, first=True)
    add_text(textbox(slide, 1.1, 4.6, 11, 0.8), "Research report", 18, False, muted, first=True)

    # group blocks into sections (each H1/H2/H3 starts a slide)
    sections: list[tuple[str, list[Block]]] = []
    for b in parse_markdown(markdown):
        if b.kind == "h":
            if sections and not sections[-1][1] and b.level > 1:
                pass
            if b.level == 1 and not sections and _title_heading_matches(b.text, title):
                continue
            sections.append((plain(b.text), []))
        else:
            if not sections:
                sections.append(("Overview", []))
            sections[-1][1].append(b)

    for heading, blocks in sections:
        bullets: list[str] = []
        tables: list[Block] = []
        for b in blocks:
            if b.kind in ("ul", "ol"):
                bullets += [_shorten(item) for item in b.items]
            elif b.kind == "p":
                bullets.append(_shorten(b.text))
            elif b.kind == "table":
                tables.append(b)
            elif b.kind == "code":
                bullets.append(_shorten(b.text, 120))
        if not bullets and not tables:
            continue
        chunks = [bullets[i:i + MAX_BULLETS] for i in range(0, len(bullets), MAX_BULLETS)] or []
        for number, chunk in enumerate(chunks):
            slide = slide_with_title(heading, f" ({number + 1}/{len(chunks)})" if len(chunks) > 1 else "")
            frame = textbox(slide, 0.8, 1.7, 11.7, 5.2, 18)
            for position, text in enumerate(chunk):
                add_text(frame, "•  " + text, 18, first=position == 0, space=12)
        for table in tables:
            rows = table.rows
            for start in range(1, max(2, len(rows)), 8):
                part = [rows[0]] + rows[start:start + 8]
                if len(part) < 2 and len(rows) > 1:
                    continue
                slide = slide_with_title(heading)
                height = min(0.5 * len(part), 5.2)
                shape = slide.shapes.add_table(len(part), len(rows[0]), Inches(0.8), Inches(1.8), Inches(11.7), Inches(height))
                for r, row in enumerate(part):
                    for c, value in enumerate(row):
                        cell = shape.table.cell(r, c)
                        cell.text = _shorten(value, 110)
                        for p in cell.text_frame.paragraphs:
                            for run in p.runs:
                                run.font.size = Pt(13 if len(rows[0]) <= 4 else 11)
                                run.font.bold = r == 0

    if sources:
        per_slide = 7
        for start in range(0, len(sources), per_slide):
            slide = slide_with_title("Sources", f" ({start // per_slide + 1}/{-(-len(sources) // per_slide)})" if len(sources) > per_slide else "")
            frame = textbox(slide, 0.8, 1.7, 11.7, 5.2, 14)
            for offset, s in enumerate(sources[start:start + per_slide]):
                p = add_text(frame, f"{start + offset + 1}. {_shorten(s['title'], 80)}", 14, True, first=offset == 0, space=0)
                add_text(frame, s["url"][:110], 11, False, muted, space=9)

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


BUILDERS = {"pdf": build_pdf, "docx": build_docx, "pptx": build_pptx, "csv": build_csv, "md": build_md}


def build_export(fmt: str, title: str, markdown: str, sources: list[dict]) -> bytes:
    title = plain(title).strip() or "Research report"
    return BUILDERS[fmt](title, markdown, sources)


def safe_filename(title: str, fmt: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower()[:40] or "research-report"
    return f"{slug}.{fmt}"
