# Autonomous Portfolio Management System (Yubi Engineering Challenge — Problem 5)

A deterministic, compliance-first **5-agent portfolio management engine** managing **50 heterogeneous client accounts** over a **2-year (504 trading days) simulated horizon** with **zero compliance breaches, zero unsuitable trades, exact `Decimal` accounting, and cryptographic SHA-256 auditability**.

## One-Command Execution

Run the entire automated invariant test suite + 50-account, 2-year simulation + offline executive dashboard generation in under 35 seconds:

```bash
make run
```

Or run inside a fully reproducible Docker container:

```bash
docker build -t yubi-p5-portfolio . && docker run --rm yubi-p5-portfolio
```

Outputs generated automatically:
- `output/metrics.json` — Full quantitative, compliance, and latency benchmark report.
- `output/dashboard.html` — Self-contained offline HTML executive dashboard & 50-account inspector.

## Multi-Agent Architectural Flow

```
MarketSnapshot (Prices, Live Credit Ratings, 10Y Yield, Shocks)
       │
       ▼
[1. MarketRegimeAgent]         Rolling Ledoit-Wolf shrunk covariance, regime detection, downgrade alerts
       │
       ▼
[2. SuitabilityAgent]          Per-client IPS envelope, credit floors, sector bans, drawdown circuit-breaker
       │
       ▼
[3. PortfolioOptimizerAgent]   SLSQP Mean-Variance + Turnover Penalty (exact analytical linear Jacobians)
       │
       ▼
[4. ComplianceGatekeeperAgent] Zero-trust pre-trade verification & deterministic repair (8 hard invariants)
       │
       ▼
[5. ExecutionLedgerAgent]      SELL-before-BUY execution, global liquidity cap, Decimal NAV conservation,
                               SHA-256 hash-chained ImmutableAuditLedger
```

## Verified Benchmark Snapshot (50 Accounts × 504 Days = 25,200 Account-Days)

| Metric | Multi-Agent Engine | Passive 60/40 Benchmark |
| :--- | :---: | :---: |
| **Compliance Breaches** | **0 / 25,200** | N/A |
| **Audit Chain Integrity** | **VERIFIED (39,267 SHA-256 records)** | N/A |
| **Aggregate CAGR (GIPS TWR)** | **5.35%** | 4.48% |
| **Annualized Volatility** | **6.63%** | 10.81% |
| **Max Drawdown** | **6.32%** | 19.09% |
| **End-to-End Runtime** | **9.44s** (2,671 account-days/sec) | — |
| **Latency (p50 / p95 / p99)** | **0.049ms / 1.462ms / 1.646ms** | — |

## CLI Options

```bash
PYTHONPATH=. python3 -m src.main --accounts 50 --days 504 --seed 42 --output-dir output
```

- `--accounts`: Number of heterogeneous client accounts (default `50`)
- `--days`: Trading days to simulate (default `504`)
- `--seed`: Deterministic RNG seed for out-of-sample testing (default `42`)
- `--no-shocks`: Disable adversarial stress shocks (credit downgrade, flash crash, rate hike)
- `--output-dir`: Output directory for `metrics.json` and `dashboard.html`

## Repository Structure

```
yubi-challenge-p5/
├── README.md                 # Architecture flow and one-command execution
├── SUBMISSION.md             # Technical engineering write-up (<=800 words)
├── Dockerfile                # Reproducible Python 3.11 production container
├── Makefile                  # One-command run/test/docker targets
├── pyproject.toml            # Strict pinned project metadata
├── requirements.txt          # Exact pinned dependencies
├── src/
│   ├── main.py               # CLI entrypoint
│   ├── models/               # Exact Decimal domain models & SHA-256 AuditLedger
│   ├── agents/               # 5 decoupled autonomous agents
│   ├── simulation/           # 16-asset universe, 50-client generator, stochastic stress market
│   └── reporting/            # Benchmarks & offline HTML dashboard generator
└── tests/
    ├── test_invariants.py    # 25,200 account-days proof, multi-seed generalization, fuzzing
    ├── test_adversarial.py   # Credit downgrade, crash circuit-breaker, liquidity contention, withdrawals
    ├── test_accounting.py    # NAV conservation, idempotency replay, SHA-256 tamper detection
    └── test_performance.py   # Bit-exact determinism & runtime budget verification
```
