"""تب «لیست قیمت همکاران».

کالاهای موجودِ سایت را با قیمت نشان می‌دهد؛ کارفرما پیش از گرفتن خروجی تصمیم
می‌گیرد کدام ستون بماند، ستون‌های قیمت (هر کدام یک گروه همکار با درصد خودش)
اضافه یا حذف کند، روی قیمت فروش یا خرید درصد بزند، برای هر محصول درصد اختصاصی
بدهد و سربرگ، لوگو و واترمارک را تنظیم کند. خروجی: اکسل یا PDF.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ... import jalali
from ...config import CredentialStore
from ...db import Database
from ...pricelist import (
    BASE_BUY,
    BASE_SITE,
    FIXED_COLUMNS,
    build_rows,
    buy_map_from_isaco,
    load_config,
    parse_percent,
    visible_columns,
)
from ...pricelist_export import display_cell, export_pdf, export_xlsx
from ..services import woo_client_from_store
from ..widgets import Card, fa, make_copyable, muted, setup_columns
from ..workers import run_async

_log = logging.getLogger("nabz.ui")

_BASE_LABELS = {BASE_SITE: "قیمت فروش سایت", BASE_BUY: "قیمت خرید (عمدهٔ ایساکو)"}


def _fetch(store: CredentialStore):
    woo = woo_client_from_store(store)
    if woo is None:
        raise RuntimeError("اطلاعات اتصال ووکامرس در تنظیمات کامل نیست.")
    return woo.fetch_products()


def _load_buy(db: Database, skus: list[str]) -> dict[str, int]:
    path = db.get_setting("isaco_excel_path", "")
    if not (path and Path(path).is_file()):
        raise RuntimeError(
            "فایل لیست قیمت ایساکو پیدا نشد. اول در «سینک ایساکو» لیست را دریافت کنید.")
    from ...sources.isaco_excel import load
    return buy_map_from_isaco(load(path), db.get_pack_map(), skus, db.get_code_map())


class PriceListTab(QWidget):
    C_INC = 0     # ستون تیک «در لیست باشد» در پیش‌نمایش

    def __init__(self, db: Database, store: CredentialStore, parent=None):
        super().__init__(parent)
        self.db = db
        self.store = store
        self.cfg = load_config(db.get_setting("pricelist_cfg", None))
        self.overrides: dict[str, str] = dict(db.get_setting("pricelist_overrides", {}) or {})
        self.excluded: set[str] = set(db.get_setting("pricelist_excluded", []) or [])
        self._products = []
        self._buy: dict[str, int] | None = None
        self._buy_loading = False
        self._rows = []
        self._filling = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._rebuild)
        self._build()
        self._write_settings_widgets()
        self._write_columns_table()

    # -- ساخت رابط -------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        # ۱) دریافت
        top = Card("لیست قیمت همکاران")
        top.add(muted(
            "۱) کالاهای موجود را از سایت بگیرید  ←  ۲) ستون‌ها و درصدها را تنظیم کنید  ←  "
            "۳) در پیش‌نمایش کالاها را بررسی کنید  ←  ۴) خروجی اکسل یا PDF بگیرید. "
            "همهٔ تنظیمات ذخیره می‌شوند و دفعهٔ بعد همین‌جا آمادهٔ استفاده‌اند."))
        row = QHBoxLayout()
        self.load_btn = QPushButton("⬇️  دریافت کالاهای موجود از سایت")
        self.load_btn.setObjectName("Primary")
        self.load_btn.clicked.connect(self._load)
        row.addWidget(self.load_btn)
        self.only_stock = QCheckBox("فقط کالاهای موجود")
        self.only_stock.toggled.connect(self._on_setting_changed)
        row.addWidget(self.only_stock)
        row.addStretch(1)
        self.status = QLabel("")
        row.addWidget(self.status)
        top.body().addLayout(row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        top.add(self.progress)
        layout.addWidget(top)

        # ۲) ستون‌ها و درصد
        cols = Card("ستون‌ها و درصد قیمت")
        cols.add(muted(
            "تیک «نمایش» = ستون در پیش‌نمایش و خروجی بیاید. عنوان هر ستون قابل ویرایش است. "
            "«ستون قیمت» یعنی یک قیمت با درصد دلخواه روی قیمت فروش سایت یا قیمت خرید؛ "
            "هر چند ستون که بخواهید اضافه کنید (مثلاً یک ستون برای هر گروه همکار). "
            "درصد مثبت = افزایش، منفی = تخفیف (مثلاً ‎-۱۰ یعنی ۱۰٪ تخفیف)."))
        self.col_table = QTableWidget(0, 5)
        self.col_table.setHorizontalHeaderLabels(
            ["نمایش", "ستون", "عنوان در خروجی", "مبنای قیمت", "درصد"])
        self.col_table.verticalHeader().setVisible(False)
        self.col_table.verticalHeader().setDefaultSectionSize(38)
        self.col_table.setMinimumHeight(8 * 38 + 44)
        self.col_table.setMaximumHeight(11 * 38 + 44)
        setup_columns(self.col_table, {0: 70, 1: 150, 2: 260, 3: 230, 4: 90},
                      db=self.db, key="pricelist_cols")
        self.col_table.itemChanged.connect(self._on_columns_edited)
        cols.add(self.col_table)
        brow = QHBoxLayout()
        for text, fn in (("⬆️ بالا", lambda: self._move(-1)), ("⬇️ پایین", lambda: self._move(1)),
                         ("➕ افزودن ستون قیمت", self._add_price_col),
                         ("🗑 حذف ستون قیمت", self._del_price_col)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            brow.addWidget(b)
        brow.addStretch(1)
        self.per_product_check = QCheckBox("درصد اختصاصی محصول روی ستون‌های قیمت اثر بگذارد")
        self.per_product_check.setChecked(True)
        self.per_product_check.toggled.connect(self._on_setting_changed)
        brow.addWidget(self.per_product_check)
        cols.body().addLayout(brow)
        layout.addWidget(cols)

        # ۳) سربرگ، لوگو، واترمارک
        look = Card("سربرگ، لوگو و واترمارک")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.f_title = QLineEdit()
        self.f_top = QLineEdit()
        self.f_top.setPlaceholderText("یک جمله بالای لیست (مثلاً: قیمت‌ها تا پایان امروز معتبر است)")
        self.f_info = QPlainTextEdit()
        self.f_info.setPlaceholderText("اطلاعات فروشگاه؛ هر خط یک مورد (تلفن، آدرس، ...)")
        self.f_info.setFixedHeight(70)
        self.f_footer = QLineEdit()
        logo_row = QHBoxLayout()
        self.f_logo = QLineEdit()
        self.f_logo.setReadOnly(True)
        pick = QPushButton("انتخاب لوگو ...")
        pick.clicked.connect(self._pick_logo)
        clear = QPushButton("حذف")
        clear.clicked.connect(lambda: (self.f_logo.setText(""), self._on_setting_changed()))
        logo_row.addWidget(self.f_logo, 1)
        logo_row.addWidget(pick)
        logo_row.addWidget(clear)
        wm_row = QHBoxLayout()
        self.f_wm_on = QCheckBox("واترمارک (متن کمرنگ مورب پس‌زمینهٔ PDF)")
        self.f_wm = QLineEdit()
        wm_row.addWidget(self.f_wm_on)
        wm_row.addWidget(self.f_wm, 1)
        self.f_date = QCheckBox("تاریخ شمسی امروز در سربرگ چاپ شود")
        self.f_stock_mode = QComboBox()
        self.f_stock_mode.addItem("تعداد موجودی", "number")
        self.f_stock_mode.addItem("فقط «موجود»", "text")
        self.f_round = QSpinBox()
        self.f_round.setRange(0, 1_000_000)
        self.f_round.setSingleStep(500)
        self.f_round.setSuffix(" تومان")
        self.f_round.setToolTip("قیمت‌ها به نزدیک‌ترین مضرب این عدد رند می‌شوند (۰ = بدون رند)")
        form.addRow("عنوان لیست:", self.f_title)
        form.addRow("جملهٔ بالای صفحه:", self.f_top)
        form.addRow("اطلاعات فروشگاه:", self.f_info)
        form.addRow("لوگو:", logo_row)
        form.addRow("واترمارک:", wm_row)
        form.addRow("پایین صفحه:", self.f_footer)
        form.addRow("ستون موجودی:", self.f_stock_mode)
        form.addRow("رند کردن قیمت‌ها:", self.f_round)
        form.addRow("", self.f_date)
        look.body().addLayout(form)
        layout.addWidget(look)
        for w in (self.f_title, self.f_top, self.f_footer, self.f_wm):
            w.textChanged.connect(self._on_setting_changed)
        self.f_info.textChanged.connect(self._on_setting_changed)
        self.f_wm_on.toggled.connect(self._on_setting_changed)
        self.f_date.toggled.connect(self._on_setting_changed)
        self.f_stock_mode.currentIndexChanged.connect(self._on_setting_changed)
        self.f_round.valueChanged.connect(self._on_setting_changed)

        # ۴) پیش‌نمایش و خروجی
        prev = Card("پیش‌نمایش و خروجی")
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("جستجو با نام یا کد ...")
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(lambda *_: self._apply_filter())
        self.cat_filter = QComboBox()
        self.cat_filter.addItem("همهٔ دسته‌ها", "")
        self.cat_filter.currentIndexChanged.connect(lambda *_: self._apply_filter())
        bar.addWidget(self.search)
        bar.addWidget(self.cat_filter)
        for text, fn in (("درصد اختصاصی برای انتخاب‌شده‌ها ...", self._set_override_selected),
                         ("پاک کردن درصدهای اختصاصی", self._clear_overrides),
                         ("✔ همه در لیست", lambda: self._set_included(True)),
                         ("✖ هیچ‌کدام", lambda: self._set_included(False))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        prev.body().addLayout(bar)
        self.table = QTableWidget(0, 0)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(420)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.itemChanged.connect(self._on_table_edited)
        prev.add(self.table)
        out = QHBoxLayout()
        self.count_label = QLabel("")
        out.addWidget(self.count_label)
        out.addStretch(1)
        self.xlsx_btn = QPushButton("📊  خروجی اکسل")
        self.xlsx_btn.clicked.connect(lambda: self._export("xlsx"))
        self.pdf_btn = QPushButton("📄  خروجی PDF")
        self.pdf_btn.setObjectName("Success")
        self.pdf_btn.clicked.connect(lambda: self._export("pdf"))
        out.addWidget(self.xlsx_btn)
        out.addWidget(self.pdf_btn)
        prev.body().addLayout(out)
        layout.addWidget(prev)
        for b in (self.xlsx_btn, self.pdf_btn):
            b.setEnabled(False)

    # -- تنظیمات ↔ ویجت‌ها ---------------------------------------------------

    def _write_settings_widgets(self) -> None:
        c = self.cfg
        self._filling = True
        self.only_stock.setChecked(bool(c["only_in_stock"]))
        self.f_title.setText(c["title"])
        self.f_top.setText(c["top_text"])
        self.f_info.setPlainText(c["shop_info"])
        self.f_footer.setText(c["footer_text"])
        self.f_logo.setText(c["logo_path"])
        self.f_wm_on.setChecked(bool(c["watermark_enabled"]))
        self.f_wm.setText(c["watermark_text"])
        self.f_date.setChecked(bool(c["show_date"]))
        self.f_stock_mode.setCurrentIndex(max(0, self.f_stock_mode.findData(c["stock_mode"])))
        self.f_round.setValue(int(c["round_to"] or 0))
        self.per_product_check.setChecked(
            all(p.get("per_product", True) for p in c["price_columns"]))
        self._filling = False

    def _read_settings_widgets(self) -> None:
        c = self.cfg
        c["only_in_stock"] = self.only_stock.isChecked()
        c["title"] = self.f_title.text().strip()
        c["top_text"] = self.f_top.text().strip()
        c["shop_info"] = self.f_info.toPlainText()
        c["footer_text"] = self.f_footer.text().strip()
        c["logo_path"] = self.f_logo.text().strip()
        c["watermark_enabled"] = self.f_wm_on.isChecked()
        c["watermark_text"] = self.f_wm.text().strip()
        c["show_date"] = self.f_date.isChecked()
        c["stock_mode"] = self.f_stock_mode.currentData()
        c["round_to"] = self.f_round.value()
        for p in c["price_columns"]:
            p["per_product"] = self.per_product_check.isChecked()

    def _price_def(self, col_id: str) -> dict | None:
        return next((p for p in self.cfg["price_columns"] if p["id"] == col_id), None)

    def _write_columns_table(self) -> None:
        self._filling = True
        t = self.col_table
        t.setRowCount(len(self.cfg["columns"]))
        for r, col in enumerate(self.cfg["columns"]):
            pdef = self._price_def(col["id"])
            show = QTableWidgetItem()
            show.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            show.setCheckState(Qt.CheckState.Checked if col.get("show") else Qt.CheckState.Unchecked)
            show.setData(Qt.ItemDataRole.UserRole, col["id"])
            kind = "💲 ستون قیمت" if pdef else FIXED_COLUMNS[col["id"]]
            kind_item = QTableWidgetItem(kind)
            kind_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            title = QTableWidgetItem(col["title"])
            t.setItem(r, 0, show)
            t.setItem(r, 1, kind_item)
            t.setItem(r, 2, title)
            t.removeCellWidget(r, 3)
            if pdef:
                combo = QComboBox()
                for key, label in _BASE_LABELS.items():
                    combo.addItem(label, key)
                combo.setCurrentIndex(max(0, combo.findData(pdef["base"])))
                combo.currentIndexChanged.connect(lambda *_: self._on_columns_edited(None))
                t.setCellWidget(r, 3, combo)
                pct = QTableWidgetItem(str(pdef.get("percent", "0")))
                pct.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                t.setItem(r, 4, pct)
            else:
                for c in (3, 4):
                    blank = QTableWidgetItem("")
                    blank.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    blank.setBackground(QBrush(QColor("#f1f3f5")))
                    t.setItem(r, c, blank)
        self._filling = False

    def _read_columns_table(self) -> bool:
        """جدول ستون‌ها را در cfg می‌ریزد؛ اگر درصدی نامعتبر باشد False."""
        t = self.col_table
        cols, ok = [], True
        for r in range(t.rowCount()):
            col_id = t.item(r, 0).data(Qt.ItemDataRole.UserRole)
            cols.append({"id": col_id,
                         "title": t.item(r, 2).text().strip() or FIXED_COLUMNS.get(col_id, "قیمت"),
                         "show": t.item(r, 0).checkState() == Qt.CheckState.Checked})
            pdef = self._price_def(col_id)
            if pdef:
                combo = t.cellWidget(r, 3)
                if combo is not None:
                    pdef["base"] = combo.currentData()
                cell = t.item(r, 4)
                try:
                    parse_percent(cell.text())
                    cell.setBackground(QBrush())
                    pdef["percent"] = cell.text().strip() or "0"
                except ValueError:
                    cell.setBackground(QBrush(QColor("#ffcdd2")))
                    ok = False
        self.cfg["columns"] = cols
        return ok

    def _on_columns_edited(self, _item) -> None:
        if self._filling:
            return
        if self._read_columns_table():
            self._schedule()

    def _on_setting_changed(self, *_a) -> None:
        if self._filling:
            return
        self._read_settings_widgets()
        self._schedule()

    def _move(self, delta: int) -> None:
        r = self.col_table.currentRow()
        cols = self.cfg["columns"]
        n = r + delta
        if r < 0 or not (0 <= n < len(cols)):
            return
        self._read_columns_table()
        cols = self.cfg["columns"]
        cols[r], cols[n] = cols[n], cols[r]
        self._write_columns_table()
        self.col_table.setCurrentCell(n, 2)
        self._schedule()

    def _add_price_col(self) -> None:
        self._read_columns_table()
        used = {int(p["id"][1:]) for p in self.cfg["price_columns"] if p["id"][1:].isdigit()}
        n = next(i for i in range(1, 100) if i not in used)
        cid = f"p{n}"
        self.cfg["price_columns"].append(
            {"id": cid, "base": BASE_SITE, "percent": "0",
             "per_product": self.per_product_check.isChecked()})
        self.cfg["columns"].append({"id": cid, "title": f"قیمت گروه {fa(n)}", "show": True})
        self._write_columns_table()
        self.col_table.setCurrentCell(len(self.cfg["columns"]) - 1, 2)
        self._schedule()

    def _del_price_col(self) -> None:
        r = self.col_table.currentRow()
        if r < 0:
            return
        cid = self.col_table.item(r, 0).data(Qt.ItemDataRole.UserRole)
        if not self._price_def(cid):
            QMessageBox.information(self, "حذف ستون",
                                    "ستون‌های ثابت حذف نمی‌شوند؛ تیک «نمایش» را بردارید.")
            return
        if len(self.cfg["price_columns"]) <= 1:
            QMessageBox.information(self, "حذف ستون", "حداقل یک ستون قیمت باید بماند.")
            return
        self._read_columns_table()
        self.cfg["price_columns"] = [p for p in self.cfg["price_columns"] if p["id"] != cid]
        self.cfg["columns"] = [c for c in self.cfg["columns"] if c["id"] != cid]
        self._write_columns_table()
        self._schedule()

    def _pick_logo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "انتخاب لوگو", "", "تصویر (*.png *.jpg *.jpeg *.bmp)")
        if path:
            self.f_logo.setText(path)
            self._on_setting_changed()

    # -- بارگذاری و ساخت ردیف‌ها ------------------------------------------------

    def _load(self) -> None:
        self._busy(True, "در حال خواندن محصولات سایت ...")
        run_async(self, _fetch, self.store, on_done=self._on_loaded, on_failed=self._on_failed)

    def _on_loaded(self, products) -> None:
        self._busy(False)
        self._products = list(products)
        self._buy = None
        self._rebuild()

    def _on_failed(self, message: str) -> None:
        self._busy(False)
        self._buy_loading = False
        self.status.setText(f"خطا: {message}")
        QMessageBox.critical(self, "خطا", message)

    def _busy(self, busy: bool, text: str = "") -> None:
        self.progress.setVisible(busy)
        self.load_btn.setEnabled(not busy)
        if text:
            self.status.setText(text)

    def _needs_buy(self) -> bool:
        if any(p["base"] == BASE_BUY for p in self.cfg["price_columns"]):
            return True
        return any(c["id"] == "buy_price" and c.get("show") for c in self.cfg["columns"])

    def _schedule(self) -> None:
        self._timer.start()

    def _save_state(self) -> None:
        self.db.set_setting("pricelist_cfg", self.cfg)
        self.db.set_setting("pricelist_overrides", self.overrides)
        self.db.set_setting("pricelist_excluded", sorted(self.excluded))

    def _rebuild(self) -> None:
        self._save_state()
        if not self._products:
            return
        if self._needs_buy() and self._buy is None:
            if not self._buy_loading:
                self._buy_loading = True
                self._busy(True, "در حال خواندن قیمت خرید از لیست ایساکو ...")
                skus = [p.sku for p in self._products if p.sku]
                run_async(self, _load_buy, self.db, skus, on_done=self._on_buy_loaded,
                          on_failed=self._on_buy_failed)
            return
        self._rows = build_rows(self._products, self.cfg, self.overrides, self._buy)
        self._fill()

    def _on_buy_loaded(self, buy) -> None:
        self._buy_loading = False
        self._busy(False)
        self._buy = buy
        self._rebuild()

    def _on_buy_failed(self, message: str) -> None:
        self._buy_loading = False
        self._busy(False)
        self._buy = {}
        QMessageBox.warning(self, "قیمت خرید", message + "\n\nقیمت خرید خالی نمایش داده می‌شود.")
        self._rebuild()

    # -- پیش‌نمایش ---------------------------------------------------------

    def _fill(self) -> None:
        cols = visible_columns(self.cfg)
        self._filling = True
        t = self.table
        t.setUpdatesEnabled(False)
        t.clear()
        headers = ["در لیست"] + [c["title"] for c in cols] + ["درصد اختصاصی"]
        t.setColumnCount(len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setRowCount(len(self._rows))
        self._ovr_col = len(headers) - 1
        cats = sorted({c.strip() for r in self._rows for c in r.category.split("،") if c.strip()})
        current = self.cat_filter.currentData()
        self.cat_filter.blockSignals(True)
        self.cat_filter.clear()
        self.cat_filter.addItem("همهٔ دسته‌ها", "")
        for c in cats:
            self.cat_filter.addItem(c, c)
        self.cat_filter.setCurrentIndex(max(0, self.cat_filter.findData(current)))
        self.cat_filter.blockSignals(False)
        for r, row in enumerate(self._rows):
            inc = QTableWidgetItem()
            inc.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                         | Qt.ItemFlag.ItemIsSelectable)
            inc.setCheckState(Qt.CheckState.Unchecked if row.sku in self.excluded
                              else Qt.CheckState.Checked)
            t.setItem(r, 0, inc)
            for c, col in enumerate(cols, start=1):
                cell = QTableWidgetItem(display_cell(row, col["id"], r + 1, self.cfg))
                cell.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                if col["id"] not in ("name", "category"):
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col["id"] in self.cfg_price_ids() and row.override is not None:
                    cell.setForeground(QBrush(QColor("#1565c0")))
                t.setItem(r, c, cell)
            ovr = QTableWidgetItem(self.overrides.get(row.sku, ""))
            ovr.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            ovr.setToolTip("درصد اختصاصی این کالا (خالی = درصد ستون). مثبت افزایش، منفی تخفیف.")
            if row.sku in self.overrides:
                ovr.setBackground(QBrush(QColor("#e3f0ff")))
            t.setItem(r, self._ovr_col, ovr)
        widths = {0: 70}
        for c, col in enumerate(cols, start=1):
            widths[c] = {"row": 60, "sku": 110, "name": 380, "category": 180,
                         "stock": 80}.get(col["id"], 130)
        widths[self._ovr_col] = 110
        setup_columns(t, widths, db=self.db, key="pricelist_preview_" + "_".join(
            c["id"] for c in cols))
        make_copyable(t, code_columns=())
        t.setUpdatesEnabled(True)
        self._filling = False
        self._apply_filter()
        self._update_counts()
        for b in (self.xlsx_btn, self.pdf_btn):
            b.setEnabled(bool(self._rows))

    def cfg_price_ids(self) -> set[str]:
        return {p["id"] for p in self.cfg["price_columns"]}

    def _apply_filter(self) -> None:
        text = self.search.text().strip()
        cat = self.cat_filter.currentData() or ""
        for r, row in enumerate(self._rows):
            ok = (not text or text in row.sku or text in row.name) and \
                 (not cat or cat in row.category)
            self.table.setRowHidden(r, not ok)

    def _update_counts(self) -> None:
        total = len(self._rows)
        inc = sum(1 for r in self._rows if r.sku not in self.excluded)
        self.count_label.setText(
            f"{fa(inc)} کالا در خروجی (از {fa(total)} کالای موجود)")
        self.status.setText(f"{fa(total)} کالا بارگذاری شد.")

    def _on_table_edited(self, cell: QTableWidgetItem) -> None:
        if self._filling:
            return
        r, c = cell.row(), cell.column()
        if r >= len(self._rows):
            return
        row = self._rows[r]
        if c == 0:
            if cell.checkState() == Qt.CheckState.Checked:
                self.excluded.discard(row.sku)
            else:
                self.excluded.add(row.sku)
            self._save_state()
            self._update_counts()
        elif c == self._ovr_col:
            text = cell.text().strip()
            try:
                value = parse_percent(text)
            except ValueError:
                QMessageBox.warning(self, "درصد نامعتبر",
                                    "درصد باید عدد باشد؛ مثلاً 5 یا ‎-10 (منفی = تخفیف).")
                self._filling = True
                cell.setText(self.overrides.get(row.sku, ""))
                self._filling = False
                return
            if value is None:
                self.overrides.pop(row.sku, None)
            else:
                self.overrides[row.sku] = str(value)
            self._rebuild()

    def _selected_rows(self) -> list[int]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()
                       if not self.table.isRowHidden(i.row())})
        return rows

    def _set_override_selected(self) -> None:
        rows = self._selected_rows()
        if not rows:
            QMessageBox.information(self, "درصد اختصاصی", "اول چند ردیف را انتخاب کنید.")
            return
        text, ok = QInputDialog.getText(
            self, "درصد اختصاصی",
            f"درصد برای {fa(len(rows))} کالای انتخاب‌شده (مثبت = افزایش، منفی = تخفیف؛ "
            "خالی = برگشت به درصد ستون):")
        if not ok:
            return
        try:
            value = parse_percent(text)
        except ValueError:
            QMessageBox.warning(self, "درصد نامعتبر", "درصد باید عدد باشد.")
            return
        for r in rows:
            sku = self._rows[r].sku
            if value is None:
                self.overrides.pop(sku, None)
            else:
                self.overrides[sku] = str(value)
        self._rebuild()

    def _clear_overrides(self) -> None:
        if self.overrides and QMessageBox.question(
                self, "پاک کردن", f"درصد اختصاصی {fa(len(self.overrides))} کالا پاک شود؟",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        ) == QMessageBox.StandardButton.Yes:
            self.overrides.clear()
            self._rebuild()

    def _set_included(self, include: bool) -> None:
        rows = self._selected_rows() or [r for r in range(len(self._rows))
                                         if not self.table.isRowHidden(r)]
        for r in rows:
            sku = self._rows[r].sku
            (self.excluded.discard if include else self.excluded.add)(sku)
        self._save_state()
        self._fill()

    # -- خروجی -------------------------------------------------------------

    def _export(self, kind: str) -> None:
        rows = [r for r in self._rows if r.sku not in self.excluded]
        if not rows:
            QMessageBox.information(self, "خروجی", "هیچ کالایی برای خروجی انتخاب نشده است.")
            return
        if not visible_columns(self.cfg):
            QMessageBox.information(self, "خروجی", "حداقل یک ستون را نمایش دهید.")
            return
        ext, label = ("xlsx", "اکسل (*.xlsx)") if kind == "xlsx" else ("pdf", "PDF (*.pdf)")
        path, _ = QFileDialog.getSaveFileName(
            self, "ذخیرهٔ لیست قیمت", f"لیست-قیمت-{jalali.today()}.{ext}", label)
        if not path:
            return
        try:
            (export_xlsx if kind == "xlsx" else export_pdf)(path, rows, self.cfg)
        except Exception as exc:  # noqa: BLE001
            _log.exception("خروجی لیست قیمت")
            QMessageBox.critical(self, "خطا", str(exc))
            return
        self.db.log("info", f"خروجی لیست قیمت ({ext}): {len(rows)} کالا")
        QMessageBox.information(self, "ذخیره شد", f"{fa(len(rows))} کالا در\n{path}\nذخیره شد.")
