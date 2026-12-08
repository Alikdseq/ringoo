"""Формирование HTML/PDF документов анкеты кандидата."""

from __future__ import annotations

from html import escape
from io import BytesIO

from .models import JobApplication

_FIELDS: list[tuple[str, str]] = [
    ("Должность", "position"),
    ("ФИО полностью", "full_name"),
    ("Дата рождения", "birth_date"),
    ("Телефон", "phone"),
    ("E-mail", "email"),
    ("Адрес проживания", "address"),
    ("Образование (учебное заведение, год окончания)", "education"),
    ("Последнее место работы (организация, должность, период)", "last_job"),
    ("Опыт в продажах / сотовой связи", "sales_experience"),
    ("Владение ПК, кассовыми программами, CRM", "pc_skills"),
    ("Желаемый график работы", "desired_schedule"),
    ("Желаемый уровень дохода", "desired_salary"),
    ("Готовность к сменному графику и работе в выходные", "ready_shift_weekends"),
    ("Возможная дата выхода на работу", "available_from"),
    ("Откуда узнали о вакансии", "vacancy_source"),
]


def _value(app: JobApplication, attr: str) -> str:
    raw = getattr(app, attr, None)
    if raw is None or raw == "":
        return "—"
    if attr == "birth_date":
        return raw.strftime("%d.%m.%Y")
    if attr == "accuracy_confirmed":
        return "Да" if raw else "Нет"
    return str(raw)


def render_job_application_html(app: JobApplication) -> str:
    rows = []
    for label, attr in _FIELDS:
        rows.append(
            "<tr>"
            f"<th>{escape(label)}</th>"
            f"<td>{escape(_value(app, attr)).replace(chr(10), '<br>')}</td>"
            "</tr>"
        )
    submitted = app.created_at.strftime("%d.%m.%Y %H:%M") if app.created_at else "—"
    accuracy = "Да" if app.accuracy_confirmed else "Нет"
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8"/>
<title>Анкета кандидата {escape(app.application_number)}</title>
<style>
  body {{ font-family: Arial, sans-serif; color: #111; margin: 24px; }}
  h1 {{ font-size: 22px; margin: 0 0 8px; }}
  .meta {{ color: #555; margin-bottom: 20px; font-size: 14px; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ border: 1px solid #ddd; padding: 10px; vertical-align: top; text-align: left; }}
  th {{ width: 38%; background: #f7f7f7; font-weight: 600; }}
  @media print {{
    body {{ margin: 0; }}
    a {{ color: inherit; text-decoration: none; }}
  }}
</style>
</head>
<body>
  <h1>Анкета кандидата</h1>
  <div class="meta">
    Номер: {escape(app.application_number)}<br/>
    Дата подачи: {escape(submitted)}<br/>
    Статус: {escape(app.get_status_display())}<br/>
    Достоверность сведений подтверждена: {escape(accuracy)}
  </div>
  <table>
    {''.join(rows)}
  </table>
</body>
</html>
"""


def render_job_application_pdf(app: JobApplication) -> bytes:
    """Аккуратный PDF с полями анкеты (reportlab)."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    font_name, font_bold = _register_cyrillic_fonts()
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Анкета кандидата {app.application_number}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "JobTitle",
        parent=styles["Heading1"],
        fontName=font_bold,
        fontSize=16,
        leading=20,
        alignment=TA_CENTER,
        spaceAfter=8,
    )
    meta_style = ParagraphStyle(
        "JobMeta",
        parent=styles["Normal"],
        fontName=font_name,
        fontSize=10,
        leading=14,
        alignment=TA_LEFT,
        textColor=colors.HexColor("#444444"),
        spaceAfter=10,
    )
    cell_style = ParagraphStyle(
        "JobCell",
        parent=styles["Normal"],
        fontName=font_name,
        fontSize=9,
        leading=12,
        alignment=TA_LEFT,
    )
    head_style = ParagraphStyle(
        "JobHead",
        parent=cell_style,
        fontName=font_bold,
    )

    submitted = app.created_at.strftime("%d.%m.%Y %H:%M") if app.created_at else "—"
    accuracy = "Да" if app.accuracy_confirmed else "Нет"

    story = [
        Paragraph("Анкета кандидата", title_style),
        Paragraph(
            f"Номер: {escape(app.application_number)}<br/>"
            f"Дата подачи: {escape(submitted)}<br/>"
            f"Статус: {escape(app.get_status_display())}<br/>"
            f"Достоверность сведений подтверждена: {escape(accuracy)}",
            meta_style,
        ),
        Spacer(1, 4),
    ]

    data = [
        [
            Paragraph("Вопрос", head_style),
            Paragraph("Ответ", head_style),
        ]
    ]
    for label, attr in _FIELDS:
        data.append(
            [
                Paragraph(escape(label), cell_style),
                Paragraph(escape(_value(app, attr)).replace("\n", "<br/>"), cell_style),
            ]
        )

    table = Table(data, colWidths=[70 * mm, 100 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f2f2f2")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(table)

    def _page_number(canvas, _doc):
        canvas.saveState()
        canvas.setFont(font_name, 8)
        canvas.setFillColor(colors.HexColor("#666666"))
        page = canvas.getPageNumber()
        canvas.drawCentredString(A4[0] / 2, 10 * mm, f"Страница {page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_page_number, onLaterPages=_page_number)
    return buffer.getvalue()


def _register_cyrillic_fonts() -> tuple[str, str]:
    """Подобрать TTF с кириллицей (bundled / Docker DejaVu / Windows)."""
    import os
    from pathlib import Path

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    fonts_dir = Path(__file__).resolve().parent / "fonts"
    pairs = [
        # Бандл в репозитории (если присутствует).
        (fonts_dir / "DejaVuSans.ttf", fonts_dir / "DejaVuSans-Bold.ttf"),
        # Docker: fonts-dejavu-core.
        (
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ),
        (
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        ),
        # Локальная Windows-разработка.
        (
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf",
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arialbd.ttf",
        ),
        (
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "Arial.ttf",
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arialbd.ttf",
        ),
    ]
    regular_name = "RingooJobSans"
    bold_name = "RingooJobSans-Bold"
    for regular, bold in pairs:
        if not regular.is_file():
            continue
        try:
            pdfmetrics.getFont(regular_name)
        except KeyError:
            pdfmetrics.registerFont(TTFont(regular_name, str(regular)))
        if bold.is_file():
            try:
                pdfmetrics.getFont(bold_name)
            except KeyError:
                pdfmetrics.registerFont(TTFont(bold_name, str(bold)))
            return regular_name, bold_name
        return regular_name, regular_name
    # Fallback без кириллицы — лучше явно, чем молча ломать Docker.
    return "Helvetica", "Helvetica-Bold"


def _register_cyrillic_font() -> str:
    """Обратная совместимость: обычный шрифт."""
    return _register_cyrillic_fonts()[0]
