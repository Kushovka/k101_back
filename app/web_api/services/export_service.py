"""
Export service for generating person dossier files (PDF, DOCX, or TXT).

Flow:
  cascade search → DossierService.generate_dossier() → ExportService.generate_*()

Structure matches HimeraSearch report style:
  - Logo + Report title
  - УСТАНОВОЧНЫЕ ДАННЫЕ (summary table)
  - AI dossier text (red section headers)
  - Source files (black bold headers + tables)
"""
import base64
import html as html_module
import io
import logging
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Embedded logo (eye.png, base64) ──────────────────────────────────────────
_LOGO_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAACXBIWXMAAAsTAAALEwEAmpwY"
    "AAAB7ElEQVR4nO2VwUuTcRjHPzDQtUGYsbNerNxSPIiHKBPBQ94aQpYQdMr+ARGkDiLepZ"
    "xSg2A76znoMK1DCdEh7FTQQMqLQcGkktXiie/gx3jfd++yHYL3Aw/bfs/3eZ73+f1+7zOI"
    "iIgIzykgCzwAXgJl4FD2QWv3gatAF/+QM8CKCtVC2negAJw/TuEu4BHwS0l/AiVgARgFeo"
    "DOJBtIAvcBT4ALgNHMi+aC1+8BVoIv/kDPAioJaCvS1EH8WWAN+KMcecClscBb4psAXQJq"
    "/x45gx2nkWrOAaW11TZctFnAv5oDHsrmAHYrpGCxnFZjyKz7kXLR7PpoTwEPnIV2rqlDc"
    "J3ZRugow2OiMA+8lsI686AC2pLEjygO3ZHnn2ErSelGQ5h3Q6Trm5XjT6HBYkqasS9bIOfl"
    "q6tYLa3RXGju2P5wGvmpxHG+S2jrb+mH8GdGrV1GMFxOqZTW7beGOFp4EJJ6U5hnNeS7t"
    "lQDNU2luo6T240ZAwKw0uRAPkJPWGvNjxm3oM/AlYMuMmwoohniAorQW40dSNQ/sRwbob5"
    "J0UEk/BVxS5NuXdqBJzv5Wh9xrJba3wY9laV7RBi4CR86UTDm+lHP2prlAm7iumV6ffG9l"
    "VWdA2ThvKxlg05l89cIbx/zjapmECqb1PSIi4v/kN0XwlvjmYuf8AAAAAElFTkSuQmCC"
)

# ── System font paths for Cyrillic support ────────────────────────────────────
_CYRILLIC_FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/Library/Fonts/Arial.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/calibri.ttf",
]

_CYRILLIC_BOLD_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/calibrib.ttf",
]


# ── Shared helpers ────────────────────────────────────────────────────────────

def _esc(text) -> str:
    """Escape XML entities for ReportLab Paragraph."""
    return html_module.escape(str(text)) if text is not None else ""


def _format_date(dt_str: Optional[str]) -> str:
    """Format ISO datetime string to human-readable."""
    if not dt_str:
        return "—"
    try:
        dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        return dt.strftime("%d.%m.%Y %H:%M")
    except (ValueError, AttributeError):
        return str(dt_str)


def _build_sources_block(person_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    return person_data.get("source_files") or []


def _build_meta(person_data: Dict[str, Any]) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    for key in ("total_sources", "first_seen", "last_updated"):
        if person_data.get(key):
            meta[key] = person_data[key]
    return meta


def _calculate_age(birthday_str: str) -> Optional[int]:
    """Calculate age from birthday string like '17.09.1990' or '1990-09-17'."""
    from datetime import date
    for fmt in ('%d.%m.%Y', '%Y-%m-%d', '%d/%m/%Y', '%Y.%m.%d'):
        try:
            bd = datetime.strptime(birthday_str.strip(), fmt).date()
            today = date.today()
            return today.year - bd.year - ((today.month, today.day) < (bd.month, bd.day))
        except (ValueError, AttributeError):
            continue
    return None


def _extract_passport(person_data: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """Extract passport series and number from source files additional_data."""
    serial = None
    number = None
    for src in (person_data.get("source_files") or []):
        ad = _parse_additional_data(src.get("additional_data"))
        if not ad:
            continue
        for key, val in ad.items():
            k = key.strip("'").lower()
            v = str(val).strip("'").strip()
            if not v or v.lower() in ("none", ""):
                continue
            if k == "serial" and not serial:
                serial = v
            elif k == "number" and not number:
                # Russian passport numbers are exactly 6 digits; skip phones and SNILS
                if re.match(r'^\d{6}$', v):
                    number = v
    return serial, number


def _build_summary_rows(person_data: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Build ОБЩАЯ ИНФОРМАЦИЯ rows as (label, value) pairs."""
    rows: List[Tuple[str, str]] = []

    # ФИО
    name_parts = [
        str(person_data[f]).strip()
        for f in ("last_name", "first_name", "middle_name")
        if person_data.get(f)
    ]
    full_name = " ".join(name_parts).upper() if name_parts else None
    if full_name:
        rows.append(("Лицо", full_name))

    # Дата рождения + возраст
    birthdays = person_data.get("birthdays") or []
    if isinstance(birthdays, str):
        birthdays = [birthdays]
    if birthdays:
        bd_parts = []
        for bd in birthdays:
            age = _calculate_age(str(bd))
            bd_parts.append(f"{bd}, {age} лет" if age else str(bd))
        rows.append(("Дата рождения", ", ".join(bd_parts)))

    # Паспорт
    serial, number = _extract_passport(person_data)
    if serial or number:
        if serial and number:
            passport_val = f"{serial} {number}"
        elif serial:
            passport_val = f"Серия: {serial}"
        else:
            passport_val = f"Номер: {number}"
        rows.append(("Паспорт", passport_val))

    # СНИЛС
    snils = person_data.get("snils") or []
    if isinstance(snils, str):
        snils = [snils]
    if snils:
        rows.append(("СНИЛС", ", ".join(snils)))

    # ИНН
    ipn = person_data.get("ipn") or []
    if isinstance(ipn, str):
        ipn = [ipn]
    if ipn:
        rows.append(("ИНН", ", ".join(ipn)))

    # Телефоны
    phones = person_data.get("phones") or []
    if isinstance(phones, str):
        phones = [phones]
    if phones:
        rows.append(("Телефоны", ", ".join(phones)))

    # Email
    emails = person_data.get("emails") or []
    if isinstance(emails, str):
        emails = [emails]
    if emails:
        rows.append(("Email", ", ".join(emails)))

    # Адреса (дедупликация)
    addresses = person_data.get("addresses") or []
    if isinstance(addresses, str):
        addresses = [addresses]
    if addresses:
        seen: List[str] = []
        for addr in addresses:
            if addr.strip().lower() not in [a.strip().lower() for a in seen]:
                seen.append(addr)
        rows.append(("Адреса", "\n".join(seen[:5])))

    return rows


def _build_personal_data_rows(person_data: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Build ЛИЧНЫЕ ДАННЫЕ rows (gender, driver license, etc.)."""
    rows: List[Tuple[str, str]] = []

    gender = person_data.get("gender")
    if gender:
        rows.append(("Пол", str(gender)))

    driver_licenses = person_data.get("driver_licenses") or []
    if isinstance(driver_licenses, str):
        driver_licenses = [driver_licenses]
    if driver_licenses:
        rows.append(("Водительское удостоверение", ", ".join(str(d) for d in driver_licenses)))

    return rows


def _build_meta_rows(person_data: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Build metadata rows including source names list."""
    rows: List[Tuple[str, str]] = []

    sources = _build_sources_block(person_data)
    source_count = person_data.get("total_sources") or (len(sources) if sources else None)
    if source_count:
        rows.append(("Количество источников", str(source_count)))

    if sources:
        names: List[str] = []
        for src in sources:
            name = src.get("display_name") or src.get("file_name") or "—"
            if name not in names:
                names.append(name)
        if names:
            rows.append(("Источники данных", "\n".join(names)))

    if person_data.get("first_seen"):
        rows.append(("Впервые обнаружен", _format_date(person_data["first_seen"])))
    if person_data.get("last_updated"):
        rows.append(("Последнее обновление", _format_date(person_data["last_updated"])))

    return rows


def _is_section_header(line: str) -> bool:
    """Detect AI-generated section headers (emoji or ALL-CAPS)."""
    return (
        any(ord(ch) > 0x1F300 for ch in line)
        or (line.isupper() and 3 < len(line) < 60)
    )


def _is_separator(line: str) -> bool:
    """Detect visual separator lines (━━━, ----, ====)."""
    stripped = line.replace("━", "").replace("-", "").replace("=", "").replace("─", "").strip()
    return not stripped and len(line) >= 4


def _logo_bytes() -> Optional[bytes]:
    """Return logo PNG bytes."""
    try:
        return base64.b64decode(_LOGO_B64)
    except Exception:
        return None


_SOURCE_LABEL_MAP = {
    "raw_file_id": "ID файла",
    "file_name": "Файл",
    "upload_date": "Дата загрузки",
    "row_number": "Строка",
    "display_name": "Название",
    "file_group": "Группа файла",
}

# Keys to skip entirely in source display (internal/redundant)
_SOURCE_SKIP_KEYS = {"doc_id", "entity_id", "raw_file_id"}

# Keys whose value is additional_data (needs special expansion)
_ADDITIONAL_DATA_KEY = "additional_data"

# Human-friendly labels for common additional_data keys
_ADDITIONAL_FIELD_LABELS = {
    "phone": "Телефон",
    "phone_2": "Телефон 2",
    "email": "Email",
    "email_2": "Email 2",
    "first_name": "Имя",
    "last_name": "Фамилия",
    "middle_name": "Отчество",
    "name": "Имя",
    "surname": "Фамилия",
    "fathername": "Отчество",
    "birthday": "Дата рождения",
    "address": "Адрес",
    "city": "Город",
    "snils": "СНИЛС",
    "ipn": "ИНН",
    "number": "Номер",
    "serial": "Серия паспорта",
    "gender": "Пол",
    "age": "Возраст",
    "login": "Логин",
}

# Keys to skip inside additional_data (passwords, tokens, checksums)
_ADDITIONAL_SKIP_KEYS = {"password", "checkword", "checkword_time"}


def _parse_additional_data(raw: Any) -> Optional[Dict[str, Any]]:
    """Parse additional_data which may be a dict or a Python repr string."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip().startswith("{"):
        try:
            import ast
            return ast.literal_eval(raw)
        except Exception:
            pass
    return None


def _flatten_source(src: Dict[str, Any]) -> List[Tuple[str, str]]:
    """
    Convert source dict to list of (label, value) pairs.
    Expands additional_data as separate rows.
    Skips internal keys (doc_id) and sensitive keys (password).
    Deduplicates file_name when it matches display_name.
    """
    rows: List[Tuple[str, str]] = []
    extra_rows: List[Tuple[str, str]] = []

    # Skip file_name if it duplicates display_name
    skip_file_name = (
        src.get("display_name") and src.get("file_name") and
        src.get("display_name") == src.get("file_name")
    )

    for k, v in src.items():
        if v is None or v == "":
            continue
        if k in _SOURCE_SKIP_KEYS:
            continue
        if k == "file_name" and skip_file_name:
            continue
        if k == _ADDITIONAL_DATA_KEY:
            parsed = _parse_additional_data(v)
            if parsed:
                for ak, av in parsed.items():
                    ak_lower = ak.strip("'").lower()
                    if ak_lower in _ADDITIONAL_SKIP_KEYS:
                        continue
                    av_str = str(av).strip("'")
                    if not av_str or av_str in ("None", ""):
                        continue
                    label = _ADDITIONAL_FIELD_LABELS.get(ak_lower, ak.strip("'"))
                    extra_rows.append((f"  {label}", av_str))
            else:
                # Fallback: show as-is but truncated
                val_str = str(v)
                if len(val_str) > 200:
                    val_str = val_str[:200] + "…"
                rows.append(("Доп. данные", val_str))
            continue

        label = _SOURCE_LABEL_MAP.get(k, k)
        val_str = _format_date(str(v)) if "date" in k.lower() else str(v)
        rows.append((label, val_str))

    if extra_rows:
        rows.append(("— Данные из файла —", ""))
        rows.extend(extra_rows)

    return rows


class ExportService:
    """Formats AI-generated dossier text + source metadata into PDF, DOCX, or TXT."""

    # ─────────────────────────────── TXT ─────────────────────────────────────

    @classmethod
    def generate_txt(
        cls,
        entity_id: str,
        dossier_text: str,
        person_data: Dict[str, Any],
    ) -> bytes:
        now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        SEP = "=" * 60
        SUB = "-" * 40
        lines: List[str] = []

        lines += [SEP, "ДОСЬЕ (AI-анализ)", SEP,
                  f"ID субъекта  : {entity_id}",
                  f"Дата выгрузки: {now}", SEP, ""]

        summary = _build_summary_rows(person_data)
        if summary:
            lines += ["[ ОБЩАЯ ИНФОРМАЦИЯ ]", SUB]
            INDENT = "  "
            CONT   = " " * 24  # continuation indent for multiline values
            for label, value in summary:
                first_line, *rest_lines = str(value).splitlines()
                lines.append(f"{INDENT}{label:<20}: {first_line}")
                for cont in rest_lines:
                    lines.append(f"{CONT}{cont}")
            lines += ["", SEP, ""]

        personal = _build_personal_data_rows(person_data)
        if personal:
            lines += ["[ ЛИЧНЫЕ ДАННЫЕ ]", SUB]
            INDENT = "  "
            CONT   = " " * 24
            for label, value in personal:
                first_line, *rest_lines = str(value).splitlines()
                lines.append(f"{INDENT}{label:<20}: {first_line}")
                for cont in rest_lines:
                    lines.append(f"{CONT}{cont}")
            lines += ["", SEP, ""]

        # Strip markdown syntax for plain text output
        for raw_line in dossier_text.strip().splitlines():
            line = raw_line.strip()
            if _is_separator(line):
                lines.append(SUB)
            elif _is_section_header(line):
                clean = _clean_header_line(line)
                lines.append(clean)
                lines.append("-" * min(len(clean), 40))
            elif _is_bullet(line):
                lines.append("  • " + _MD_BULLET_RE.sub("", _strip_md(line)))
            else:
                lines.append(_strip_md(line))
        lines.append("")

        meta_rows = _build_meta_rows(person_data)
        if meta_rows:
            lines += [SUB, "[ МЕТАДАННЫЕ ]", SUB]
            INDENT = "  "
            CONT   = " " * 24
            for label, value in meta_rows:
                first_line, *rest_lines = str(value).splitlines()
                lines.append(f"{INDENT}{label:<20}: {first_line}")
                for cont in rest_lines:
                    lines.append(f"{CONT}{cont}")
            lines.append("")

        lines += [SEP, f"Сгенерировано: {now}", SEP]
        return "\n".join(lines).encode("utf-8")

    # ─────────────────────────────── PDF ─────────────────────────────────────

    @classmethod
    def generate_pdf(
        cls,
        entity_id: str,
        dossier_text: str,
        person_data: Dict[str, Any],
    ) -> bytes:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen import canvas as rl_canvas
        from reportlab.platypus import (
            HRFlowable, Image, Paragraph, SimpleDocTemplate, Spacer,
            Table, TableStyle,
        )

        font_name, font_bold = cls._register_pdf_fonts(pdfmetrics, TTFont)

        # ── Color palette ─────────────────────────────────────────────
        C_NAVY_DARK  = colors.HexColor("#1B2A4A")
        C_NAVY_LIGHT = colors.HexColor("#2D4470")
        C_RED        = colors.HexColor("#C0392B")
        C_LABEL_BG   = colors.HexColor("#EBF0F7")
        C_ALT_ROW    = colors.HexColor("#F7F9FC")
        C_BORDER     = colors.HexColor("#C8D6E5")
        C_WHITE      = colors.HexColor("#FFFFFF")
        C_TEXT       = colors.HexColor("#1A1A1A")
        C_GREY_TEXT  = colors.HexColor("#5A6A7A")
        C_HDR_META   = colors.HexColor("#B0C4DE")  # light blue-grey for header meta

        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=20 * mm,
            leftMargin=20 * mm,
            topMargin=20 * mm,
            bottomMargin=25 * mm,  # extra for footer
            title=f"Досье {entity_id}",
            author="K101 System",
        )

        usable_w = A4[0] - 40 * mm
        label_w  = usable_w * 0.28
        value_w  = usable_w * 0.72

        # ── Paragraph styles ──────────────────────────────────────────
        def ps(name, **kw):
            return ParagraphStyle(name, fontName=kw.pop("fn", font_name), **kw)

        s_hdr_title  = ps("HdrTitle",  fn=font_bold, fontSize=20, leading=26,
                          textColor=C_WHITE, spaceAfter=0)
        s_hdr_meta   = ps("HdrMeta",   fontSize=8,  leading=12,
                          textColor=C_HDR_META, spaceAfter=0, alignment=2)  # RIGHT
        s_sec_bar    = ps("SecBar",    fn=font_bold, fontSize=10, leading=14,
                          textColor=C_WHITE, spaceAfter=0)
        s_lbl        = ps("Lbl",       fontSize=10, leading=14,
                          textColor=C_WHITE)
        s_val        = ps("Val",       fontSize=10, leading=14,
                          textColor=C_TEXT)
        s_ai_hdr     = ps("AiHdr",     fn=font_bold, fontSize=11, leading=16,
                          spaceBefore=6, spaceAfter=2, textColor=C_NAVY_DARK)
        s_body       = ps("Body",      fontSize=10, leading=15,
                          spaceAfter=3, textColor=C_TEXT)
        s_src_div    = ps("SrcDiv",    fn=font_bold, fontSize=9,  leading=13,
                          textColor=C_WHITE)
        s_src_lbl    = ps("SrcLbl",    fontSize=9,  leading=13,
                          textColor=C_GREY_TEXT)
        s_src_val    = ps("SrcVal",    fontSize=9,  leading=13,
                          textColor=C_TEXT)

        # ── Section bar helper ────────────────────────────────────────
        def section_bar(title: str) -> Table:
            t = Table(
                [[Paragraph(_esc(title), s_sec_bar)]],
                colWidths=[usable_w],
            )
            t.setStyle(TableStyle([
                ("BACKGROUND",    (0, 0), (-1, -1), C_NAVY_DARK),
                ("LEFTPADDING",   (0, 0), (-1, -1), 6 * mm),
                ("RIGHTPADDING",  (0, 0), (-1, -1), 4 * mm),
                ("TOPPADDING",    (0, 0), (-1, -1), 3 * mm),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3 * mm),
            ]))
            return t

        # ── Summary table (no grid, only row bottom borders) ──────────
        def make_summary_table(rows: List[Tuple[str, str]]) -> Table:
            data = [
                [
                    Paragraph(_esc(lbl), s_lbl),
                    Paragraph(_esc(val).replace('\n', '<br/>'), s_val),
                ]
                for lbl, val in rows
            ]
            t = Table(data, colWidths=[label_w, value_w])
            style_cmds = [
                ("BACKGROUND",    (0, 0), (0, -1), C_NAVY_DARK),
                ("BACKGROUND",    (1, 0), (1, -1), C_WHITE),
                ("VALIGN",        (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING",   (0, 0), (-1, -1), 6),
                ("RIGHTPADDING",  (0, 0), (-1, -1), 6),
                ("TOPPADDING",    (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("NOSPLIT",       (0, 0), (-1, -1)),
            ]
            # Bottom border on every row
            for idx in range(len(rows)):
                style_cmds.append(("LINEBELOW", (0, idx), (-1, idx), 0.5, C_BORDER))
            t.setStyle(TableStyle(style_cmds))
            return t

        # ── Source table ──────────────────────────────────────────────
        def make_source_table(flat_rows: List[Tuple[str, str]]) -> Table:
            data = []
            for lbl, val in flat_rows:
                if val == "":
                    data.append([Paragraph(_esc(lbl), s_src_div), Paragraph("", s_src_div)])
                else:
                    data.append([Paragraph(_esc(lbl), s_src_lbl), Paragraph(_esc(val), s_src_val)])
            t = Table(data, colWidths=[label_w, value_w])
            style_cmds = [
                ("VALIGN",        (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING",   (0, 0), (-1, -1), 6),
                ("RIGHTPADDING",  (0, 0), (-1, -1), 6),
                ("TOPPADDING",    (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("GRID",          (0, 0), (-1, -1), 0.3, C_BORDER),
            ]
            even_idx = 0  # track non-divider rows for alternating bg
            for idx, (lbl, val) in enumerate(flat_rows):
                if val == "":
                    style_cmds.append(("BACKGROUND", (0, idx), (1, idx), C_NAVY_DARK))
                    style_cmds.append(("SPAN",        (0, idx), (1, idx)))
                    even_idx = 0
                else:
                    style_cmds.append(("BACKGROUND", (0, idx), (0, idx), C_LABEL_BG))
                    bg = C_ALT_ROW if even_idx % 2 == 0 else C_WHITE
                    style_cmds.append(("BACKGROUND", (1, idx), (1, idx), bg))
                    even_idx += 1
            t.setStyle(TableStyle(style_cmds))
            return t

        # ── Source name header bar ────────────────────────────────────
        def source_name_bar(name: str) -> Table:
            t = Table(
                [[Paragraph(_esc(name), ps("SrcName", fn=font_bold, fontSize=10,
                                           leading=14, textColor=C_NAVY_DARK))]],
                colWidths=[usable_w],
            )
            t.setStyle(TableStyle([
                ("BACKGROUND",    (0, 0), (-1, -1), C_LABEL_BG),
                ("LINEBEFORE",    (0, 0), (0, -1),  3, C_NAVY_DARK),
                ("LEFTPADDING",   (0, 0), (-1, -1), 4 * mm),
                ("RIGHTPADDING",  (0, 0), (-1, -1), 4 * mm),
                ("TOPPADDING",    (0, 0), (-1, -1), 4 * mm),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4 * mm),
            ]))
            return t

        # ── Footer canvas ─────────────────────────────────────────────
        _fn  = font_name
        _clr = colors
        _mm  = mm
        _A4  = A4

        class _FooterCanvas(rl_canvas.Canvas):
            def __init__(self, *args, **kw):
                super().__init__(*args, **kw)
                self._saved_states: list = []

            def showPage(self):
                self._saved_states.append(dict(self.__dict__))
                self._startPage()

            def save(self):
                total = len(self._saved_states)
                for i, state in enumerate(self._saved_states, 1):
                    self.__dict__.update(state)
                    self._draw_footer(i, total)
                    rl_canvas.Canvas.showPage(self)
                rl_canvas.Canvas.save(self)

            def _draw_footer(self, page: int, total: int):
                self.saveState()
                self.setStrokeColor(_clr.HexColor("#C8D6E5"))
                self.setLineWidth(0.5)
                self.line(20 * _mm, 16 * _mm, _A4[0] - 20 * _mm, 16 * _mm)
                self.setFont(_fn, 8)
                self.setFillColor(_clr.HexColor("#5A6A7A"))
                self.drawString(20 * _mm, 10 * _mm, "K101 System — Конфиденциально")
                self.drawRightString(_A4[0] - 20 * _mm, 10 * _mm, f"Стр. {page} / {total}")
                self.restoreState()

        # ── Build story ───────────────────────────────────────────────
        story = []
        now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        eid_short = entity_id[:20] + ("…" if len(entity_id) > 20 else "")

        # 1. Full-width navy header band
        logo_data = _logo_bytes()
        left_content: List = []
        if logo_data:
            try:
                img = Image(io.BytesIO(logo_data), width=12 * mm, height=12 * mm)
                left_content.append(img)
                left_content.append(Spacer(1, 2 * mm))
            except Exception:
                pass
        left_content.append(Paragraph("ДОСЬЕ", s_hdr_title))

        right_content = [
            Paragraph(_esc(f"ID: {eid_short}"), s_hdr_meta),
            Paragraph(_esc(f"Дата: {now}"),     s_hdr_meta),
        ]

        hdr_tbl = Table(
            [[left_content, right_content]],
            colWidths=[usable_w * 0.65, usable_w * 0.35],
        )
        hdr_tbl.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, -1), C_NAVY_DARK),
            ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING",   (0, 0), (0, -1),  8 * mm),
            ("RIGHTPADDING",  (0, 0), (0, -1),  4 * mm),
            ("LEFTPADDING",   (1, 0), (1, -1),  4 * mm),
            ("RIGHTPADDING",  (1, 0), (1, -1),  6 * mm),
            ("TOPPADDING",    (0, 0), (-1, -1), 6 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6 * mm),
        ]))
        story.append(hdr_tbl)

        # 2. Red accent line
        story.append(HRFlowable(width="100%", thickness=3, color=C_RED, spaceAfter=0))
        story.append(Spacer(1, 5 * mm))

        # 3. ОБЩАЯ ИНФОРМАЦИЯ
        summary_rows = _build_summary_rows(person_data)
        if summary_rows:
            story.append(section_bar("ОБЩАЯ ИНФОРМАЦИЯ"))
            story.append(Spacer(1, 2 * mm))
            story.append(make_summary_table(summary_rows))
            story.append(Spacer(1, 6 * mm))

        # 4. ЛИЧНЫЕ ДАННЫЕ
        personal_rows = _build_personal_data_rows(person_data)
        if personal_rows:
            story.append(section_bar("ЛИЧНЫЕ ДАННЫЕ"))
            story.append(Spacer(1, 2 * mm))
            story.append(make_summary_table(personal_rows))
            story.append(Spacer(1, 6 * mm))

        # 5. AI АНАЛИЗ
        story.append(section_bar("AI АНАЛИЗ"))
        story.append(Spacer(1, 3 * mm))
        for raw_line in dossier_text.strip().splitlines():
            line = raw_line.strip()
            if not line:
                story.append(Spacer(1, 2 * mm))
            elif _is_separator(line):
                story.append(Spacer(1, 2 * mm))
            elif _is_section_header(line):
                story.append(Paragraph(_esc(line), s_ai_hdr))
            else:
                story.append(Paragraph(_esc(line), s_body))
        story.append(Spacer(1, 6 * mm))

        # 6. МЕТАДАННЫЕ
        meta_rows = _build_meta_rows(person_data)
        if meta_rows:
            story.append(section_bar("МЕТАДАННЫЕ"))
            story.append(Spacer(1, 2 * mm))
            story.append(make_summary_table(meta_rows))

        doc.build(story, canvasmaker=_FooterCanvas)
        buffer.seek(0)
        return buffer.read()

    # ─────────────────────────────── DOCX ────────────────────────────────────

    @classmethod
    def generate_docx(
        cls,
        entity_id: str,
        dossier_text: str,
        person_data: Dict[str, Any],
    ) -> bytes:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Cm, Pt, RGBColor

        # ── Color palette ─────────────────────────────────────────────
        C_NAVY_DARK  = RGBColor(0x1B, 0x2A, 0x4A)
        C_WHITE      = RGBColor(0xFF, 0xFF, 0xFF)
        C_TEXT       = RGBColor(0x1A, 0x1A, 0x1A)
        C_GREY_TEXT  = RGBColor(0x5A, 0x6A, 0x7A)
        C_HDR_META   = RGBColor(0xB0, 0xC4, 0xDE)
        BG_NAVY      = "1B2A4A"
        BG_LABEL     = "EBF0F7"
        BG_ALT       = "F7F9FC"
        BG_WHITE     = "FFFFFF"
        BORDER_CLR   = "C8D6E5"

        doc = Document()

        # Page margins
        for sec in doc.sections:
            sec.top_margin    = Cm(1.8)
            sec.bottom_margin = Cm(2.0)
            sec.left_margin   = Cm(2.0)
            sec.right_margin  = Cm(2.0)

        # ── Cell helpers ──────────────────────────────────────────────
        def _cell_shading(cell, hex_fill: str):
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), hex_fill)
            tcPr.append(shd)

        def _cell_no_borders(cell):
            """Remove all visible borders from a cell."""
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            tcBorders = OxmlElement("w:tcBorders")
            for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
                el = OxmlElement(f"w:{side}")
                el.set(qn("w:val"), "none")
                el.set(qn("w:sz"), "0")
                el.set(qn("w:space"), "0")
                el.set(qn("w:color"), "auto")
                tcBorders.append(el)
            tcPr.append(tcBorders)

        def _cell_borders(cell, clr: str = BORDER_CLR, sz: str = "4"):
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            tcBorders = OxmlElement("w:tcBorders")
            for side in ("top", "left", "bottom", "right"):
                el = OxmlElement(f"w:{side}")
                el.set(qn("w:val"), "single")
                el.set(qn("w:sz"), sz)
                el.set(qn("w:space"), "0")
                el.set(qn("w:color"), clr)
                tcBorders.append(el)
            tcPr.append(tcBorders)

        def _set_cell_valign(cell, valign: str = "center"):
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            vAlign = OxmlElement("w:vAlign")
            vAlign.set(qn("w:val"), valign)
            tcPr.append(vAlign)

        def _set_cell_margins(cell, top: int = 0, left: int = 113,
                              bottom: int = 0, right: int = 113):
            """Set cell margins in twips (1/1440 inch). 113 twips ≈ 2mm."""
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            tcMar = OxmlElement("w:tcMar")
            for side, val in [("top", top), ("left", left), ("bottom", bottom), ("right", right)]:
                el = OxmlElement(f"w:{side}")
                el.set(qn("w:w"), str(val))
                el.set(qn("w:type"), "dxa")
                tcMar.append(el)
            tcPr.append(tcMar)

        def _cell_text(cell, text: str, color: RGBColor, size_pt: int,
                       bold: bool = False, align=WD_ALIGN_PARAGRAPH.LEFT):
            p = cell.paragraphs[0]
            p.clear()
            p.alignment = align
            run = p.add_run(text)
            run.font.color.rgb = color
            run.font.size = Pt(size_pt)
            run.font.bold = bold

        def _cell_add_paragraph(cell, text: str, color: RGBColor, size_pt: int,
                                bold: bool = False, align=WD_ALIGN_PARAGRAPH.LEFT) -> None:
            """Append a new paragraph to a cell (does not clear existing content)."""
            p = cell.add_paragraph()
            p.alignment = align
            run = p.add_run(text)
            run.font.color.rgb = color
            run.font.size = Pt(size_pt)
            run.font.bold = bold

        # ── Section bar helper ────────────────────────────────────────
        def add_section_bar(text: str):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(14)
            p.paragraph_format.space_after  = Pt(0)
            # Navy background shading
            pPr = p._p.get_or_add_pPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), BG_NAVY)
            pPr.append(shd)
            run = p.add_run(text)
            run.bold = True
            run.font.size = Pt(11)
            run.font.color.rgb = C_WHITE
            # Tiny spacer after
            sp = doc.add_paragraph()
            sp.paragraph_format.space_before = Pt(0)
            sp.paragraph_format.space_after  = Pt(4)

        # ── Red accent line ───────────────────────────────────────────
        def add_red_accent_line():
            p = doc.add_paragraph()
            pPr = p._p.get_or_add_pPr()
            pBdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "18")
            bottom.set(qn("w:space"), "0")
            bottom.set(qn("w:color"), "C0392B")
            pBdr.append(bottom)
            pPr.append(pBdr)
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after  = Pt(8)

        # ── Summary / meta table ──────────────────────────────────────
        def add_summary_table(rows: List[Tuple[str, str]], sz: int = 10):
            tbl = doc.add_table(rows=0, cols=2)
            tbl.allow_autofit = False
            for label, value in rows:
                row = tbl.add_row()
                lc = row.cells[0]
                vc = row.cells[1]
                lc.width = Cm(4.5)
                vc.width = Cm(12.5)
                _cell_shading(lc, BG_NAVY)
                _cell_shading(vc, BG_WHITE)
                _cell_no_borders(lc)
                _cell_no_borders(vc)
                # Only bottom border
                _apply_bottom_border(lc, BORDER_CLR)
                _apply_bottom_border(vc, BORDER_CLR)
                _cell_text(lc, str(label), C_WHITE, sz)
                value_lines = str(value).split('\n')
                _cell_text(vc, value_lines[0], C_TEXT, sz)
                for extra_line in value_lines[1:]:
                    _cell_add_paragraph(vc, extra_line, C_TEXT, sz)
                _set_cell_margins(lc, top=57, left=170, bottom=57, right=85)
                _set_cell_margins(vc, top=57, left=170, bottom=57, right=85)
            return tbl

        def _apply_bottom_border(cell, clr: str):
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            tcBorders = OxmlElement("w:tcBorders")
            el = OxmlElement("w:bottom")
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), "4")
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), clr)
            tcBorders.append(el)
            tcPr.append(tcBorders)

        # ── Source table ──────────────────────────────────────────────
        def add_source_table(flat_rows: List[Tuple[str, str]], sz: int = 9):
            tbl = doc.add_table(rows=0, cols=2)
            tbl.allow_autofit = False
            even_idx = 0
            for label, value in flat_rows:
                row = tbl.add_row()
                lc = row.cells[0]
                vc = row.cells[1]
                lc.width = Cm(4.5)
                vc.width = Cm(12.5)
                if value == "":
                    # Divider row
                    merged = lc.merge(vc)
                    _cell_shading(merged, BG_NAVY)
                    _cell_borders(merged, BG_NAVY)
                    _cell_text(merged, str(label), C_WHITE, sz, bold=True)
                    _set_cell_margins(merged, top=40, left=170, bottom=40, right=85)
                    even_idx = 0
                else:
                    alt_bg = BG_ALT if even_idx % 2 == 0 else BG_WHITE
                    _cell_shading(lc, BG_LABEL)
                    _cell_shading(vc, alt_bg)
                    _cell_borders(lc, BORDER_CLR)
                    _cell_borders(vc, BORDER_CLR)
                    _cell_text(lc, str(label), C_GREY_TEXT, sz)
                    _cell_text(vc, str(value), C_TEXT, sz)
                    _set_cell_margins(lc, top=40, left=170, bottom=40, right=85)
                    _set_cell_margins(vc, top=40, left=170, bottom=40, right=85)
                    even_idx += 1
            return tbl

        now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        eid_short = entity_id[:20] + ("…" if len(entity_id) > 20 else "")

        # 1. Header table (full width, navy background)
        hdr_tbl = doc.add_table(rows=1, cols=2)
        hdr_tbl.allow_autofit = False
        hdr_tbl.autofit = False
        lc = hdr_tbl.rows[0].cells[0]
        rc = hdr_tbl.rows[0].cells[1]
        lc.width = Cm(12)
        rc.width = Cm(5)

        _cell_shading(lc, BG_NAVY)
        _cell_shading(rc, BG_NAVY)
        _cell_no_borders(lc)
        _cell_no_borders(rc)
        _set_cell_valign(lc, "center")
        _set_cell_valign(rc, "center")
        _set_cell_margins(lc, top=114, left=170, bottom=114, right=85)
        _set_cell_margins(rc, top=114, left=85, bottom=114, right=170)

        # Left cell: logo + "ДОСЬЕ"
        logo_data = _logo_bytes()
        lc_p = lc.paragraphs[0]
        lc_p.clear()
        if logo_data:
            try:
                run_img = lc_p.add_run()
                run_img.add_picture(io.BytesIO(logo_data), width=Cm(1.2))
            except Exception:
                pass
        run_title = lc_p.add_run("  ДОСЬЕ")
        run_title.bold = True
        run_title.font.size = Pt(22)
        run_title.font.color.rgb = C_WHITE
        _cell_add_paragraph(lc, "K101 System", C_HDR_META, 9)

        # Right cell: date + entity_id
        rc_p = rc.paragraphs[0]
        rc_p.clear()
        rc_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        run_date = rc_p.add_run(now)
        run_date.font.size = Pt(9)
        run_date.font.color.rgb = C_HDR_META
        _cell_add_paragraph(rc, eid_short, C_HDR_META, 8)
        rc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.RIGHT

        # 2. Red accent line
        add_red_accent_line()

        # 3. ОБЩАЯ ИНФОРМАЦИЯ
        summary_rows = _build_summary_rows(person_data)
        if summary_rows:
            add_section_bar("ОБЩАЯ ИНФОРМАЦИЯ")
            add_summary_table(summary_rows)
            sp = doc.add_paragraph()
            sp.paragraph_format.space_after = Pt(6)

        # 4. ЛИЧНЫЕ ДАННЫЕ
        personal_rows = _build_personal_data_rows(person_data)
        if personal_rows:
            add_section_bar("ЛИЧНЫЕ ДАННЫЕ")
            add_summary_table(personal_rows)
            sp = doc.add_paragraph()
            sp.paragraph_format.space_after = Pt(6)

        # 5. AI АНАЛИЗ
        add_section_bar("AI АНАЛИЗ")
        for raw_line in dossier_text.strip().splitlines():
            line = raw_line.strip()
            if not line:
                ep = doc.add_paragraph()
                ep.paragraph_format.space_after = Pt(2)
            elif _is_separator(line):
                ep = doc.add_paragraph()
                ep.paragraph_format.space_after = Pt(2)
            elif _is_section_header(line):
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(8)
                p.paragraph_format.space_after  = Pt(2)
                run = p.add_run(line)
                run.bold = True
                run.font.size = Pt(12)
                run.font.color.rgb = C_NAVY_DARK
            else:
                p = doc.add_paragraph(line)
                if p.runs:
                    p.runs[0].font.size = Pt(10)
                    p.runs[0].font.color.rgb = C_TEXT
        sp = doc.add_paragraph()
        sp.paragraph_format.space_after = Pt(6)

        # 6. МЕТАДАННЫЕ
        meta_rows = _build_meta_rows(person_data)
        if meta_rows:
            add_section_bar("МЕТАДАННЫЕ")
            add_summary_table(meta_rows, sz=9)

        buf = io.BytesIO()
        doc.save(buf)
        buf.seek(0)
        return buf.read()

    # ─────────────────────── Bulk export (table) ─────────────────────────────

    @classmethod
    def generate_bulk_docx(
        cls,
        rows: List[Dict[str, Any]],
        search_description: str = "",
    ) -> bytes:
        """
        Generate a compact .docx table for bulk search export.

        Each input dict should have keys (any subset):
            first_name, last_name, middle_name, birthday, phone, email

        Rows are deduplicated by (full_name, birthday) before rendering;
        phones and emails from duplicate rows are merged with comma.

        Table columns: ФИО | Email | Дата рождения | Телефон
        """
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Cm, Pt, RGBColor

        # ── Deduplicate ──────────────────────────────────────────────────
        merged: Dict[str, Dict[str, Any]] = {}
        for rec in rows:
            fn = " ".join(
                p for p in [
                    str(rec.get("last_name") or "").strip(),
                    str(rec.get("first_name") or "").strip(),
                    str(rec.get("middle_name") or "").strip(),
                ] if p
            )
            bd = str(rec.get("birthday") or "").strip()
            key = f"{fn.lower()}|{bd}"

            if key not in merged:
                merged[key] = {
                    "fio": fn or "—",
                    "birthday": bd or "—",
                    "phones": set(),
                    "emails": set(),
                }

            phone_val = str(rec.get("phone") or "").strip()
            if phone_val:
                merged[key]["phones"].add(phone_val)

            email_val = str(rec.get("email") or "").strip()
            if email_val:
                merged[key]["emails"].add(email_val)

        table_rows = list(merged.values())

        # ── Build document ────────────────────────────────────────────────
        C_NAVY  = RGBColor(0x1B, 0x2A, 0x4A)
        C_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
        C_TEXT  = RGBColor(0x1A, 0x1A, 0x1A)
        BG_NAVY = "1B2A4A"
        BG_ALT  = "F7F9FC"
        BG_WH   = "FFFFFF"
        BORDER  = "C8D6E5"

        doc = Document()
        for sec in doc.sections:
            sec.top_margin    = Cm(1.5)
            sec.bottom_margin = Cm(1.5)
            sec.left_margin   = Cm(1.5)
            sec.right_margin  = Cm(1.5)
            sec.page_width    = Cm(29.7)   # A4 landscape
            sec.page_height   = Cm(21.0)
            sec.orientation   = 1          # WD_ORIENT.LANDSCAPE

        def _shd(cell, fill: str):
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), fill)
            tcPr.append(shd)

        def _borders(cell, clr: str = BORDER):
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            tcBorders = OxmlElement("w:tcBorders")
            for side in ("top", "left", "bottom", "right"):
                el = OxmlElement(f"w:{side}")
                el.set(qn("w:val"), "single")
                el.set(qn("w:sz"), "4")
                el.set(qn("w:space"), "0")
                el.set(qn("w:color"), clr)
                tcBorders.append(el)
            tcPr.append(tcBorders)

        def _cell_margins(cell, twips: int = 80):
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            tcMar = OxmlElement("w:tcMar")
            for side in ("top", "left", "bottom", "right"):
                el = OxmlElement(f"w:{side}")
                el.set(qn("w:w"), str(twips))
                el.set(qn("w:type"), "dxa")
                tcMar.append(el)
            tcPr.append(tcMar)

        def _write(cell, text: str, color: RGBColor, size_pt: int,
                   bold: bool = False, align=WD_ALIGN_PARAGRAPH.LEFT):
            p = cell.paragraphs[0]
            p.clear()
            p.alignment = align
            run = p.add_run(text)
            run.font.color.rgb = color
            run.font.size = Pt(size_pt)
            run.font.bold = bold

        now = datetime.now().strftime("%d.%m.%Y %H:%M")

        # Title paragraph
        title_p = doc.add_paragraph()
        title_p.paragraph_format.space_after = Pt(6)
        title_run = title_p.add_run("Выгрузка результатов поиска")
        title_run.bold = True
        title_run.font.size = Pt(14)
        title_run.font.color.rgb = C_NAVY

        meta_p = doc.add_paragraph()
        meta_p.paragraph_format.space_after = Pt(10)
        meta_run = meta_p.add_run(
            f"Дата: {now}"
            + (f"   Запрос: {search_description}" if search_description else "")
            + f"   Записей: {len(table_rows)}"
        )
        meta_run.font.size = Pt(9)
        meta_run.font.color.rgb = RGBColor(0x5A, 0x6A, 0x7A)

        # Table
        HEADERS = ["ФИО", "Email", "Дата рождения", "Телефон"]
        COL_W   = [Cm(9), Cm(6), Cm(4), Cm(6)]

        tbl = doc.add_table(rows=0, cols=4)
        tbl.allow_autofit = False

        # Header row
        hdr_row = tbl.add_row()
        for i, (hdr, w) in enumerate(zip(HEADERS, COL_W)):
            cell = hdr_row.cells[i]
            cell.width = w
            _shd(cell, BG_NAVY)
            _borders(cell, BG_NAVY)
            _cell_margins(cell)
            _write(cell, hdr, C_WHITE, 10, bold=True)

        # Data rows
        for idx, rec in enumerate(table_rows):
            row = tbl.add_row()
            bg = BG_ALT if idx % 2 == 0 else BG_WH
            values = [
                rec["fio"],
                ", ".join(sorted(rec["emails"])) or "—",
                rec["birthday"],
                ", ".join(sorted(rec["phones"])) or "—",
            ]
            for i, (val, w) in enumerate(zip(values, COL_W)):
                cell = row.cells[i]
                cell.width = w
                _shd(cell, bg)
                _borders(cell)
                _cell_margins(cell)
                _write(cell, val, C_TEXT, 9)

        buf = io.BytesIO()
        doc.save(buf)
        buf.seek(0)
        return buf.read()

    # ─────────────────────────── Font helpers ─────────────────────────────────

    @staticmethod
    def _register_pdf_fonts(pdfmetrics, TTFont):
        """Try to register Cyrillic-capable TTF fonts. Returns (normal, bold) names."""
        font_name = "Helvetica"
        font_bold = "Helvetica-Bold"

        for path in _CYRILLIC_FONT_PATHS:
            if not os.path.exists(path):
                continue
            try:
                pdfmetrics.registerFont(TTFont("CyrillicFont", path))
                font_name = "CyrillicFont"
                font_bold = "CyrillicFont"
                logger.info(f"[EXPORT] Registered PDF font: {path}")
                break
            except Exception as e:
                logger.warning(f"[EXPORT] Failed to register font {path}: {e}")

        if font_name == "CyrillicFont":
            for bold_path in _CYRILLIC_BOLD_PATHS:
                if not os.path.exists(bold_path):
                    continue
                try:
                    pdfmetrics.registerFont(TTFont("CyrillicFont-Bold", bold_path))
                    from reportlab.pdfbase.pdfmetrics import registerFontFamily
                    registerFontFamily(
                        "CyrillicFont",
                        normal="CyrillicFont",
                        bold="CyrillicFont-Bold",
                    )
                    font_bold = "CyrillicFont-Bold"
                    logger.info(f"[EXPORT] Registered bold PDF font: {bold_path}")
                    break
                except Exception as e:
                    logger.warning(f"[EXPORT] Failed to register bold font {bold_path}: {e}")

        if font_name == "Helvetica":
            logger.warning(
                "[EXPORT] No Cyrillic TTF font found. "
                "Install fonts-dejavu-core in Docker to enable Cyrillic PDF support."
            )

        return font_name, font_bold
