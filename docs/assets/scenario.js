/* Supply Chain Command Center - what-if cascade engine (browser + Node).
 * Line-for-line port of src/command_center/scenario.py `compute` and src/logistics/network.py `npv`.
 * tests/test_scenario_parity.py runs both implementations on the same inputs and requires agreement to 1e-9.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.SCCScenario = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // Abramowitz & Stegun 7.1.26 - mirrors src/shared/stats.py erf
  function erf(x) {
    const sign = Math.sign(x), a = Math.abs(x);
    const t = 1.0 / (1.0 + 0.3275911 * a);
    const y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-a * a);
    return sign * y;
  }
  const SQRT2 = Math.sqrt(2.0), INV_SQRT_2PI = 1.0 / Math.sqrt(2.0 * Math.PI);
  const normCdf = (z) => 0.5 * (1.0 + erf(z / SQRT2));
  const normPdf = (z) => INV_SQRT_2PI * Math.exp(-0.5 * z * z);
  const normalLoss = (z) => normPdf(z) - z * (1.0 - normCdf(z));

  // Acklam inverse normal - mirrors stats.norm_ppf
  function normPpf(p) {
    p = Math.min(Math.max(p, 1e-12), 1 - 1e-12);
    const a = [-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00];
    const b = [-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01];
    const c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00];
    const d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00];
    const plow = 0.02425, phigh = 1 - 0.02425;
    let q, r;
    if (p < plow) {
      q = Math.sqrt(-2 * Math.log(p));
      return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
    }
    if (p > phigh) {
      q = Math.sqrt(-2 * Math.log(1 - p));
      return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
    }
    q = p - 0.5; r = q * q;
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
  }

  function clampScore(value, poor, target) {
    if (target === poor) return 100.0;
    const s = (value - poor) / (target - poor) * 100.0;
    return Math.min(100.0, Math.max(0.0, s));
  }

  function interp(x, xs, ys) {
    if (x <= xs[0]) return ys[0] + (ys[1] - ys[0]) * (x - xs[0]) / (xs[1] - xs[0]);
    for (let i = 1; i < xs.length; i++) {
      if (x <= xs[i]) return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - xs[i - 1]) / (xs[i] - xs[i - 1]);
    }
    const n = xs.length;
    return ys[n - 2] + (ys[n - 1] - ys[n - 2]) * (x - xs[n - 2]) / (xs[n - 1] - xs[n - 2]);
  }

  function quadrant(risk, impact) {
    if (risk >= 50 && impact >= 50) return "Strategic";
    if (impact >= 50) return "Leverage";
    return risk >= 50 ? "Bottleneck" : "Non-critical";
  }

  function eoqQ(mu, cost, moq, cas, P) {
    const eoq = Math.sqrt(2 * 52 * mu * P.ordering_cost / Math.max(P.holding_rate * cost, 1e-9));
    const q = Math.max(eoq, moq);
    return Math.max(Math.ceil(q / cas) * cas, cas);
  }

  function num(v, dflt) { return (v === undefined || v === null || v === "") ? dflt : Number(v); }

  function compute(base, levers) {
    levers = levers || {};
    const sk = base.skus, P = base.params, L = base.logistics, PR = base.procurement, PL = base.planning;
    const IA = P.anchors, LA = L.anchors;
    const surge = num(levers.demand_surge_pct, 0) / 100;
    const shock = num(levers.freight_shock_pct, 0) / 100;
    const sl = levers.service_level_pct;
    const hasSl = !(sl === undefined || sl === null || sl === "");
    const d = (levers.disrupt_supplier === undefined || levers.disrupt_supplier === null || levers.disrupt_supplier === "") ? -1 : Number(levers.disrupt_supplier);
    const loss = num(levers.capacity_loss_pct, 0) / 100;
    const ltAdd = num(levers.lead_time_add_days, 0) / 7;
    const n = sk.mu.length;
    const zSl = hasSl ? normPpf(Number(sl) / 100) : null;
    const reroute = loss >= P.reroute_threshold;
    const headroom = d >= 0 ? base.suppliers[d].headroom : 0;

    let anyHit = false;
    for (let i = 0; i < n; i++) if (d >= 0 && sk.sup[i] === d && (loss > 0 || ltAdd > 0)) { anyHit = true; break; }

    let invR = 0, invF = 0, invBase = 0, revSum = 0, fillNum = 0, fillRNum = 0, ssR = 0, cogs = 0, stockout = 0, rerouteCost = 0;
    let rerCount = 0, hitCount = 0;
    const fam = {};
    for (let i = 0; i < n; i++) {
      const mu0 = sk.mu[i], cost = sk.cost[i];
      const mu = mu0 * (1 + surge), sd = sk.sigma[i] * (1 + surge);
      const zPol = hasSl ? zSl : sk.z[i];
      let lt = sk.lt[i], ltsd = sk.lt_sd[i], tcov = sk.tco[i], capf = 1.0, rer = false;
      const hit = (sk.sup[i] === d) && (d >= 0) && (loss > 0 || ltAdd > 0);
      if (d >= 0 && anyHit && hit) {
        if (reroute) { lt = sk.lt_b[i]; ltsd = sk.lt_sd_b[i]; tcov = sk.tco_b[i]; rer = true; }
        else { lt = lt + ltAdd; ltsd = ltsd + 0.5 * ltAdd; capf = Math.min(1.0, (1 - loss) * (1 + headroom)); }
      }
      if (hit) hitCount += 1;
      if (rer) rerCount += 1;
      const sig = Math.sqrt(lt * sd * sd + mu * mu * ltsd * ltsd);
      // re-plan
      const qR = eoqQ(mu, cost, sk.moq[i], sk.case[i], P);
      const ssRi = zPol * sig;
      const fillR = Math.min(1, Math.max(0, 1 - sig * normalLoss(zPol) / Math.max(qR, 1e-9))) * capf;
      invR += (ssRi + qR / 2 + sk.fwd[i] * mu) * cost;
      ssR += ssRi * cost;
      // exposure: plan held
      const sigB = Math.sqrt(sk.lt[i] * sk.sigma[i] * sk.sigma[i] + mu0 * mu0 * sk.lt_sd[i] * sk.lt_sd[i]);
      const qB = eoqQ(mu0, cost, sk.moq[i], sk.case[i], P);
      const ropF = mu0 * sk.lt[i] + zPol * sigB;
      const zEff = (ropF - mu * lt) / Math.max(sig, 1e-9);
      const fillI = Math.min(1, Math.max(0, 1 - sig * normalLoss(zEff) / Math.max(qB, 1e-9))) * capf;
      invF += (Math.max(ropF - mu * lt, 0) + qB / 2 + sk.fwd[i] * mu0) * cost;
      invBase += (sk.z[i] * sigB + qB / 2 + sk.fwd[i] * mu0) * cost;
      const rev = mu * sk.price[i];
      revSum += rev; fillNum += fillI * rev; fillRNum += fillR * rev;
      cogs += mu * cost;
      if (fillI < P.stockout_fill) stockout += 1;
      if (rer) rerouteCost += 52 * mu * cost * (tcov - sk.tco[i]) / Math.max(sk.tco[i], 1e-9);
      const f = sk.family[i];
      if (!fam[f]) fam[f] = [0, 0, 0];
      fam[f][0] += fillI * rev; fam[f][1] += fillR * rev; fam[f][2] += rev;
    }
    const fill = fillNum / revSum;
    const cogsDay = cogs / 7;
    const dio = invF / cogsDay;
    const procDelta = rerouteCost + PR.spend_total * (1 + surge) * PR.freight_share * shock;
    const m = 1 + surge;
    const vehicles = interp(m, L.multiplier, L.vehicles);
    const cpd = interp(m, L.multiplier, L.cpd) * (1 + shock * L.km_share);
    const onTime = L.on_time * (vehicles > 0 ? Math.min(1.0, L.fleet_size / vehicles) : 1.0);
    const logAnnual = cpd * L.orders_day * m * L.days_year;
    const catD = d >= 0 ? base.suppliers[d].category_id : null;
    const kr = base.kraljic.map((c) => {
      const riskAfter = c.category_id === catD ? Math.min(100.0, c.risk + 25 * loss) : c.risk;
      return { category_id: c.category_id, category: c.category, risk: riskAfter, impact: c.impact, quadrant: quadrant(riskAfter, c.impact), quadrant_base: c.quadrant };
    });
    const sInv = 0.5 * clampScore(fill, IA.fill[0], IA.fill[1]) + 0.3 * clampScore(-dio, -IA.dio[0], -IA.dio[1])
      + 0.2 * clampScore(-P.excess_value / P.inventory_now, -IA.excess[0], -IA.excess[1]);
    const sLog = 0.35 * clampScore(1 - cpd / L.cpd_base, LA.cost_saving[0], LA.cost_saving[1])
      + 0.35 * clampScore(onTime, LA.on_time[0], LA.on_time[1]) + 0.15 * L.util_part + 0.15 * L.dc_part;
    const exposed = PR.hr_spend + ((d >= 0 && loss > 0 && !reroute) ? base.suppliers[d].spend * Math.min(1.0, 2 * loss) : 0.0);
    const sPro = 0.35 * PR.comp_part + 0.25 * PR.sb_part + 0.25 * clampScore(-exposed / PR.spend_total, -0.10, 0.0) + 0.15 * PR.eudr_part;
    const extra = (d >= 0 && loss > 0 && !reroute) ? 1 : 0;
    const sPln = 0.5 * PL.fc_part + 0.35 * PL.otif_part + 0.15 * clampScore(-(PL.cap_alerts + extra), -10, 0);
    const scores = { sourcing: base.fixed_scores.sourcing, planning: sPln, process: base.fixed_scores.process, procurement: sPro, inventory: sInv, logistics: sLog };
    let hs = 0, ws = 0;
    for (const k of Object.keys(base.weights)) { hs += scores[k] * base.weights[k]; ws += base.weights[k]; }
    const famFill = {}, famFillR = {};
    for (const f of Object.keys(fam).sort()) { famFill[f] = fam[f][0] / fam[f][2]; famFillR[f] = fam[f][1] / fam[f][2]; }
    return {
      fill_rate: fill, fill_rate_replan: fillRNum / revSum, ss_value_replan: ssR, avg_inventory: invF, avg_inventory_replan: invR,
      wc_to_protect: invR - invBase, dio: dio, dio_replan: invR / cogsDay, stockout_skus: stockout, rerouted_skus: rerCount,
      affected_skus: hitCount, procurement_cost_delta: procDelta, vehicles: vehicles, cost_per_delivery: cpd, on_time: onTime,
      logistics_annual: logAnnual, kraljic: kr, scores: scores, health: hs / ws, family_fill: famFill, family_fill_replan: famFillR,
    };
  }

  // 5-year NPV of a network design - mirrors src/logistics/network.py npv()
  function npv(variableSaving, opexDelta, capex, wacc, growth, years, volumeMultiple) {
    let v = -capex;
    for (let t = 1; t <= years; t++) v += (volumeMultiple * variableSaving * Math.pow(1 + growth, t - 1) - opexDelta) / Math.pow(1 + wacc, t);
    return v;
  }

  return { compute, npv, normPpf, normalLoss, erf, clampScore };
});
