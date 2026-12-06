**Submission Header:** Problem 5 – Autonomous Portfolio Management System
**Candidate Name:** Arnav Majithia
**Institution & Roll Identifier:** [VIT | 23BCE11196]
**GitHub Repository Link:** [https://github.com/ArnavBuddy/yubi-challenge-p5]
**Target Commit Hash:** [ab17ed3b1464486578b682ce08d4db15bf11e594]

## 1. Problem Definition

Managing 50 heterogeneous wealth accounts over a 2-year horizon requires continuous allocation across sovereign bonds, corporate bonds, money markets, equities, and gold while strictly enforcing client Investment Policy Statements (IPS). The core engineering challenge is guaranteeing **zero compliance breaches and zero unsuitable trades** under adversarial shocks—credit downgrades, equity flash crashes, rate spikes, liquidity contention, and exogenous redemptions—while maintaining exact monetary accounting and full auditability.

## 2. Solution Approach with Usecase

From a wealth-operations perspective, the system runs a deterministic daily loop across 50 accounts:

1. **Market Ingestion:** Ingest live prices, 10Y yields, and credit ratings across 16 instruments; classify macro regime (`NORMAL`, `HIGH_VOLATILITY`, `CREDIT_STRESS`, `CRASH`).
2. **Suitability Profiling:** Evaluate each client's IPS (credit rating floor, allowed asset classes, ESG/sector bans, duration ceiling, cash floor) and activate drawdown circuit-breakers at 70% of tolerance.
3. **Portfolio Optimization:** Solve constrained mean-variance optimization with turnover regularization when drift exceeds threshold or compliance/cashflow triggers fire.
4. **Zero-Trust Compliance Gate:** Independently verify and deterministically repair or reject proposed orders against 8 hard invariants before execution.
5. **Settlement & Audit:** Execute SELLs before BUYs using `Decimal` arithmetic and append every decision to a SHA-256 hash-chained ledger.

**Decision Trade-Off:** We chose deterministic optimization plus a hard compliance gate over LLM-driven trade generation. Free-form LLM agents are non-deterministic and prone to constraint hallucination; separating optimization from a zero-trust gatekeeper guarantees provable safety and bit-exact reproducibility.

## 3. User Interface Design

Every run generates a self-contained offline HTML dashboard (`output/dashboard.html`) displaying: (a) compliance breach scorecard and SHA-256 verification badge, (b) normalized aggregate AUM vs. passive 60/40 benchmark SVG chart, (c) risk-tier performance table, and (d) an interactive, tier-filterable 50-account inspector showing IPS bounds, returns, drawdown, and trades.

## 4. System Architecture & Technical Approach

Five decoupled agents communicate via immutable dataclasses:

- **MarketRegimeAgent:** Computes a 30-day Ledoit-Wolf-style shrunk covariance matrix ($\Sigma_{\text{shrunk}} = 0.75\Sigma + 0.25\operatorname{diag}(\Sigma)$) guaranteeing positive-definiteness.
- **SuitabilityAgent:** Builds a live `SuitabilityEnvelope`, flagging downgraded holdings for mandatory liquidation and halving equity caps when the drawdown circuit-breaker triggers.
- **PortfolioOptimizerAgent:** Maximizes $\mu^T w - \frac{\lambda_i}{2} w^T \Sigma w - \gamma \|w - w_{\text{curr}}\|_2^2$ via `scipy.optimize.minimize` (SLSQP) with precomputed linear constraint masks and exact analytical Jacobians, backed by an inverse-volatility constraint-projected fallback.
- **ComplianceGatekeeperAgent & ExecutionLedgerAgent:** Enforce exact `Decimal` ledgers (`ROUND_HALF_EVEN` / `ROUND_DOWN`) and SHA-256 hash chaining (`prev_hash -> record_hash`).

## 5. Invariants, Concurrency & Edge Conditions

Eight non-negotiable invariants are enforced pre-trade and audited end-of-day:

- **INV-01:** Zero negative cash and minimum cash buffer.
- **INV-02:** Zero unsuitable assets (live rating floor, asset class, sector bans) plus mandatory downgrade liquidation.
- **INV-03/04/05/06:** Hard ceilings on issuer weight, sector weight, portfolio modified duration, and equity weight.
- **INV-07:** Idempotency key deduplication and global daily liquidity pool enforcement (zero double-allocation).
- **INV-08:** Exact `Decimal` NAV conservation ($\text{NAV}_{\text{post}} = \text{NAV}_{\text{pre}} - \text{TxCosts}$).

The automated suite (`tests/`, 12 tests) proves multi-seed out-of-sample generalization, 100-trial malicious order fuzzing, `AA->BB` downgrade liquidation, 20% withdrawal shocks, liquidity double-allocation attacks, replay attacks, and SHA-256 tamper detection.

## 6. Empirical Benchmarks & Performance Metrics

Measured on Python 3.11.2, `numpy==2.1.3`, `scipy==1.15.2` (50 accounts × 504 days = 25,200 account-days, seed 42, adversarial shocks enabled, $R_f=6.5\%$):

- **Compliance:** **0 / 25,200 breaches**, 315 pre-trade repairs, 32,587 trades, 39,267 SHA-256 records verified.
- **Quantitative Performance (GIPS TWR):** Aggregate **CAGR 5.35%**, **Vol 6.63%**, **Max Drawdown 6.32%** vs. passive 60/40 benchmark (**CAGR 4.48%**, **Vol 10.81%**, **Max Drawdown 19.09%**) — 3.0× lower drawdown under flash crash, rate-hike, and credit-downgrade shocks.
- **Systems Speedup:** Analytical Jacobians on SLSQP linear constraints reduced runtime from **73.25s to 9.44s (7.76× speedup)**, achieving **2,671 account-days/sec** (`p50=0.049ms`, `p95=1.462ms`, `p99=1.646ms`).

## 7. Trade-Off Analysis & Scalability Limits

- **Trade-Off:** Exact `Decimal` accounting adds ~15% CPU overhead versus `float64`, accepted to eliminate floating-point drift on NAV conservation.
- **10× Scale (500 accounts):** Bottlenecks are single-threaded SLSQP solves and synchronous liquidity locking. **Remediation:** Parallelize per-account MVO across worker processes (`multiprocessing`/Ray) and serialize only the O(1) liquidity reservation via an atomic Redis/PostgreSQL ledger.

## 8. AI Assistance Audit Log (Mandatory)

- **Tools Used:** Gemini (architecture design, code drafting, test generation).
- **Flawed Logic Diagnosed & Fixed:** The initial AI-generated `PortfolioOptimizerAgent` passed Python lambdas to SLSQP linear constraints without analytical Jacobians. Profiling revealed SciPy fell back to finite-difference probing across all 16 assets per constraint, inflating runtime to **73.25s** (`p99=15.68ms`). Diagnosing this via per-account-day latency instrumentation, we precomputed constraint masks and supplied exact constant analytical Jacobians (`-mask`), cutting runtime **7.76×** to **9.44s** and `p99` latency **9.5×** to **1.65ms** with identical compliance guarantees.
