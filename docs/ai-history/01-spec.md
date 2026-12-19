Working folder: `<project-dir>` (empty git repo, open it as the workspace).

## Goal
Build a working prototype for a job test task: «От ларька до торговой сети» — a browser game where the player grows a
small kiosk into a store chain while doing real retail bookkeeping and setting up automation. The reviewer must be able to
run it locally in 2 commands without any paid service, play a few in-game days, and clearly see (a) the accounting,
(b) the automation rules working, (c) the system ADAPTING to data, with a visible log of what changed and why, and
a reset. All UI text in Russian. Code, identifiers and comments in English.

## Files (create everything inside the current directory, it is an empty git repo)
- `requirements.txt` — fastapi, uvicorn[standard], pytest, httpx. Nothing else.
- `app/main.py` — FastAPI app: REST API under `/api/*`, serves `static/` at `/`.
- `app/db.py` — SQLite via stdlib `sqlite3` (no ORM). DB file `data/game.db` (created on start, path configurable by env `SHOP_DB`). Schema created in code.
- `app/sim.py` — pure simulation logic (no FastAPI, no DB) so it is unit-testable.
- `app/adapt.py` — adaptation logic (pure functions).
- `app/advisor.py` — rule-based advisor (tips from current numbers). Optional LLM: if env `GEMINI_API_KEY` is set, call Gemini REST API (`gemini-2.5-flash`, free tier) via `httpx` with a short prompt built from the state; on any error or no key fall back to rule-based tips. The game must fully work with no key.
- `static/index.html`, `static/app.js`, `static/style.css` — single page, vanilla JS (no build step, no CDN frameworks).
- `tests/test_sim.py`, `tests/test_adapt.py`, `tests/test_api.py`.
- `README.md` (Russian).
- `docs/ai-history/README.md` — placeholder file saying the AI work history will be added by the author.

## Game design (follow this, do not invent a different game)
State: day number (starts 1, weekday derived from day), cash (start 30 000 ₽), store level, inventory, prices, rules.
Randomness: one `random.Random(seed)` per day, seed = game seed (default 42) + day, so a replay is reproducible.

Catalog (8 products, defined in code): bread, milk, eggs, water, chips, coffee, chocolate, cigarettes-free (use "сок" instead of tobacco). Each: name_ru, buy_price, base_sell_price, base_daily_demand, perishable_days (bread 2, milk 4, eggs 10, others None).

Store levels: 1 Ларёк → 2 Магазин у дома → 3 Супермаркет → 4 Торговая сеть (2 точки). Each level: demand multiplier (1.0/2.2/4.5/9.0), daily rent (500/1500/4000/9000), daily salaries (0/1200/3500/8000), shelf capacity in units (150/400/1000/2500), upgrade cost (–/40 000/150 000/400 000). Upgrade is a player action, allowed if cash >= cost; unlocks automation features: level 2 auto-reorder, level 3 auto-pricing, level 4 second outlet (just doubles demand within the multiplier, shown in UI).

Daily turn (`POST /api/day/next`), in this order, every step recorded in the ledger:
1. Automation runs first (if unlocked and enabled): auto-reorder buys up to target stock where stock < reorder point; auto-pricing sets price = buy_price * (1 + markup%) clamped to [buy_price*1.05, base_sell_price*2].
2. Demand per product = base_daily_demand * level_multiplier * weekday_factor (Fri/Sat 1.3, Sun 0.8, else 1.0) * price_factor * noise. price_factor = (base_sell_price / price) ** elasticity (elasticity per product, default 1.5). noise = rng uniform 0.8..1.2. Round to int.
3. Sales = min(stock, demand). Unmet demand is recorded as "lost sales" (needed for adaptation).
4. Perishables: stock is kept as batches with purchase day; batches older than perishable_days are written off (ledger: writeoff at cost).
5. Expenses: rent + salaries.
6. Daily report saved.
Cash may go negative → game shows a warning "кассовый разрыв"; if negative 3 days in a row → bankruptcy screen with "начать заново".

Player actions: buy stock (product, qty) — cash decreases, capacity limit enforced with clear error; set price; upgrade level; edit automation rules per product (enabled, reorder_point, target_stock, markup%); next day; new game (optional seed).

## Accounting (the "учёт" part, must be correct)
Ledger table: id, day, type (purchase|sale|writeoff|rent|salary|upgrade|auto_purchase), product (nullable), qty, amount (signed, cash effect; writeoff has cash effect 0 and a separate cost field), note_ru.
Reports endpoint returns per day: revenue, COGS (FIFO by batches), gross profit, expenses, net profit, writeoffs, lost sales, cash at end of day; plus totals. Invariant that tests must check: cash_now == start_cash + sum(ledger.amount).

## Adaptation (REQUIRED by the task, make it clearly visible)
Per product parameters stored in table `adapt_params`: forecast (units/day, start = base_daily_demand * level multiplier), elasticity (start 1.5), and a global `learning_rate` alpha = 0.3.
After each day, for each product:
- observed demand = sales + lost_sales (true demand signal, not just sales).
- forecast_new = forecast + alpha * (observed - forecast) (exponential smoothing).
- elasticity: if the player price changed vs yesterday by more than 5% and demand moved, estimate local elasticity = -ln(d2/d1)/ln(p2/p1), clamp to [0.3, 4], and blend: e_new = e + 0.2*(est - e). Otherwise unchanged.
- Auto-reorder uses the forecast: if "smart reorder" is on, target_stock = ceil(forecast * days_cover) where days_cover default 2 (min of perishable_days). So the behaviour visibly changes as data arrives.
Every change is appended to `adapt_log` (day, product, param, old, new, reason_ru e.g. "Спрос 34 шт. при прогнозе 22 → прогноз вырос"). UI tab «Адаптация» shows current params vs initial params, the log (newest first), and a button «Сбросить адаптацию» (POST /api/adapt/reset) that restores initial params and clears the log, without resetting the game. Initial params are recomputed from catalog constants, not stored copies.

## API (JSON, Russian error messages in `detail`)
GET /api/state · POST /api/buy {product, qty} · POST /api/price {product, price} · POST /api/upgrade · PUT /api/rules/{product} · POST /api/day/next · GET /api/ledger?day= · GET /api/reports · GET /api/adapt · POST /api/adapt/reset · GET /api/advice · POST /api/game/new {seed?}
Validate input (qty > 0 int, price > 0, unknown product → 404). Return the new state after every mutating call.

## UI
Single page, clean modern look (CSS variables, light theme, cards, readable tables), responsive down to 375px.
Top bar: day + weekday, cash (red when negative), level name, «Следующий день» button.
Tabs: «Магазин» (products: stock, price, forecast, today's sales; buy and price inputs), «Учёт» (daily P&L table + ledger with filter by day + a simple inline SVG line chart of cash and net profit by day, hand-drawn SVG, no library), «Автоматизация» (rules per product, locked features show which level unlocks them), «Адаптация» (see above), «Советник» (tips).
After EVERY action show a toast explaining what happened in plain Russian ("Куплено 20 × Молоко за 1 200 ₽", "День 5: выручка 8 340 ₽, списано 3 хлеба"). After next day show a day summary modal.

## README.md (Russian), sections:
Запуск (Windows/macOS commands: venv, pip install, `uvicorn app.main:app --reload`, open http://localhost:8000) · Как проверить за 5 минут (exact click path) · Правила игры · Учёт (ledger, FIFO, invariant) · Адаптация: сигналы, начальные параметры, правила изменения, ограничения, где хранится состояние (SQLite `data/game.db`, tables) и как сбросить (button / API / delete the file) · Советник и внешние сервисы (Gemini optional, how to get a free key, where to put it: env var; game works without it) · Архитектура и ключевые решения · Тесты (`pytest`) · Известные ограничения · История работы с AI (link to docs/ai-history/).

## Constraints
- Python 3.11. Only the listed dependencies. No Node, no build step.
- No secrets in the repo. `.env` is gitignored; read the key only from environment.
- Deterministic tests: use fixed seeds; API tests use a temp DB via `SHOP_DB` and FastAPI TestClient.
- Keep sim/adapt pure and small; money as integers (rubles), no floats for cash.

## Do not touch
- `.gitignore` except adding entries. Do not commit, do not create remotes, do not push. Do not create files outside this directory.

## Acceptance (I will run these myself)
1. `python -m venv .venv && .venv/Scripts/pip install -r requirements.txt` succeeds.
2. `.venv/Scripts/python -m pytest -q` — all pass, at least 15 tests, including: ledger invariant after 10 simulated days with purchases; FIFO writeoff of perishables; capacity limit error; adaptation moves forecast toward observed demand; adapt reset restores initial params; same seed → same results.
3. `.venv/Scripts/uvicorn app.main:app` starts; GET / returns the page; a scripted run via API (new game, buy, next day ×7, upgrade when affordable) works without errors.
