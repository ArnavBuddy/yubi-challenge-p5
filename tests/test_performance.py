"""Determinism and runtime performance budget verification tests."""

from __future__ import annotations

import unittest

from src.simulation.market_engine import MarketSimulationEngine
from src.simulation.orchestrator import MultiAgentOrchestrator
from src.simulation.universe import build_default_universe, generate_client_accounts


class TestPerformanceAndDeterminism(unittest.TestCase):
    def test_bit_exact_determinism_across_runs(self) -> None:
        """Two independent runs with the same seed must produce identical SHA-256 audit head hashes."""
        assets = build_default_universe()

        def run_once():
            accs = generate_client_accounts(num_accounts=15, seed=77)
            mkt = MarketSimulationEngine(assets=assets, days=120, seed=77)
            snaps = mkt.generate_snapshots()
            cfs = mkt.generate_client_cashflows([a.ips.account_id for a in accs], days=120)
            return MultiAgentOrchestrator(assets, accs, snaps, cfs).run()

        r1 = run_once()
        r2 = run_once()

        self.assertEqual(r1.ledger.head_hash, r2.ledger.head_hash)
        self.assertEqual(r1.total_trades_executed, r2.total_trades_executed)
        self.assertEqual(r1.aggregate_nav_series[-1], r2.aggregate_nav_series[-1])

    def test_runtime_well_under_3_minute_mandate(self) -> None:
        """Full 50 accounts x 504 days simulation must finish well under 30 seconds."""
        assets = build_default_universe()
        accs = generate_client_accounts(num_accounts=50, seed=42)
        mkt = MarketSimulationEngine(assets=assets, days=504, seed=42)
        snaps = mkt.generate_snapshots()
        cfs = mkt.generate_client_cashflows([a.ips.account_id for a in accs], days=504)
        res = MultiAgentOrchestrator(assets, accs, snaps, cfs).run()

        self.assertLess(res.total_runtime_seconds, 30.0)
        self.assertEqual(res.total_compliance_breaches, 0)


if __name__ == "__main__":
    unittest.main()
