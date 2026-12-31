"""جزئیات یک اجرای سینک: هر محصول تغییرکرده با قیمت قبل/بعد و دلیل قیمت."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .widgets import fa, make_copyable, money, muted, setup_columns


class RunDetailsDialog(QDialog):
    COLS = ["کد", "قیمت قبلی", "قیمت جدید", "موجودی قبلی", "موجودی جدید", "اعمال شد؟",
            "دلیل قیمت"]

    def __init__(self, run_id: int, snapshots: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"جزئیات اجرای {fa(run_id)}")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(1100, 600)
        self._snaps = snapshots
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{fa(len(snapshots))}</b> محصول در این اجرا تغییر کرده است."))
        lay.addWidget(muted(
            "ستون «دلیل قیمت» نشان می‌دهد قیمت جدید از کدام قیمت ایساکو، با چه ضریب و "
            "درصدی ساخته شد. اجراهای قدیمی‌تر از این قابلیت دلیل ندارند."))
        self.search = QLineEdit()
        self.search.setPlaceholderText("جستجو با کد ...")
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)
        t = self.table = QTableWidget(len(snapshots), len(self.COLS))
        t.setHorizontalHeaderLabels(self.COLS)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setWordWrap(True)
        setup_columns(t, {0: 110, 1: 110, 2: 110, 3: 90, 4: 90, 5: 80, 6: 520})
        for r, s in enumerate(snapshots):
            cells = [
                s.get("sku") or "",
                money(s["old_price"], unit="") if s.get("old_price") not in (None, "") else "—",
                money(s["new_price"], unit="") if s.get("new_price") not in (None, "") else "—",
                fa(s["old_stock"]) if s.get("old_stock") is not None else "—",
                fa(s["new_stock"]) if s.get("new_stock") is not None else "—",
                "بله" if s.get("applied") else "خیر",
                s.get("price_note") or "—",
            ]
            for c, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if c != 6:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                t.setItem(r, c, cell)
        t.resizeRowsToContents()
        make_copyable(t, code_columns=(0,))
        lay.addWidget(t, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("بستن")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

    def _filter(self) -> None:
        text = self.search.text().strip()
        for r, s in enumerate(self._snaps):
            self.table.setRowHidden(r, bool(text) and text not in (s.get("sku") or ""))
