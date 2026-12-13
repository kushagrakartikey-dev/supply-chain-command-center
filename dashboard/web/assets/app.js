/* Supply Chain Command Center - static app. Reads data/payload.json (built by run_demo.py --export-reports)
 * and renders every view client-side; what-if scenarios run in assets/scenario.js (parity-tested with Python). */
(function () {
  "use strict";
  const $ = (s, el) => (el || document).querySelector(s);
  const h = (tag, attrs, html) => { const e = document.createElement(tag); if (attrs) for (const k in attrs) { if (k === "class") e.className = attrs[k]; else e.setAttribute(k, attrs[k]); } if (html !== undefined) e.innerHTML = html; return e; };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const PLOT_CFG = { displaylogo: false, responsive: true, displayModeBar: "hover", modeBarButtonsToRemove: ["lasso2d", "select2d", "autoScale2d", "toggleSpikelines"] };
  const ORDER = ["sourcing", "planning", "process", "procurement", "inventory", "logistics"];
  let P = null;
  const rendered = new Set();

  // ------------------------------------------------------------------ formatting
  const f1 = (v) => Number(v).toLocaleString("en-IN", { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const f0 = (v) => Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  const pct = (v, d = 1) => (v * 100).toFixed(d) + "%";
  const cr = (v) => "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2, minimumFractionDigits: v !== 0 && Math.abs(v) < 10 ? 2 : 1 }) + " Cr";
  function fmtKpi(k, v) {
    if (v === null || v === undefined) return "-";
    switch (k.unit) {
      case "%": return pct(v, k.fmt === "pct0" ? 0 : 1);
      case "INR Cr": return cr(v);
      case "INR Lakh": return "₹" + f1(v) + " L";
      case "INR": return "₹" + f0(v);
      case "days": return f1(v) + " d";
      case "min": return f0(v) + " min";
      case "x": return f1(v) + "x";
      case "count": case "weeks": return f0(v);
      case "score": return f1(v);
      default: return k.fmt === "int" ? f0(v) : Number(v).toFixed(2);
    }
  }
  function fmtDelta(k) {
    if (k.prior === null || k.prior === undefined) return "";
    const d = k.value - k.prior;
    const good = Math.abs(d) < 1e-12 ? null : (d > 0) === k.higher_is_better;
    const cls = good === null ? "flat" : (good ? "up" : "down");
    const arrow = d > 0 ? "▲" : (d < 0 ? "▼" : "▬");
    const mag = k.unit === "%" ? (Math.abs(d) * 100).toFixed(1) + " pts" : fmtKpi(k, Math.abs(d)).replace(/^-/, "");
    return `<span class="delta ${cls}">${arrow} ${mag}</span> <span>${esc(k.prior_label)}</span>`;
  }
  const STATUS = { green: ["✓", "On target"], amber: ["!", "Near target"], red: ["✕", "Off target"], neutral: ["-", "No target"] };
  const pill = (s) => `<span class="pill ${s}">${STATUS[s][0]} ${STATUS[s][1]}</span>`;
  const sevPill = (s) => { const m = { Critical: "red", High: "amber", Medium: "neutral" }[s] || "neutral"; const ic = { Critical: "✕", High: "!", Medium: "-" }[s] || "-"; return `<span class="pill ${m}">${ic} ${esc(s)}</span>`; };
  const kpiById = (id) => P.kpis.find((k) => k.id === id);

  // ------------------------------------------------------------------ plots
  function plot(el, figId, override) {
    const f = P.figures[figId];
    if (!f) { el.innerHTML = `<p class="sub">Figure ${esc(figId)} not in payload.</p>`; return; }
    // Plotly writes computed state (axis type, range, uid) into the objects it is given: hand it deep copies so the
    // shared payload stays pristine for every later chart that reuses a layout (baseLayout, re-renders, resizes).
    const layout = Object.assign(structuredClone(f.layout), override || {});
    Plotly.react(el, structuredClone(f.data), layout, PLOT_CFG);
  }
  function plotData(el, data, layout) { Plotly.react(el, data, layout, PLOT_CFG); }
  function baseLayout(height, extra) {
    const b = JSON.parse(JSON.stringify(P.figures.model_accuracy.layout));
    delete b.barmode; delete b.bargap; delete b.yaxis.ticksuffix; b.yaxis.title = { text: "" }; b.xaxis.title = { text: "" };
    b.height = height; b.shapes = []; b.annotations = [];
    return Object.assign(b, extra || {});
  }
  function resizeIn(view) { view.querySelectorAll(".js-plotly-plot").forEach((p) => Plotly.Plots.resize(p)); }

  // ------------------------------------------------------------------ building blocks
  function panel(cls, title, sub, body) {
    const p = h("div", { class: "panel " + (cls || "") });
    p.innerHTML = `<div class="panel-head"><div><h2>${esc(title)}</h2>${sub ? `<p class="sub">${sub}</p>` : ""}</div><div class="controls"></div></div>`;
    if (body) p.appendChild(body);
    return p;
  }
  function figPanel(cls, title, sub, figId, height) {
    const d = h("div", { class: "plot", "data-fig": figId, role: "img", "aria-label": title });
    if (height) d.style.minHeight = height + "px";
    return panel(cls, title, sub, d);
  }
  function kpiStrip(module) {
    const head = P.headline[module];
    const sup = P.supporting[module] || [];
    const box = h("div", { class: "kpis", role: "list" });
    [head, ...sup].forEach((k, i) => {
      const d = h("div", { class: "kpi" + (i === 0 ? " head" : ""), role: "listitem" });
      d.innerHTML = `<div class="l">${esc(k.label)}</div><div class="v">${fmtKpi(k, k.value)}</div>
        <div class="c">${pill(k.status)}${k.target !== null ? `<span>target ${fmtKpi(k, k.target)}</span>` : ""}</div><div class="c">${fmtDelta(k)}</div>`;
      box.appendChild(d);
    });
    return box;
  }
  function pageHead(title, narrative) {
    const d = h("div", { class: "page-head" });
    d.innerHTML = `<h1>${esc(title)}</h1><p>${narrative}</p>`;
    return d;
  }
  function table(cols, rows) {
    const w = h("div", { class: "tbl-wrap" });
    const t = h("table");
    t.innerHTML = `<thead><tr>${cols.map((c) => `<th class="${c.n ? "n" : ""}">${esc(c.h)}</th>`).join("")}</tr></thead>` +
      `<tbody>${rows.map((r) => `<tr>${cols.map((c) => `<td class="${c.n ? "n" : ""}">${c.f ? c.f(r) : esc(r[c.k])}</td>`).join("")}</tr>`).join("")}</tbody>`;
    w.appendChild(t);
    return w;
  }
  function kpiTable(module) {
    const rows = P.kpis.filter((k) => k.module === module);
    return table([{ h: "KPI", k: "label" }, { h: "Value", n: true, f: (k) => fmtKpi(k, k.value) },
      { h: "Target", n: true, f: (k) => k.target === null ? "-" : fmtKpi(k, k.target) }, { h: "Status", f: (k) => pill(k.status) },
      { h: "Change", f: (k) => fmtDelta(k) || "-" }], rows);
  }
  function selectCtl(panelEl, label, options, onChange) {
    const ctl = panelEl.querySelector(".controls");
    const id = "s" + Math.random().toString(36).slice(2, 8);
    ctl.innerHTML = `<label for="${id}">${esc(label)}</label>`;
    const s = h("select", { id });
    options.forEach((o) => { const op = h("option", { value: o.value }, esc(o.label)); s.appendChild(op); });
    s.addEventListener("change", () => onChange(s.value));
    ctl.appendChild(s);
    return s;
  }

  // ------------------------------------------------------------------ war room
  function dialSvg(today, plan, size) {
    const r = 80, c = 2 * Math.PI * r;
    return `<svg viewBox="0 0 200 200" aria-hidden="true">
      <circle cx="100" cy="100" r="${r}" fill="none" stroke="rgba(148,163,184,0.14)" stroke-width="14"/>
      <circle class="arc-plan" cx="100" cy="100" r="${r}" fill="none" stroke="#00A888" stroke-width="14" stroke-linecap="round"
        stroke-dasharray="${c}" stroke-dashoffset="${c}" data-target="${c * (1 - plan / 100)}" style="transition: stroke-dashoffset 1.6s cubic-bezier(.2,.7,.2,1) .35s"/>
      <circle class="arc-today" cx="100" cy="100" r="${r}" fill="none" stroke="#64748B" stroke-width="14" stroke-linecap="round"
        stroke-dasharray="${c}" stroke-dashoffset="${c}" data-target="${c * (1 - today / 100)}" style="transition: stroke-dashoffset 1.1s cubic-bezier(.2,.7,.2,1)"/>
    </svg>`;
  }
  function animateDial(root) {
    requestAnimationFrame(() => requestAnimationFrame(() => root.querySelectorAll("circle[data-target]").forEach((c) => { c.style.strokeDashoffset = c.dataset.target; })));
  }
  function band(s) { return s >= 75 ? "Healthy" : (s >= 55 ? "Watch" : "At risk"); }

  function renderWarRoom(v) {
    const H = P.health;
    const hero = h("div", { class: "hero" });
    hero.innerHTML = `<div class="dial">${dialSvg(H.today, H.plan)}<div class="readout"><div class="big">${f0(H.plan)}<small>/100</small></div>
        <div class="cap">plan executed, <b>${f0(H.today)}</b> today</div></div></div>
      <div class="hero-text"><h1>Health ${f0(H.today)} today. ${f0(H.plan)} once the plan is executed.</h1>
        <p>One data model connects sourcing, S&amp;OP, quality, procurement, inventory and logistics for ${esc(P.meta.company)}
        (${f0(P.meta.counts.skus)} SKUs, ${f0(P.meta.counts.suppliers)} suppliers, ₹${f0(P.meta.counts.spend_cr)} Cr spend). Every score below is
        recomputed from the same run, and every what-if cascades across all six domains.</p>
        <div class="legend-inline"><span><i style="background:#64748B"></i>Today (${band(H.today)})</span><span><i style="background:#00A888"></i>Plan executed (${band(H.plan)})</span>
        <span>Weights: ${ORDER.map((m) => `${P.meta.module_labels[m]} ${Math.round(H.weights[m] * 100)}%`).join(", ")}</span></div></div>`;
    v.appendChild(hero);
    animateDial(hero);

    const tiles = h("div", { class: "tiles" });
    ORDER.forEach((m) => {
      const k = P.headline[m];
      const t = h("button", { class: "tile", "aria-label": `Open ${P.meta.module_labels[m]}` });
      t.style.setProperty("--accent", P.meta.module_colors[m]);
      t.innerHTML = `<div class="m"><span>${esc(P.meta.module_labels[m])}</span><em>${f0(H.domain_today[m])} → ${f0(H.domain_plan[m])}</em></div>
        <div class="l">${esc(k.label)}</div><div class="v">${fmtKpi(k, k.value)}</div><div class="c">${fmtDelta(k) || pill(k.status)}</div>
        <div class="bar2" title="Domain score today vs plan"><span class="p" style="width:${H.domain_plan[m]}%"></span><span class="t" style="width:${H.domain_today[m]}%"></span></div>`;
      t.addEventListener("click", () => { location.hash = m; });
      tiles.appendChild(t);
    });
    v.appendChild(tiles);

    const g = h("div", { class: "grid" });
    const top = P.alerts.filter((a) => a.top5);
    const al = h("div");
    al.innerHTML = `<ol class="alerts">${top.map((a) => `<li class="alert"><div class="rank">${a.rank}</div><div><div class="t">${esc(a.title)}</div>
      <div class="meta">${sevPill(a.severity)}<span>${esc(a.module_label)}</span><span>${esc(a.owner)}</span></div>
      <div class="act">${esc(a.action)}</div></div><div class="impact">${cr(a.impact_inr / 1e7)}<small>per year</small></div></li>`).join("")}</ol>
      <details class="watch"><summary>Watchlist: ${P.tables.alerts_watch.length} more alerts</summary>${""}</details>`;
    al.querySelector("details").appendChild(table([{ h: "Alert", k: "title" }, { h: "Domain", k: "module_label" }, { h: "Severity", f: (r) => sevPill(r.severity) },
      { h: "Impact / yr", n: true, f: (r) => cr(r.impact_inr / 1e7) }], P.tables.alerts_watch));
    g.appendChild(panel("w5", "Top 5 business-impact alerts", "Best alert of each core type, ranked by expected annual impact (basis shown on hover in the Excel workbook).", al));
    const sk = figPanel("w7", "Cross-module flows", "Width = rupees carried across each interface in this run. Hover a link for the interface and what it changed.", "sankey", 380);
    const tog = h("div", { class: "seg" });
    tog.innerHTML = `<button aria-pressed="true">Flow map</button><button aria-pressed="false">Table</button>`;
    sk.querySelector(".controls").appendChild(tog);
    const ft = table([{ h: "From", f: (r) => esc(P.meta.module_labels[r.source]) }, { h: "To", f: (r) => esc(P.meta.module_labels[r.target]) },
      { h: "Interface", k: "interface" }, { h: "₹ Cr", n: true, f: (r) => (r.value_inr / 1e7).toFixed(2) }, { h: "What it did", k: "detail" }], P.flows);
    ft.hidden = true;
    sk.appendChild(ft);
    tog.querySelectorAll("button").forEach((b, i) => b.addEventListener("click", () => {
      tog.querySelectorAll("button").forEach((x, j) => x.setAttribute("aria-pressed", String(i === j)));
      sk.querySelector(".plot").hidden = i === 1; ft.hidden = i === 0;
      if (i === 0) Plotly.Plots.resize(sk.querySelector(".plot"));
    }));
    g.appendChild(sk);
    g.appendChild(figPanel("w7", "Domain health: today vs plan executed", "Each domain score is a weighted attainment of its KPIs (0 = poor anchor, 100 = target anchor).", "domain_dumbbell", 300));
    const pr = h("div");
    pr.innerHTML = `<p class="sub">Open a preset in the Scenario Lab. The cascade runs in your browser with the same engine the Python pipeline uses.</p>
      <div class="presets">${P.scenario.presets.map((p, i) => `<button data-i="${i}">${esc(p.name)}</button>`).join("")}</div>
      ${""}`;
    pr.appendChild(table([{ h: "Scenario", k: "scenario" }, { h: "Health", n: true, f: (r) => f1(r.health) }, { h: "Fill, plan held", n: true, f: (r) => pct(r.fill_rate) },
      { h: "WC to protect", n: true, f: (r) => cr(r.wc_to_protect_inr / 1e7) }], P.tables.presets));
    pr.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { state.preset = Number(b.dataset.i); location.hash = "scenario"; }));
    g.appendChild(panel("w5", "What-if presets", "", pr));
    v.appendChild(g);
    v.querySelectorAll(".plot[data-fig]").forEach((el) => plot(el, el.dataset.fig));
  }

  // ------------------------------------------------------------------ module views
  const VIEWS = {
    sourcing: [
      ["w7", "Kraljic matrix with the live supplier-risk feed", "Bubble size = 12-month spend. Arrows show categories whose quadrant changed once Output 4's failure probabilities were added to the risk axis.", "kraljic", 460],
      ["w5", "Where the addressable savings come from", "Four independently priced levers, ₹ Cr per year.", "savings_waterfall", 340],
      ["w5", "Contract renewal pipeline", "Savings opportunity by expiry quarter, at a 60% capture rate. Red = already expired.", "contract_pipeline", 320],
      ["w7", "Negotiation leverage, top 30 suppliers", "Above the upper band the buyer holds leverage; below the lower band the supplier does. Grades come from Output 4 scorecards.", "leverage", 380],
      ["w12", "Spend cube: category to supplier", "Click a category to drill into its suppliers; click the centre to go back.", "spend_treemap", 420],
    ],
    planning: [
      ["w12", "Forecast vs actual by product family", "Backtest on the last 12 weeks (incl. Diwali), then the 12-week ensemble forecast with 80% and 95% intervals.", "forecast", 360],
      ["w6", "Accuracy by model, test window", "Weighted MAPE; the ensemble weights members by inverse validation error per SKU.", "model_accuracy", 320],
      ["w6", "Consensus plan bridge", "Statistical forecast, commercial overrides and supplier capacity caps, valued at cost for 12 weeks.", "consensus_waterfall", 340],
      ["w7", "Customer OTIF control chart", "Individuals chart with a 2-sigma lower limit; months below it are flagged for root cause.", "otif", 320],
    ],
    process: [
      ["w8", "SPC X-bar chart, last 60 days", "Limits from the 2024 baseline. Diamonds mark Western Electric rule violations (1: beyond 3-sigma, 2: nine one side, 3: six trending, 4: two of three beyond 2-sigma).", "spc", 340],
      ["w4", "CUSUM, harness crimp (Machine 5)", "Detects the small sustained drift from tool wear that the X-bar chart misses.", "cusum", 300],
      ["w6", "Capability by step", "Cpk over the last 90 days and the projection after centring and removing assignable causes.", "cpk_steps", 430],
      ["w6", "Cpk heatmap: step by shift", "Shift C on Machine 3 (press-fit, seal) stands out.", "cpk_heatmap", 430],
      ["w6", "Defect Pareto", "Share of the cost of poor quality; the vital few (to 80%) highlighted. One axis.", "pareto", 330],
      ["w6", "FMEA risk matrix", "Occurrence comes from each step's measured Ppk. Red = RPN above 100.", "fmea", 340],
      ["w12", "Value stream: current vs future state", "Lead time per unit split into value-added work, non-value-added work and queue time (Little's law).", "vsm", 250],
    ],
    procurement: [
      ["w6", "Why is this supplier at risk? (SHAP)", "Exact TreeSHAP contributions from the XGBoost failure model. Red bars push risk up.", "shap", 420],
      ["w6", "Failure risk vs scorecard", "Bubble = spend. The model catches financial distress before operational grades fall.", "risk_scatter", 360],
      ["w7", "Hidden cost above purchase price", "TCO components for the 15 suppliers furthest above price: freight (Output 6), quality (Output 3), risk premium (risk model).", "tco_stack", 460],
      ["w5", "PO policy compliance by buyer", "Value-weighted, severity-weighted share of 12-month spend without a breach.", "compliance_buyers", 440],
      ["w12", "EUDR / HREDD traceability network", "Buyer to Tier 1 to Tier 2 to origin plot for rubber, palm derivatives, wood and leather. Crosses mark chains with a gap.", "eudr_network", 480],
    ],
    inventory: [
      ["w6", "Monte Carlo cost-service frontier", "Four policies, every SKU, 52 weeks per simulated year. Bars show P10 to P90.", "mc_frontier", 380],
      ["w6", "Fill rate per simulated year", "Distribution of revenue-weighted fill across simulated years.", "mc_hist", 300],
      ["w5", "ABC-XYZ segmentation", "Revenue class by demand variability; cell text = SKUs and 52-week revenue.", "abc_xyz", 300],
      ["w7", "DIO by family: today vs optimized", "Optimized = safety stock + half an order + forward presentation stock.", "dio_family", 360],
    ],
    logistics: [
      ["w12", "Mumbai last-mile routes, 15 Dec 2025", "OR-Tools CVRPTW vs the dispatcher's beat plan, re-timed with time-of-day traffic. Route colour = depot; white dots arrive on time, red late. Base map tiles load from CARTO.", "route_map", 560],
      ["w12", "Network design: candidate micro-fulfilment sites", "500 delivery points, today's three sites and the 15 candidates evaluated by the p-median model.", "network_map", 430],
      ["w6", "Fleet sizing curve", "Minimum fleet by demand level from repeated CVRPTW solves.", "fleet_curve", 320],
      ["w6", "Cost per delivery by demand level", "Route density lowers unit cost as volume rises.", "fleet_cost", 320],
      ["w6", "DC dispatch simulation (SimPy)", "Same headcount, rebalanced, meets the 2-hour promise; Diwali peak needs extra staff.", "dc_sim", 330],
      ["w6", "p-median elbow", "Average distance to customer as forward sites are added.", "elbow", 300],
    ],
  };
  const TITLES = { "war-room": "War Room", sourcing: "Strategic sourcing", planning: "S&OP planning", process: "Lean Six Sigma", procurement: "Procurement analytics",
    inventory: "Inventory optimization", logistics: "Logistics & network design", scenario: "Scenario Lab", about: "About this project" };

  function renderModule(v, m) {
    v.appendChild(pageHead(TITLES[m], P.narratives[m]));
    v.appendChild(kpiStrip(m));
    const g = h("div", { class: "grid" });
    VIEWS[m].forEach(([cls, title, sub, fid, ht]) => g.appendChild(figPanel(cls, title, sub, fid, ht)));
    if (m === "sourcing") {
      g.appendChild(panel("w12", "Contracts to act on first", "Ranked by savings opportunity weighted by urgency.", table([
        { h: "Contract", k: "contract_id" }, { h: "Supplier", k: "supplier_name" }, { h: "Category", k: "category_id" }, { h: "Urgency", k: "urgency" },
        { h: "Days to expiry", n: true, f: (r) => f0(r.days_to_expiry) }, { h: "Opportunity", n: true, f: (r) => cr(r.savings_opportunity_inr / 1e7) }, { h: "Action", k: "action" }],
      P.tables.contracts)));
    }
    if (m === "planning") {
      g.appendChild(panel("w5", "Supplier capacity breaches in the plan", "First week each supplier's planned load exceeds capacity.", table([
        { h: "Supplier", k: "supplier_name" }, { h: "First breach (wk)", n: true, f: (r) => r.first_breach_week },
        { h: "Utilisation", n: true, f: (r) => pct(r.utilisation, 0) }, { h: "Short (units)", n: true, f: (r) => f0(r.shortfall_units) }], P.tables.capacity)));
    }
    if (m === "process") {
      g.appendChild(panel("w12", "Root causes ranked by variation explained", "ANOVA eta-squared or Spearman rho-squared; INR impact allocates the monthly cost of poor quality across significant causes.", table([
        { h: "6M", k: "category_6m" }, { h: "Cause", k: "cause" }, { h: "Evidence", k: "evidence" }, { h: "Variance explained", n: true, f: (r) => pct(r.variance_explained) },
        { h: "p-value", n: true, f: (r) => r.p_value < 1e-4 ? "< 0.0001" : r.p_value.toFixed(4) }, { h: "₹ per month", n: true, f: (r) => "₹" + f0(r.est_monthly_impact_inr) }], P.tables.root_causes)));
    }
    if (m === "procurement") {
      g.appendChild(panel("w12", "Highest failure risk (60-180 days)", "Blocked suppliers are skipped by the replenishment engine (Output 5) and lift the category's Kraljic supply risk (Output 1).", table([
        { h: "Supplier", k: "supplier_name" }, { h: "Category", k: "category_id" }, { h: "P(failure)", n: true, f: (r) => pct(r.p_fail) }, { h: "Band", k: "band" },
        { h: "Grade", k: "grade" }, { h: "Blocked", f: (r) => r.blocked ? "Yes" : "No" }, { h: "Top drivers (SHAP)", k: "top_drivers" }], P.tables.risk_top)));
    }
    if (m === "inventory") g.appendChild(wcSimulator());
    if (m === "logistics") g.appendChild(npvCalculator());
    g.appendChild(panel("w12", "All KPIs in this domain", "Status: green = target met, amber = within 10% of target, red otherwise.", kpiTable(m)));
    v.appendChild(g);

    v.querySelectorAll(".plot[data-fig]").forEach((el) => {
      const id = el.dataset.fig;
      if (id === "forecast") {
        const fams = P.selectors.families;
        selectCtl(el.closest(".panel"), "Family", fams.map((f) => ({ value: f, label: f })), (val) => plot(el, "forecast:" + val));
        plot(el, "forecast:" + fams[0]);
      } else if (id === "spc") {
        const st = P.selectors.steps;
        selectCtl(el.closest(".panel"), "Process step", st.map((s) => ({ value: s.step, label: s.label })), (val) => plot(el, "spc:" + val));
        plot(el, "spc:" + st[0].step);
      } else if (id === "shap") {
        const ss = P.selectors.shap_suppliers;
        selectCtl(el.closest(".panel"), "Supplier", ss.map((s) => ({ value: s.id, label: s.label })), (val) => plot(el, "shap:" + val));
        plot(el, "shap:" + ss[0].id);
      } else if (id === "route_map") {
        const seg = h("div", { class: "seg", role: "group", "aria-label": "Route plan" });
        seg.innerHTML = `<button aria-pressed="true">Optimized</button><button aria-pressed="false">Dispatcher baseline</button>`;
        el.closest(".panel").querySelector(".controls").appendChild(seg);
        plot(el, id);
        seg.querySelectorAll("button").forEach((b, i) => b.addEventListener("click", () => {
          seg.querySelectorAll("button").forEach((x, j) => x.setAttribute("aria-pressed", String(i === j)));
          const want = i === 0 ? "Optimized" : "Baseline";
          Plotly.restyle(el, { visible: P.figures.route_map.data.map((t) => t.meta === "Depots" || t.meta === want) });
        }));
      } else plot(el, id);
    });
  }

  // ------------------------------------------------------------------ inventory WC simulator
  function wcSimulator() {
    const body = h("div");
    body.innerHTML = `<div class="out-grid" style="grid-template-columns:repeat(4,minmax(0,1fr))"></div>
      <div class="lever"><div class="row"><label for="wc-sl">Service target for every SKU</label><b id="wc-sl-v"></b></div>
      <input id="wc-sl" type="range" min="85" max="99.5" step="0.5" value="95"><label class="check"><input id="wc-class" type="checkbox" checked> Use class targets (A 99%, B 95%, C 90%)</label></div>
      <div class="lever"><div class="row"><label for="wc-d">Demand change</label><b id="wc-d-v"></b></div><input id="wc-d" type="range" min="-30" max="60" step="5" value="0"></div>`;
    const p = panel("w12", "Working-capital simulator", "Re-plans safety stock and order quantities for the chosen service target and demand level, then prices the working capital it needs. Runs the cascade engine in your browser.", body);
    const upd = () => {
      const useClass = $("#wc-class", body).checked;
      const sl = Number($("#wc-sl", body).value), dem = Number($("#wc-d", body).value);
      $("#wc-sl-v", body).textContent = useClass ? "class-based" : sl.toFixed(1) + "%";
      $("#wc-d-v", body).textContent = (dem > 0 ? "+" : "") + dem + "%";
      const lev = { demand_surge_pct: dem, service_level_pct: useClass ? null : sl };
      const r = SCCScenario.compute(P.scenario.base, lev), b = SCCScenario.compute(P.scenario.base, {});
      const items = [["Fill rate (re-planned)", pct(r.fill_rate_replan, 2), `base ${pct(b.fill_rate_replan, 2)}`],
        ["Average inventory", cr(r.avg_inventory_replan / 1e7), `base ${cr(b.avg_inventory_replan / 1e7)}`],
        ["Working capital needed vs plan", cr(r.wc_to_protect / 1e7), "positive = more cash tied up"],
        ["DIO (re-planned)", f1(r.dio_replan) + " d", `base ${f1(b.dio_replan)} d`]];
      $(".out-grid", body).innerHTML = items.map(([l, v, s]) => `<div class="out"><div class="l">${l}</div><div class="v">${v}</div><div class="b">${s}</div></div>`).join("");
    };
    body.querySelectorAll("input").forEach((i) => i.addEventListener("input", upd));
    upd();
    return p;
  }

  // ------------------------------------------------------------------ NPV calculator
  function npvCalculator() {
    const N = P.npv;
    const body = h("div");
    body.innerHTML = `<div style="display:grid;grid-template-columns:260px minmax(0,1fr);gap:16px" class="npv-wrap">
      <div><div class="lever"><div class="row"><label for="n-w">WACC</label><b id="n-w-v"></b></div><input id="n-w" type="range" min="6" max="18" step="0.5" value="${N.wacc * 100}"></div>
      <div class="lever"><div class="row"><label for="n-g">Annual parcel growth</label><b id="n-g-v"></b></div><input id="n-g" type="range" min="0" max="30" step="1" value="${N.growth * 100}"></div>
      <div class="lever"><div class="row"><label for="n-m">Volume vs today</label><b id="n-m-v"></b></div><input id="n-m" type="range" min="1" max="60" step="1" value="1"></div>
      <p class="sub" id="n-msg"></p></div><div class="plot" id="n-plot" style="min-height:300px"></div></div>`;
    const p = panel("w12", "p-median network NPV calculator", "Five-year NPV of each forward-site design versus today's two sites: variable last-mile savings scale with volume, opex is fixed, capex at year 0. Same formula as the Python model.", body);
    const upd = () => {
      const w = Number($("#n-w", body).value) / 100, g = Number($("#n-g", body).value) / 100, m = Number($("#n-m", body).value);
      $("#n-w-v", body).textContent = pct(w, 1); $("#n-g-v", body).textContent = pct(g, 0); $("#n-m-v", body).textContent = m + "x";
      const ds = N.designs.filter((d) => !d.is_current);
      const vals = ds.map((d) => SCCScenario.npv(d.variable_saving, d.opex_delta, d.capex, w, g, N.years, m) / 1e7);
      const best = vals.reduce((bi, v, i) => v > vals[bi] ? i : bi, 0);
      $("#n-msg", body).innerHTML = vals[best] > 0 ? `<b style="color:#5BD36C">${esc(ds[best].design)}</b> pays back: NPV ${cr(vals[best])} (${esc(ds[best].sites)}).`
        : `No expansion pays back at ${m}x today's volume. Keep the current two forward sites.`;
      plotData($("#n-plot", body), [{ type: "bar", orientation: "h", y: ds.map((d) => `${d.design} (${pct(d.sla, 0)} in 2 h)`), x: vals,
        marker: { color: vals.map((v) => v > 0 ? "#00A888" : "#64748B"), cornerradius: 4 }, text: vals.map((v) => cr(v)), textposition: "outside",
        cliponaxis: false, constraintext: "none",
        textfont: { color: "#E6ECF5" }, customdata: ds.map((d) => d.sites), hovertemplate: "%{y}<br>%{customdata}<br>NPV ₹%{x:.2f} Cr<extra></extra>" }],
      baseLayout(300, { margin: { l: 230, r: 60, t: 10, b: 40 }, showlegend: false, xaxis: Object.assign(baseLayout(1).xaxis, { title: { text: "5-year NPV (₹ Cr)" }, zeroline: true, zerolinecolor: "#8A97AD",
          range: (() => { const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals), pad = 0.28 * Math.max(hi - lo, 1); return [lo - (lo < 0 ? pad : 0), hi + (hi > 0 ? pad : 0.05 * pad)]; })() }) }));
    };
    body.querySelectorAll("input").forEach((i) => i.addEventListener("input", upd));
    const plot = $("#n-plot", body);
    const first = () => (plot.isConnected && plot.offsetWidth > 0 ? upd() : requestAnimationFrame(first)); // draw once laid out
    requestAnimationFrame(first);
    return p;
  }

  // ------------------------------------------------------------------ scenario lab
  const state = { preset: null };
  function renderScenario(v) {
    const S = P.scenario, base = S.base;
    v.appendChild(pageHead("Scenario Lab", "Change a lever and watch it cascade: demand and supplier shocks move lead-time demand, safety stock, fill rate and working capital, reroute replenishment, re-price procurement, resize the fleet, shift the Kraljic map and re-score every domain. <b>Exposure</b> holds today's plan parameters; <b>re-plan</b> prices what it costs to protect service."));
    const lab = h("div", { class: "lab" });
    const sup = base.disruption_choices.map((i) => ({ value: i, label: `${base.suppliers[i].name} (${base.suppliers[i].category_id})` }));
    const lev = h("div", { class: "panel levers" });
    lev.innerHTML = `<h2>Levers</h2><div class="presets" role="group" aria-label="Presets">${S.presets.map((p, i) => `<button data-i="${i}" aria-pressed="false">${esc(p.name)}</button>`).join("")}</div>
      <div class="lever"><div class="row"><label for="l-d">Demand surge</label><b id="l-d-v"></b></div><input id="l-d" type="range" min="${S.config.demand_surge_pct.min}" max="${S.config.demand_surge_pct.max}" step="5" value="0"></div>
      <div class="lever"><div class="row"><label for="l-s">Service-level target</label><b id="l-s-v"></b></div><input id="l-s" type="range" min="85" max="99.5" step="0.5" value="95">
        <label class="check"><input id="l-sc" type="checkbox" checked> Keep class targets (A 99%, B 95%, C 90%)</label></div>
      <div class="lever"><label for="l-sup">Supplier disruption</label><select id="l-sup" style="width:100%;margin-top:6px"><option value="">None</option>${sup.map((s) => `<option value="${s.value}">${esc(s.label)}</option>`).join("")}</select>
        <div class="row" style="margin-top:8px"><label for="l-c">Capacity lost</label><b id="l-c-v"></b></div><input id="l-c" type="range" min="0" max="100" step="5" value="0">
        <div class="row" style="margin-top:6px"><label for="l-t">Extra lead time</label><b id="l-t-v"></b></div><input id="l-t" type="range" min="0" max="30" step="1" value="0">
        <p class="sub">At ${Math.round(base.params.reroute_threshold * 100)}% capacity loss or more, replenishment reroutes to each SKU's backup supplier.</p></div>
      <div class="lever"><div class="row"><label for="l-f">Freight cost shock</label><b id="l-f-v"></b></div><input id="l-f" type="range" min="0" max="50" step="5" value="0"></div>
      <button class="ghost" id="l-reset" style="margin-top:8px">Reset to base plan</button>`;
    const out = h("div");
    out.innerHTML = `<div class="panel" style="margin-bottom:16px"><div class="hdial"><div><div class="sub">Cross-module Health Score</div><div class="num" id="o-h"></div></div><div id="o-hd"></div></div>
      <div class="out-grid" id="o-grid"></div><h2 style="margin:6px 0 8px">How it cascades</h2><ol class="cascade" id="o-chain"></ol></div>
      <div class="grid"><div class="panel w6"><h2>Domain scores</h2><p class="sub">Base plan vs scenario (exposure view).</p><div class="plot" id="o-dom" style="min-height:300px"></div></div>
      <div class="panel w6"><h2>Fill rate by family</h2><p class="sub">Revenue-weighted; plan held vs re-planned.</p><div class="plot" id="o-fam" style="min-height:300px"></div></div></div>`;
    lab.appendChild(lev); lab.appendChild(out); v.appendChild(lab);
    const b0 = SCCScenario.compute(base, {});
    const read = () => ({ demand_surge_pct: Number($("#l-d", lev).value), service_level_pct: $("#l-sc", lev).checked ? null : Number($("#l-s", lev).value),
      disrupt_supplier: $("#l-sup", lev).value === "" ? null : Number($("#l-sup", lev).value), capacity_loss_pct: Number($("#l-c", lev).value),
      lead_time_add_days: Number($("#l-t", lev).value), freight_shock_pct: Number($("#l-f", lev).value) });
    const set = (L) => {
      $("#l-d", lev).value = L.demand_surge_pct || 0; $("#l-sc", lev).checked = L.service_level_pct == null; $("#l-s", lev).value = L.service_level_pct || 95;
      $("#l-sup", lev).value = L.disrupt_supplier == null ? "" : String(L.disrupt_supplier); $("#l-c", lev).value = L.capacity_loss_pct || 0;
      $("#l-t", lev).value = L.lead_time_add_days || 0; $("#l-f", lev).value = L.freight_shock_pct || 0;
    };
    const run = () => {
      const L = read();
      $("#l-d-v", lev).textContent = (L.demand_surge_pct > 0 ? "+" : "") + L.demand_surge_pct + "%";
      $("#l-s-v", lev).textContent = L.service_level_pct == null ? "class-based" : L.service_level_pct.toFixed(1) + "%";
      $("#l-c-v", lev).textContent = L.capacity_loss_pct + "%"; $("#l-t-v", lev).textContent = "+" + L.lead_time_add_days + " days";
      $("#l-f-v", lev).textContent = "+" + L.freight_shock_pct + "%";
      const r = SCCScenario.compute(base, L);
      const dh = r.health - b0.health;
      $("#o-h", out).innerHTML = `${f1(r.health)}<small>/100</small>`;
      $("#o-hd", out).innerHTML = `<span class="delta ${Math.abs(dh) < 0.05 ? "flat" : (dh > 0 ? "up" : "down")}">${dh >= 0 ? "▲" : "▼"} ${f1(Math.abs(dh))} vs base plan (${f1(b0.health)})</span><div class="sub">${band(r.health)}</div>`;
      const cell = (l, val, bv, good) => `<div class="out"><div class="l">${l}</div><div class="v">${val}</div><div class="b">${bv}${good === undefined ? "" : ""}</div></div>`;
      $("#o-grid", out).innerHTML = [
        cell("Fill rate, plan held", pct(r.fill_rate, 2), `base ${pct(b0.fill_rate, 2)}`),
        cell("SKUs below 97% fill", f0(r.stockout_skus), `base ${f0(b0.stockout_skus)}`),
        cell("Working capital to protect service", cr(r.wc_to_protect / 1e7), `re-planned fill ${pct(r.fill_rate_replan, 2)}`),
        cell("DIO, plan held", f1(r.dio) + " d", `base ${f1(b0.dio)} d`),
        cell("Vehicles needed / day", f1(r.vehicles), `base ${f1(b0.vehicles)}`),
        cell("Cost per delivery", "₹" + f0(r.cost_per_delivery), `base ₹${f0(b0.cost_per_delivery)}`),
        cell("Procurement cost change", cr(r.procurement_cost_delta / 1e7) + "/yr", `${r.rerouted_skus} SKUs rerouted`),
        cell("Logistics cost / yr", cr(r.logistics_annual / 1e7), `base ${cr(b0.logistics_annual / 1e7)}`)].join("");
      const moved = r.kraljic.filter((k) => k.quadrant !== k.quadrant_base);
      const steps = [];
      if (L.demand_surge_pct) steps.push(`<b>Demand ${L.demand_surge_pct > 0 ? "+" : ""}${L.demand_surge_pct}%</b> <span>scales weekly demand and forecast error for all ${P.meta.counts.skus} SKUs (Output 2 interface).</span>`);
      if (L.disrupt_supplier != null && (L.capacity_loss_pct || L.lead_time_add_days)) {
        const s = base.suppliers[L.disrupt_supplier];
        steps.push(r.rerouted_skus ? `<b>${esc(s.name)} loses ${L.capacity_loss_pct}% capacity</b> <span>so ${r.rerouted_skus} SKUs reroute to backup suppliers with their own lanes and TCO (Outputs 4 and 6).</span>`
          : `<b>${esc(s.name)} loses ${L.capacity_loss_pct}% capacity, +${L.lead_time_add_days} days</b> <span>hits ${r.affected_skus} SKUs: longer, more variable lead time and constrained supply (Outputs 4 and 6).</span>`);
      }
      if (L.service_level_pct != null) steps.push(`<b>Service target ${L.service_level_pct}% on every SKU</b> <span>changes the safety-stock Z factor (Output 5 policy).</span>`);
      steps.push(`<b>Fill rate ${pct(b0.fill_rate, 2)} → ${pct(r.fill_rate, 2)}</b> <span>with today's reorder points held; ${f0(r.stockout_skus)} SKUs drop below 97%.</span>`);
      steps.push(`<b>Re-planning costs ${cr(r.wc_to_protect / 1e7)}</b> <span>of working capital and restores fill to ${pct(r.fill_rate_replan, 2)}.</span>`);
      if (L.freight_shock_pct || L.demand_surge_pct) steps.push(`<b>Fleet ${f1(b0.vehicles)} → ${f1(r.vehicles)} vehicles, ₹${f0(b0.cost_per_delivery)} → ₹${f0(r.cost_per_delivery)} per delivery</b> <span>from the CVRPTW fleet curve (Output 6).</span>`);
      if (Math.abs(r.procurement_cost_delta) > 1) steps.push(`<b>Procurement ${r.procurement_cost_delta >= 0 ? "+" : ""}${cr(r.procurement_cost_delta / 1e7)} per year</b> <span>from rerouted TCO and inbound freight (Output 4).</span>`);
      if (moved.length) steps.push(`<b>${moved.map((k) => `${esc(k.category)}: ${k.quadrant_base} → ${k.quadrant}`).join("; ")}</b> <span>on the Kraljic map (Output 1).</span>`);
      steps.push(`<b>Health ${f1(b0.health)} → ${f1(r.health)}</b> <span>after every domain is re-scored.</span>`);
      $("#o-chain", out).innerHTML = steps.map((s) => `<li><div>${s}</div></li>`).join("");
      const mods = ORDER.slice().reverse();
      plotData($("#o-dom", out), [
        { type: "bar", orientation: "h", name: "Base plan", y: mods.map((m) => P.meta.module_labels[m]), x: mods.map((m) => b0.scores[m]), marker: { color: "#64748B", cornerradius: 4 }, hovertemplate: "%{y}<br>Base %{x:.1f}<extra></extra>" },
        { type: "bar", orientation: "h", name: "Scenario", y: mods.map((m) => P.meta.module_labels[m]), x: mods.map((m) => r.scores[m]), marker: { color: "#00A888", cornerradius: 4 }, hovertemplate: "%{y}<br>Scenario %{x:.1f}<extra></extra>" }],
      baseLayout(300, { barmode: "group", bargap: 0.25, margin: { l: 130, r: 16, t: 30, b: 36 }, xaxis: Object.assign(baseLayout(1).xaxis, { range: [0, 100] }) }));
      const fams = Object.keys(r.family_fill);
      plotData($("#o-fam", out), [
        { type: "bar", name: "Plan held", x: fams, y: fams.map((f) => r.family_fill[f] * 100), marker: { color: "#D28E05", cornerradius: 4 }, hovertemplate: "%{x}<br>Plan held %{y:.2f}%<extra></extra>" },
        { type: "bar", name: "Re-planned", x: fams, y: fams.map((f) => r.family_fill_replan[f] * 100), marker: { color: "#00A888", cornerradius: 4 }, hovertemplate: "%{x}<br>Re-planned %{y:.2f}%<extra></extra>" }],
      baseLayout(300, { barmode: "group", bargap: 0.3, margin: { l: 50, r: 16, t: 30, b: 70 }, yaxis: Object.assign(baseLayout(1).yaxis, { ticksuffix: "%", range: [Math.max(0, Math.min(...fams.map((f) => r.family_fill[f] * 100)) - 3), 100.5] }) }));
    };
    lev.querySelectorAll("input,select").forEach((i) => i.addEventListener("input", () => { lev.querySelectorAll(".presets button").forEach((x) => x.setAttribute("aria-pressed", "false")); run(); }));
    lev.querySelectorAll(".presets button").forEach((b) => b.addEventListener("click", () => {
      lev.querySelectorAll(".presets button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      set(S.presets[Number(b.dataset.i)].levers); run();
    }));
    $("#l-reset", lev).addEventListener("click", () => { set({}); run(); });
    v._applyPreset = (i) => { const b = lev.querySelector(`.presets button[data-i="${i}"]`); if (b) b.click(); };
    run();
  }

  // ------------------------------------------------------------------ about
  function renderAbout(v) {
    const a = P.meta.author;
    v.appendChild(pageHead("About this project", `${esc(P.meta.description)} All data is synthetic: generated under seed ${P.meta.seed}, analysed for real.`));
    const d = h("div", { class: "panel w12 prose" });
    d.innerHTML = `<h3>What makes it one system</h3><ul>
      <li>S&amp;OP ensemble forecast mean and error sigma set every SKU's safety stock and reorder point.</li>
      <li>Supplier failure probability and scorecard grades move the Kraljic supply-risk axis and block or reroute auto-POs.</li>
      <li>Reorder-point breaches raise auto-POs that the procurement policy engine audits like any buyer's PO.</li>
      <li>Supplier incoming Cpk prices the quality-failure component of total cost of ownership.</li>
      <li>Inbound lane transit variability feeds safety stock; lane freight and carbon feed TCO; the fleet curve prices last-mile cost.</li></ul>
      <h3>Deliverables</h3><ul><li>Live-formula Excel workbook: <code>outputs/Supply_Chain_Command_Center.xlsx</code> (six tabs, zero formula errors, reconciled to the KPI registry).</li>
      <li>Tableau: <code>bi/tableau/</code> (.hyper extract, .twb and packaged .twbx). Power BI: <code>bi/powerbi/</code> (.pbip project, TMDL model, DAX library, themes).</li>
      <li>This site (static, GitHub Pages) and the Dash app (<code>python run_demo.py --modules all --export-reports --open-dashboard</code>, localhost:8050) render the same figure payload.</li></ul>
      <h3>Run</h3><p>Generated ${esc(P.meta.generated)} with plotly ${esc(P.meta.plotly_js)}; ${f0(P.meta.counts.kpis)} KPIs in the registry; ${f0(P.meta.counts.pos)} purchase orders; ${f0(P.meta.counts.process_subgroups)} SPC subgroups.</p>
      <h3>Author</h3><p>${esc(a.name)}: <a href="${esc(a.portfolio)}">portfolio</a>, <a href="${esc(a.github)}">GitHub</a>, <a href="${esc(a.linkedin)}">LinkedIn</a>, <a href="${esc(a.repo)}">source code</a>.</p>`;
    const g = h("div", { class: "grid" }); g.appendChild(d); v.appendChild(g);
  }

  // ------------------------------------------------------------------ router
  const RENDER = { "war-room": renderWarRoom, scenario: renderScenario, about: renderAbout };
  function show(name) {
    if (!TITLES[name]) name = "war-room";
    document.querySelectorAll(".view").forEach((s) => { s.hidden = s.id !== "view-" + name; });
    document.querySelectorAll("#nav button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === name)));
    $("#top-view").textContent = TITLES[name];
    const v = $("#view-" + name);
    if (!rendered.has(name)) {
      rendered.add(name);
      (RENDER[name] || ((el) => renderModule(el, name)))(v);
    } else requestAnimationFrame(() => resizeIn(v));
    if (name === "scenario" && state.preset !== null && v._applyPreset) { v._applyPreset(state.preset); state.preset = null; }
    document.title = `${TITLES[name]} | Supply Chain Command Center`;
  }
  function buildNav() {
    const nav = $("#nav");
    const items = [["war-room", "War Room", "#E6ECF5", P.health.plan], null, ...ORDER.map((m) => [m, P.meta.module_labels[m], P.meta.module_colors[m], P.health.domain_plan[m]]), null,
      ["scenario", "Scenario Lab", "#D28E05", null], ["about", "About", "#5D6A82", null]];
    items.forEach((it) => {
      if (!it) { nav.appendChild(h("div", { class: "group-gap", "aria-hidden": "true" })); return; }
      const [id, label, color, score] = it;
      const b = h("button", { role: "tab", "data-view": id, "aria-selected": "false" });
      b.innerHTML = `<span class="dot" style="background:${color}"></span><span>${esc(label)}</span><span class="score">${score == null ? "" : f0(score)}</span>`;
      b.addEventListener("click", () => { location.hash = id; });
      nav.appendChild(b);
    });
  }

  fetch("data/payload.json").then((r) => { if (!r.ok) throw new Error("payload " + r.status); return r.json(); }).then((data) => {
    P = data;
    $("#loading").remove();
    $("#brand-company").textContent = P.meta.company;
    $("#top-company").textContent = P.meta.company;
    $("#rail-asof").textContent = `As of ${P.meta.as_of}`;
    $("#top-health").innerHTML = `Health ${f0(P.health.today)} <i>today</i> | ${f0(P.health.plan)} <i>plan</i>`;
    $("#foot-gen").textContent = `Payload generated ${P.meta.generated}`;
    buildNav();
    window.addEventListener("hashchange", () => show(location.hash.slice(1)));
    show(location.hash.slice(1) || "war-room");
    let t; window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(() => document.querySelectorAll(".view:not([hidden])").forEach(resizeIn), 150); });
    window.SCC_READY = true;
  }).catch((e) => { $("#loading").textContent = "Could not load data/payload.json: " + e.message + ". Serve this folder over HTTP (python -m http.server -d docs)."; });
})();
