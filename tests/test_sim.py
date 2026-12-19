"""Unit tests for pure simulation logic (app/sim.py)."""

from app.sim import (
    Batch,
    CATALOG,
    CATALOG_MAP,
    START_CASH,
    compute_auto_price,
    default_prices,
    default_rules,
    simulate_day,
    weekday_info,
)


def _empty_batches() -> dict[str, list[Batch]]:
    return {p.id: [] for p in CATALOG}


def _initial_forecasts(mult: float = 1.0) -> dict[str, float]:
    return {p.id: p.base_daily_demand * mult for p in CATALOG}


def test_same_seed_reproducible():
    batches = _empty_batches()
    batches["bread"].append(Batch(id=1, product="bread", qty=50, unit_cost=30, purchase_day=1))
    batches["water"].append(Batch(id=2, product="water", qty=50, unit_cost=20, purchase_day=1))

    res1 = simulate_day(
        day=1,
        cash=START_CASH,
        level=1,
        seed=42,
        prices=default_prices(),
        batches=batches,
        rules=default_rules(),
        forecasts=_initial_forecasts(),
    )
    res2 = simulate_day(
        day=1,
        cash=START_CASH,
        level=1,
        seed=42,
        prices=default_prices(),
        batches=batches,
        rules=default_rules(),
        forecasts=_initial_forecasts(),
    )
    assert res1.report == res2.report
    assert res1.product_results == res2.product_results


def test_different_seed_differs():
    batches = _empty_batches()
    for p in CATALOG:
        batches[p.id].append(Batch(id=None, product=p.id, qty=15, unit_cost=p.buy_price, purchase_day=1))

    res_a = simulate_day(
        day=1,
        cash=START_CASH,
        level=1,
        seed=100,
        prices=default_prices(),
        batches=batches,
        rules=default_rules(),
        forecasts=_initial_forecasts(),
    )
    res_b = simulate_day(
        day=1,
        cash=START_CASH,
        level=1,
        seed=999,
        prices=default_prices(),
        batches=batches,
        rules=default_rules(),
        forecasts=_initial_forecasts(),
    )
    assert [res_a.product_results[p.id].demand for p in CATALOG] != [
        res_b.product_results[p.id].demand for p in CATALOG
    ]


def test_weekday_factors():
    assert weekday_info(1) == ("Пн", 1.0)
    assert weekday_info(4) == ("Чт", 1.0)
    assert weekday_info(5) == ("Пт", 1.3)
    assert weekday_info(6) == ("Сб", 1.3)
    assert weekday_info(7) == ("Вс", 0.8)
    assert weekday_info(8) == ("Пн", 1.0)


def test_fifo_cogs_and_perishable_writeoff():
    batches = _empty_batches()
    # Two bread batches: older one bought at 25 on day 1, newer one at 35 on day 2
    batches["bread"] = [
        Batch(id=1, product="bread", qty=10, unit_cost=25, purchase_day=1),
        Batch(id=2, product="bread", qty=40, unit_cost=35, purchase_day=2),
    ]
    prices = default_prices()
    # Make bread price high enough so demand is small (< 10) on day 3, or normal
    prices["bread"] = 120  # very high price -> low demand (< 10)

    res = simulate_day(
        day=3,
        cash=10_000,
        level=1,
        seed=42,
        prices=prices,
        batches=batches,
        rules=default_rules(),
        forecasts=_initial_forecasts(),
    )
    bread_res = res.product_results["bread"]
    assert bread_res.sales < 10
    # Sold units must come from the day-1 batch (unit_cost=25)
    assert bread_res.cogs == bread_res.sales * 25
    # Remaining units of day-1 batch (age = 3 - 1 = 2 >= perishable_days=2) must be written off
    expected_wo_qty = 10 - bread_res.sales
    assert bread_res.writeoff_qty == expected_wo_qty
    assert bread_res.writeoff_cost == expected_wo_qty * 25
    # Day-2 batch (age 1) stays on shelf
    assert bread_res.stock_end == 40
    # Writeoff ledger entry has cash effect 0 and cost = writeoff_cost
    wo_entries = [e for e in res.ledger_entries if e.type == "writeoff" and e.product == "bread"]
    assert len(wo_entries) == 1
    assert wo_entries[0].amount == 0
    assert wo_entries[0].cost == expected_wo_qty * 25


def test_automation_level_unlocks_and_price_clamp():
    batches = _empty_batches()
    rules = default_rules()
    rules["water"] = type(rules["water"])(
        product="water",
        enabled=True,
        reorder_point=10,
        target_stock=40,
        markup_pct=500.0,  # should clamp to base_sell_price * 2
        auto_price_enabled=True,
        smart_reorder=False,
        days_cover=2,
    )

    # Level 1: automation does NOT run
    res_l1 = simulate_day(
        day=1,
        cash=20_000,
        level=1,
        seed=42,
        prices=default_prices(),
        batches=batches,
        rules=rules,
        forecasts=_initial_forecasts(),
    )
    assert res_l1.product_results["water"].auto_bought_qty == 0
    assert res_l1.updated_prices["water"] == CATALOG_MAP["water"].base_sell_price

    # Level 2: auto-reorder runs, auto-price stays locked
    res_l2 = simulate_day(
        day=1,
        cash=20_000,
        level=2,
        seed=42,
        prices=default_prices(),
        batches=batches,
        rules=rules,
        forecasts=_initial_forecasts(2.2),
    )
    assert res_l2.product_results["water"].auto_bought_qty == 40
    assert res_l2.updated_prices["water"] == CATALOG_MAP["water"].base_sell_price

    # Level 3: auto-price runs and clamps
    res_l3 = simulate_day(
        day=1,
        cash=20_000,
        level=3,
        seed=42,
        prices=default_prices(),
        batches=batches,
        rules=rules,
        forecasts=_initial_forecasts(4.5),
    )
    assert res_l3.updated_prices["water"] == CATALOG_MAP["water"].base_sell_price * 2
    assert compute_auto_price(20, 45, 0.0) == 21  # ceil(20 * 1.05) = 21


def test_ledger_invariant_after_10_days_pure():
    cash = START_CASH
    batches = _empty_batches()
    prices = default_prices()
    rules = default_rules()
    forecasts = _initial_forecasts()
    ledger_sum = 0

    for day in range(1, 11):
        # Manual purchase every 2 days
        if day % 2 == 1:
            for p in CATALOG:
                qty = 10
                cost = qty * p.buy_price
                cash -= cost
                ledger_sum -= cost
                batches[p.id].append(Batch(id=None, product=p.id, qty=qty, unit_cost=p.buy_price, purchase_day=day))

        res = simulate_day(
            day=day,
            cash=cash,
            level=1,
            seed=42,
            prices=prices,
            batches=batches,
            rules=rules,
            forecasts=forecasts,
        )
        cash = res.cash_end
        batches = res.updated_batches
        ledger_sum += sum(e.amount for e in res.ledger_entries)

    assert cash == START_CASH + ledger_sum
