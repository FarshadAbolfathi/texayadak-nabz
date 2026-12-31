"""موتور همگام‌سازی: قلب برنامه.

سه منبع را به هم وصل می‌کند و تصمیم می‌گیرد هر محصول سایت چه قیمت و
موجودی جدیدی بگیرد:

    محصولات سایت (ووکامرس)
        ×  لیست قیمت ایساکو   (بر اساس SKU نرمال‌شده)
        ×  موجودی حاسب        (بر اساس همان SKU)
        →  قیمت جدید (قواعد pricing) + موجودی جدید (قواعد stock)

خروجی یک «برنامهٔ سینک» است: فهرستی از تغییرات پیشنهادی که در حالت
دستی به کارفرما نشان داده می‌شود و در حالت خودکار مستقیم اعمال می‌شود.
موتور خودش چیزی روی سایت نمی‌نویسد؛ فقط برنامه را می‌سازد. اعمال آن
کار جداگانه‌ای است تا پیش‌نمایش و رول‌بک ممکن باشد.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from decimal import Decimal

from .pricing import GuardReason, PriceResult, PriceRules, compute as compute_price
from .skucode import normalize
from .sources.haseb_dbf import HasebItem
from .sources.isaco_excel import IsacoItem
from .stock import StockResult, StockRules, compute as compute_stock
from .targets.woocommerce import WooProduct


class MatchStatus(enum.StrEnum):
    """وضعیت تطبیق یک محصول سایت با منابع."""

    OK = "ok"                          # هم قیمت ایساکو، هم موجودی حاسب
    NO_SKU = "no_sku"                  # محصول سایت SKU ندارد
    NO_ISACO_PRICE = "no_isaco_price"  # کد در لیست ایساکو نیست
    NO_HASEB_STOCK = "no_haseb_stock"  # کد در حاسب نیست


@dataclass(frozen=True, slots=True)
class SyncItem:
    """یک ردیف از برنامهٔ سینک؛ همان چیزی که در جدول پیش‌نمایش می‌بینیم."""

    product_id: int
    sku: str                    # SKU نرمال‌شده
    name: str
    match: MatchStatus

    current_price: int | None = None
    new_price: int | None = None
    price_result: PriceResult | None = None

    current_stock: int | None = None
    new_stock: int | None = None
    stock_result: StockResult | None = None

    isaco: IsacoItem | None = None
    haseb: HasebItem | None = None
    product_type: str = "simple"
    #: اگر قیمت از «تطبیق تأییدشده» آمده، کد ایساکوی استفاده‌شده
    mapped_code: str = ""
    #: ضریب تعداد در دست (۱ = عادی)
    multiplier: int = 1
    #: درصد سود اختصاصی این کالا (None = درصد کلی)
    markup: Decimal | None = None
    #: نام پیشنهادی از حاسب (فقط وقتی «مقایسهٔ نام» روشن است و نام فرق دارد)
    new_name: str | None = None

    @property
    def name_changes(self) -> bool:
        return bool(self.new_name) and self.new_name != self.name

    @property
    def fills_empty_price(self) -> bool:
        """محصول ساده روی سایت قیمت ندارد ولی ایساکو قیمت دارد → قیمت‌گذاری.

        محصول متغیر (چندحالته) کنار گذاشته می‌شود؛ قیمتش روی تک‌تک حالت‌هاست.
        """
        return (
            self.current_price is None
            and bool(self.new_price)
            and self.product_type == "simple"
            and self.match is not MatchStatus.NO_SKU
        )

    @property
    def price_changes(self) -> bool:
        if self.new_price is None:
            return False
        if self.current_price is None:
            return self.fills_empty_price
        return self.new_price != self.current_price

    @property
    def stock_changes(self) -> bool:
        return (
            self.new_stock is not None
            and self.current_stock is not None
            and self.new_stock != self.current_stock
        )

    @property
    def changes(self) -> bool:
        return self.price_changes or self.stock_changes or self.name_changes

    @property
    def needs_review(self) -> bool:
        """آیا این تغییر باید دستی تأیید شود (محافظ فعال شده)؟"""
        return self.price_result is not None and self.price_result.needs_review

    def to_woo_update(
        self, *, include_price: bool = True, include_stock: bool = True,
        include_name: bool = False,
    ) -> dict | None:
        """این ردیف را به شکل قابل‌فهم برای ``products/batch`` درمی‌آورد.

        اگر تغییری ندارد یا نیاز به بازبینی دارد، ``None`` برمی‌گرداند تا
        به‌طور خودکار اعمال نشود.
        """
        if self.needs_review or not self.changes:
            return None
        payload: dict = {"id": self.product_id}
        if include_price and self.price_changes:
            payload["regular_price"] = str(self.new_price)
        if include_stock and self.stock_changes and self.stock_result is not None:
            payload["manage_stock"] = True
            payload["stock_quantity"] = self.new_stock
            payload["stock_status"] = self.stock_result.status.value
        if include_name and self.name_changes:
            payload["name"] = self.new_name
        return payload if len(payload) > 1 else None


@dataclass(slots=True)
class SyncPlan:
    """کل برنامهٔ سینک به‌همراه آمار خلاصه."""

    items: list[SyncItem] = field(default_factory=list)
    #: قواعد قیمت‌گذاری همین اجرا (برای ثبت دلیل قیمت در گزارش)
    price_rules: PriceRules | None = None

    def matched(self) -> list[SyncItem]:
        return [i for i in self.items if i.match is MatchStatus.OK]

    def with_changes(self) -> list[SyncItem]:
        return [i for i in self.items if i.changes and not i.needs_review]

    def needing_review(self) -> list[SyncItem]:
        return [i for i in self.items if i.needs_review]

    def unmatched(self) -> list[SyncItem]:
        return [i for i in self.items if i.match is not MatchStatus.OK]

    def summary(self) -> dict[str, int]:
        return {
            "total": len(self.items),
            "matched": len(self.matched()),
            "price_changes": sum(1 for i in self.items if i.price_changes),
            "stock_changes": sum(1 for i in self.items if i.stock_changes),
            "name_changes": sum(1 for i in self.items if i.name_changes),
            "changes": len(self.with_changes()),
            "needs_review": len(self.needing_review()),
            "no_isaco_price": sum(
                1 for i in self.items if i.match is MatchStatus.NO_ISACO_PRICE
            ),
            "no_haseb_stock": sum(
                1 for i in self.items if i.match is MatchStatus.NO_HASEB_STOCK
            ),
            "no_sku": sum(1 for i in self.items if i.match is MatchStatus.NO_SKU),
        }

    def to_woo_updates(
        self, *, include_price: bool = True, include_stock: bool = True
    ) -> list[dict]:
        updates = []
        for item in self.items:
            payload = item.to_woo_update(
                include_price=include_price, include_stock=include_stock
            )
            if payload is not None:
                updates.append(payload)
        return updates


def _name_from_haseb(site_name: str, haseb_item, clean) -> str | None:
    """نام حاسب اگر واقعاً با نام سایت فرق دارد (ي/ك عربی و فاصله‌ها حساب نیست).

    >>> from nabz.new_products import clean_title
    >>> class H: name = "سپر  عقب پژو ي"
    >>> _name_from_haseb("سپر عقب پژو ی", H, clean_title) is None
    True
    >>> _name_from_haseb("سپر", H, clean_title)
    'سپر عقب پژو ی'
    """
    if haseb_item is None:
        return None
    new = clean(haseb_item.name)
    if not new or new == clean(site_name):
        return None
    return new


def build_plan(
    products: list[WooProduct],
    isaco: dict[str, IsacoItem],
    haseb: dict[str, HasebItem],
    price_rules: PriceRules,
    stock_rules: StockRules,
    *,
    update_price: bool = True,
    update_stock: bool = True,
    code_map: dict[str, str] | None = None,
    compare_names: bool = False,
    pack_map: dict[str, int] | None = None,
    markup_map: dict[str, Decimal] | None = None,
) -> SyncPlan:
    """برنامهٔ سینک را از سه منبع می‌سازد.

    :param products: محصولات سایت (فقط این‌ها؛ محصول جدید ساخته نمی‌شود).
    :param isaco: لیست قیمت ایساکو، «کد نرمال‌شده → کالا».
    :param haseb: موجودی حاسب، «کد نرمال‌شده → کالا».
    :param update_price: اگر خاموش باشد فقط موجودی سینک می‌شود.
    :param update_stock: اگر خاموش باشد فقط قیمت سینک می‌شود.
    :param pack_map: «کد سایت → ضریب تعداد در دست». قیمت ایساکو (تکی) در این
        ضریب ضرب می‌شود تا قیمت دست/بستهٔ سایت درست دربیاید.
    :param markup_map: «کد سایت → درصد سود اختصاصی»؛ برای این کدها جای درصد کلی
        تنظیمات می‌نشیند.
    :param code_map: تطبیق‌های تأییدشده «کد سایت → کد ایساکو» (وقتی ایساکو
        کد را عوض/کوتاه کرده). کد دقیق همیشه اولویت دارد.
    """
    from .codematch import resolve
    from .new_products import clean_title

    code_map = code_map or {}
    pack_map = pack_map or {}
    markup_map = markup_map or {}
    plan = SyncPlan(price_rules=price_rules)

    for product in products:
        sku = normalize(product.sku)

        if not sku:
            plan.items.append(
                SyncItem(
                    product_id=product.id,
                    sku="",
                    name=product.name,
                    match=MatchStatus.NO_SKU,
                    current_price=product.price_toman,
                    current_stock=product.stock_quantity,
                )
            )
            continue

        isaco_item, mapped_code = resolve(sku, isaco, code_map)
        haseb_item = haseb.get(sku)

        # --- قیمت ---
        price_result: PriceResult | None = None
        new_price: int | None = None
        if update_price and isaco_item is not None:
            price_result = compute_price(
                isaco_retail=isaco_item.retail,
                isaco_vat=isaco_item.vat,
                isaco_wholesale=isaco_item.wholesale,
                rules=price_rules,
                current_site_price=product.price_toman,
                multiplier=pack_map.get(sku, 1),
                markup_override=markup_map.get(sku),
            )
            if price_result.guard is not GuardReason.NO_SOURCE_PRICE:
                new_price = price_result.price

        # --- موجودی ---
        stock_result: StockResult | None = None
        new_stock: int | None = None
        if update_stock and haseb_item is not None:
            stock_result = compute_stock(sku, haseb_item.quantity, stock_rules)
            new_stock = stock_result.quantity

        # --- وضعیت تطبیق ---
        if isaco_item is None:
            match = MatchStatus.NO_ISACO_PRICE
        elif haseb_item is None:
            match = MatchStatus.NO_HASEB_STOCK
        else:
            match = MatchStatus.OK

        plan.items.append(
            SyncItem(
                product_id=product.id,
                sku=sku,
                name=product.name,
                match=match,
                current_price=product.price_toman,
                new_price=new_price,
                price_result=price_result,
                current_stock=product.stock_quantity,
                new_stock=new_stock,
                stock_result=stock_result,
                isaco=isaco_item,
                haseb=haseb_item,
                product_type=product.type or "simple",
                mapped_code=mapped_code,
                multiplier=pack_map.get(sku, 1),
                markup=markup_map.get(sku),
                new_name=_name_from_haseb(product.name, haseb_item, clean_title)
                if compare_names else None,
            )
        )

    return plan


_BASE_FA = {"vat": "با ارزش افزوده", "retail": "مصرف‌کننده", "wholesale": "فی فروش (عمده)"}
_GUARD_FA = {
    "too_big_change": "⚠️ تغییر از سقف مجاز بیشتر است؛ دستی تأیید شود",
    "below_min": "⚠️ کمتر از کف قیمت",
    "above_max": "⚠️ بیشتر از سقف قیمت",
}


def explain_price(item: SyncItem, rules: PriceRules) -> str:
    """توضیح گام‌به‌گامِ قیمت جدید؛ برای tooltip جدول سینک.

    >>> from decimal import Decimal
    >>> from nabz.pricing import PriceRules, compute
    >>> from nabz.sources.isaco_excel import IsacoItem
    >>> r = PriceRules(markup_percent=Decimal(10), round_to=1000)
    >>> i = IsacoItem("1", "x", "", "عدد", 1, 53_760_000, 59_136_000, 48_000_000)
    >>> pr = compute(i.retail, i.vat, i.wholesale, r, multiplier=2)
    >>> it = SyncItem(1, "1", "x", MatchStatus.OK, price_result=pr, new_price=pr.price,
    ...               isaco=i, multiplier=2)
    >>> "۲" in explain_price(it, r) and "۱۳٬۰۱۰٬۰۰۰" in explain_price(it, r)
    True
    """
    from .jalali import fa_digits

    pr = item.price_result
    if pr is None or item.isaco is None:
        return "قیمتی از ایساکو محاسبه نشده (کد در لیست ایساکو نیست یا قیمت ندارد)."

    def n(value) -> str:
        return fa_digits(f"{int(value):,}".replace(",", "٬"))

    markup = rules.markup_percent if item.markup is None else item.markup
    toman = Decimal(pr.base_rial) / rules.rial_divisor
    lines = []
    if item.mapped_code:
        lines.append(f"کد ایساکوی تطبیق‌داده‌شده: {item.mapped_code}")
    lines.append(f"قیمت ایساکو ({_BASE_FA.get(rules.base.value, rules.base.value)}): "
                 f"{n(pr.base_rial)} ریال")
    lines.append(f"÷ {fa_digits(rules.rial_divisor)} (ریال به تومان) = {n(toman)} تومان")
    step = toman
    if item.multiplier > 1:
        step = toman * item.multiplier
        lines.append(f"× ضریب تعداد در دست {fa_digits(item.multiplier)} = {n(step)}")
    kind = "درصد سود اختصاصی این کالا" if item.markup is not None else "درصد سود کلی"
    pct = fa_digits(format(markup.normalize(), "f"))
    lines.append(f"× (۱ + {pct}٪) [{kind}] = {n(pr.before_round)}")
    if rules.round_to:
        lines.append(f"رند به {n(rules.round_to)} ← {n(pr.price)} تومان")
    else:
        lines.append(f"قیمت نهایی: {n(pr.price)} تومان")
    if pr.guard.value in _GUARD_FA:
        lines.append(_GUARD_FA[pr.guard.value])
    return "\n".join(lines)
