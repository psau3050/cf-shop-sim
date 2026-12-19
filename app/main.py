"""FastAPI application for the retail store simulation game."""

from __future__ import annotations

from pathlib import Path
import math
import sqlite3
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.adapt import (
    DayObservation,
    LEARNING_RATE,
    adapt_after_day,
    initial_adapt_params,
)
from app.advisor import get_advice
from app.db import (
    get_conn,
    insert_ledger_entry,
    load_adapt_params,
    load_batches,
    load_game_state,
    load_latest_product_stats,
    load_prices,
    load_rules,
    reset_adaptation_tx,
    reset_game_tx,
    save_day_outcome,
)
from app.sim import (
    CATALOG,
    CATALOG_MAP,
    DEFAULT_SEED,
    LEVELS,
    LedgerItem,
    START_CASH,
    compute_smart_target,
    simulate_day,
    weekday_info,
)


BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="От ларька до торговой сети", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Return Russian error detail on invalid request payloads."""
    return JSONResponse(
        status_code=422,
        content={"detail": "Некорректные параметры запроса: проверьте формат и значения полей."},
    )


class BuyRequest(BaseModel):
    product: str
    qty: Any


class PriceRequest(BaseModel):
    product: str
    price: Any


class RuleRequest(BaseModel):
    enabled: bool = False
    reorder_point: Any = 10
    target_stock: Any = 30
    markup_pct: Any = 60.0
    auto_price_enabled: bool = False
    smart_reorder: bool = True
    days_cover: Any = 2


class NewGameRequest(BaseModel):
    seed: Any = DEFAULT_SEED


def _require_strict_int(value: Any, field_ru: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise HTTPException(status_code=400, detail=f"Поле «{field_ru}» должно быть целым числом.")
    if value < minimum:
        raise HTTPException(
            status_code=400,
            detail=f"Поле «{field_ru}» должно быть не меньше {minimum}.",
        )
    return value


def _require_number(value: Any, field_ru: str, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HTTPException(status_code=400, detail=f"Поле «{field_ru}» должно быть числом.")
    num = float(value)
    if not math.isfinite(num) or num < minimum:
        raise HTTPException(
            status_code=400,
            detail=f"Поле «{field_ru}» должно быть конечным числом не меньше {minimum}.",
        )
    return num


def _require_product(product: str) -> None:
    if product not in CATALOG_MAP:
        raise HTTPException(status_code=404, detail=f"Товар «{product}» не найден в каталоге.")


def _build_state_payload(conn: sqlite3.Connection) -> dict:
    gs = load_game_state(conn)
    prices = load_prices(conn)
    batches = load_batches(conn)
    rules = load_rules(conn)
    adapt = load_adapt_params(conn)
    latest_stats = load_latest_product_stats(conn)

    level = gs["level"]
    level_def = LEVELS[level]
    next_level_def = LEVELS.get(level + 1)
    weekday, weekday_factor = weekday_info(gs["day"])

    products_out = []
    total_stock = 0
    for prod in CATALOG:
        pid = prod.id
        p_batches = batches[pid]
        stock = sum(b.qty for b in p_batches)
        total_stock += stock
        rule = rules[pid]
        ap = adapt[pid]
        stat = latest_stats.get(pid)

        expiring_soon = 0
        if prod.perishable_days is not None:
            for b in p_batches:
                if (gs["day"] - b.purchase_day) >= prod.perishable_days:
                    expiring_soon += b.qty

        smart_target = compute_smart_target(ap.forecast, rule.days_cover, prod.perishable_days)

        products_out.append(
            {
                "id": pid,
                "name_ru": prod.name_ru,
                "buy_price": prod.buy_price,
                "base_sell_price": prod.base_sell_price,
                "base_daily_demand": prod.base_daily_demand,
                "perishable_days": prod.perishable_days,
                "stock": stock,
                "expiring_soon": expiring_soon,
                "price": prices[pid],
                "forecast": round(ap.forecast, 2),
                "elasticity": round(ap.elasticity, 3),
                "last_sales": int(stat["sales"]) if stat else 0,
                "last_demand": int(stat["demand"]) if stat else 0,
                "last_lost_sales": int(stat["lost_sales"]) if stat else 0,
                "last_writeoff_qty": int(stat["writeoff_qty"]) if stat else 0,
                "last_auto_bought_qty": int(stat["auto_bought_qty"]) if stat else 0,
                "rule": {
                    "enabled": rule.enabled,
                    "reorder_point": rule.reorder_point,
                    "target_stock": rule.target_stock,
                    "smart_target_stock": smart_target,
                    "markup_pct": rule.markup_pct,
                    "auto_price_enabled": rule.auto_price_enabled,
                    "smart_reorder": rule.smart_reorder,
                    "days_cover": rule.days_cover,
                },
            }
        )

    levels_list = [
        {
            "level": lvl.level,
            "name_ru": lvl.name_ru,
            "demand_multiplier": lvl.demand_multiplier,
            "daily_rent": lvl.daily_rent,
            "daily_salaries": lvl.daily_salaries,
            "capacity": lvl.capacity,
            "upgrade_cost": lvl.upgrade_cost,
            "unlock_ru": lvl.unlock_ru,
        }
        for lvl in LEVELS.values()
    ]

    return {
        "day": gs["day"],
        "weekday": weekday,
        "weekday_factor": weekday_factor,
        "cash": gs["cash"],
        "start_cash": START_CASH,
        "cash_gap": gs["cash"] < 0,
        "negative_cash_streak": gs["negative_cash_streak"],
        "is_bankrupt": gs["is_bankrupt"],
        "seed": gs["seed"],
        "level": level,
        "level_name": level_def.name_ru,
        "demand_multiplier": level_def.demand_multiplier,
        "daily_rent": level_def.daily_rent,
        "daily_salaries": level_def.daily_salaries,
        "capacity": level_def.capacity,
        "total_stock": total_stock,
        "outlets": 2 if level >= 4 else 1,
        "unlocks": {
            "auto_reorder": level >= 2,
            "auto_pricing": level >= 3,
            "second_outlet": level >= 4,
        },
        "next_level": (
            {
                "level": next_level_def.level,
                "name_ru": next_level_def.name_ru,
                "upgrade_cost": next_level_def.upgrade_cost,
                "capacity": next_level_def.capacity,
                "demand_multiplier": next_level_def.demand_multiplier,
                "daily_rent": next_level_def.daily_rent,
                "daily_salaries": next_level_def.daily_salaries,
                "unlock_ru": next_level_def.unlock_ru,
            }
            if next_level_def
            else None
        ),
        "levels": levels_list,
        "products": products_out,
    }


def _build_reports_payload(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT * FROM reports ORDER BY day ASC").fetchall()
    reports = [dict(r) for r in rows]
    totals = {
        "revenue": sum(r["revenue"] for r in reports),
        "cogs": sum(r["cogs"] for r in reports),
        "gross_profit": sum(r["gross_profit"] for r in reports),
        "expenses": sum(r["expenses"] for r in reports),
        "writeoffs": sum(r["writeoffs"] for r in reports),
        "net_profit": sum(r["net_profit"] for r in reports),
        "lost_sales": sum(r["lost_sales"] for r in reports),
    }
    return {"reports": reports, "totals": totals}


def _build_adapt_payload(conn: sqlite3.Connection) -> dict:
    gs = load_game_state(conn)
    current = load_adapt_params(conn)
    initial = initial_adapt_params(level=gs["level"])
    log_rows = conn.execute("SELECT * FROM adapt_log ORDER BY day DESC, id DESC").fetchall()

    params_out = []
    for prod in CATALOG:
        pid = prod.id
        cur = current[pid]
        init = initial[pid]
        params_out.append(
            {
                "product": pid,
                "name_ru": prod.name_ru,
                "initial_forecast": round(init.forecast, 2),
                "forecast": round(cur.forecast, 2),
                "forecast_delta": round(cur.forecast - init.forecast, 2),
                "initial_elasticity": round(init.elasticity, 3),
                "elasticity": round(cur.elasticity, 3),
                "elasticity_delta": round(cur.elasticity - init.elasticity, 3),
                "last_price": cur.last_price,
                "last_observed": cur.last_observed,
            }
        )

    return {
        "learning_rate": LEARNING_RATE,
        "level": gs["level"],
        "params": params_out,
        "log": [dict(r) for r in log_rows],
    }


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/state")
def get_state() -> dict:
    with get_conn() as conn:
        return _build_state_payload(conn)


@app.post("/api/buy")
def buy_stock(req: BuyRequest) -> dict:
    _require_product(req.product)
    qty = _require_strict_int(req.qty, "Количество", minimum=1)
    prod = CATALOG_MAP[req.product]

    with get_conn() as conn:
        gs = load_game_state(conn)
        if gs["is_bankrupt"]:
            raise HTTPException(status_code=400, detail="Магазин обанкротился. Начните новую игру.")

        level_def = LEVELS[gs["level"]]
        batches = load_batches(conn)
        total_stock = sum(b.qty for blist in batches.values() for b in blist)
        free_space = level_def.capacity - total_stock
        if qty > free_space:
            raise HTTPException(
                status_code=400,
                detail=f"Превышена вместимость склада ({level_def.capacity} шт.): свободно только {free_space} шт.",
            )

        total_cost = qty * prod.buy_price
        if gs["cash"] < total_cost:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Недостаточно средств: нужно {total_cost:,} ₽, в кассе {gs['cash']:,} ₽."
                ).replace(",", " "),
            )

        new_cash = gs["cash"] - total_cost
        conn.execute("UPDATE game_state SET cash = ? WHERE id = 1", (new_cash,))
        conn.execute(
            "INSERT INTO batches (product, qty, unit_cost, purchase_day) VALUES (?, ?, ?, ?)",
            (prod.id, qty, prod.buy_price, gs["day"]),
        )
        insert_ledger_entry(
            conn,
            LedgerItem(
                day=gs["day"],
                type="purchase",
                product=prod.id,
                qty=qty,
                amount=-total_cost,
                cost=0,
                note_ru=f"Закупка: {qty} × {prod.name_ru} по {prod.buy_price} ₽",
            ),
        )
        state = _build_state_payload(conn)
        state["action"] = {
            "product": prod.id,
            "name_ru": prod.name_ru,
            "qty": qty,
            "total_cost": total_cost,
        }
        return state


@app.post("/api/price")
def set_price(req: PriceRequest) -> dict:
    _require_product(req.product)
    price = _require_strict_int(req.price, "Цена", minimum=1)
    prod = CATALOG_MAP[req.product]

    with get_conn() as conn:
        gs = load_game_state(conn)
        if gs["is_bankrupt"]:
            raise HTTPException(status_code=400, detail="Магазин обанкротился. Начните новую игру.")

        conn.execute("UPDATE prices SET price = ? WHERE product = ?", (price, prod.id))
        state = _build_state_payload(conn)
        state["action"] = {"product": prod.id, "name_ru": prod.name_ru, "price": price}
        return state


@app.post("/api/upgrade")
def upgrade_store() -> dict:
    with get_conn() as conn:
        gs = load_game_state(conn)
        if gs["is_bankrupt"]:
            raise HTTPException(status_code=400, detail="Магазин обанкротился. Начните новую игру.")

        cur_level = gs["level"]
        if cur_level >= 4:
            raise HTTPException(status_code=400, detail="Достигнут максимальный уровень торговой сети.")

        old_lvl = LEVELS[cur_level]
        next_lvl = LEVELS[cur_level + 1]
        assert next_lvl.upgrade_cost is not None
        if gs["cash"] < next_lvl.upgrade_cost:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Недостаточно средств для перехода на уровень «{next_lvl.name_ru}»: "
                    f"нужно {next_lvl.upgrade_cost:,} ₽, в кассе {gs['cash']:,} ₽."
                ).replace(",", " "),
            )

        new_cash = gs["cash"] - next_lvl.upgrade_cost
        conn.execute(
            "UPDATE game_state SET level = ?, cash = ? WHERE id = 1",
            (next_lvl.level, new_cash),
        )
        # Scale forecast to the new level's demand multiplier and reset yesterday's
        # observation so a level jump is not mistaken for price elasticity.
        scale = next_lvl.demand_multiplier / old_lvl.demand_multiplier
        adapt_params = load_adapt_params(conn)
        for pid, ap in adapt_params.items():
            old_f = round(ap.forecast, 2)
            new_f = round(ap.forecast * scale, 2)
            conn.execute(
                """
                UPDATE adapt_params
                SET forecast = ?, last_price = NULL, last_observed = NULL
                WHERE product = ?
                """,
                (ap.forecast * scale, pid),
            )
            if abs(new_f - old_f) >= 0.01:
                conn.execute(
                    """
                    INSERT INTO adapt_log (day, product, param, old_val, new_val, reason_ru)
                    VALUES (?, ?, 'forecast', ?, ?, ?)
                    """,
                    (
                        gs["day"],
                        pid,
                        old_f,
                        new_f,
                        (
                            f"{CATALOG_MAP[pid].name_ru}: переход на уровень {next_lvl.level} "
                            f"(множитель спроса ×{old_lvl.demand_multiplier}→×{next_lvl.demand_multiplier}) "
                            f"→ прогноз масштабирован"
                        ),
                    ),
                )
        insert_ledger_entry(
            conn,
            LedgerItem(
                day=gs["day"],
                type="upgrade",
                product=None,
                qty=1,
                amount=-next_lvl.upgrade_cost,
                cost=0,
                note_ru=f"Улучшение магазина до уровня {next_lvl.level}: {next_lvl.name_ru}",
            ),
        )
        state = _build_state_payload(conn)
        state["action"] = {
            "level": next_lvl.level,
            "name_ru": next_lvl.name_ru,
            "cost": next_lvl.upgrade_cost,
        }
        return state


@app.put("/api/rules/{product}")
def update_rule(product: str, req: RuleRequest) -> dict:
    _require_product(product)
    reorder_point = _require_strict_int(req.reorder_point, "Точка заказа", minimum=0)
    target_stock = _require_strict_int(req.target_stock, "Целевой запас", minimum=0)
    markup_pct = _require_number(req.markup_pct, "Наценка %", minimum=0.0)
    days_cover = _require_strict_int(req.days_cover, "Дней запаса", minimum=1)

    with get_conn() as conn:
        gs = load_game_state(conn)
        if gs["is_bankrupt"]:
            raise HTTPException(status_code=400, detail="Магазин обанкротился. Начните новую игру.")

        conn.execute(
            """
            UPDATE rules
            SET enabled = ?, reorder_point = ?, target_stock = ?, markup_pct = ?,
                auto_price_enabled = ?, smart_reorder = ?, days_cover = ?
            WHERE product = ?
            """,
            (
                int(req.enabled),
                reorder_point,
                target_stock,
                round(markup_pct, 2),
                int(req.auto_price_enabled),
                int(req.smart_reorder),
                days_cover,
                product,
            ),
        )
        return _build_state_payload(conn)


@app.post("/api/day/next")
def next_day() -> dict:
    with get_conn() as conn:
        gs = load_game_state(conn)
        if gs["is_bankrupt"]:
            raise HTTPException(status_code=400, detail="Магазин обанкротился. Начните новую игру.")

        day = gs["day"]
        prices = load_prices(conn)
        batches = load_batches(conn)
        rules = load_rules(conn)
        adapt_params = load_adapt_params(conn)
        forecasts = {pid: ap.forecast for pid, ap in adapt_params.items()}

        sim_result = simulate_day(
            day=day,
            cash=gs["cash"],
            level=gs["level"],
            seed=gs["seed"],
            prices=prices,
            batches=batches,
            rules=rules,
            forecasts=forecasts,
        )

        observations = {
            pid: DayObservation(
                product=pid,
                price=sim_result.updated_prices[pid],
                sales=pr.sales,
                lost_sales=pr.lost_sales,
            )
            for pid, pr in sim_result.product_results.items()
        }
        next_adapt, adapt_logs = adapt_after_day(
            day=day,
            current_params=adapt_params,
            observations=observations,
        )

        streak = (gs["negative_cash_streak"] + 1) if sim_result.cash_end < 0 else 0
        is_bankrupt = streak >= 3

        save_day_outcome(
            conn,
            next_day=day + 1,
            cash_end=sim_result.cash_end,
            negative_cash_streak=streak,
            is_bankrupt=is_bankrupt,
            updated_prices=sim_result.updated_prices,
            updated_batches=sim_result.updated_batches,
            ledger_entries=sim_result.ledger_entries,
            report=sim_result.report,
            product_results=sim_result.product_results,
            next_adapt=next_adapt,
            adapt_logs=adapt_logs,
        )

        state = _build_state_payload(conn)
        weekday_name, _ = weekday_info(day)
        writeoff_units = sum(pr.writeoff_qty for pr in sim_result.product_results.values())
        auto_bought_units = sum(pr.auto_bought_qty for pr in sim_result.product_results.values())
        state["day_summary"] = {
            "day": day,
            "weekday": weekday_name,
            "revenue": sim_result.report.revenue,
            "cogs": sim_result.report.cogs,
            "gross_profit": sim_result.report.gross_profit,
            "expenses": sim_result.report.expenses,
            "writeoffs": sim_result.report.writeoffs,
            "writeoff_units": writeoff_units,
            "net_profit": sim_result.report.net_profit,
            "lost_sales": sim_result.report.lost_sales,
            "cash_end": sim_result.report.cash_end,
            "auto_bought_units": auto_bought_units,
            "adapt_changes_count": len(adapt_logs),
            "cash_gap": sim_result.cash_end < 0,
            "negative_cash_streak": streak,
            "is_bankrupt": is_bankrupt,
        }
        return state


@app.get("/api/ledger")
def get_ledger(day: int | None = Query(default=None, ge=1)) -> dict:
    with get_conn() as conn:
        gs = load_game_state(conn)
        if day is not None:
            rows = conn.execute(
                "SELECT * FROM ledger WHERE day = ? ORDER BY id DESC",
                (day,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM ledger ORDER BY id DESC").fetchall()

        sum_row = conn.execute("SELECT COALESCE(SUM(amount), 0) AS total_amount FROM ledger").fetchone()
        ledger_sum = int(sum_row["total_amount"])
        days_rows = conn.execute("SELECT DISTINCT day FROM ledger ORDER BY day DESC").fetchall()

        return {
            "entries": [dict(r) for r in rows],
            "days": [int(r["day"]) for r in days_rows],
            "start_cash": START_CASH,
            "cash_now": gs["cash"],
            "ledger_sum": ledger_sum,
            "invariant_ok": (START_CASH + ledger_sum) == gs["cash"],
        }


@app.get("/api/reports")
def get_reports() -> dict:
    with get_conn() as conn:
        return _build_reports_payload(conn)


@app.get("/api/adapt")
def get_adapt() -> dict:
    with get_conn() as conn:
        return _build_adapt_payload(conn)


@app.post("/api/adapt/reset")
def reset_adapt() -> dict:
    with get_conn() as conn:
        gs = load_game_state(conn)
        reset_adaptation_tx(conn, level=gs["level"])
        state = _build_state_payload(conn)
        state["adapt"] = _build_adapt_payload(conn)
        return state


@app.get("/api/advice")
def advice() -> dict:
    with get_conn() as conn:
        state = _build_state_payload(conn)
        reports_payload = _build_reports_payload(conn)
    return get_advice(state, reports_payload["reports"])


@app.post("/api/game/new")
def new_game(req: NewGameRequest | None = None) -> dict:
    seed_val = DEFAULT_SEED if req is None or req.seed is None else req.seed
    if isinstance(seed_val, bool) or not isinstance(seed_val, int):
        raise HTTPException(status_code=400, detail="Поле «seed» должно быть целым числом.")

    with get_conn() as conn:
        reset_game_tx(conn, seed=seed_val)
        return _build_state_payload(conn)
