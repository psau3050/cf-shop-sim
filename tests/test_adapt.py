"""Unit tests for adaptation logic (app/adapt.py)."""

from app.adapt import (
    AdaptParams,
    DayObservation,
    ELASTICITY_MAX,
    ELASTICITY_MIN,
    LEARNING_RATE,
    adapt_after_day,
    initial_adapt_params,
)
from app.sim import CATALOG, compute_smart_target


def _obs_all(override: dict[str, DayObservation] | None = None) -> dict[str, DayObservation]:
    base = {
        p.id: DayObservation(
            product=p.id,
            price=p.base_sell_price,
            sales=p.base_daily_demand,
            lost_sales=0,
        )
        for p in CATALOG
    }
    if override:
        base.update(override)
    return base


def test_forecast_moves_toward_observed_demand():
    params = initial_adapt_params(level=1)
    old_bread_forecast = params["bread"].forecast  # 20.0
    obs = _obs_all(
        {"bread": DayObservation(product="bread", price=50, sales=30, lost_sales=10)}  # observed=40
    )
    next_params, logs = adapt_after_day(day=1, current_params=params, observations=obs)

    expected = old_bread_forecast + LEARNING_RATE * (40 - old_bread_forecast)  # 20 + 0.3*20 = 26.0
    assert abs(next_params["bread"].forecast - expected) < 1e-6
    assert any(l.product == "bread" and l.param == "forecast" and "вырос" in l.reason_ru for l in logs)


def test_forecast_uses_lost_sales_even_with_zero_sales():
    params = initial_adapt_params(level=1)
    obs = _obs_all(
        {"milk": DayObservation(product="milk", price=95, sales=0, lost_sales=25)}
    )
    next_params, _ = adapt_after_day(day=1, current_params=params, observations=obs)
    # initial milk forecast = 15, observed = 25 -> moves up to 18.0
    assert next_params["milk"].forecast > params["milk"].forecast
    assert abs(next_params["milk"].forecast - 18.0) < 1e-6


def test_elasticity_unchanged_for_small_price_change():
    params = initial_adapt_params(level=1)
    params["chips"] = AdaptParams(
        product="chips",
        forecast=10.0,
        elasticity=1.5,
        last_price=100,
        last_observed=10,
    )
    # 4% price change (<= 5% threshold)
    obs = _obs_all(
        {"chips": DayObservation(product="chips", price=104, sales=8, lost_sales=0)}
    )
    next_params, logs = adapt_after_day(day=2, current_params=params, observations=obs)
    assert next_params["chips"].elasticity == 1.5
    assert not any(l.product == "chips" and l.param == "elasticity" for l in logs)


def test_elasticity_updates_and_clamps_on_significant_price_change():
    params = initial_adapt_params(level=1)
    params["coffee"] = AdaptParams(
        product="coffee",
        forecast=5.0,
        elasticity=1.5,
        last_price=200,
        last_observed=10,
    )
    # +25% price increase, huge drop in demand (10 -> 2) => high raw elasticity, clamped to 4.0
    obs = _obs_all(
        {"coffee": DayObservation(product="coffee", price=250, sales=2, lost_sales=0)}
    )
    next_params, logs = adapt_after_day(day=2, current_params=params, observations=obs)
    # blended: 1.5 + 0.2 * (4.0 - 1.5) = 2.0
    assert abs(next_params["coffee"].elasticity - 2.0) < 1e-6
    assert ELASTICITY_MIN <= next_params["coffee"].elasticity <= ELASTICITY_MAX
    assert any(l.product == "coffee" and l.param == "elasticity" for l in logs)


def test_smart_target_respects_perishable_days():
    assert compute_smart_target(forecast=12.3, days_cover=5, perishable_days=2) == 25  # ceil(12.3 * 2)
    assert compute_smart_target(forecast=10.0, days_cover=3, perishable_days=None) == 30
