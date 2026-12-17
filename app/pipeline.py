"""Run the rules over a 1P consignment set and a 3P settlement set, and report.

The report deliberately separates three numbers that teams usually merge into one
and then cannot explain:

  recoverable  - a named defendant owes this, evidence complete, window open
  blocked      - a named defendant owes this, but a document is missing or the
                 window has closed
  not_a_claim  - a gap exists and nobody owes anything, with the reason

The third number is the one that earns trust with the channel being claimed against,
because it is the proof that we are not raising claims on arithmetic we misread.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from .classify import CLAIMABLE, Finding, classify_all
from .recovery import Claim, claim_from_finding, claim_from_leak, rank
from .settlement import Leak, find_all
from .shortfall import Line, Pod


def run(
    lines: list[Line] | None = None,
    pods: dict[str, Pod] | None = None,
    orders: list | None = None,
    on_hand: set[str] | None = None,
    today: date | None = None,
) -> dict:
    lines = lines or []
    pods = pods or {}
    orders = orders or []
    on_hand = on_hand if on_hand is not None else set()
    today = today or date.today()

    findings: list[Finding] = classify_all(lines, pods)
    leaks: list[Leak] = find_all(orders)

    claims: list[Claim] = []
    for f in findings:
        c = claim_from_finding(f, pods.get(f.line.consignment), on_hand, today)
        if c:
            claims.append(c)
    for lk in leaks:
        c = claim_from_leak(lk, on_hand)
        if c:
            claims.append(c)

    claims = rank(claims)

    recoverable = [c for c in claims if c.filable]
    blocked = [c for c in claims if not c.filable]

    # Every gap we deliberately did not claim, and why. This is the output that stops
    # a claims process from becoming a nuisance to the people paying.
    not_a_claim = [
        {
            "reference": f"{f.line.consignment}/{f.line.sku}",
            "cause": f.cause,
            "gap_units": max(0, f.line.gap_units) if f.line.grn_qty is not None else None,
            "reason": f.reason,
        }
        for f in findings
        if f.cause not in CLAIMABLE and f.cause != "matched"
    ] + [
        {
            "reference": f"{lk.order.marketplace}/{lk.order.order_id}",
            "cause": lk.leak_type,
            "gap_units": lk.order.units,
            "reason": lk.reason,
        }
        for lk in leaks
        if lk.leak_type not in ("clean",) and not lk.recoverable
    ]

    by_cause: dict[str, dict] = defaultdict(lambda: {"claims": 0, "value": 0.0})
    for c in claims:
        by_cause[c.cause]["claims"] += 1
        by_cause[c.cause]["value"] = round(by_cause[c.cause]["value"] + c.value, 2)

    by_defendant: dict[str, float] = defaultdict(float)
    for c in claims:
        by_defendant[c.defendant] = round(by_defendant[c.defendant] + c.value, 2)

    exposure = round(sum(ln.invoice_value for ln in lines), 2)
    recoverable_value = round(sum(c.value for c in recoverable), 2)

    return {
        "as_of": today.isoformat(),
        "totals": {
            "consignment_lines": len(lines),
            "settlement_orders": len(orders),
            "invoice_exposure": exposure,
            "recoverable_value": recoverable_value,
            "blocked_value": round(sum(c.value for c in blocked), 2),
            "recoverable_claims": len(recoverable),
            "blocked_claims": len(blocked),
            "gaps_that_are_not_claims": len(not_a_claim),
            # The metric most claims tools never show: of every gap we found, what
            # share did we decline to claim? A number near zero means the rules are
            # not discriminating and the channel is about to stop trusting us.
            "declined_share": round(
                len(not_a_claim) / max(1, len(not_a_claim) + len(claims)), 3
            ),
        },
        "cause_mix": {k: v for k, v in sorted(by_cause.items(), key=lambda kv: -kv[1]["value"])},
        "owed_by": dict(sorted(by_defendant.items(), key=lambda kv: -kv[1])),
        "claims": [
            {
                "reference": c.reference,
                "defendant": c.defendant,
                "cause": c.cause,
                "units": c.units,
                "value": c.value,
                "days_left": c.days_left,
                "urgency_per_day": c.urgency,
                "filable": c.filable,
                "expired": c.expired,
                "evidence_missing": list(c.evidence_missing),
                "reason": c.reason,
            }
            for c in claims
        ],
        "not_a_claim": not_a_claim,
        "cause_counts": dict(Counter(f.cause for f in findings)),
    }
