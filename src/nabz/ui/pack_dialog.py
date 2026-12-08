"""پنجرهٔ «ضریب تعداد در دست».

ایساکو برای بعضی کالاها قیمت «یک عدد» می‌دهد ولی سایت همان کالا را «دست
۸تایی» یا «۱۶تایی» می‌فروشد. اینجا برای هر محصول تعداد در دست را وارد
می‌کنید و قیمت سایت = قیمت تکی ایساکو × ضریب (با همان درصد سود) می‌شود.
ضریب ۱ یعنی عادی.

هر محصول می‌تواند «درصد سود اختصاصی» هم داشته باشد که یک بار تعریف می‌شود و در
هر سینک (دستی و خودکار) جای درصد کلی تنظیمات می‌نشیند.
"""

from __future__ import annotations

from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..pricelist import parse_percent
from ..pricing import compute as compute_price
from .widgets import fa, make_copyable, money, muted, setup_columns

_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def parse_multiplier(text: str) -> int | None:
    """«۸» یا «8» → ۸. خالی → ۱. نامعتبر → None."""
    text = (text or "").strip().translate(_PERSIAN_DIGITS)
    if not text:
        return 1
    if not text.isdigit():
        return None
    value = int(text)
    return value if 1 <= value <= 1000 else None


class PackDialog(QDialog):
    """``items``: ``SyncItem``هایی که قیمت ایساکو دارند؛ ``pack_map``: ضریب‌های فعلی."""

    COLS = ["کد", "نام محصول سایت", "قیمت تکی ایساکو (درصد کلی)", "ضریب تعداد در دست",
            "درصد سود اختصاصی", "قیمت سایت با این تنظیم", "قیمت فعلی سایت"]
    C_SKU, C_NAME, C_UNIT, C_MULT, C_PCT, C_NEW, C_CUR = range(7)

    def __init__(self, items, pack_map: dict[str, int], price_rules, parent=None,
                 markup_map: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("ضریب تعداد و درصد سود اختصاصی")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(1150, 620)
        self._rules = price_rules
        self._items = [i for i in items if i.isaco is not None and i.sku]
        self._initial = dict(pack_map)
        self._filling = True
        self.result_map: dict[str, int] = {}
        self.result_markup: dict[str, Decimal] = {}
        markup_map = markup_map or {}

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>ضریب تعداد و درصد سود اختصاصی</b>"))
        lay.addWidget(muted(
            "اگر ایساکو قیمت «یک عدد» را می‌دهد ولی روی سایت «دست ۸تایی» می‌فروشید، "
            "در ستون «ضریب» عدد ۸ را بنویسید. قیمت سایت = قیمت تکی ایساکو × ضریب. "
            "ضریب ۱ یا خالی یعنی عادی. «درصد سود اختصاصی» (مثبت = افزایش، منفی = تخفیف) "
            "جای درصد کلی تنظیمات برای همین کالا می‌نشیند؛ خالی = درصد کلی. هر دو یک بار "
            "تعریف می‌شوند و در هر سینک خودکار اعمال می‌شوند. بعد از ذخیره، «دریافت و "
            "مقایسه» را بزنید."))

        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("جستجو با نام یا کد ...")
        self.search.textChanged.connect(lambda *_: self._filter())
        self.only_set = QCheckBox("فقط محصولات دارای ضریب یا درصد اختصاصی")
        self.only_set.toggled.connect(lambda *_: self._filter())
        top.addWidget(self.search, 1)
        top.addWidget(self.only_set)
        lay.addLayout(top)

        self.table = QTableWidget(len(self._items), len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.SelectedClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed)
        setup_columns(self.table, {self.C_SKU: 110, self.C_NAME: 380, self.C_UNIT: 180,
                                   self.C_MULT: 130, self.C_PCT: 130, self.C_NEW: 160,
                                   self.C_CUR: 130})
        for r, item in enumerate(self._items):
            unit = compute_price(isaco_retail=item.isaco.retail, isaco_vat=item.isaco.vat,
                                 isaco_wholesale=item.isaco.wholesale,
                                 rules=price_rules).price
            cells = {
                self.C_SKU: item.sku, self.C_NAME: item.name,
                self.C_UNIT: money(unit, unit=""),
                self.C_MULT: str(pack_map.get(item.sku, "")) if pack_map.get(item.sku, 1) > 1 else "",
                self.C_PCT: (str(markup_map[item.sku].normalize()) if item.sku in markup_map else ""),
                self.C_CUR: money(item.current_price, unit=""),
            }
            for c, text in cells.items():
                cell = QTableWidgetItem(text)
                if c != self.C_NAME:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if c not in (self.C_MULT, self.C_PCT):
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(r, c, cell)
            self.table.setItem(r, self.C_NEW, QTableWidgetItem(""))
            self.table.item(r, self.C_NEW).setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.item(r, self.C_NEW).setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.item(r, self.C_UNIT).setData(Qt.ItemDataRole.UserRole, unit)
            self._refresh_row(r)
        make_copyable(self.table, code_columns=(self.C_SKU,))
        self.table.itemChanged.connect(self._on_changed)
        self._filling = False
        lay.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.summary = QLabel("")
        buttons.addWidget(self.summary)
        buttons.addStretch(1)
        cancel = QPushButton("انصراف")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("ذخیره")
        ok.setObjectName("Success")
        ok.clicked.connect(self._accept)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        lay.addLayout(buttons)
        self._update_summary()
        self._filter()

    # -- داخلی -------------------------------------------------------------

    def _mult(self, r: int) -> int | None:
        return parse_multiplier(self.table.item(r, self.C_MULT).text())

    def _pct(self, r: int):
        """درصد اختصاصی: Decimal، یا None (خالی)، یا False (نامعتبر)."""
        try:
            return parse_percent(self.table.item(r, self.C_PCT).text())
        except ValueError:
            return False

    def _refresh_row(self, r: int) -> None:
        mult, pct = self._mult(r), self._pct(r)
        cell = self.table.item(r, self.C_NEW)
        mcell, pcell = self.table.item(r, self.C_MULT), self.table.item(r, self.C_PCT)
        red = QBrush(QColor("#ffcdd2"))
        mcell.setBackground(red if mult is None else QBrush())
        pcell.setBackground(red if pct is False else QBrush())
        if mult is None or pct is False:
            cell.setText("مقدار نامعتبر")
            cell.setBackground(QBrush())
            return
        item = self._items[r]
        price = compute_price(
            isaco_retail=item.isaco.retail, isaco_vat=item.isaco.vat,
            isaco_wholesale=item.isaco.wholesale, rules=self._rules,
            multiplier=mult, markup_override=pct).price
        cell.setText(money(price, unit=""))
        special = mult > 1 or pct is not None
        cell.setBackground(QBrush(QColor("#e8f5e9")) if special else QBrush())
        if mult > 1:
            mcell.setBackground(QBrush(QColor("#fff8e1")))
        if pct is not None:
            pcell.setBackground(QBrush(QColor("#fff8e1")))

    def _on_changed(self, cell: QTableWidgetItem) -> None:
        if self._filling or cell.column() not in (self.C_MULT, self.C_PCT):
            return
        self._refresh_row(cell.row())
        self._update_summary()

    def _filter(self) -> None:
        text = self.search.text().strip()
        only = self.only_set.isChecked()
        for r, item in enumerate(self._items):
            ok = not text or text in item.sku or text in item.name
            if ok and only:
                ok = (self._mult(r) or 1) > 1 or self._pct(r) not in (None,)
            self.table.setRowHidden(r, not ok)

    def _collect(self) -> tuple[dict[str, int], dict[str, Decimal]]:
        packs, markups = {}, {}
        for r, item in enumerate(self._items):
            mult, pct = self._mult(r), self._pct(r)
            if mult and mult > 1:
                packs[item.sku] = mult
            if pct is not None and pct is not False:
                markups[item.sku] = pct
        return packs, markups

    def _bad_rows(self) -> int:
        return sum(1 for r in range(len(self._items))
                   if self._mult(r) is None or self._pct(r) is False)

    def _update_summary(self) -> None:
        packs, markups = self._collect()
        text = f"{fa(len(packs))} محصول با ضریب، {fa(len(markups))} با درصد اختصاصی"
        if self._bad_rows():
            text += f" — ⚠️ {fa(self._bad_rows())} مقدار نامعتبر"
        self.summary.setText(text)

    def _accept(self) -> None:
        if self._bad_rows():
            self.summary.setText("⚠️ ضریب باید عدد صحیح ۱ تا ۱۰۰۰ و درصد باید عدد باشد.")
            return
        self.result_map, self.result_markup = self._collect()
        self.accept()
