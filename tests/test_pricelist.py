"""لیست قیمت همکاران: منطق، خروجی اکسل/PDF و تب (بدون شبکه)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from nabz import pricelist as pl
from nabz import pricelist_export as ex
from nabz.config import CredentialStore, MemoryBackend
from nabz.db import Database
from nabz.targets.woocommerce import WooProduct


def prod(i, sku, price, qty, status="publish", name=None):
    return WooProduct(id=i, name=name or f"کالا {i}", sku=sku, regular_price=str(price),
                      stock_quantity=qty, stock_status="instock" if qty else "outofstock",
                      manage_stock=True, type="simple", status=status)


PRODUCTS = [prod(1, "A1", 100_000, 5), prod(2, "A2", 250_000, 0), prod(3, "A3", 80_000, 3),
            prod(4, "A4", 50_000, 2, status="draft")]


def test_parse_percent():
    assert pl.parse_percent("۱۰") == 10 and pl.parse_percent("-5.5") == Decimal("-5.5")
    assert pl.parse_percent("٪۵") == 5 and pl.parse_percent("") is None
    for bad in ("abc", "-100", "-150"):
        with pytest.raises(ValueError):
            pl.parse_percent(bad)


def test_only_in_stock_and_published():
    rows = pl.build_rows(PRODUCTS, pl.default_config())
    assert {r.sku for r in rows} == {"A1", "A3"}
    cfg = pl.default_config()
    cfg["only_in_stock"] = False
    assert {r.sku for r in pl.build_rows(PRODUCTS, cfg)} == {"A1", "A2", "A3"}


def test_multiple_price_columns_and_override():
    cfg = pl.default_config()
    cfg["price_columns"][0]["percent"] = "10"
    cfg["price_columns"].append({"id": "p2", "base": "site", "percent": "-10", "per_product": True})
    rows = {r.sku: r for r in pl.build_rows(PRODUCTS, cfg, overrides={"A3": "50"})}
    assert rows["A1"].prices == {"p1": 110_000, "p2": 90_000}
    assert rows["A3"].prices == {"p1": 120_000, "p2": 120_000}     # درصد اختصاصی
    cfg["price_columns"][0]["per_product"] = False
    rows = {r.sku: r for r in pl.build_rows(PRODUCTS, cfg, overrides={"A3": "50"})}
    assert rows["A3"].prices["p1"] == 88_000                        # این ستون اختصاصی نمی‌گیرد


def test_buy_base():
    cfg = pl.default_config()
    cfg["price_columns"][0].update(base="buy", percent="20")
    rows = {r.sku: r for r in pl.build_rows(PRODUCTS, cfg, buy_map={"A1": 50_000})}
    assert rows["A1"].prices["p1"] == 60_000
    assert rows["A3"].prices["p1"] is None                          # قیمت خرید ندارد


def test_load_config_merges_and_repairs():
    cfg = pl.load_config({"title": "X", "columns": [{"id": "sku", "title": "کد", "show": True},
                                                    {"id": "zzz", "title": "?", "show": True}]})
    ids = [c["id"] for c in cfg["columns"]]
    assert "zzz" not in ids and "p1" in ids and "name" in ids and cfg["title"] == "X"
    assert pl.load_config(None) == pl.default_config()


def _full_cfg(tmp_path):
    cfg = pl.default_config()
    cfg["price_columns"].append({"id": "p2", "base": "site", "percent": "-10", "per_product": True})
    cfg["columns"].append({"id": "p2", "title": "همکار ویژه", "show": True})
    cfg.update(title="لیست تست", top_text="جملهٔ بالا", shop_info="تلفن ۱\nآدرس ۲",
               footer_text="پایین", watermark_text="تکسایدک")
    return cfg


def test_export_xlsx(tmp_path):
    from openpyxl import load_workbook
    cfg = _full_cfg(tmp_path)
    rows = pl.build_rows(PRODUCTS, cfg)
    path = tmp_path / "o.xlsx"
    ex.export_xlsx(path, rows, cfg)
    ws = load_workbook(path).active
    values = [[c.value for c in r] for r in ws.iter_rows()]
    flat = [v for r in values for v in r]
    assert "لیست تست" in flat and "همکار ویژه" in flat and 100_000 in flat and 90_000 in flat
    assert ws.sheet_view.rightToLeft is True


def test_export_pdf(tmp_path):
    QApplication.instance() or QApplication([])
    cfg = _full_cfg(tmp_path)
    rows = pl.build_rows([prod(i, f"S{i}", 10_000 * i, 3) for i in range(1, 200)], cfg)
    path = tmp_path / "o.pdf"
    ex.export_pdf(path, rows, cfg)
    data = path.read_bytes()
    assert data.startswith(b"%PDF") and data.count(b"/Type /Page\n") + data.count(b"/Type /Page ") >= 2


def test_export_requires_columns(tmp_path):
    cfg = pl.default_config()
    for c in cfg["columns"]:
        c["show"] = False
    with pytest.raises(ValueError):
        ex.export_xlsx(tmp_path / "x.xlsx", [], cfg)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_tab_flow(qapp, tmp_path, monkeypatch):
    from nabz.ui.tabs.pricelist import PriceListTab
    db = Database(":memory:")
    tab = PriceListTab(db, CredentialStore(backend=MemoryBackend()))
    tab._products = list(PRODUCTS)
    tab._rebuild()
    assert len(tab._rows) == 2 and tab.table.rowCount() == 2
    # تغییر درصد ستون قیمت از جدول
    pr = next(r for r in range(tab.col_table.rowCount())
              if tab.col_table.item(r, 0).data(Qt.ItemDataRole.UserRole) == "p1")
    tab.col_table.item(pr, 4).setText("10")
    tab._rebuild()
    assert tab._rows[0].prices["p1"] in (110_000, 88_000)
    # درصد اختصاصی از پیش‌نمایش
    tab.table.item(0, tab._ovr_col).setText("20")
    assert tab.overrides and db.get_setting("pricelist_overrides")
    # حذف از لیست
    tab.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert len(tab.excluded) == 1
    # ستون قیمت جدید و ذخیرهٔ تنظیمات
    tab._add_price_col()
    tab._rebuild()
    assert len(db.get_setting("pricelist_cfg")["price_columns"]) == 2
    # خروجی
    out = tmp_path / "t.xlsx"
    monkeypatch.setattr("nabz.ui.tabs.pricelist.QFileDialog.getSaveFileName",
                        lambda *a, **k: (str(out), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    tab._export("xlsx")
    assert out.exists()
    # بازسازی تب از تنظیمات ذخیره‌شده
    tab2 = PriceListTab(db, CredentialStore(backend=MemoryBackend()))
    assert len(tab2.cfg["price_columns"]) == 2 and tab2.overrides == tab.overrides
