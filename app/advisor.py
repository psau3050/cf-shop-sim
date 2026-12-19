"""Rule-based retail advisor with optional Gemini 2.5 Flash REST integration."""

from __future__ import annotations

import json
import os
import httpx

from app.sim import CATALOG, LEVELS


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"


def generate_rule_tips(state: dict, reports: list[dict]) -> list[dict]:
    """Produce deterministic Russian retail advice from current game numbers."""
    tips: list[dict] = []
    cash = state["cash"]
    level = state["level"]
    level_def = LEVELS[level]
    daily_expenses = level_def.daily_rent + level_def.daily_salaries
    products = state["products"]
    last_report = reports[-1] if reports else None

    if state["is_bankrupt"]:
        tips.append(
            {
                "severity": "danger",
                "title": "Банкротство",
                "text": "Касса была отрицательной 3 дня подряд. Начните новую игру и контролируйте закупки скоропорта и постоянные расходы.",
            }
        )
        return tips

    if cash < 0:
        tips.append(
            {
                "severity": "danger",
                "title": "Кассовый разрыв!",
                "text": f"На счёте {cash:,} ₽ (серия дней в минусе: {state['negative_cash_streak']} из 3). Срочно распродайте остатки и не закупайте лишний товар.".replace(",", " "),
            }
        )
    elif cash < daily_expenses * 2:
        tips.append(
            {
                "severity": "warning",
                "title": "Низкий запас наличных",
                "text": f"Денег ({cash:,} ₽) хватит менее чем на 2 дня аренды и зарплат ({daily_expenses:,} ₽/день). Закупайте только самый маржинальный и быстрый товар.".replace(",", " "),
            }
        )

    # Check stockouts and lost sales
    out_of_stock = [p for p in products if p["stock"] == 0]
    if out_of_stock:
        names = ", ".join(p["name_ru"] for p in out_of_stock[:4])
        more = f" и ещё {len(out_of_stock) - 4}" if len(out_of_stock) > 4 else ""
        tips.append(
            {
                "severity": "warning",
                "title": "Пустые полки",
                "text": f"Нет в наличии: {names}{more}. Закупите хотя бы на 1–2 дня по прогнозу спроса, чтобы не терять покупателей.",
            }
        )

    if last_report and last_report["lost_sales"] > 0:
        lost_products = [p for p in products if p["last_lost_sales"] > 0]
        lost_products.sort(key=lambda x: x["last_lost_sales"], reverse=True)
        top = ", ".join(f"{p['name_ru']} (−{p['last_lost_sales']} шт.)" for p in lost_products[:3])
        tips.append(
            {
                "severity": "info",
                "title": f"Упущенный спрос вчера: {last_report['lost_sales']} шт.",
                "text": f"Не хватило товара: {top}. Увеличьте закупки или включите умный автозаказ.",
            }
        )

    # Check perishables overstock
    overstocked_perishables = [
        p
        for p in products
        if p["perishable_days"] is not None and p["stock"] > p["forecast"] * p["perishable_days"]
    ]
    if overstocked_perishables:
        names = ", ".join(
            f"{p['name_ru']} ({p['stock']} шт. при сроке {p['perishable_days']} дн.)"
            for p in overstocked_perishables[:3]
        )
        tips.append(
            {
                "severity": "warning",
                "title": "Риск списания скоропорта",
                "text": f"Запас превышает спрос за срок годности: {names}. Снизьте цену для ускорения продаж или уменьшите закупки.",
            }
        )

    if last_report and last_report["writeoffs"] > 0:
        tips.append(
            {
                "severity": "warning",
                "title": f"Списания за прошлый день: {last_report['writeoffs']:,} ₽".replace(",", " "),
                "text": "Включите «Умный запас» в Автоматизации: он ограничивает целевой запас сроком годности и текущим прогнозом.",
            }
        )

    # Capacity check
    total_stock = state["total_stock"]
    cap = state["capacity"]
    if cap > 0 and total_stock / cap >= 0.85:
        tips.append(
            {
                "severity": "info",
                "title": f"Склад заполнен на {round(total_stock / cap * 100)}%",
                "text": f"Занято {total_stock} из {cap} мест. Освободите полки перед закупкой или подумайте о расширении магазина.",
            }
        )

    # Upgrade readiness
    if level < 4:
        next_lvl = LEVELS[level + 1]
        if next_lvl.upgrade_cost is not None and cash >= next_lvl.upgrade_cost + 12_000:
            tips.append(
                {
                    "severity": "success",
                    "title": f"Можно расти до уровня «{next_lvl.name_ru}»",
                    "text": (
                        f"У вас достаточно средств для улучшения за {next_lvl.upgrade_cost:,} ₽ "
                        f"с резервом на оборотку. Откроется: {next_lvl.unlock_ru}."
                    ).replace(",", " "),
                }
            )

    # Automation reminder
    if level >= 2 and not any(p["rule"]["enabled"] for p in products):
        tips.append(
            {
                "severity": "info",
                "title": "Доступен автозаказ",
                "text": "На вашем уровне уже работает автозаказ! Настройте правила на вкладке «Автоматизация», чтобы не докупать товары вручную.",
            }
        )

    if not tips:
        tips.append(
            {
                "severity": "success",
                "title": "Магазин работает стабильно",
                "text": "Следите за прогнозами на вкладке «Адаптация» и тестируйте изменение цен на ±10%, чтобы система уточнила эластичность спроса.",
            }
        )

    return tips


def _call_gemini(state: dict, reports: list[dict], api_key: str) -> list[dict] | None:
    """Call Gemini 2.5 Flash REST API via httpx; return parsed tips or None on error."""
    last_report = reports[-1] if reports else None
    summary_lines = [
        f"День: {state['day']} ({state['weekday']}), Касса: {state['cash']} руб., Уровень: {state['level_name']} ({state['level']}/4).",
        f"Склад: {state['total_stock']}/{state['capacity']} шт.",
    ]
    if last_report:
        summary_lines.append(
            f"Прошлый день: выручка {last_report['revenue']} ₽, COGS {last_report['cogs']} ₽, "
            f"чистая прибыль {last_report['net_profit']} ₽, списания {last_report['writeoffs']} ₽, "
            f"упущенный спрос {last_report['lost_sales']} шт."
        )
    prod_lines = [
        f"- {p['name_ru']}: остаток {p['stock']} шт., цена {p['price']} ₽ (закуп {p['buy_price']} ₽), "
        f"прогноз {p['forecast']:.1f}/день, упущено вчера {p['last_lost_sales']}"
        for p in state["products"]
    ]
    prompt = (
        "Ты опытный аналитик розничной торговли. Дай ровно 3–4 коротких конкретных совета владельцу магазина на русском языке "
        "по текущим цифрам. Ответь ТОЛЬКО JSON-массивом объектов вида "
        '[{"severity":"info|warning|danger|success","title":"Короткий заголовок","text":"1-2 предложения с цифрами"}].\n'
        + "\n".join(summary_lines)
        + "\nТовары:\n"
        + "\n".join(prod_lines)
    )

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }

    with httpx.Client(timeout=8.0) as client:
        resp = client.post(
            GEMINI_URL,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()

    candidates = data.get("candidates") or []
    if not candidates:
        return None
    parts = candidates[0].get("content", {}).get("parts", [])
    if not parts:
        return None
    raw_text = parts[0].get("text", "").strip()
    if not raw_text:
        return None

    parsed = json.loads(raw_text)
    if not isinstance(parsed, list):
        return None

    valid: list[dict] = []
    for item in parsed[:5]:
        if isinstance(item, dict) and item.get("title") and item.get("text"):
            sev = item.get("severity", "info")
            if sev not in ("info", "warning", "danger", "success"):
                sev = "info"
            valid.append(
                {
                    "severity": sev,
                    "title": str(item["title"]),
                    "text": str(item["text"]),
                }
            )
    return valid or None


def get_advice(state: dict, reports: list[dict]) -> dict:
    """Return advice using Gemini if GEMINI_API_KEY is set and succeeds, else rule-based fallback."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            llm_tips = _call_gemini(state, reports, api_key)
            if llm_tips:
                return {"source": "gemini", "model": "gemini-2.5-flash", "tips": llm_tips}
        except Exception:
            pass

    return {
        "source": "rules",
        "model": None,
        "tips": generate_rule_tips(state, reports),
    }
