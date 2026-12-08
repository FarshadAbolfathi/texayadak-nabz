"""لیست قیمت همکاران: منطق خالص (بدون UI).

کارفرما کالاهای موجودِ سایت را می‌بیند، ستون‌های دلخواهش را انتخاب می‌کند،
برای هر «ستون قیمت» یک درصد (مثبت = افزایش، منفی = تخفیف) روی قیمت فروش سایت یا
قیمت خرید (عمدهٔ ایساکو) می‌گذارد و می‌تواند برای هر محصول درصد اختصاصی بدهد.
هر ستون قیمت می‌تواند یک گروه همکار باشد («همکار ویژه: ۱۰٪ تخفیف»).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from .pricing import round_to_step

BASE_SITE = "site"   # قیمت فروش روی سایت
BASE_BUY = "buy"     # قیمت خرید = عمدهٔ ایساکو (تومان) × ضریب تعداد

#: ستون‌های ثابت؛ ستون‌های قیمت با شناسهٔ «p1»، «p2» ... اضافه می‌شوند.
FIXED_COLUMNS: dict[str, str] = {
    "row": "ردیف",
    "sku": "کد",
    "name": "نام کالا",
    "category": "دسته‌بندی",
    "stock": "موجودی",
    "site_price": "قیمت فروش سایت",
    "buy_price": "قیمت خرید",
}


def default_config() -> dict:
    return {
        "columns": [
            {"id": "row", "title": "ردیف", "show": True},
            {"id": "sku", "title": "کد", "show": True},
            {"id": "name", "title": "نام کالا", "show": True},
            {"id": "category", "title": "دسته‌بندی", "show": False},
            {"id": "stock", "title": "موجودی", "show": True},
            {"id": "site_price", "title": "قیمت فروش سایت", "show": False},
            {"id": "buy_price", "title": "قیمت خرید", "show": False},
            {"id": "p1", "title": "قیمت همکار", "show": True},
        ],
        "price_columns": [
            {"id": "p1", "base": BASE_SITE, "percent": "0", "per_product": True},
        ],
        "stock_mode": "number",         # number | text
        "round_to": 1000,
        "only_in_stock": True,
        "title": "لیست قیمت همکاران",
        "top_text": "",
        "shop_info": "",
        "footer_text": "",
        "logo_path": "",
        "watermark_enabled": True,
        "watermark_text": "تکسایدک",
        "show_date": True,
    }


def load_config(raw: dict | None) -> dict:
    """تنظیمات ذخیره‌شده را با پیش‌فرض‌ها ادغام می‌کند (برای نسخه‌های قدیمی امن)."""
    cfg = default_config()
    if not isinstance(raw, dict):
        return cfg
    for key, value in raw.items():
        if key in cfg:
            cfg[key] = copy.deepcopy(value)
    known = {c["id"] for c in cfg["columns"]}
    price_ids = {p["id"] for p in cfg["price_columns"]}
    # ستون ثابتِ جاافتاده را اضافه کن؛ ستون قیمتِ بی‌تعریف را حذف کن
    for fid, title in FIXED_COLUMNS.items():
        if fid not in known:
            cfg["columns"].append({"id": fid, "title": title, "show": False})
    cfg["columns"] = [c for c in cfg["columns"]
                      if c["id"] in FIXED_COLUMNS or c["id"] in price_ids]
    for pid in price_ids:
        if pid not in {c["id"] for c in cfg["columns"]}:
            cfg["columns"].append({"id": pid, "title": "قیمت", "show": True})
    return cfg


def parse_percent(value) -> Decimal | None:
    """«۱۰»، «-5.5»، «٪۵» → Decimal. خالی → None. نامعتبر → ValueError."""
    if value is None:
        return None
    text = str(value).strip().translate(
        str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫٬،", "01234567890123456789.,,"))
    text = text.replace("%", "").replace("٪", "").replace(",", ".").replace(" ", "")
    if text in ("", "+", "-"):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"درصد نامعتبر: {value}") from exc
    if not number.is_finite() or number <= Decimal(-100) or number > Decimal(10000):
        raise ValueError(f"درصد نامعتبر: {value}")
    return number


def apply_percent(base: int | None, percent: Decimal | None, round_to: int) -> int | None:
    """قیمت پایه × (۱ + درصد/۱۰۰)، رندشده. بدون قیمت پایه → None.

    >>> apply_percent(100_000, Decimal(-10), 1000)
    90000
    >>> apply_percent(100_000, Decimal("2.5"), 1000)
    103000
    >>> apply_percent(None, Decimal(5), 1000) is None
    True
    """
    if not base or base <= 0:
        return None
    pct = percent or Decimal(0)
    return round_to_step(Decimal(base) * (Decimal(100) + pct) / Decimal(100), round_to)


@dataclass(slots=True)
class ListRow:
    product_id: int
    sku: str
    name: str
    category: str
    stock: int | None            # None = موجود ولی تعداد نامشخص
    site_price: int | None
    buy_price: int | None
    prices: dict[str, int | None] = field(default_factory=dict)
    percents: dict[str, Decimal] = field(default_factory=dict)  # درصد اعمال‌شده
    override: Decimal | None = None


def in_stock(product) -> bool:
    if product.status != "publish":
        return False
    if product.stock_quantity is not None:
        return product.stock_quantity > 0
    return product.stock_status == "instock"


def build_rows(
    products,
    cfg: dict,
    overrides: dict[str, str] | None = None,
    buy_map: dict[str, int] | None = None,
) -> list[ListRow]:
    """محصولات → ردیف‌های لیست با همهٔ ستون‌های قیمت محاسبه‌شده."""
    overrides = overrides or {}
    buy_map = buy_map or {}
    round_to = int(cfg.get("round_to") or 0)
    rows: list[ListRow] = []
    for p in products:
        if p.status != "publish":          # پیش‌نویس و خصوصی هرگز در لیست همکاران نیست
            continue
        if cfg.get("only_in_stock", True) and not in_stock(p):
            continue
        sku = p.sku or ""
        try:
            ovr = parse_percent(overrides.get(sku)) if sku in overrides else None
        except ValueError:
            ovr = None
        row = ListRow(
            product_id=p.id, sku=sku, name=p.name, category=p.category_names,
            stock=p.stock_quantity, site_price=p.price_toman,
            buy_price=buy_map.get(sku), override=ovr,
        )
        for pc in cfg["price_columns"]:
            base = row.site_price if pc["base"] == BASE_SITE else row.buy_price
            try:
                pct = parse_percent(pc.get("percent")) or Decimal(0)
            except ValueError:
                pct = Decimal(0)
            if ovr is not None and pc.get("per_product", True):
                pct = ovr
            row.percents[pc["id"]] = pct
            row.prices[pc["id"]] = apply_percent(base, pct, round_to)
        rows.append(row)
    rows.sort(key=lambda r: (r.category, r.name))
    return rows


def visible_columns(cfg: dict) -> list[dict]:
    return [c for c in cfg["columns"] if c.get("show")]


def cell_value(row: ListRow, col_id: str, index: int, cfg: dict):
    """مقدار خام یک خانه (عدد یا متن) برای اکسل و پیش‌نمایش."""
    if col_id == "row":
        return index
    if col_id == "sku":
        return row.sku
    if col_id == "name":
        return row.name
    if col_id == "category":
        return row.category
    if col_id == "stock":
        if cfg.get("stock_mode") == "text":
            return "موجود"
        return row.stock if row.stock is not None else "موجود"
    if col_id == "site_price":
        return row.site_price
    if col_id == "buy_price":
        return row.buy_price
    return row.prices.get(col_id)


def buy_map_from_isaco(isaco: dict, pack_map: dict[str, int], skus, code_map=None,
                       rial_divisor: int = 10) -> dict[str, int]:
    """قیمت خرید (عمدهٔ ایساکو، تومان) × ضریب تعداد برای SKUهای سایت."""
    from .codematch import resolve
    from .skucode import normalize

    out: dict[str, int] = {}
    for sku in skus:
        norm = normalize(sku)
        if not norm:
            continue
        item, _ = resolve(norm, isaco, code_map or {})
        if item is not None and item.wholesale:
            out[sku] = int(Decimal(item.wholesale) / rial_divisor * pack_map.get(norm, 1))
    return out
