"""Pure retail store simulation logic (no DB, no FastAPI)."""

from __future__ import annotations

from dataclasses import dataclass
import math
import random


START_CASH: int = 30_000
DEFAULT_SEED: int = 42
WEEKDAYS_RU: tuple[str, ...] = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


@dataclass(frozen=True)
class ProductDef:
    id: str
    name_ru: str
    buy_price: int
    base_sell_price: int
    base_daily_demand: int
    perishable_days: int | None
    elasticity: float = 1.5


CATALOG: tuple[ProductDef, ...] = (
    ProductDef("bread", "Хлеб", buy_price=30, base_sell_price=50, base_daily_demand=20, perishable_days=2, elasticity=0.9),
    ProductDef("milk", "Молоко", buy_price=60, base_sell_price=95, base_daily_demand=15, perishable_days=4, elasticity=1.1),
    ProductDef("eggs", "Яйца (дес.)", buy_price=80, base_sell_price=120, base_daily_demand=10, perishable_days=10, elasticity=1.0),
    ProductDef("water", "Вода 0.5л", buy_price=20, base_sell_price=45, base_daily_demand=18, perishable_days=None, elasticity=1.5),
    ProductDef("chips", "Чипсы", buy_price=65, base_sell_price=115, base_daily_demand=10, perishable_days=None, elasticity=2.0),
    ProductDef("coffee", "Кофе растворимый", buy_price=180, base_sell_price=290, base_daily_demand=5, perishable_days=None, elasticity=1.8),
    ProductDef("chocolate", "Шоколад", buy_price=55, base_sell_price=95, base_daily_demand=12, perishable_days=None, elasticity=2.1),
    ProductDef("juice", "Сок 1л", buy_price=75, base_sell_price=130, base_daily_demand=10, perishable_days=None, elasticity=1.6),
)

CATALOG_MAP: dict[str, ProductDef] = {p.id: p for p in CATALOG}


@dataclass(frozen=True)
class LevelDef:
    level: int
    name_ru: str
    demand_multiplier: float
    daily_rent: int
    daily_salaries: int
    capacity: int
    upgrade_cost: int | None
    unlock_ru: str


LEVELS: dict[int, LevelDef] = {
    1: LevelDef(
        level=1,
        name_ru="Ларёк",
        demand_multiplier=1.0,
        daily_rent=500,
        daily_salaries=0,
        capacity=150,
        upgrade_cost=None,
        unlock_ru="Базовая ручная торговля",
    ),
    2: LevelDef(
        level=2,
        name_ru="Магазин у дома",
        demand_multiplier=2.2,
        daily_rent=1500,
        daily_salaries=1200,
        capacity=400,
        upgrade_cost=40_000,
        unlock_ru="Автозаказ (auto-reorder)",
    ),
    3: LevelDef(
        level=3,
        name_ru="Супермаркет",
        demand_multiplier=4.5,
        daily_rent=4000,
        daily_salaries=3500,
        capacity=1000,
        upgrade_cost=150_000,
        unlock_ru="Автоценообразование (auto-pricing)",
    ),
    4: LevelDef(
        level=4,
        name_ru="Торговая сеть (2 точки)",
        demand_multiplier=9.0,
        daily_rent=9000,
        daily_salaries=8000,
        capacity=2500,
        upgrade_cost=400_000,
        unlock_ru="Вторая торговая точка (удвоение охвата)",
    ),
}


@dataclass(frozen=True)
class Batch:
    id: int | None
    product: str
    qty: int
    unit_cost: int
    purchase_day: int


@dataclass(frozen=True)
class Rule:
    product: str
    enabled: bool = False
    reorder_point: int = 10
    target_stock: int = 30
    markup_pct: float = 60.0
    auto_price_enabled: bool = False
    smart_reorder: bool = True
    days_cover: int = 2


@dataclass(frozen=True)
class ProductDayResult:
    product: str
    demand: int
    sales: int
    lost_sales: int
    revenue: int
    cogs: int
    writeoff_qty: int
    writeoff_cost: int
    auto_bought_qty: int
    auto_bought_cost: int
    price_used: int
    stock_end: int


@dataclass(frozen=True)
class LedgerItem:
    day: int
    type: str
    product: str | None
    qty: int
    amount: int
    cost: int
    note_ru: str


@dataclass(frozen=True)
class DayReport:
    day: int
    revenue: int
    cogs: int
    gross_profit: int
    expenses: int
    writeoffs: int
    net_profit: int
    lost_sales: int
    cash_end: int


@dataclass(frozen=True)
class SimDayResult:
    day: int
    cash_end: int
    updated_batches: dict[str, list[Batch]]
    updated_prices: dict[str, int]
    product_results: dict[str, ProductDayResult]
    ledger_entries: list[LedgerItem]
    report: DayReport


def weekday_info(day: int) -> tuple[str, float]:
    """Return Russian weekday short name and demand multiplier for the 1-based day."""
    idx = (day - 1) % 7
    name = WEEKDAYS_RU[idx]
    if idx in (4, 5):  # Friday, Saturday
        factor = 1.3
    elif idx == 6:  # Sunday
        factor = 0.8
    else:
        factor = 1.0
    return name, factor


def default_rules() -> dict[str, Rule]:
    """Build initial automation rules per product."""
    rules: dict[str, Rule] = {}
    for prod in CATALOG:
        default_markup = round(((prod.base_sell_price - prod.buy_price) / prod.buy_price) * 100.0, 1)
        cover = min(2, prod.perishable_days) if prod.perishable_days is not None else 2
        rules[prod.id] = Rule(
            product=prod.id,
            enabled=False,
            reorder_point=max(3, prod.base_daily_demand // 2),
            target_stock=prod.base_daily_demand * cover,
            markup_pct=default_markup,
            auto_price_enabled=False,
            smart_reorder=True,
            days_cover=2,
        )
    return rules


def default_prices() -> dict[str, int]:
    """Return initial selling prices from catalog."""
    return {prod.id: prod.base_sell_price for prod in CATALOG}


def compute_auto_price(buy_price: int, base_sell_price: int, markup_pct: float) -> int:
    """Compute markup price clamped to [ceil(buy_price * 1.05), base_sell_price * 2]."""
    min_price = math.ceil(buy_price * 1.05)
    max_price = base_sell_price * 2
    raw = round(buy_price * (1.0 + markup_pct / 100.0))
    return max(min_price, min(max_price, raw))


def compute_smart_target(forecast: float, days_cover: int, perishable_days: int | None) -> int:
    """Compute adaptive target stock using forecast and shelf life cap."""
    effective_days = max(1, days_cover)
    if perishable_days is not None:
        effective_days = min(effective_days, perishable_days)
    return max(0, math.ceil(forecast * effective_days))


def simulate_day(
    *,
    day: int,
    cash: int,
    level: int,
    seed: int,
    prices: dict[str, int],
    batches: dict[str, list[Batch]],
    rules: dict[str, Rule],
    forecasts: dict[str, float],
) -> SimDayResult:
    """Execute one full daily simulation turn deterministically without mutating inputs."""
    level_def = LEVELS[level]
    _, weekday_factor = weekday_info(day)
    rng = random.Random(seed + day)

    cash_now = cash
    working_prices = dict(prices)
    working_batches: dict[str, list[Batch]] = {
        prod.id: sorted(
            [Batch(b.id, b.product, b.qty, b.unit_cost, b.purchase_day) for b in batches.get(prod.id, []) if b.qty > 0],
            key=lambda b: (b.purchase_day, b.id or 0),
        )
        for prod in CATALOG
    }
    total_stock_now = sum(b.qty for blist in working_batches.values() for b in blist)

    ledger_entries: list[LedgerItem] = []
    auto_bought_qty_map: dict[str, int] = {p.id: 0 for p in CATALOG}
    auto_bought_cost_map: dict[str, int] = {p.id: 0 for p in CATALOG}

    # 1. Automation runs first (if unlocked and enabled)
    for prod in CATALOG:
        rule = rules[prod.id]
        if level >= 2 and rule.enabled:
            current_stock = sum(b.qty for b in working_batches[prod.id])
            if rule.smart_reorder:
                target = compute_smart_target(
                    forecasts.get(prod.id, float(prod.base_daily_demand)),
                    rule.days_cover,
                    prod.perishable_days,
                )
            else:
                target = rule.target_stock

            if current_stock < rule.reorder_point and target > current_stock:
                needed = target - current_stock
                space_left = max(0, level_def.capacity - total_stock_now)
                affordable = max(0, cash_now // prod.buy_price)
                buy_qty = min(needed, space_left, affordable)
                if buy_qty > 0:
                    cost = buy_qty * prod.buy_price
                    cash_now -= cost
                    total_stock_now += buy_qty
                    working_batches[prod.id].append(
                        Batch(id=None, product=prod.id, qty=buy_qty, unit_cost=prod.buy_price, purchase_day=day)
                    )
                    auto_bought_qty_map[prod.id] = buy_qty
                    auto_bought_cost_map[prod.id] = cost
                    ledger_entries.append(
                        LedgerItem(
                            day=day,
                            type="auto_purchase",
                            product=prod.id,
                            qty=buy_qty,
                            amount=-cost,
                            cost=0,
                            note_ru=f"Автозаказ: {buy_qty} × {prod.name_ru} по {prod.buy_price} ₽",
                        )
                    )

        if level >= 3 and rule.auto_price_enabled:
            working_prices[prod.id] = compute_auto_price(prod.buy_price, prod.base_sell_price, rule.markup_pct)

    # 2-4. Demand, sales (FIFO), and perishable writeoffs
    product_results: dict[str, ProductDayResult] = {}
    total_revenue = 0
    total_cogs = 0
    total_writeoffs = 0
    total_lost_sales = 0

    for prod in CATALOG:
        price = working_prices[prod.id]
        price_factor = (prod.base_sell_price / price) ** prod.elasticity
        noise = rng.uniform(0.8, 1.2)
        raw_demand = prod.base_daily_demand * level_def.demand_multiplier * weekday_factor * price_factor * noise
        demand = max(0, round(raw_demand))

        stock = sum(b.qty for b in working_batches[prod.id])
        sales = min(stock, demand)
        lost_sales = demand - sales
        revenue = sales * price

        # Consume FIFO batches
        remaining_to_sell = sales
        cogs = 0
        remaining_batches: list[Batch] = []
        for batch in working_batches[prod.id]:
            if remaining_to_sell <= 0:
                remaining_batches.append(batch)
                continue
            take = min(batch.qty, remaining_to_sell)
            cogs += take * batch.unit_cost
            remaining_to_sell -= take
            leftover = batch.qty - take
            if leftover > 0:
                remaining_batches.append(Batch(batch.id, batch.product, leftover, batch.unit_cost, batch.purchase_day))

        if sales > 0:
            cash_now += revenue
            ledger_entries.append(
                LedgerItem(
                    day=day,
                    type="sale",
                    product=prod.id,
                    qty=sales,
                    amount=revenue,
                    cost=cogs,
                    note_ru=f"Продажа: {sales} × {prod.name_ru} по {price} ₽",
                )
            )

        # 4. Perishables writeoff: batches with age >= perishable_days
        writeoff_qty = 0
        writeoff_cost = 0
        fresh_batches: list[Batch] = []
        for batch in remaining_batches:
            if prod.perishable_days is not None and (day - batch.purchase_day) >= prod.perishable_days:
                writeoff_qty += batch.qty
                writeoff_cost += batch.qty * batch.unit_cost
            else:
                fresh_batches.append(batch)

        if writeoff_qty > 0:
            ledger_entries.append(
                LedgerItem(
                    day=day,
                    type="writeoff",
                    product=prod.id,
                    qty=writeoff_qty,
                    amount=0,
                    cost=writeoff_cost,
                    note_ru=f"Списание просрочки: {writeoff_qty} × {prod.name_ru} (себест. {writeoff_cost} ₽)",
                )
            )

        working_batches[prod.id] = fresh_batches
        stock_end = sum(b.qty for b in fresh_batches)

        total_revenue += revenue
        total_cogs += cogs
        total_writeoffs += writeoff_cost
        total_lost_sales += lost_sales

        product_results[prod.id] = ProductDayResult(
            product=prod.id,
            demand=demand,
            sales=sales,
            lost_sales=lost_sales,
            revenue=revenue,
            cogs=cogs,
            writeoff_qty=writeoff_qty,
            writeoff_cost=writeoff_cost,
            auto_bought_qty=auto_bought_qty_map[prod.id],
            auto_bought_cost=auto_bought_cost_map[prod.id],
            price_used=price,
            stock_end=stock_end,
        )

    # 5. Expenses: rent + salaries
    rent = level_def.daily_rent
    salaries = level_def.daily_salaries
    cash_now -= rent
    ledger_entries.append(
        LedgerItem(
            day=day,
            type="rent",
            product=None,
            qty=0,
            amount=-rent,
            cost=0,
            note_ru=f"Аренда за день {day} ({level_def.name_ru})",
        )
    )
    if salaries > 0:
        cash_now -= salaries
        ledger_entries.append(
            LedgerItem(
                day=day,
                type="salary",
                product=None,
                qty=0,
                amount=-salaries,
                cost=0,
                note_ru=f"Зарплаты за день {day}",
            )
        )

    # 6. Daily report
    expenses = rent + salaries
    gross_profit = total_revenue - total_cogs
    net_profit = gross_profit - expenses - total_writeoffs
    report = DayReport(
        day=day,
        revenue=total_revenue,
        cogs=total_cogs,
        gross_profit=gross_profit,
        expenses=expenses,
        writeoffs=total_writeoffs,
        net_profit=net_profit,
        lost_sales=total_lost_sales,
        cash_end=cash_now,
    )

    return SimDayResult(
        day=day,
        cash_end=cash_now,
        updated_batches=working_batches,
        updated_prices=working_prices,
        product_results=product_results,
        ledger_entries=ledger_entries,
        report=report,
    )
