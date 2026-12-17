"""Turning a finding into a claim: the window, the evidence, and the priority.

A correct finding is worth nothing on its own. Three things decide whether the money
actually comes back, and all three are mechanical:

1. Is the claim still inside the channel's window, and how many days are left.
2. Is the evidence pack complete, because an incomplete claim is rejected once and
   rarely reopened.
3. Where it ranks, which is not by value: a 4,000-rupee claim expiring tomorrow beats
   a 90,000-rupee claim with three weeks left, because the second one can wait.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .classify import CARRIER, CHANNEL, Finding
from .settlement import Leak
from .shortfall import Pod, claim_window_days

# What each defendant will actually accept as proof. Missing any one of these is why
# a claim with a true finding behind it still gets refused.
EVIDENCE = {
    CHANNEL: ("tax invoice", "signed POD", "channel GRN report", "PO copy"),
    CARRIER: ("tax invoice", "signed POD with the exception noted", "carton manifest", "LR / AWB copy"),
}

SETTLEMENT_EVIDENCE = {
    "commission_overcharge": ("settlement report line", "contracted rate card", "order invoice"),
    "shipping_overcharge": ("settlement report line", "contracted rate card", "order invoice"),
    "weight_overcharge": ("settlement report line", "catalogue dimensions", "weighbridge or packing slip"),
    "lost_in_transit": ("order invoice", "carrier tracking showing no delivery", "marketplace claim form"),
    "rto_not_returned": ("order invoice", "RTO initiation record", "inward register showing no receipt"),
    "settlement_short": ("settlement report", "order invoice", "bank credit advice"),
}


@dataclass(frozen=True)
class Claim:
    reference: str
    defendant: str
    cause: str
    units: int
    value: float
    reason: str
    days_left: int | None          # None when no window can be computed yet
    evidence_required: tuple[str, ...]
    evidence_missing: tuple[str, ...]

    @property
    def expired(self) -> bool:
        return self.days_left is not None and self.days_left < 0

    @property
    def filable(self) -> bool:
        """Complete evidence and still inside the window. Anything else needs a human
        to fetch a document or accept that the money is gone."""
        return not self.expired and not self.evidence_missing

    @property
    def urgency(self) -> float:
        """Rupees per remaining day. An expiring claim outranks a larger patient one,
        which is the opposite of how almost every claims queue is actually sorted."""
        if self.expired:
            return 0.0
        if self.days_left is None:
            return 0.0
        return round(self.value / max(1, self.days_left), 2)


def _missing(required: tuple[str, ...], on_hand: set[str]) -> tuple[str, ...]:
    return tuple(d for d in required if d not in on_hand)


def claim_from_finding(f: Finding, pod: Pod | None, on_hand: set[str], today: date | None = None) -> Claim | None:
    """Build the claim for a 1P consignment finding, or None when nothing is owed."""
    if not f.claimable:
        return None

    today = today or date.today()
    days_left: int | None = None
    if f.line.grn_date is not None:
        window = claim_window_days(f.line.channel)
        days_left = window - (today - f.line.grn_date).days

    required = EVIDENCE[f.defendant]
    # A carrier claim is only as good as the exception written on the POD. Without a
    # noted exception the carrier will say the consignment was delivered clean, and
    # on their paperwork it was.
    on_hand = set(on_hand)
    if f.defendant == CARRIER and pod is not None and pod.clean:
        on_hand.discard("signed POD with the exception noted")

    return Claim(
        reference=f"{f.line.consignment}/{f.line.sku}",
        defendant=f.defendant,
        cause=f.cause,
        units=f.claim_units,
        value=f.claim_value,
        reason=f.reason,
        days_left=days_left,
        evidence_required=required,
        evidence_missing=_missing(required, on_hand),
    )


def claim_from_leak(leak: Leak, on_hand: set[str], window_days: int = 30) -> Claim | None:
    """Build the claim for a 3P settlement leak, or None when nothing is recoverable."""
    if not leak.recoverable:
        return None

    required = SETTLEMENT_EVIDENCE.get(leak.leak_type, ("settlement report", "order invoice"))
    return Claim(
        reference=f"{leak.order.marketplace}/{leak.order.order_id}",
        defendant=leak.order.marketplace,
        cause=leak.leak_type,
        units=leak.order.units,
        value=leak.amount,
        reason=leak.reason,
        days_left=window_days,
        evidence_required=required,
        evidence_missing=_missing(required, set(on_hand)),
    )


def rank(claims: list[Claim]) -> list[Claim]:
    """Filable and expiring first, then by rupees per remaining day."""
    return sorted(claims, key=lambda c: (c.expired, not c.filable, -c.urgency, -c.value))
