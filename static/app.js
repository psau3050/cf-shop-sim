(() => {
  const state = {
    game: null,
    reports: null,
    ledger: null,
    adapt: null,
    advice: null,
    activeTab: "shop",
    ledgerDayFilter: "",
  };

  const TYPE_LABELS = {
    purchase: "Закупка",
    auto_purchase: "Автозаказ",
    sale: "Продажа",
    writeoff: "Списание",
    rent: "Аренда",
    salary: "Зарплаты",
    upgrade: "Улучшение",
  };

  const ICON_CHECK = `<svg class="ico ico-sm" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>`;
  const ICON_CROSS = `<svg class="ico ico-sm" viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>`;
  const ICON_WARN = `<svg class="ico ico-sm" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 9v4"/><path d="M12 17h.01"/><path d="M10.3 3.9 2.4 18a2 2 0 0 0 1.7 3h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/></svg>`;

  function fmtRub(val) {
    const n = Math.round(Number(val) || 0);
    return n.toLocaleString("ru-RU") + " ₽";
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function productName(pid) {
    if (!pid) return "—";
    const found = state.game && state.game.products.find((p) => p.id === pid);
    return found ? found.name_ru : pid;
  }

  function showToast(message, type = "info") {
    const container = document.getElementById("toast-container");
    while (container.children.length >= 3) {
      container.firstElementChild.remove();
    }
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3500);
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const msg = typeof data.detail === "string" ? data.detail : "Ошибка запроса к серверу";
      throw new Error(msg);
    }
    return data;
  }

  function openModal(id) {
    document.getElementById(id).classList.remove("hidden");
  }

  function closeModal(id) {
    document.getElementById(id).classList.add("hidden");
  }

  function renderTopBar() {
    const g = state.game;
    if (!g) return;

    document.getElementById("seed-badge").textContent = `Seed: ${g.seed}`;
    const factorNote = g.weekday_factor !== 1 ? ` (×${g.weekday_factor})` : "";
    document.getElementById("top-day").textContent = `День ${g.day} · ${g.weekday}${factorNote}`;

    const cashEl = document.getElementById("top-cash");
    cashEl.textContent = fmtRub(g.cash);
    const cashPill = document.getElementById("cash-pill");
    cashPill.classList.toggle("danger", g.cash < 0);

    const outletsText = g.outlets > 1 ? " · 2 точки" : "";
    document.getElementById("top-level").textContent =
      `Ур. ${g.level}: ${g.level_name} (${g.total_stock}/${g.capacity})${outletsText}`;

    const gapBanner = document.getElementById("cash-gap-banner");
    if (g.cash_gap && !g.is_bankrupt) {
      gapBanner.classList.remove("hidden");
      document.getElementById("streak-count").textContent = String(g.negative_cash_streak);
    } else {
      gapBanner.classList.add("hidden");
    }

    document.getElementById("btn-next-day").disabled = g.is_bankrupt;
    if (g.is_bankrupt) {
      openModal("bankrupt-modal");
    } else {
      closeModal("bankrupt-modal");
    }
  }

  function renderShop() {
    const g = state.game;
    if (!g) return;

    // Upgrade card + 4-step progression track
    const upCard = document.getElementById("upgrade-card");
    const shortNames = { 1: "Ларёк", 2: "Магазин", 3: "Супермаркет", 4: "Сеть (2 точки)" };
    const trackHtml = `
      <div class="level-track" aria-label="Уровни развития магазина">
        ${(g.levels || []).map((lvl) => {
          const cls = lvl.level < g.level ? "done" : lvl.level === g.level ? "current" : "";
          return `
            <div class="level-step ${cls}">
              <span class="step-num">${lvl.level}</span>
              <span class="step-name">${escapeHtml(shortNames[lvl.level] || lvl.name_ru)}</span>
            </div>
          `;
        }).join("")}
      </div>
    `;
    if (g.next_level) {
      const n = g.next_level;
      const canAfford = !g.is_bankrupt && g.cash >= n.upgrade_cost;
      upCard.innerHTML = `
        <div class="upgrade-top">
          <div class="upgrade-info">
            <h3>Следующий уровень: ${escapeHtml(n.name_ru)} (Ур. ${n.level})</h3>
            <div class="upgrade-meta">
              <span>Спрос <strong>×${n.demand_multiplier}</strong></span>
              <span>Склад <strong>${n.capacity} шт.</strong></span>
              <span>Аренда и ЗП <strong>${fmtRub(n.daily_rent + n.daily_salaries)}/день</strong></span>
              <span>Откроет: <strong style="font-family:var(--ff)">${escapeHtml(n.unlock_ru)}</strong></span>
            </div>
          </div>
          <div>
            <button class="btn btn-primary" id="btn-upgrade" ${canAfford ? "" : "disabled"}>
              Улучшить за ${fmtRub(n.upgrade_cost)}
            </button>
          </div>
        </div>
        ${trackHtml}
      `;
      document.getElementById("btn-upgrade").addEventListener("click", handleUpgrade);
    } else {
      upCard.innerHTML = `
        <div class="upgrade-top">
          <div class="upgrade-info">
            <h3>Максимальный уровень: ${escapeHtml(g.level_name)}</h3>
            <div class="upgrade-meta">
              <span>Работают 2 торговые точки</span>
              <span>Множитель спроса <strong>×${g.demand_multiplier}</strong></span>
              <span>Склад <strong>${g.capacity} шт.</strong></span>
            </div>
          </div>
          <span class="badge badge-success">Все функции открыты</span>
        </div>
        ${trackHtml}
      `;
    }

    // Capacity meter
    const pct = g.capacity > 0 ? Math.min(100, Math.round((g.total_stock / g.capacity) * 100)) : 0;
    document.getElementById("capacity-meter").innerHTML = `
      <div>Склад: <strong>${g.total_stock} / ${g.capacity} шт.</strong> (${pct}%)</div>
      <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
    `;

    // Products table
    const tbody = document.getElementById("shop-products-body");
    tbody.innerHTML = "";
    for (const p of g.products) {
      const tr = document.createElement("tr");
      const perishBadge = p.perishable_days
        ? `<span class="badge badge-warning">Срок ${p.perishable_days} дн.</span>`
        : `<span class="badge">Нескоропорт</span>`;
      const expNote = p.expiring_soon > 0
        ? `<div class="badge badge-danger" title="Спишется в конце дня, если не продать">Истекает: ${p.expiring_soon}</div>`
        : "";
      const stockClass = p.stock === 0 ? "text-neg" : "";
      const lastDayText = g.day > 1
        ? `Прод.: <strong>${p.last_sales}</strong>` +
          (p.last_lost_sales > 0 ? ` <span class="badge badge-danger">Упущ.: ${p.last_lost_sales}</span>` : "")
        : `<span class="muted">—</span>`;
      const suggestedQty = Math.max(5, Math.ceil(p.forecast));

      tr.innerHTML = `
        <td>
          <div class="cell-title">${escapeHtml(p.name_ru)}</div>
          ${perishBadge}
        </td>
        <td class="num">
          <span class="${stockClass}">${p.stock} шт.</span>
          ${expNote ? `<div style="margin-top:3px">${expNote}</div>` : ""}
        </td>
        <td class="num">${fmtRub(p.buy_price)}</td>
        <td>
          <div class="inline-group">
            <input type="number" class="input-sm input-num price-input" data-product="${p.id}" value="${p.price}" min="1" step="1" />
            <button class="btn btn-secondary btn-sm btn-set-price" data-product="${p.id}">Ок</button>
          </div>
          <div class="cell-sub mono">Баз.: ${fmtRub(p.base_sell_price)}</div>
        </td>
        <td class="num"><strong>${p.forecast.toFixed(1)}</strong> шт./дн.</td>
        <td>${lastDayText}</td>
        <td>
          <div class="inline-group">
            <input type="number" class="input-sm input-num buy-input" data-product="${p.id}" value="${suggestedQty}" min="1" step="1" />
            <button class="btn btn-primary btn-sm btn-buy" data-product="${p.id}">Купить</button>
          </div>
          <div class="cell-sub mono">На 1 дн.: ~${suggestedQty} шт. (${fmtRub(suggestedQty * p.buy_price)})</div>
        </td>
      `;
      tbody.appendChild(tr);
    }

    tbody.querySelectorAll(".btn-buy").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.product;
        const input = tbody.querySelector(`.buy-input[data-product="${pid}"]`);
        handleBuy(pid, parseInt(input.value, 10));
      });
    });

    tbody.querySelectorAll(".btn-set-price").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.product;
        const input = tbody.querySelector(`.price-input[data-product="${pid}"]`);
        handleSetPrice(pid, parseInt(input.value, 10));
      });
    });
  }

  function renderSvgChart(reports) {
    const wrap = document.getElementById("svg-chart-wrap");
    if (!reports || reports.length === 0) {
      wrap.innerHTML = `<p class="muted">Закройте хотя бы 1 день, чтобы увидеть график кассы и прибыли.</p>`;
      return;
    }

    const width = 760;
    const height = 230;
    const padL = 64;
    const padR = 24;
    const padT = 20;
    const padB = 34;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    const values = [];
    for (const r of reports) {
      values.push(r.cash_end, r.net_profit);
    }
    values.push(0);
    const minV = Math.min(...values);
    const maxV = Math.max(...values);
    const span = Math.max(1, maxV - minV);

    const xFor = (idx) => {
      if (reports.length === 1) return padL + plotW / 2;
      return padL + (idx / (reports.length - 1)) * plotW;
    };
    const yFor = (val) => padT + ((maxV - val) / span) * plotH;

    const cashPoints = reports.map((r, i) => `${xFor(i).toFixed(1)},${yFor(r.cash_end).toFixed(1)}`).join(" ");
    const profitPoints = reports.map((r, i) => `${xFor(i).toFixed(1)},${yFor(r.net_profit).toFixed(1)}`).join(" ");
    const baseBottomY = yFor(0).toFixed(1);
    const firstX = xFor(0).toFixed(1);
    const lastX = xFor(reports.length - 1).toFixed(1);
    const cashAreaPoints = reports.length > 1 ? `${firstX},${baseBottomY} ${cashPoints} ${lastX},${baseBottomY}` : "";

    const gridLines = [];
    const steps = 4;
    for (let s = 0; s <= steps; s++) {
      const val = minV + (span * s) / steps;
      const y = yFor(val);
      gridLines.push(`
        <line x1="${padL}" y1="${y.toFixed(1)}" x2="${width - padR}" y2="${y.toFixed(1)}" stroke="rgba(238,240,245,0.08)" stroke-width="1" />
        <text x="${padL - 10}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-family="JetBrains Mono, ui-monospace, monospace" font-size="11" fill="#7a8296">${Math.round(val).toLocaleString("ru-RU")}</text>
      `);
    }

    const zeroY = yFor(0);
    const zeroLine = `<line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${width - padR}" y2="${zeroY.toFixed(1)}" stroke="rgba(238,240,245,0.22)" stroke-dasharray="4 4" stroke-width="1" />`;

    const xLabels = reports
      .map((r, i) => {
        if (reports.length > 14 && i % 2 !== 0 && i !== reports.length - 1) return "";
        return `<text x="${xFor(i).toFixed(1)}" y="${height - 10}" text-anchor="middle" font-family="JetBrains Mono, ui-monospace, monospace" font-size="11" fill="#7a8296">Д${r.day}</text>`;
      })
      .join("");

    const cashDots = reports
      .map(
        (r, i) =>
          `<circle cx="${xFor(i).toFixed(1)}" cy="${yFor(r.cash_end).toFixed(1)}" r="4.5" fill="#46d9c3" stroke="#11141c" stroke-width="2"><title>День ${r.day}: Касса ${fmtRub(r.cash_end)}</title></circle>`
      )
      .join("");

    const profitDots = reports
      .map(
        (r, i) =>
          `<circle cx="${xFor(i).toFixed(1)}" cy="${yFor(r.net_profit).toFixed(1)}" r="4" fill="#4cc38a" stroke="#11141c" stroke-width="2"><title>День ${r.day}: Чистая прибыль ${fmtRub(r.net_profit)}</title></circle>`
      )
      .join("");

    wrap.innerHTML = `
      <svg class="trend-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="График кассы и чистой прибыли">
        ${gridLines.join("")}
        ${zeroLine}
        ${cashAreaPoints ? `<polygon fill="rgba(70,217,195,0.08)" points="${cashAreaPoints}" />` : ""}
        <polyline fill="none" stroke="#46d9c3" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" points="${cashPoints}" />
        <polyline fill="none" stroke="#4cc38a" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" points="${profitPoints}" />
        ${cashDots}
        ${profitDots}
        ${xLabels}
      </svg>
    `;
  }

  function renderAccounting() {
    if (!state.reports || !state.ledger) return;
    const { reports, totals } = state.reports;
    const ledger = state.ledger;

    const kpis = [
      { label: "Выручка", val: fmtRub(totals.revenue), cls: "" },
      { label: "Себестоимость (COGS)", val: fmtRub(totals.cogs), cls: "" },
      { label: "Валовая прибыль", val: fmtRub(totals.gross_profit), cls: totals.gross_profit >= 0 ? "text-pos" : "text-neg" },
      { label: "Расходы (аренда+ЗП)", val: fmtRub(totals.expenses), cls: "" },
      { label: "Списания просрочки", val: fmtRub(totals.writeoffs), cls: totals.writeoffs > 0 ? "text-neg" : "" },
      { label: "Чистая прибыль", val: fmtRub(totals.net_profit), cls: totals.net_profit >= 0 ? "text-pos" : "text-neg" },
      { label: "Упущенный спрос", val: `${totals.lost_sales} шт.`, cls: "" },
    ];
    document.getElementById("accounting-kpis").innerHTML = kpis
      .map(
        (k) => `
      <div class="kpi-card">
        <div class="kpi-label">${k.label}</div>
        <div class="kpi-val ${k.cls}">${k.val}</div>
      </div>
    `
      )
      .join("");

    renderSvgChart(reports);

    const repBody = document.getElementById("reports-body");
    if (reports.length === 0) {
      repBody.innerHTML = `<tr><td colspan="9" class="muted">Пока нет закрытых дней.</td></tr>`;
    } else {
      repBody.innerHTML = [...reports]
        .reverse()
        .map(
          (r) => `
        <tr>
          <td class="cell-title cell-nowrap">День ${r.day}</td>
          <td class="num">${fmtRub(r.revenue)}</td>
          <td class="num">${fmtRub(r.cogs)}</td>
          <td class="num">${fmtRub(r.gross_profit)}</td>
          <td class="num">${fmtRub(r.expenses)}</td>
          <td class="num ${r.writeoffs > 0 ? "text-neg" : ""}">${fmtRub(r.writeoffs)}</td>
          <td class="num ${r.net_profit >= 0 ? "text-pos" : "text-neg"}">${fmtRub(r.net_profit)}</td>
          <td class="num">${r.lost_sales}</td>
          <td class="num ${r.cash_end < 0 ? "text-neg" : ""}">${fmtRub(r.cash_end)}</td>
        </tr>
      `
        )
        .join("");
    }

    const invBadge = document.getElementById("invariant-badge");
    invBadge.className = `muted invariant-line ${ledger.invariant_ok ? "ok" : "fail"}`;
    const okIcon = ledger.invariant_ok ? ICON_CHECK : ICON_CROSS;
    const okText = ledger.invariant_ok ? "Баланс сходится" : "Расхождение баланса";
    invBadge.innerHTML = `${okIcon}<span>${okText}: <span class="mono">старт ${fmtRub(ledger.start_cash)} + операции (${fmtRub(ledger.ledger_sum)}) = ${fmtRub(ledger.cash_now)}</span></span>`;

    const daySel = document.getElementById("ledger-day-filter");
    const curFilter = state.ledgerDayFilter;
    daySel.innerHTML = `<option value="">Все дни</option>` +
      ledger.days.map((d) => `<option value="${d}" ${String(d) === String(curFilter) ? "selected" : ""}>День ${d}</option>`).join("");

    const ledBody = document.getElementById("ledger-body");
    if (ledger.entries.length === 0) {
      ledBody.innerHTML = `<tr><td colspan="8" class="muted">Операций пока нет.</td></tr>`;
    } else {
      ledBody.innerHTML = ledger.entries
        .map((e) => {
          const amtCls = e.amount > 0 ? "text-pos" : e.amount < 0 ? "text-neg" : "";
          const amtStr = e.amount > 0 ? `+${fmtRub(e.amount)}` : fmtRub(e.amount);
          const costStr = e.cost > 0 ? fmtRub(e.cost) : "—";
          return `
            <tr>
              <td class="num">${e.id}</td>
              <td class="mono">Д${e.day}</td>
              <td><span class="badge">${TYPE_LABELS[e.type] || escapeHtml(e.type)}</span></td>
              <td>${escapeHtml(productName(e.product))}</td>
              <td class="num">${e.qty || "—"}</td>
              <td class="num ${amtCls}">${amtStr}</td>
              <td class="num">${costStr}</td>
              <td>${escapeHtml(e.note_ru)}</td>
            </tr>
          `;
        })
        .join("");
    }
  }

  function renderAutomation() {
    const g = state.game;
    if (!g) return;

    const u = g.unlocks;
    document.getElementById("automation-unlocks").innerHTML = `
      <div class="unlock-card ${u.auto_reorder ? "unlocked" : ""}">
        <strong>Автозаказ (Auto-reorder)</strong><br/>
        <span class="badge ${u.auto_reorder ? "badge-success" : "badge-warning"}">
          ${u.auto_reorder ? "Открыто" : "Откроется на ур. 2 (Магазин у дома)"}
        </span>
      </div>
      <div class="unlock-card ${u.auto_pricing ? "unlocked" : ""}">
        <strong>Автоценообразование (Auto-pricing)</strong><br/>
        <span class="badge ${u.auto_pricing ? "badge-success" : "badge-warning"}">
          ${u.auto_pricing ? "Открыто" : "Откроется на ур. 3 (Супермаркет)"}
        </span>
      </div>
      <div class="unlock-card ${u.second_outlet ? "unlocked" : ""}">
        <strong>Вторая торговая точка</strong><br/>
        <span class="badge ${u.second_outlet ? "badge-success" : "badge-warning"}">
          ${u.second_outlet ? "Активна (2 точки)" : "Откроется на ур. 4 (Торговая сеть)"}
        </span>
      </div>
    `;

    const anyRuleUnlocked = u.auto_reorder || u.auto_pricing;
    document.getElementById("btn-save-all-rules").disabled = !anyRuleUnlocked || g.is_bankrupt;

    const tbody = document.getElementById("automation-body");
    tbody.innerHTML = "";
    for (const p of g.products) {
      const r = p.rule;
      const tr = document.createElement("tr");
      tr.dataset.product = p.id;
      tr.innerHTML = `
        <td>
          <strong>${escapeHtml(p.name_ru)}</strong><br/>
          <span class="muted" style="font-size:11px">Остаток: ${p.stock}, прогноз: ${p.forecast.toFixed(1)}</span>
        </td>
        <td>
          <label class="inline-group">
            <input type="checkbox" class="rule-enabled" ${r.enabled ? "checked" : ""} ${u.auto_reorder ? "" : "disabled"} />
            <span>${u.auto_reorder ? "Вкл" : "Ур. 2"}</span>
          </label>
        </td>
        <td>
          <input type="number" class="input-sm input-num rule-reorder-point" value="${r.reorder_point}" min="0" step="1" ${u.auto_reorder ? "" : "disabled"} />
        </td>
        <td>
          <div style="display:flex;flex-direction:column;gap:4px;">
            <label class="inline-group" style="font-size:12px;">
              <input type="checkbox" class="rule-smart" ${r.smart_reorder ? "checked" : ""} ${u.auto_reorder ? "" : "disabled"} />
              <span>Умный (по прогнозу): <strong>${r.smart_target_stock} шт.</strong></span>
            </label>
            <div class="inline-group">
              <span class="muted" style="font-size:11px;">Дн.:</span>
              <input type="number" class="input-sm input-num rule-days-cover" style="width:52px" value="${r.days_cover}" min="1" step="1" ${u.auto_reorder ? "" : "disabled"} />
              <span class="muted" style="font-size:11px;">Ручн.:</span>
              <input type="number" class="input-sm input-num rule-target-stock" style="width:60px" value="${r.target_stock}" min="0" step="1" ${u.auto_reorder ? "" : "disabled"} />
            </div>
          </div>
        </td>
        <td>
          <label class="inline-group">
            <input type="checkbox" class="rule-auto-price" ${r.auto_price_enabled ? "checked" : ""} ${u.auto_pricing ? "" : "disabled"} />
            <span>${u.auto_pricing ? "Вкл" : "Ур. 3"}</span>
          </label>
        </td>
        <td>
          <input type="number" class="input-sm input-num rule-markup" value="${r.markup_pct}" min="0" step="0.1" ${u.auto_pricing ? "" : "disabled"} />
        </td>
        <td>
          <button class="btn btn-secondary btn-sm btn-save-rule" ${anyRuleUnlocked && !g.is_bankrupt ? "" : "disabled"}>Сохранить</button>
        </td>
      `;
      tbody.appendChild(tr);
    }

    tbody.querySelectorAll(".btn-save-rule").forEach((btn) => {
      btn.addEventListener("click", () => {
        const row = btn.closest("tr");
        saveRuleRow(row, true);
      });
    });
  }

  function renderAdaptation() {
    if (!state.adapt) return;
    const a = state.adapt;

    document.getElementById("adapt-subtitle").textContent =
      `Темп обучения α = ${a.learning_rate}. Прогноз обновляется по истинному спросу (продажи + упущенный спрос), а эластичность — при изменении цены > 5%.`;

    const pBody = document.getElementById("adapt-params-body");
    pBody.innerHTML = a.params
      .map((p) => {
        const fDelta = p.forecast_delta;
        const fDeltaBadge = fDelta > 0.05
          ? `<span class="badge badge-success">+${fDelta.toFixed(2)}</span>`
          : fDelta < -0.05
          ? `<span class="badge badge-danger">${fDelta.toFixed(2)}</span>`
          : `<span class="badge">0</span>`;
        const eDelta = p.elasticity_delta;
        const eDeltaBadge = eDelta > 0.005
          ? `<span class="badge badge-info">+${eDelta.toFixed(3)}</span>`
          : eDelta < -0.005
          ? `<span class="badge badge-warning">${eDelta.toFixed(3)}</span>`
          : `<span class="badge">0</span>`;
        const lastObs = p.last_price !== null ? `${fmtRub(p.last_price)} / ${p.last_observed} шт.` : "—";

        return `
          <tr>
            <td class="cell-title">${escapeHtml(p.name_ru)}</td>
            <td class="num">${p.initial_forecast.toFixed(2)}</td>
            <td class="num"><strong>${p.forecast.toFixed(2)}</strong> ${fDeltaBadge}</td>
            <td class="num">${p.initial_elasticity.toFixed(2)}</td>
            <td class="num"><strong>${p.elasticity.toFixed(3)}</strong> ${eDeltaBadge}</td>
            <td class="num">${lastObs}</td>
          </tr>
        `;
      })
      .join("");

    const lBody = document.getElementById("adapt-log-body");
    if (a.log.length === 0) {
      lBody.innerHTML = `<tr><td colspan="6" class="muted">Изменений пока нет — закройте хотя бы 1 день.</td></tr>`;
    } else {
      lBody.innerHTML = a.log
        .map(
          (entry) => `
        <tr>
          <td class="mono">Д${entry.day}</td>
          <td>${escapeHtml(productName(entry.product))}</td>
          <td><span class="badge">${entry.param === "forecast" ? "Прогноз" : "Эластичность"}</span></td>
          <td class="num">${entry.old_val}</td>
          <td class="num"><strong>${entry.new_val}</strong></td>
          <td>${escapeHtml(entry.reason_ru)}</td>
        </tr>
      `
        )
        .join("");
    }
  }

  function renderAdvisor() {
    if (!state.advice) return;
    const adv = state.advice;
    const badge = document.getElementById("advisor-source-badge");
    if (adv.source === "gemini") {
      badge.textContent = `Gemini (${adv.model})`;
      badge.className = "badge badge-info";
    } else {
      badge.textContent = "Локальный анализ (без API-ключа)";
      badge.className = "badge";
    }

    document.getElementById("advisor-tips").innerHTML = adv.tips
      .map(
        (t) => `
      <div class="tip-card ${escapeHtml(t.severity || "info")}">
        <div class="tip-title">${escapeHtml(t.title)}</div>
        <div>${escapeHtml(t.text)}</div>
      </div>
    `
      )
      .join("");
  }

  async function refreshAll() {
    const dayParam = state.ledgerDayFilter ? `?day=${encodeURIComponent(state.ledgerDayFilter)}` : "";
    const [game, reports, ledger, adapt, advice] = await Promise.all([
      apiFetch("/api/state"),
      apiFetch("/api/reports"),
      apiFetch(`/api/ledger${dayParam}`),
      apiFetch("/api/adapt"),
      apiFetch("/api/advice"),
    ]);
    state.game = game;
    state.reports = reports;
    state.ledger = ledger;
    state.adapt = adapt;
    state.advice = advice;

    renderTopBar();
    renderShop();
    renderAccounting();
    renderAutomation();
    renderAdaptation();
    renderAdvisor();
  }

  async function refreshLedgerOnly() {
    const dayParam = state.ledgerDayFilter ? `?day=${encodeURIComponent(state.ledgerDayFilter)}` : "";
    state.ledger = await apiFetch(`/api/ledger${dayParam}`);
    renderAccounting();
  }

  async function handleBuy(product, qty) {
    try {
      const res = await apiFetch("/api/buy", {
        method: "POST",
        body: JSON.stringify({ product, qty }),
      });
      const act = res.action;
      showToast(`Куплено ${act.qty} × ${act.name_ru} за ${fmtRub(act.total_cost)}`, "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleSetPrice(product, price) {
    try {
      const res = await apiFetch("/api/price", {
        method: "POST",
        body: JSON.stringify({ product, price }),
      });
      const act = res.action;
      showToast(`Цена на ${act.name_ru}: ${fmtRub(act.price)}`, "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleUpgrade() {
    try {
      const res = await apiFetch("/api/upgrade", { method: "POST" });
      const act = res.action;
      showToast(`Магазин улучшен до уровня «${act.name_ru}» за ${fmtRub(act.cost)}`, "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function saveRuleRow(row, announce = true) {
    const pid = row.dataset.product;
    const payload = {
      enabled: row.querySelector(".rule-enabled").checked,
      reorder_point: parseInt(row.querySelector(".rule-reorder-point").value, 10),
      target_stock: parseInt(row.querySelector(".rule-target-stock").value, 10),
      markup_pct: parseFloat(row.querySelector(".rule-markup").value),
      auto_price_enabled: row.querySelector(".rule-auto-price").checked,
      smart_reorder: row.querySelector(".rule-smart").checked,
      days_cover: parseInt(row.querySelector(".rule-days-cover").value, 10),
    };
    try {
      await apiFetch(`/api/rules/${pid}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      if (announce) {
        showToast(`Правило для «${productName(pid)}» сохранено`, "success");
        await refreshAll();
      }
      return true;
    } catch (err) {
      showToast(err.message, "error");
      return false;
    }
  }

  async function handleSaveAllRules() {
    const rows = Array.from(document.querySelectorAll("#automation-body tr"));
    let ok = 0;
    for (const row of rows) {
      if (await saveRuleRow(row, false)) ok++;
    }
    showToast(`Сохранено правил: ${ok} из ${rows.length}`, "success");
    await refreshAll();
  }

  async function handleNextDay() {
    try {
      const res = await apiFetch("/api/day/next", { method: "POST" });
      const s = res.day_summary;
      showToast(
        `День ${s.day}: выручка ${fmtRub(s.revenue)}, чистая прибыль ${fmtRub(s.net_profit)}` +
          (s.writeoff_units > 0 ? `, списано ${s.writeoff_units} шт.` : ""),
        s.net_profit >= 0 ? "success" : "info"
      );

      document.getElementById("day-modal-title").textContent = `Итоги дня ${s.day} (${s.weekday})`;
      document.getElementById("day-modal-body").innerHTML = `
        <div class="summary-grid">
          <div class="summary-item"><div class="label">Выручка</div><div class="val">${fmtRub(s.revenue)}</div></div>
          <div class="summary-item"><div class="label">Себестоимость (COGS)</div><div class="val">${fmtRub(s.cogs)}</div></div>
          <div class="summary-item"><div class="label">Расходы (аренда+ЗП)</div><div class="val">${fmtRub(s.expenses)}</div></div>
          <div class="summary-item"><div class="label">Списания просрочки</div><div class="val ${s.writeoffs > 0 ? "text-neg" : ""}">${s.writeoff_units} шт. (${fmtRub(s.writeoffs)})</div></div>
          <div class="summary-item"><div class="label">Чистая прибыль</div><div class="val ${s.net_profit >= 0 ? "text-pos" : "text-neg"}">${fmtRub(s.net_profit)}</div></div>
          <div class="summary-item"><div class="label">Касса на конец дня</div><div class="val ${s.cash_end < 0 ? "text-neg" : ""}">${fmtRub(s.cash_end)}</div></div>
          <div class="summary-item"><div class="label">Упущенный спрос</div><div class="val">${s.lost_sales} шт.</div></div>
          <div class="summary-item"><div class="label">Автозаказ / Адаптация</div><div class="val">+${s.auto_bought_units} шт. / ${s.adapt_changes_count} изм.</div></div>
        </div>
        ${s.cash_gap && !s.is_bankrupt ? `<p class="text-neg invariant-line" style="margin-top:12px;">${ICON_WARN}<span>Кассовый разрыв (${s.negative_cash_streak} из 3 дней подряд в минусе).</span></p>` : ""}
      `;
      await refreshAll();
      if (!s.is_bankrupt) {
        openModal("day-modal");
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleResetAdapt() {
    try {
      await apiFetch("/api/adapt/reset", { method: "POST" });
      showToast("Параметры адаптации и журнал сброшены к начальным значениям", "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleNewGame(seed) {
    try {
      await apiFetch("/api/game/new", {
        method: "POST",
        body: JSON.stringify({ seed }),
      });
      state.ledgerDayFilter = "";
      closeModal("new-game-modal");
      closeModal("bankrupt-modal");
      showToast(`Начата новая игра (seed ${seed})`, "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function setupListeners() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-selected", "false");
        });
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        btn.setAttribute("aria-selected", "true");
        state.activeTab = btn.dataset.tab;
        document.getElementById(`tab-${state.activeTab}`).classList.add("active");
      });
    });

    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.close));
    });

    ["day-modal", "new-game-modal"].forEach((id) => {
      document.getElementById(id).addEventListener("click", (e) => {
        if (e.target.id === id) closeModal(id);
      });
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeModal("day-modal");
        closeModal("new-game-modal");
      }
    });

    document.getElementById("btn-next-day").addEventListener("click", handleNextDay);
    document.getElementById("btn-new-game").addEventListener("click", () => openModal("new-game-modal"));
    document.getElementById("btn-confirm-new-game").addEventListener("click", () => {
      const seed = parseInt(document.getElementById("new-game-seed").value, 10);
      handleNewGame(Number.isNaN(seed) ? 42 : seed);
    });
    document.getElementById("btn-bankrupt-restart").addEventListener("click", () => {
      const seed = state.game && Number.isInteger(state.game.seed) ? state.game.seed : 42;
      handleNewGame(seed);
    });
    document.getElementById("btn-save-all-rules").addEventListener("click", handleSaveAllRules);
    document.getElementById("btn-reset-adapt").addEventListener("click", handleResetAdapt);
    document.getElementById("btn-refresh-advice").addEventListener("click", async () => {
      try {
        state.advice = await apiFetch("/api/advice");
        renderAdvisor();
        showToast("Советы обновлены", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("ledger-day-filter").addEventListener("change", (e) => {
      state.ledgerDayFilter = e.target.value;
      refreshLedgerOnly();
    });
  }

  setupListeners();
  refreshAll().catch((err) => showToast(err.message, "error"));
})();
