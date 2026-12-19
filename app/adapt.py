"""Pure adaptation logic for demand forecasting and price elasticity learning."""

from __future__ import annotations

from dataclasses import dataclass
import math

from app.sim import CATALOG, CATALOG_MAP, LEVELS


LEARNING_RATE: float = 0.3
INITIAL_ELASTICITY: float = 1.5
ELASTICITY_BLEND: float = 0.2
ELASTICITY_MIN: float = 0.3
ELASTICITY_MAX: float = 4.0


@dataclass(frozen=True)
class AdaptParams:
    product: str
    forecast: float
    elasticity: float
    last_price: int | None = None
    last_observed: int | None = None


@dataclass(frozen=True)
class DayObservation:
    product: str
    price: int
    sales: int
    lost_sales: int

    @property
    def observed_demand(self) -> int:
        return self.sales + self.lost_sales


@dataclass(frozen=True)
class AdaptLogEntry:
    day: int
    product: str
    param: str
    old_val: float
    new_val: float
    reason_ru: str


def initial_adapt_params(level: int = 1) -> dict[str, AdaptParams]:
    """Recompute initial adaptation parameters from catalog and level constants."""
    mult = LEVELS[level].demand_multiplier
    return {
        prod.id: AdaptParams(
            product=prod.id,
            forecast=round(prod.base_daily_demand * mult, 2),
            elasticity=INITIAL_ELASTICITY,
            last_price=None,
            last_observed=None,
        )
        for prod in CATALOG
    }


def adapt_after_day(
    *,
    day: int,
    current_params: dict[str, AdaptParams],
    observations: dict[str, DayObservation],
    alpha: float = LEARNING_RATE,
) -> tuple[dict[str, AdaptParams], list[AdaptLogEntry]]:
    """Update forecast and elasticity from observed daily demand without mutating inputs."""
    next_params: dict[str, AdaptParams] = {}
    logs: list[AdaptLogEntry] = []

    for prod in CATALOG:
        pid = prod.id
        cur = current_params[pid]
        obs = observations[pid]
        observed = obs.observed_demand

        # 1. Exponential smoothing on true demand signal (sales + lost_sales)
        forecast_new = cur.forecast + alpha * (observed - cur.forecast)
        forecast_new_rounded = round(forecast_new, 2)
        old_forecast_rounded = round(cur.forecast, 2)

        if abs(forecast_new_rounded - old_forecast_rounded) >= 0.01:
            direction = "вырос" if forecast_new > cur.forecast else "снизился"
            logs.append(
                AdaptLogEntry(
                    day=day,
                    product=pid,
                    param="forecast",
                    old_val=old_forecast_rounded,
                    new_val=forecast_new_rounded,
                    reason_ru=(
                        f"{CATALOG_MAP[pid].name_ru}: спрос {observed} шт. "
                        f"при прогнозе {cur.forecast:.1f} → прогноз {direction}"
                    ),
                )
            )

        # 2. Local price elasticity update if price shifted >5% vs yesterday and demand moved
        e_new = cur.elasticity
        if (
            cur.last_price is not None
            and cur.last_observed is not None
            and cur.last_price > 0
            and obs.price > 0
            and cur.last_observed > 0
            and observed > 0
            and observed != cur.last_observed
        ):
            rel_change = abs(obs.price - cur.last_price) / cur.last_price
            if rel_change > 0.05:
                est_raw = -math.log(observed / cur.last_observed) / math.log(obs.price / cur.last_price)
                est = max(ELASTICITY_MIN, min(ELASTICITY_MAX, est_raw))
                e_new = cur.elasticity + ELASTICITY_BLEND * (est - cur.elasticity)
                e_new = max(ELASTICITY_MIN, min(ELASTICITY_MAX, e_new))
                e_old_r = round(cur.elasticity, 3)
                e_new_r = round(e_new, 3)
                if abs(e_new_r - e_old_r) >= 0.001:
                    pct = ((obs.price - cur.last_price) / cur.last_price) * 100.0
                    logs.append(
                        AdaptLogEntry(
                            day=day,
                            product=pid,
                            param="elasticity",
                            old_val=e_old_r,
                            new_val=e_new_r,
                            reason_ru=(
                                f"{CATALOG_MAP[pid].name_ru}: цена {cur.last_price}→{obs.price} ₽ "
                                f"({pct:+.0f}%), спрос {cur.last_observed}→{observed} шт. "
                                f"→ оценка {est:.2f}"
                            ),
                        )
                    )

        next_params[pid] = AdaptParams(
            product=pid,
            forecast=forecast_new,
            elasticity=e_new,
            last_price=obs.price,
            last_observed=observed,
        )

    return next_params, logs
