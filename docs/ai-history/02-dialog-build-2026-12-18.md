# Диалог 1 — Создание прототипа (2026-12-18)

Инструмент: Antigravity (источник: сохранённый локальный журнал диалога; вызовы инструментов и промежуточные технические дампы опущены для читаемости).

## Сообщение автора (16:32)

```text
@[<tasks-dir>/01-spec.md]
```

_(Передан файл ТЗ — см. [`01-spec.md`](01-spec.md).)_

## Ответ AI (16:37)

Создал виртуальное окружение `.venv` и устанавливаю зависимости из `requirements.txt`. Жду завершения установки.

## Итоговый ответ AI (16:39)

Прототип игры **«От ларька до торговой сети»** создан в `<project-dir>`.

### Что реализовано

- **Зависимости и структура:**
  - [requirements.txt](<project-dir>/requirements.txt) — `fastapi`, `uvicorn[standard]`, `pytest`, `httpx`.
  - [README.md](<project-dir>/README.md) — инструкция запуска для Windows/macOS, сценарий проверки за 5 минут, правила, учёт, адаптация, советник и ограничения.
  - [docs/ai-history/README.md](<project-dir>/docs/ai-history/README.md) — заглушка для истории работы с AI.
- **Бэкенд и логика:**
  - [app/sim.py](<project-dir>/app/sim.py) — чистая детерминированная симуляция (`random.Random(seed + day)`): 8 товаров (с `juice` «Сок 1л» и сроками годности), 4 уровня магазина (Ларёк → Магазин у дома → Супермаркет → Торговая сеть 2 точки), FIFO-партии и списание просрочки, автозаказ (с 2 ур.) и автоцена с ограничением `[ceil(buy_price*1.05), base_sell_price*2]` (с 3 ур.).
  - [app/adapt.py](<project-dir>/app/adapt.py) — чистая адаптация: экспоненциальное сглаживание прогноза (`alpha = 0.3`) по истинному спросу `sales + lost_sales`, оценка локальной эластичности при сдвиге цены > 5% (`[0.3, 4.0]`), пересчёт начальных параметров из констант каталога и уровня.
  - [app/db.py](<project-dir>/app/db.py) — SQLite через `sqlite3` (без ORM), путь `data/game.db` или `SHOP_DB`, транзакционное сохранение дня, инвариант `cash_now == start_cash + sum(ledger.amount)`.
  - [app/advisor.py](<project-dir>/app/advisor.py) — детерминированный советник по цифрам магазина + опциональный вызов Gemini REST API (`gemini-2.5-flash`) при наличии `GEMINI_API_KEY` с fallback на локальные правила.
  - [app/main.py](<project-dir>/app/main.py) — REST API (`/api/state`, `/api/buy`, `/api/price`, `/api/upgrade`, `/api/rules/{product}`, `/api/day/next`, `/api/ledger`, `/api/reports`, `/api/adapt`, `/api/adapt/reset`, `/api/advice`, `/api/game/new`) с русскоязычными ошибками в `detail` и отдачей статики.
- **Фронтенд (vanilla JS, без сборки и CDN):**
  - [static/index.html](<project-dir>/static/index.html), [static/style.css](<project-dir>/static/style.css), [static/app.js](<project-dir>/static/app.js) — 5 вкладок («Магазин», «Учёт» со встроенным SVG-графиком кассы и чистой прибыли, «Автоматизация», «Адаптация» с логом и сбросом, «Советник»), тосты после каждого действия, модальное окно итогов дня, предупреждение о кассовом разрыве и экран банкротства при 3 днях в минусе подряд.

### Проверки

1. Установка окружения: `python -m venv .venv; .venv\Scripts\pip install -r requirements.txt` — выполнена без ошибок.
2. Тесты ([tests/test_sim.py](<project-dir>/tests/test_sim.py), [tests/test_adapt.py](<project-dir>/tests/test_adapt.py), [tests/test_api.py](<project-dir>/tests/test_api.py)):
   `.venv\Scripts\python -m pytest -v` → **19 passed** (включая инвариант леджера за 10 дней, FIFO-списание просрочки, лимит вместимости, воспроизводимость по seed, адаптацию прогноза/эластичности, сброс адаптации без сброса игры, апгрейд и автозаказ, банкротство за 3 дня в минусе).
3. Живой прогон через `uvicorn app.main:app` и `httpx`: `GET /` отдал страницу (`200`), сценарный прогон (`new game`, `buy`, `next day ×7`, `upgrade`) завершился без ошибок (`LIVE_CHECK_OK day= 8 cash= 6000 level= 2 upgraded= True`) с сохранением `invariant_ok = True`.

### Запуск локально

```powershell
.venv\Scripts\uvicorn app.main:app --reload
```

Открыть в браузере: `http://localhost:8000`

---

_Примечание: последующие сообщения в том же чате относились к личному контексту вне разработки прототипа и исключены при публикации истории._
