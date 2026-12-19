"""API integration tests using FastAPI TestClient and isolated temp SQLite DB."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.sim import CATALOG, START_CASH


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_game.db"
    monkeypatch.setenv("SHOP_DB", str(db_file))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with TestClient(app) as c:
        yield c


def test_index_and_initial_state(client):
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "От ларька до торговой сети" in r_home.text

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    data = r_state.json()
    assert data["day"] == 1
    assert data["cash"] == START_CASH
    assert data["level"] == 1
    assert len(data["products"]) == len(CATALOG)


def test_validation_errors_and_unknown_product(client):
    r_unknown = client.post("/api/buy", json={"product": "tobacco", "qty": 5})
    assert r_unknown.status_code == 404
    assert "не найден" in r_unknown.json()["detail"]

    r_bad_qty = client.post("/api/buy", json={"product": "bread", "qty": 0})
    assert r_bad_qty.status_code == 400
    assert "Количество" in r_bad_qty.json()["detail"]

    r_bad_price = client.post("/api/price", json={"product": "bread", "price": -10})
    assert r_bad_price.status_code == 400
    assert "Цена" in r_bad_price.json()["detail"]


def test_capacity_limit_error(client):
    # Level 1 capacity is 150 units
    r = client.post("/api/buy", json={"product": "water", "qty": 151})
    assert r.status_code == 400
    assert "вместимость склада" in r.json()["detail"]


def test_ledger_invariant_after_10_days_with_purchases(client):
    for day in range(1, 11):
        # Buy small stock every day within capacity
        state = client.get("/api/state").json()
        free = state["capacity"] - state["total_stock"]
        if free >= 40 and state["cash"] >= 3000:
            r_buy = client.post("/api/buy", json={"product": "water", "qty": 20})
            assert r_buy.status_code == 200
            r_buy2 = client.post("/api/buy", json={"product": "bread", "qty": 20})
            assert r_buy2.status_code == 200

        r_next = client.post("/api/day/next")
        assert r_next.status_code == 200

    ledger = client.get("/api/ledger").json()
    assert ledger["invariant_ok"] is True
    assert ledger["cash_now"] == ledger["start_cash"] + ledger["ledger_sum"]

    reports = client.get("/api/reports").json()
    assert len(reports["reports"]) == 10


def test_adapt_reset_restores_initial_params_without_resetting_game(client):
    client.post("/api/buy", json={"product": "bread", "qty": 20})
    for _ in range(3):
        assert client.post("/api/day/next").status_code == 200

    before = client.get("/api/adapt").json()
    assert len(before["log"]) > 0
    bread_before = next(p for p in before["params"] if p["product"] == "bread")
    assert bread_before["forecast"] != bread_before["initial_forecast"]

    state_before = client.get("/api/state").json()
    assert state_before["day"] == 4

    r_reset = client.post("/api/adapt/reset")
    assert r_reset.status_code == 200
    after = r_reset.json()["adapt"]
    assert after["log"] == []
    for p in after["params"]:
        assert p["forecast"] == p["initial_forecast"]
        assert p["elasticity"] == p["initial_elasticity"]

    # Game day and cash were NOT reset
    state_after = client.get("/api/state").json()
    assert state_after["day"] == 4
    assert state_after["cash"] == state_before["cash"]


def test_upgrade_and_auto_reorder_flow(client):
    # Earn enough to reach 40 000 RUB upgrade cost by stocking high-margin items
    for _ in range(8):
        st = client.get("/api/state").json()
        if st["cash"] >= 40_000:
            break
        # Buy balanced basket within capacity and cash
        for p in st["products"]:
            free = st["capacity"] - st["total_stock"]
            want = min(15, free, st["cash"] // p["buy_price"])
            if want > 0 and p["stock"] < 15:
                client.post("/api/buy", json={"product": p["id"], "qty": want})
                st = client.get("/api/state").json()
        assert client.post("/api/day/next").status_code == 200

    st = client.get("/api/state").json()
    assert st["cash"] >= 40_000

    r_up = client.post("/api/upgrade")
    assert r_up.status_code == 200
    assert r_up.json()["level"] == 2

    # Enable auto-reorder on water with reorder_point high enough to trigger immediately
    r_rule = client.put(
        "/api/rules/water",
        json={
            "enabled": True,
            "reorder_point": 100,
            "target_stock": 50,
            "markup_pct": 125.0,
            "auto_price_enabled": False,
            "smart_reorder": False,
            "days_cover": 2,
        },
    )
    assert r_rule.status_code == 200

    r_day = client.post("/api/day/next")
    assert r_day.status_code == 200
    assert r_day.json()["day_summary"]["auto_bought_units"] > 0


def test_bankruptcy_after_3_negative_cash_days(client):
    # Spend almost all cash on expensive coffee at high price (won't sell much), let rent push cash < 0
    st = client.get("/api/state").json()
    # Buy 150 coffee? 150*180 = 27000; 30000 - 27000 = 3000 left; set coffee price to 9999 so 0 demand
    assert client.post("/api/price", json={"product": "coffee", "price": 9999}).status_code == 200
    assert client.post("/api/buy", json={"product": "coffee", "qty": 150}).status_code == 200
    # Wait: cash is 3000, rent is 500/day -> takes 7 days to go negative, then 3 days negative
    # Even faster: buy water? No, water is cheap. Coffee leaves 3000 cash -> 7 days to < 0, then 2 more = 9 days.
    for _ in range(9):
        res = client.post("/api/day/next")
        assert res.status_code == 200
        if res.json()["is_bankrupt"]:
            break

    st = client.get("/api/state").json()
    assert st["is_bankrupt"] is True
    assert st["negative_cash_streak"] == 3

    blocked = client.post("/api/day/next")
    assert blocked.status_code == 400
    assert "обанкротился" in blocked.json()["detail"]

    restarted = client.post("/api/game/new", json={"seed": 42})
    assert restarted.status_code == 200
    assert restarted.json()["is_bankrupt"] is False
    assert restarted.json()["day"] == 1
    assert restarted.json()["cash"] == START_CASH


def test_advice_and_ledger_filter(client):
    adv = client.get("/api/advice")
    assert adv.status_code == 200
    payload = adv.json()
    assert payload["source"] == "rules"
    assert len(payload["tips"]) >= 1

    client.post("/api/buy", json={"product": "bread", "qty": 10})
    client.post("/api/day/next")
    client.post("/api/day/next")

    led_d1 = client.get("/api/ledger?day=1").json()
    assert all(e["day"] == 1 for e in led_d1["entries"])
    assert led_d1["invariant_ok"] is True


def test_upgrade_scales_forecast_and_resets_elasticity_baseline(client):
    # Earn enough to upgrade to level 2
    for _ in range(10):
        st = client.get("/api/state").json()
        if st["cash"] >= 40_000:
            break
        for p in st["products"]:
            free = st["capacity"] - st["total_stock"]
            want = min(15, free, st["cash"] // p["buy_price"])
            if want > 0 and p["stock"] < 15:
                client.post("/api/buy", json={"product": p["id"], "qty": want})
                st = client.get("/api/state").json()
        assert client.post("/api/day/next").status_code == 200

    before_adapt = {p["product"]: p for p in client.get("/api/adapt").json()["params"]}
    bread_before = before_adapt["bread"]["forecast"]
    assert before_adapt["bread"]["last_price"] is not None

    r_up = client.post("/api/upgrade")
    assert r_up.status_code == 200
    assert r_up.json()["level"] == 2

    after_adapt = {p["product"]: p for p in client.get("/api/adapt").json()["params"]}
    bread_after = after_adapt["bread"]
    assert abs(bread_after["forecast"] - round(bread_before * 2.2, 2)) <= 0.02
    assert bread_after["last_price"] is None
    assert bread_after["last_observed"] is None

    # Raising price right after upgrade must not trigger a bogus elasticity drop
    assert client.post("/api/price", json={"product": "bread", "price": 65}).status_code == 200
    assert client.post("/api/day/next").status_code == 200
    post_day_adapt = {p["product"]: p for p in client.get("/api/adapt").json()["params"]}
    assert post_day_adapt["bread"]["elasticity"] == 1.5
    assert post_day_adapt["bread"]["last_price"] == 65
