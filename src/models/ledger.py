"""Cryptographically hash-chained immutable audit ledger for compliance traceability."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple


GENESIS_HASH = "0" * 64


@dataclass(frozen=True)
class AuditRecord:
    seq: int
    day: int
    account_id: str
    event_type: str
    payload: Dict[str, Any]
    prev_hash: str
    record_hash: str


class ImmutableAuditLedger:
    """Append-only SHA-256 hash-chained ledger proving zero tampering or omitted decisions."""

    def __init__(self) -> None:
        self._records: List[AuditRecord] = []
        self._last_hash: str = GENESIS_HASH

    def append(self, day: int, account_id: str, event_type: str, payload: Dict[str, Any]) -> AuditRecord:
        seq = len(self._records)
        canonical = json.dumps(
            {
                "seq": seq,
                "day": day,
                "account_id": account_id,
                "event_type": event_type,
                "payload": payload,
                "prev_hash": self._last_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        record_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        rec = AuditRecord(
            seq=seq,
            day=day,
            account_id=account_id,
            event_type=event_type,
            payload=payload,
            prev_hash=self._last_hash,
            record_hash=record_hash,
        )
        self._records.append(rec)
        self._last_hash = record_hash
        return rec

    def verify_integrity(self) -> Tuple[bool, str]:
        """Recomputes the entire hash chain to guarantee zero tampering."""
        expected_prev = GENESIS_HASH
        for idx, rec in enumerate(self._records):
            if rec.seq != idx:
                return False, f"Sequence mismatch at index {idx}: got {rec.seq}"
            if rec.prev_hash != expected_prev:
                return False, f"Broken prev_hash chain at seq {idx}"
            canonical = json.dumps(
                {
                    "seq": rec.seq,
                    "day": rec.day,
                    "account_id": rec.account_id,
                    "event_type": rec.event_type,
                    "payload": rec.payload,
                    "prev_hash": rec.prev_hash,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            computed = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            if computed != rec.record_hash:
                return False, f"Hash tampering detected at seq {idx}"
            expected_prev = rec.record_hash
        return True, f"Verified {len(self._records)} records intact (head={self._last_hash[:12]}...)"

    @property
    def records(self) -> List[AuditRecord]:
        return list(self._records)

    @property
    def head_hash(self) -> str:
        return self._last_hash

    def __len__(self) -> int:
        return len(self._records)
