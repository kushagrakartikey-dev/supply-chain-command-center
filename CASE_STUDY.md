# Case study: one command center for six supply chain problems

**Company:** Bharat Auto Components Ltd (fictitious). It is a Tier-1 auto-parts maker in the Mumbai region with 500 aftermarket SKUs in 10 product families, 116 suppliers in 11 countries, ₹432 Cr of annual spend, a 12-step machining and assembly line, and last-mile delivery from three Mumbai sites.

**Analysis date:** 29 December 2025. All data is synthetic (seed 42). Every number in this document is read from the pipeline's KPI registry.

---

## 1. The situation

The company had a separate fix in progress for each of its six functions, and each one looked sensible on its own:

- **Planning** wanted a better forecast.
- **Inventory** wanted lower stock.
- **Procurement** wanted fewer maverick POs.
- **Quality** wanted to fix the line.
- **Logistics** wanted a cheaper last mile.
- **Sourcing** wanted savings from renegotiation.

Run in isolation, these fixes work against each other:

- An inventory policy built on a planner's moving average sets safety stock on the wrong σ.
- A replenishment engine that ignores supplier risk keeps ordering from a supplier procurement is about to block.
- An award decision made on price alone keeps business with a supplier whose poor Cpk costs more in rework than the discount saves.
- Safety stock calculated with a fixed lead time misses the transit variability that logistics measures every day.

The brief for the Command Center was to put all six models on one data model, make each hand-off between them explicit, and give leadership one place to see the system: one health score, the five issues worth money this quarter, and a way to stress-test the plan before Diwali.

## 2. The approach

```
Master data ─▶ S&OP ──── forecast μ, σ ─────────────────▶ Inventory ── auto-POs ──▶ Procurement audit
          ├──▶ Lean Six Sigma ── incoming Cpk ─▶ Procurement ── risk, blocks, TCO ─▶ │
          ├──▶ Logistics ─── lane lead-time σ ───────────────────────────────────────▶ │
          │            └──── freight ₹/lane ─▶ Procurement ── failure probability ─▶ Sourcing
          └──▶ Procurement
```

Each module publishes its results to a contract bus. Downstream modules read those contracts and never reach into another module's internals.

A registry of 107 KPIs is the single source of truth for every deliverable:

- the Excel workbook (live formulas)
- the Tableau and Power BI models (star schema)
- the GitHub Pages dashboard
- the Dash app

Each module is scored twice: **today**, meaning the company's current practice (which is part of the data), and **plan executed**, meaning the module's recommendation in place. The weighted Health Score moves from **45 to 79**.

## 3. What each module found

### Strategic sourcing: ₹39.7 Cr addressable (9.2% of spend)

| Lever | ₹ Cr / year |
|---|---:|
| L1: Renegotiate to price benchmark (60% capture) | 14.0 |
| L2: Bring maverick spend onto contract (70% capture) | 5.5 |
| L3: Consolidate the tail | 5.1 |
| L4: Re-allocate share to the lowest-TCO supplier (award LP) | 15.1 |

The live risk feed moves 5 of 16 categories into a different Kraljic quadrant, and 7 categories end up Strategic. 45 contracts have expired or expire within 90 days. That is the #1 alert, at ₹5.5 Cr of capture-adjusted savings at stake.

### S&OP: forecast error cut by two-thirds at the level S&OP decides on

The ensemble (damped Holt, global XGBoost, Croston SBA and seasonal naive) reaches **4.0% WMAPE at family-month level**, against 11.7% for the planner's moving average, on a 12-week holdout that includes Diwali. At SKU-week level the gain is smaller (20.5% vs 25.0%) but still real, and bias falls from 6.4% to 1.3%.

18 sales overrides were above ±20%, and the plan breaches supplier capacity 4 times in the next 12 weeks. Both go to the consensus meeting with owners.

### Lean Six Sigma: the line runs at Cpk 0.91

All 12 steps are below Cpk 1.33. There were 16 points beyond 3σ in the last 30 days across 9 steps; this is alert #4, at ₹3.4 Cr a year of cost of poor quality. Variance decomposition finds the two causes, in this order:

1. tool wear on Machine 5, a drift that only the CUSUM catches early
2. a set-up problem on Machine 3, Shift C

Removing both and applying the future-state value stream lifts projected Cpk to **1.38** and process cycle efficiency from 16% to 34%.

### Procurement: compliance 72 out of 100, ₹7.8 Cr of priced leakage

The six policy rules price ₹7.8 Cr of leakage over 12 months, and 12.5% of spend is off contract.

- **TCO.** TCO runs **9.3% above purchase price** on a spend-weighted basis. For 9 suppliers, the cheapest on price is not the cheapest on TCO, because quality cost (from the line's incoming Cpk) or freight and duty (from the logistics lanes) cancel out the discount.
- **Risk model.** The failure-risk model scores AUC 0.91 out-of-time. It flagged 5 of the 7 test-period failures with a median of 75 days' warning. It also ranks **5 of the 6 hidden deteriorating suppliers in its top 10** without ever seeing them labelled.
- **Top risk.** Nilgiri Castings is alert #3, with a 58% failure probability.
- **EUDR / HREDD.** Only 56% of traceable volume is fully compliant, with 35 chain gaps (alert #2).

### Inventory: better service and half the inventory days

Replacing the flat "order up to 8 weeks" practice with a forecast-driven (s, Q) policy lifts expected fill rate from **93.9% to 99.8%**, while DIO falls from **55 to 28 days**. That releases **₹15.0 Cr of working capital**, and safety stock alone falls by 72%. The Monte Carlo frontier shows the optimized policy dominates today's practice on both cost and service.

### Logistics: ₹169 → ₹110 per delivery

The OR-Tools CVRPTW plan uses 10 vehicles where the dispatcher's beat plan uses 13. It drives 27% fewer kilometres, lifts load utilisation from 39% to 70%, and keeps 99% of deliveries inside their time window after re-timing with real traffic bands.

Rebalancing DC staff cuts P95 dispatch time from 241 to 82 minutes. At a Diwali peak with today's staff, P95 would be 11 hours. No micro-fulfilment expansion pays back at today's volume: the best option has an NPV of −₹8.6 Cr and breaks even only at 15× volume. The recommendation is to keep the network and revisit when volume justifies it.

## 4. What only the connected system can see

1. **Risk reroutes replenishment before stock runs out.** Procurement blocks suppliers with a failure probability of 0.30 or more, or grade D with a declining trend. The inventory policy reroutes **139 SKUs** to their backups before any reorder point is set. Three SKUs have both sources blocked. They stay on the primary and are escalated as a dual-sourcing gap, a problem neither module would have surfaced alone.
2. **Automation still has to obey policy.** 987 auto-POs worth ₹38.9 Cr are raised at reorder-point breaches over 90 days. The policy engine passes only **60%**. Most failures are orders to suppliers outside the preferred list: the SKU master's supplier assignments have drifted from sourcing policy. Automated replenishment would have spread that drift at machine speed. Another ₹1.2 Cr of auto-PO value goes to suppliers without an active contract, which sourcing reports as contracting work.
3. **Quality is a procurement cost.** Incoming Cpk from the quality model sets each supplier's expected defect cost in TCO. Suppliers with lower Cpk carry visibly higher quality cost per rupee, and the award LP moves share accordingly.
4. **Lead-time noise is a stocking decision.** Lane transit σ from logistics enters every SKU's safety stock. Import lanes carry about five times the transit σ of domestic lanes: lead-time variance makes up 25% of an imported SKU's safety stock, against 17% for a domestic one.

## 5. Stress tests

All tests start from the executed plan (Health 78.7). **Plan held** shows what the shock does to today's plan; **re-planned** shows the service level after re-optimising.

| Scenario | Health | Fill rate, plan held | Fill rate, re-planned | Cost to protect service |
|---|---:|---:|---:|---:|
| Diwali demand surge +40% | 72.5 | 92.2% (433 SKUs below 97%) | 99.8% | ₹3.7 Cr extra working capital; 12.4 vehicles a day |
| Narmada Diecast loses 45% capacity, +10 days | 71.6 | 94.5% | 97.3% | ₹0.5 Cr |
| Narmada Diecast exits, SKUs rerouted to backups | 78.6 | 99.4% | 99.8% | 19 SKUs rerouted; TCO falls ₹0.2 Cr, as Narmada carried a high risk premium |
| 99% service target on every SKU | 78.6 | 99.9% | 99.9% | ₹0.7 Cr extra working capital |
| Fuel shock: freight +30% | 78.0 | 99.8% | 99.8% | ₹3.4 Cr a year procurement TCO; ₹121 per delivery |
| Perfect storm: demand +30%, Narmada −40% capacity and +12 days, freight +20% | 67.9 | 88.1% | 97.8% | ₹3.6 Cr extra working capital |

A supplier exit with a clean reroute costs less than a partial capacity loss that keeps the supplier in the network. That argues for decisive dual-sourcing on Strategic categories over waiting for a struggling supplier to recover.

## 6. 90-day plan

| Weeks | Action | Owner | Evidence |
|---|---|---|---|
| 1–2 | Renew or re-source the 45 critical contracts, starting with Strategic categories | Sourcing lead | Alert #1, ₹5.5 Cr |
| 1–2 | Qualify a backup for Nilgiri Castings and pre-position 4 weeks of its A-class SKUs | Category manager | Alert #3, 58% failure probability |
| 1–4 | Tool-change interval on Machine 5; Shift C set-up audit on Machine 3; CUSUM on the crimp step | Quality lead | Alert #4; Cpk 0.91 → 1.38 projected |
| 2–6 | Close the 35 EUDR chain gaps (geolocation, renewals of 11 expiring certificates) | Compliance | Alert #2 |
| 3–8 | Switch A and B SKUs to the (s, Q) policy; release safety stock from DC to MFCs for the 20 at-risk SKUs | Inventory planner | Fill 99.8%, ₹15.0 Cr WC release |
| 3–8 | Fix the SKU master's supplier assignments against the preferred list before scaling auto-POs | Procurement ops | Auto-PO compliance 60% |
| 4–10 | Move dispatch to the optimized routing; rebalance DC staffing before the next peak | Logistics | ₹169 → ₹110 per delivery |
| 6–12 | Run the award LP for the next sourcing cycle | Sourcing | L4 lever, ₹15.1 Cr |

## 7. What I would do next with real data

- Calibrate the risk model on more failure events. Twelve labelled failures give a usable ranking, but a wide confidence band on AUC.
- Route a full month of days, not one representative day, before committing the fleet size.
- Replace the closed-form scenario engine with scheduled re-runs of the full pipeline for board-level scenarios. Keep the closed form for interactive exploration.
- Connect the ERP extracts (PO lines, goods receipts, inspection lots) through the same contract interfaces. The modules don't need to change.

---

**Kushagra Kartikey** · [Portfolio](https://kushagrakartikey-dev.github.io/portfolio/) · [LinkedIn](https://www.linkedin.com/in/kushagrakartikey) · [GitHub](https://github.com/kushagrakartikey-dev)
