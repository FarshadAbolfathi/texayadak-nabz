"""خروجی لیست قیمت: اکسل و PDF (فارسی، راست‌به‌چپ، با لوگو و واترمارک)."""

from __future__ import annotations

import html
from pathlib import Path

from . import jalali
from .pricelist import ListRow, cell_value, visible_columns


def _fa(text) -> str:
    return jalali.fa_digits(text)


def _money_fa(value) -> str:
    if value is None or value == "":
        return "—"
    return _fa(f"{int(value):,}".replace(",", "٬"))


def _display(value, col_id: str) -> str:
    """مقدار خانه برای نمایش (PDF/پیش‌نمایش): عددها فارسی و با جداکنندهٔ هزارگان."""
    if value is None or value == "":
        return "—"
    if col_id in ("sku",):
        return str(value)
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return _fa(value) if col_id in ("row", "stock") else _money_fa(value)
    return str(value)


def display_cell(row: ListRow, col_id: str, index: int, cfg: dict) -> str:
    return _display(cell_value(row, col_id, index, cfg), col_id)


def _date() -> str:
    return jalali.fa_digits(str(jalali.today()).replace("-", "/"))


def _info_lines(cfg: dict) -> list[str]:
    return [ln.strip() for ln in (cfg.get("shop_info") or "").splitlines() if ln.strip()]


# -- اکسل -------------------------------------------------------------------


def export_xlsx(path: str | Path, rows: list[ListRow], cfg: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    cols = visible_columns(cfg)
    if not cols:
        raise ValueError("حداقل یک ستون باید انتخاب شود.")
    wb = Workbook()
    ws = wb.active
    ws.title = "لیست قیمت"
    ws.sheet_view.rightToLeft = True
    ncols = len(cols)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    right = Alignment(horizontal="right", vertical="center", wrap_text=True)
    thin = Side(style="thin", color="C7CED7")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def banner(text: str, *, size=11, bold=False, height=None) -> None:
        r = ws.max_row + 1 if ws.max_row > 1 or ws["A1"].value else 1
        ws.cell(row=r, column=1, value=text)
        if ncols > 1:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncols)
        ws.cell(row=r, column=1).font = Font(size=size, bold=bold)
        ws.cell(row=r, column=1).alignment = center
        if height:
            ws.row_dimensions[r].height = height

    logo = (cfg.get("logo_path") or "").strip()
    if logo and Path(logo).is_file():
        try:
            from openpyxl.drawing.image import Image as XlImage
            img = XlImage(logo)
            scale = 60 / max(img.height, 1)
            img.height, img.width = 60, int(img.width * scale)
            ws.add_image(img, "A1")
            ws.row_dimensions[1].height = 48
            ws["A1"].value = " "
        except Exception:  # noqa: BLE001 - بدون لوگو هم خروجی ساخته شود
            pass
    if cfg.get("title"):
        banner(cfg["title"], size=16, bold=True, height=26)
    if cfg.get("top_text"):
        banner(cfg["top_text"], size=11)
    for line in _info_lines(cfg):
        banner(line, size=10)
    if cfg.get("show_date"):
        banner(f"تاریخ: {_date()}", size=10)

    header_row = ws.max_row + 2
    fill = PatternFill("solid", fgColor="1565C0")
    for c, col in enumerate(cols, start=1):
        cell = ws.cell(row=header_row, column=c, value=col["title"])
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = center
        cell.border = border
    for i, row in enumerate(rows, start=1):
        for c, col in enumerate(cols, start=1):
            value = cell_value(row, col["id"], i, cfg)
            cell = ws.cell(row=header_row + i, column=c, value=value)
            cell.border = border
            if isinstance(value, int) and col["id"] not in ("row", "stock"):
                cell.number_format = "#,##0"
            cell.alignment = right if col["id"] in ("name", "category") else center
    widths = {"row": 7, "sku": 14, "name": 52, "category": 24, "stock": 10}
    for c, col in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(c)].width = widths.get(col["id"], 18)
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    if rows:
        ws.auto_filter.ref = f"A{header_row}:{get_column_letter(ncols)}{header_row + len(rows)}"
    if cfg.get("footer_text"):
        r = header_row + len(rows) + 2
        ws.cell(row=r, column=1, value=cfg["footer_text"])
        if ncols > 1:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncols)
        ws.cell(row=r, column=1).alignment = center
    # واترمارک: اکسل پس‌زمینهٔ متنی ندارد؛ در سرصفحهٔ چاپ می‌آید
    if cfg.get("watermark_enabled") and cfg.get("watermark_text"):
        ws.oddHeader.center.text = cfg["watermark_text"]
        ws.oddHeader.center.size = 20
        ws.oddHeader.center.color = "BBBBBB"
    ws.page_setup.orientation = "portrait" if ncols <= 6 else "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{header_row}:{header_row}"
    wb.save(str(path))


# -- PDF --------------------------------------------------------------------


def build_html(rows: list[ListRow], cfg: dict, *, has_logo: bool) -> str:
    cols = visible_columns(cfg)
    if not cols:
        raise ValueError("حداقل یک ستون باید انتخاب شود.")
    e = html.escape
    parts = ['<html><body dir="rtl" style="font-size:9pt;">']
    if has_logo:
        parts.append('<p align="center"><img src="logo" height="60"></p>')
    if cfg.get("title"):
        parts.append(f'<h2 align="center" style="margin:2px;">{e(cfg["title"])}</h2>')
    if cfg.get("top_text"):
        parts.append(f'<p align="center" style="margin:2px;">{e(cfg["top_text"])}</p>')
    for line in _info_lines(cfg):
        parts.append(f'<p align="center" style="margin:0;font-size:8pt;color:#444;">{e(line)}</p>')
    if cfg.get("show_date"):
        parts.append(
            f'<p align="center" style="margin:2px;font-size:8pt;color:#444;">'
            f'تاریخ: {e(_date())}</p>')
    parts.append("<p></p>")
    widths = {"row": 5, "sku": 11, "stock": 8}
    named = sum(1 for c in cols if c["id"] == "name")
    parts.append('<table width="100%" border="1" cellspacing="0" cellpadding="4" '
                 'style="border-color:#9aa5b1;border-collapse:collapse;">')
    parts.append("<thead><tr>")
    for col in cols:
        w = widths.get(col["id"])
        wattr = f' width="{w}%"' if w else (' width="40%"' if col["id"] == "name" and named else "")
        parts.append(f'<th{wattr} bgcolor="#1565c0" style="color:#ffffff;" align="center">'
                     f'{e(col["title"])}</th>')
    parts.append("</tr></thead>")
    for i, row in enumerate(rows, start=1):
        parts.append("<tr>")
        for col in cols:
            align = "right" if col["id"] in ("name", "category") else "center"
            parts.append(f'<td align="{align}">{e(display_cell(row, col["id"], i, cfg))}</td>')
        parts.append("</tr>")
    parts.append("</table>")
    if cfg.get("footer_text"):
        parts.append(f'<p align="center" style="font-size:8pt;">{e(cfg["footer_text"])}</p>')
    parts.append("</body></html>")
    return "".join(parts)


def export_pdf(path: str | Path, rows: list[ListRow], cfg: dict) -> None:
    from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
    from PySide6.QtGui import (
        QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter,
        QTextDocument, QTextOption,
    )

    logo = (cfg.get("logo_path") or "").strip()
    image = QImage(logo) if logo and Path(logo).is_file() else QImage()
    has_logo = not image.isNull()

    writer = QPdfWriter(str(path))
    cols = visible_columns(cfg)
    landscape = len(cols) > 6
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageOrientation(
        QPageLayout.Orientation.Landscape if landscape else QPageLayout.Orientation.Portrait)
    writer.setPageMargins(QMarginsF(12, 12, 12, 16), QPageLayout.Unit.Millimeter)
    writer.setResolution(96)
    writer.setTitle(cfg.get("title") or "لیست قیمت")

    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(writer)
    font = QFont("Vazirmatn")
    font.setFamilies(["Vazirmatn", "Segoe UI", "Tahoma", "Arial"])
    font.setPointSize(9)
    doc.setDefaultFont(font)
    opt = QTextOption()
    opt.setTextDirection(Qt.LayoutDirection.RightToLeft)
    doc.setDefaultTextOption(opt)
    if has_logo:
        doc.addResource(QTextDocument.ResourceType.ImageResource, "logo", image)
    page = writer.pageLayout().paintRectPixels(writer.resolution())
    doc.setPageSize(QSizeF(page.width(), page.height()))
    doc.setHtml(build_html(rows, cfg, has_logo=has_logo))
    doc.setPageSize(QSizeF(page.width(), page.height()))

    wm_text = (cfg.get("watermark_text") or "").strip() if cfg.get("watermark_enabled") else ""
    painter = QPainter(writer)
    try:
        total = max(doc.pageCount(), 1)
        w, h = page.width(), page.height()
        for n in range(total):
            if n:
                writer.newPage()
            if wm_text:
                painter.save()
                painter.translate(w / 2, h / 2)
                painter.rotate(-35)
                wm_font = QFont(font)
                wm_font.setPointSize(60 if len(wm_text) < 14 else 36)
                wm_font.setBold(True)
                painter.setFont(wm_font)
                painter.setPen(QColor(150, 150, 150, 55))
                painter.drawText(QRectF(-h, -h / 4, 2 * h, h / 2),
                                 Qt.AlignmentFlag.AlignCenter, wm_text)
                painter.restore()
            painter.save()
            painter.translate(0, -n * h)
            doc.drawContents(painter, QRectF(0, n * h, w, h))
            painter.restore()
            painter.save()
            painter.setFont(font)
            painter.setPen(QColor(110, 110, 110))
            painter.drawText(QRectF(0, h - 14, w, 14), Qt.AlignmentFlag.AlignCenter,
                             f"{_fa(n + 1)} / {_fa(total)}")
            painter.restore()
    finally:
        painter.end()
