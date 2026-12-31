from decimal import Decimal

from nabz.db import Database
from nabz.engine import build_plan
from nabz.pricing import PriceRules, compute
from nabz.sources.isaco_excel import IsacoItem
from nabz.stock import StockRules
from nabz.targets.woocommerce import WooProduct
from nabz.ui.pack_dialog import parse_multiplier


def _isaco():
    return IsacoItem(code="0170700821", name="کاسه نمد", car="پژو 405", unit="عدد",
                     pack_size=1, retail=1_000_000, vat=1_100_000, wholesale=900_000)


def _prod(price="0"):
    return WooProduct(id=1, name="x", sku="0170700821", regular_price=price,
                      stock_quantity=1, stock_status="instock", manage_stock=True,
                      type="simple", status="publish")


def test_compute_multiplier():
    rules = PriceRules(round_to=0)
    assert compute(None, 1_100_000, None, rules).price == 110_000
    assert compute(None, 1_100_000, None, rules, multiplier=8).price == 880_000
    assert compute(None, 1_100_000, None, rules, multiplier=0).price == 110_000


def test_build_plan_uses_pack_map():
    rules = PriceRules(round_to=0, max_change_percent=Decimal(0))
    code = "0170700821"
    plan = build_plan([_prod()], {code: _isaco()}, {}, rules, StockRules(),
                      update_stock=False, pack_map={code: 8})
    item = plan.items[0]
    assert item.new_price == 880_000 and item.multiplier == 8
    plain = build_plan([_prod()], {code: _isaco()}, {}, rules, StockRules(), update_stock=False)
    assert plain.items[0].new_price == 110_000


def test_db_pack_map(tmp_path):
    db = Database(tmp_path / "t.db")
    db.set_pack_multiplier("A", 8)
    db.set_pack_multiplier("B", 16)
    assert db.get_pack_map() == {"A": 8, "B": 16}
    db.set_pack_multiplier("A", 1)       # ضریب ۱ = حذف
    assert db.get_pack_map() == {"B": 16}


def test_parse_multiplier():
    assert parse_multiplier("۸") == 8 and parse_multiplier("") == 1
    assert parse_multiplier("abc") is None and parse_multiplier("0") is None


def test_markup_override_in_compute_and_plan(tmp_path):
    from nabz.pricing import PriceRules as R
    rules = R(markup_percent=Decimal("10"), round_to=0, max_change_percent=Decimal(0))
    assert compute(None, 1_100_000, None, rules).price == 121_000
    assert compute(None, 1_100_000, None, rules, markup_override=Decimal("-10")).price == 99_000
    assert compute(None, 1_100_000, None, rules, markup_override=Decimal(0)).price == 110_000
    code = "0170700821"
    plan = build_plan([_prod()], {code: _isaco()}, {}, rules, StockRules(), update_stock=False,
                      pack_map={code: 8}, markup_map={code: Decimal("50")})
    assert plan.items[0].new_price == 110_000 * 8 * 3 // 2 and plan.items[0].markup == 50


def test_db_markup_map(tmp_path):
    db = Database(tmp_path / "m.db")
    db.set_product_markup("A", Decimal("12.5"))
    db.set_product_markup("B", "-5")
    db.set_product_markup("C", Decimal(0))          # صفر یعنی «بدون سود»، نه «درصد کلی»
    assert db.get_markup_map() == {"A": Decimal("12.5"), "B": Decimal("-5"), "C": Decimal(0)}
    db.set_product_markup("A", None)
    assert "A" not in db.get_markup_map()


def test_explain_price_mentions_steps():
    from nabz.engine import explain_price
    rules = PriceRules(markup_percent=Decimal("10"), round_to=1000, max_change_percent=Decimal(0))
    code = "0170700821"
    plan = build_plan([_prod()], {code: _isaco()}, {}, rules, StockRules(), update_stock=False,
                      pack_map={code: 2}, markup_map={code: Decimal(5)})
    text = explain_price(plan.items[0], rules)
    assert "ضریب تعداد" in text and "اختصاصی" in text and "رند" in text
    plain = build_plan([_prod()], {code: _isaco()}, {}, rules, StockRules(), update_stock=False)
    assert "کلی" in explain_price(plain.items[0], rules)
    nomatch = build_plan([_prod()], {}, {}, rules, StockRules(), update_stock=False)
    assert "نشده" in explain_price(nomatch.items[0], rules)


def test_run_records_price_reason(tmp_path):
    from nabz.runner import _plan_to_snapshots
    rules = PriceRules(markup_percent=Decimal("10"), round_to=1000, max_change_percent=Decimal(0))
    code = "0170700821"
    plan = build_plan([_prod("50000")], {code: _isaco()}, {}, rules, StockRules(),
                      update_stock=False, pack_map={code: 2})
    snaps = _plan_to_snapshots(plan, {1})
    assert snaps and "ضریب تعداد" in snaps[0].price_note
    db = Database(tmp_path / "r.db")
    run = db.start_run("auto")
    db.record_snapshots(run, snaps)
    rows = db.run_snapshots(run)
    assert rows[0]["price_note"] == snaps[0].price_note
    assert db.rollback_data(run)[0].price_note == snaps[0].price_note


def test_details_dialog_and_reports_tab(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from nabz.ui.run_details_dialog import RunDetailsDialog
    dlg = RunDetailsDialog(3, [{"sku": "A", "old_price": "100", "new_price": "200",
                                "old_stock": 1, "new_stock": 2, "applied": 1,
                                "price_note": "الف\nب"}])
    assert dlg.table.rowCount() == 1 and "الف" in dlg.table.item(0, 6).text()
