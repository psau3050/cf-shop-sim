"""SQLite database persistence layer (stdlib sqlite3, no ORM)."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Iterator

from app.adapt import AdaptLogEntry, AdaptParams, initial_adapt_params
from app.sim import (
    Batch,
    CATALOG,
    DEFAULT_SEED,
    DayReport,
    LedgerItem,
    ProductDayResult,
    Rule,
    START_CASH,
    default_prices,
    default_rules,
)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS game_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    day INTEGER NOT NULL,
    cash INTEGER NOT NULL,
    level INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    negative_cash_streak INTEGER NOT NULL DEFAULT 0,
    is_bankrupt INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS prices (
    product TEXT PRIMARY KEY,
    price INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product TEXT NOT NULL,
    qty INTEGER NOT NULL,
    unit_cost INTEGER NOT NULL,
    purchase_day INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS rules (
    product TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    reorder_point INTEGER NOT NULL,
    target_stock INTEGER NOT NULL,
    markup_pct REAL NOT NULL,
    auto_price_enabled INTEGER NOT NULL DEFAULT 0,
    smart_reorder INTEGER NOT NULL DEFAULT 1,
    days_cover INTEGER NOT NULL DEFAULT 2
);

CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day INTEGER NOT NULL,
    type TEXT NOT NULL,
    product TEXT,
    qty INTEGER NOT NULL DEFAULT 0,
    amount INTEGER NOT NULL,
    cost INTEGER NOT NULL DEFAULT 0,
    note_ru TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    day INTEGER PRIMARY KEY,
    revenue INTEGER NOT NULL,
    cogs INTEGER NOT NULL,
    gross_profit INTEGER NOT NULL,
    expenses INTEGER NOT NULL,
    writeoffs INTEGER NOT NULL,
    net_profit INTEGER NOT NULL,
    lost_sales INTEGER NOT NULL,
    cash_end INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS product_daily_stats (
    day INTEGER NOT NULL,
    product TEXT NOT NULL,
    demand INTEGER NOT NULL,
    sales INTEGER NOT NULL,
    lost_sales INTEGER NOT NULL,
    revenue INTEGER NOT NULL,
    cogs INTEGER NOT NULL,
    writeoff_qty INTEGER NOT NULL,
    writeoff_cost INTEGER NOT NULL,
    auto_bought_qty INTEGER NOT NULL,
    PRIMARY KEY (day, product)
);

CREATE TABLE IF NOT EXISTS adapt_params (
    product TEXT PRIMARY KEY,
    forecast REAL NOT NULL,
    elasticity REAL NOT NULL,
    last_price INTEGER,
    last_observed INTEGER
);

CREATE TABLE IF NOT EXISTS adapt_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day INTEGER NOT NULL,
    product TEXT NOT NULL,
    param TEXT NOT NULL,
    old_val REAL NOT NULL,
    new_val REAL NOT NULL,
    reason_ru TEXT NOT NULL
);
"""


def get_db_path() -> Path:
    """Return configured SQLite database path from SHOP_DB env or default data/game.db."""
    raw = os.environ.get("SHOP_DB", "data/game.db").strip()
    return Path(raw) if raw else Path("data/game.db")


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection, ensuring schema and initial game exist."""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        ensure_initialized(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_initialized(conn: sqlite3.Connection) -> None:
    """Create schema if missing and seed initial game if empty."""
    conn.executescript(SCHEMA_SQL)
    row = conn.execute("SELECT id FROM game_state WHERE id = 1").fetchone()
    if row is None:
        reset_game_tx(conn, seed=DEFAULT_SEED)


def reset_game_tx(conn: sqlite3.Connection, seed: int = DEFAULT_SEED) -> None:
    """Reset all game tables to day 1 inside the caller's transaction."""
    for table in (
        "game_state",
        "prices",
        "batches",
        "rules",
        "ledger",
        "reports",
        "product_daily_stats",
        "adapt_params",
        "adapt_log",
    ):
        conn.execute(f"DELETE FROM {table}")

    has_seq = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
    ).fetchone()
    if has_seq is not None:
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('batches', 'ledger', 'adapt_log')")

    conn.execute(
        """
        INSERT INTO game_state (id, day, cash, level, seed, negative_cash_streak, is_bankrupt)
        VALUES (1, 1, ?, 1, ?, 0, 0)
        """,
        (START_CASH, seed),
    )

    prices = default_prices()
    for pid, price in prices.items():
        conn.execute("INSERT INTO prices (product, price) VALUES (?, ?)", (pid, price))

    rules = default_rules()
    for rule in rules.values():
        conn.execute(
            """
            INSERT INTO rules (
                product, enabled, reorder_point, target_stock,
                markup_pct, auto_price_enabled, smart_reorder, days_cover
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rule.product,
                int(rule.enabled),
                rule.reorder_point,
                rule.target_stock,
                rule.markup_pct,
                int(rule.auto_price_enabled),
                int(rule.smart_reorder),
                rule.days_cover,
            ),
        )

    init_adapt = initial_adapt_params(level=1)
    for ap in init_adapt.values():
        conn.execute(
            """
            INSERT INTO adapt_params (product, forecast, elasticity, last_price, last_observed)
            VALUES (?, ?, ?, NULL, NULL)
            """,
            (ap.product, ap.forecast, ap.elasticity),
        )


def load_game_state(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT * FROM game_state WHERE id = 1").fetchone()
    return {
        "day": int(row["day"]),
        "cash": int(row["cash"]),
        "level": int(row["level"]),
        "seed": int(row["seed"]),
        "negative_cash_streak": int(row["negative_cash_streak"]),
        "is_bankrupt": bool(row["is_bankrupt"]),
    }


def load_prices(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT product, price FROM prices").fetchall()
    return {row["product"]: int(row["price"]) for row in rows}


def load_batches(conn: sqlite3.Connection) -> dict[str, list[Batch]]:
    result: dict[str, list[Batch]] = {p.id: [] for p in CATALOG}
    rows = conn.execute(
        "SELECT id, product, qty, unit_cost, purchase_day FROM batches WHERE qty > 0 ORDER BY purchase_day ASC, id ASC"
    ).fetchall()
    for row in rows:
        result[row["product"]].append(
            Batch(
                id=int(row["id"]),
                product=row["product"],
                qty=int(row["qty"]),
                unit_cost=int(row["unit_cost"]),
                purchase_day=int(row["purchase_day"]),
            )
        )
    return result


def load_rules(conn: sqlite3.Connection) -> dict[str, Rule]:
    rows = conn.execute("SELECT * FROM rules").fetchall()
    return {
        row["product"]: Rule(
            product=row["product"],
            enabled=bool(row["enabled"]),
            reorder_point=int(row["reorder_point"]),
            target_stock=int(row["target_stock"]),
            markup_pct=float(row["markup_pct"]),
            auto_price_enabled=bool(row["auto_price_enabled"]),
            smart_reorder=bool(row["smart_reorder"]),
            days_cover=int(row["days_cover"]),
        )
        for row in rows
    }


def load_adapt_params(conn: sqlite3.Connection) -> dict[str, AdaptParams]:
    rows = conn.execute("SELECT * FROM adapt_params").fetchall()
    return {
        row["product"]: AdaptParams(
            product=row["product"],
            forecast=float(row["forecast"]),
            elasticity=float(row["elasticity"]),
            last_price=int(row["last_price"]) if row["last_price"] is not None else None,
            last_observed=int(row["last_observed"]) if row["last_observed"] is not None else None,
        )
        for row in rows
    }


def load_latest_product_stats(conn: sqlite3.Connection) -> dict[str, dict]:
    row = conn.execute("SELECT MAX(day) AS max_day FROM product_daily_stats").fetchone()
    if not row or row["max_day"] is None:
        return {}
    max_day = int(row["max_day"])
    rows = conn.execute("SELECT * FROM product_daily_stats WHERE day = ?", (max_day,)).fetchall()
    return {r["product"]: dict(r) for r in rows}


def insert_ledger_entry(conn: sqlite3.Connection, item: LedgerItem) -> None:
    conn.execute(
        """
        INSERT INTO ledger (day, type, product, qty, amount, cost, note_ru)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (item.day, item.type, item.product, item.qty, item.amount, item.cost, item.note_ru),
    )


def save_batches(conn: sqlite3.Connection, batches: dict[str, list[Batch]]) -> None:
    conn.execute("DELETE FROM batches")
    for pid, blist in batches.items():
        for b in blist:
            if b.qty > 0:
                conn.execute(
                    """
                    INSERT INTO batches (product, qty, unit_cost, purchase_day)
                    VALUES (?, ?, ?, ?)
                    """,
                    (pid, b.qty, b.unit_cost, b.purchase_day),
                )


def save_day_outcome(
    conn: sqlite3.Connection,
    *,
    next_day: int,
    cash_end: int,
    negative_cash_streak: int,
    is_bankrupt: bool,
    updated_prices: dict[str, int],
    updated_batches: dict[str, list[Batch]],
    ledger_entries: list[LedgerItem],
    report: DayReport,
    product_results: dict[str, ProductDayResult],
    next_adapt: dict[str, AdaptParams],
    adapt_logs: list[AdaptLogEntry],
) -> None:
    """Persist all mutations from a simulated day atomically."""
    conn.execute(
        """
        UPDATE game_state
        SET day = ?, cash = ?, negative_cash_streak = ?, is_bankrupt = ?
        WHERE id = 1
        """,
        (next_day, cash_end, negative_cash_streak, int(is_bankrupt)),
    )

    for pid, price in updated_prices.items():
        conn.execute("UPDATE prices SET price = ? WHERE product = ?", (price, pid))

    save_batches(conn, updated_batches)

    for item in ledger_entries:
        insert_ledger_entry(conn, item)

    conn.execute(
        """
        INSERT INTO reports (day, revenue, cogs, gross_profit, expenses, writeoffs, net_profit, lost_sales, cash_end)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            report.day,
            report.revenue,
            report.cogs,
            report.gross_profit,
            report.expenses,
            report.writeoffs,
            report.net_profit,
            report.lost_sales,
            report.cash_end,
        ),
    )

    for pid, pr in product_results.items():
        conn.execute(
            """
            INSERT INTO product_daily_stats (
                day, product, demand, sales, lost_sales, revenue, cogs,
                writeoff_qty, writeoff_cost, auto_bought_qty
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report.day,
                pid,
                pr.demand,
                pr.sales,
                pr.lost_sales,
                pr.revenue,
                pr.cogs,
                pr.writeoff_qty,
                pr.writeoff_cost,
                pr.auto_bought_qty,
            ),
        )

    for pid, ap in next_adapt.items():
        conn.execute(
            """
            UPDATE adapt_params
            SET forecast = ?, elasticity = ?, last_price = ?, last_observed = ?
            WHERE product = ?
            """,
            (ap.forecast, ap.elasticity, ap.last_price, ap.last_observed, pid),
        )

    for entry in adapt_logs:
        conn.execute(
            """
            INSERT INTO adapt_log (day, product, param, old_val, new_val, reason_ru)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (entry.day, entry.product, entry.param, entry.old_val, entry.new_val, entry.reason_ru),
        )


def reset_adaptation_tx(conn: sqlite3.Connection, level: int) -> None:
    """Reset adaptation parameters to catalog+level defaults and clear log."""
    init_adapt = initial_adapt_params(level=level)
    for pid, ap in init_adapt.items():
        conn.execute(
            """
            UPDATE adapt_params
            SET forecast = ?, elasticity = ?, last_price = NULL, last_observed = NULL
            WHERE product = ?
            """,
            (ap.forecast, ap.elasticity, pid),
        )
    conn.execute("DELETE FROM adapt_log")
