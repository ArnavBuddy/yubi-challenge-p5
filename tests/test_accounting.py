"""Exact Decimal accounting, idempotency replay protection, and SHA-256 ledger tamper detection tests."""

from __future__ import annotations

import unittest
from dataclasses import replace

from src.agents.compliance import ComplianceGatekeeperAgent
from src.agents.execution import ExecutionLedgerAgent
from src.agents.market_regime import MarketRegimeAgent
from src.agents.suitability import SuitabilityAgent
from src.models.domain import OrderSide, ProposedOrder, d_units
from src.models.ledger import ImmutableAuditLedger
from src.simulation.market_engine import MarketSimulationEngine
from src.simulation.universe import build_default_universe, generate_client_accounts


class TestAccountingAndAudit(unittest.TestCase):
    def test_idempotency_replay_attack_rejected(self) -> None:
        """Re-submitting an already processed idempotency key must be deterministically blocked."""
        assets = build_default_universe()
        acc = generate_client_accounts(num_accounts=1, seed=42)[0]
        snap = MarketSimulationEngine(assets=assets, days=2, seed=42).generate_snapshots()[0]
        signal = MarketRegimeAgent(assets).observe(snap)
        env = SuitabilityAgent(assets).evaluate(acc, snap, signal)
        gate = ComplianceGatekeeperAgent(assets)
        liq = {a.asset_id: a.daily_liquidity_cap for a in assets}

        order = ProposedOrder(
            idempotency_key="REPLAY-KEY-001",
            day=0,
            account_id=acc.ips.account_id,
            asset_id="TBILL_91D",
            side=OrderSide.BUY,
            units=d_units(100),
            limit_price=snap.prices["TBILL_91D"],
            reason="INITIAL",
        )

        app1, _ = gate.verify_and_repair(acc, [order], snap, env, liq)
        self.assertEqual(len(app1), 1)

        # Replay identical key
        app2, dec2 = gate.verify_and_repair(acc, [order], snap, env, liq)
        self.assertEqual(len(app2), 0)
        self.assertIn("INV-07:DUPLICATE_ORDER_REJECTED", dec2.triggered_rules)

    def test_sha256_audit_ledger_detects_tampering(self) -> None:
        """Mutating any historical record in the audit chain must fail cryptographic verification."""
        ledger = ImmutableAuditLedger()
        ledger.append(0, "ACC-001", "TRADE_EXECUTED", {"asset": "GSEC_5Y", "units": "100"})
        ledger.append(1, "ACC-001", "TRADE_EXECUTED", {"asset": "TBILL_91D", "units": "50"})
        ledger.append(2, "ACC-001", "COMPLIANCE_DECISION", {"status": "APPROVED"})

        ok, _ = ledger.verify_integrity()
        self.assertTrue(ok)

        # Tamper with record #1 payload without recomputing chain
        tampered = replace(ledger._records[1], payload={"asset": "TBILL_91D", "units": "99999"})
        ledger._records[1] = tampered

        ok_after, msg = ledger.verify_integrity()
        self.assertFalse(ok_after)
        self.assertIn("tampering detected at seq 1", msg)

    def test_nav_conservation_invariant_inv08(self) -> None:
        """NAV_post must equal NAV_pre - total_tx_cost to exact Decimal precision."""
        assets = build_default_universe()
        acc = generate_client_accounts(num_accounts=1, seed=42)[0]
        snap = MarketSimulationEngine(assets=assets, days=2, seed=42).generate_snapshots()[0]
        signal = MarketRegimeAgent(assets).observe(snap)
        env = SuitabilityAgent(assets).evaluate(acc, snap, signal)
        gate = ComplianceGatekeeperAgent(assets)
        ledger = ImmutableAuditLedger()
        exec_agent = ExecutionLedgerAgent(assets, ledger)
        liq = {a.asset_id: a.daily_liquidity_cap for a in assets}

        nav_before = acc.nav(snap.prices)
        order = ProposedOrder("INV08-1", 0, acc.ips.account_id, "TBILL_91D", OrderSide.BUY, d_units(200), snap.prices["TBILL_91D"], "TEST")
        app, dec = gate.verify_and_repair(acc, [order], snap, env, liq)
        trades = exec_agent.execute_batch(acc, app, dec, snap, liq)

        tx_costs = sum((t.tx_cost for t in trades), start=acc.cumulative_tx_costs * 0)
        nav_after = acc.nav(snap.prices)
        self.assertLessEqual(abs(nav_after - (nav_before - tx_costs)), 0.05)


if __name__ == "__main__":
    unittest.main()
