"""The classification rules. Pure functions, no I/O, no model.

A quantity gap between an invoice and a channel GRN has six possible meanings and
only two of them are money somebody owes us. Getting the other four wrong is how a
claims process loses the trust of the channel it is claiming against.

The order below is the whole design. Each cause is checked only after every cause
above it has been ruled out, because several of them can look true at once.
"""
from __future__ import annotations

from dataclasses import dataclass

from .shortfall import Line, Pod

# Who owes the money, which decides where the claim is filed and what evidence it needs.
CHANNEL = "channel"
CARRIER = "carrier"
NOBODY = "nobody"

CAUSES = (
    "uom_mismatch",
    "grn_not_recorded",
    "grn_open",
    "cancelled",
    "over_received",
    "transit_damage",
    "short_received",
    "matched",
)

# Only these two are claimable. Everything else is a reason NOT to raise one, which
# is the output most teams never build and then wonder why their claims get rejected.
CLAIMABLE = ("transit_damage", "short_received")


@dataclass(frozen=True)
class Finding:
    line: Line
    cause: str
    defendant: str
    claim_units: int
    claim_value: float
    reason: str

    @property
    def claimable(self) -> bool:
        return self.cause in CLAIMABLE


def _uom_factor(line: Line) -> int | None:
    """Return the pack factor if the invoice and GRN are counting different things.

    The channel receives in cases, we invoice in eaches, and the GRN comes back as
    'quantity 40' against an invoice of 960. That is not a 96% short, it is the same
    consignment counted in cases of 24. The gap is real only if the factor does not
    explain it exactly.
    """
    if line.invoice_uom == line.grn_uom:
        return None
    if line.units_per_case <= 1:
        return None
    if line.grn_qty is None:
        return None
    if line.invoice_uom in ("ea", "eac", "each", "pc", "pcs") and line.grn_uom in ("cs", "case", "ctn", "carton"):
        return line.units_per_case
    return None


def classify(line: Line, pod: Pod | None) -> Finding:
    """Name the cause of the gap on one line, and say who owes what."""

    # 1. Unit-of-measure mismatch. Checked first because it is the only cause that
    #    makes a correct consignment look catastrophically short. A claim raised here
    #    is filed against a channel that received exactly what it ordered.
    factor = _uom_factor(line)
    if factor:
        implied = (line.grn_qty or 0) * factor
        if implied == line.invoice_qty:
            return Finding(
                line, "uom_mismatch", NOBODY, 0, 0.0,
                f"GRN is in cases of {factor}; {line.grn_qty} cases is {implied} units, "
                f"which matches the invoice exactly. No gap.",
            )
        # The factor explains part of it. Re-express and carry on with the remainder.
        line = Line(**{**line.__dict__, "grn_qty": implied, "grn_uom": line.invoice_uom})

    # 2. No receipt recorded. A blank GRN is not a zero receipt. The channel has not
    #    told us anything yet, so there is nothing to claim and nothing to conclude.
    if line.grn_qty is None:
        return Finding(
            line, "grn_not_recorded", NOBODY, 0, 0.0,
            "No GRN recorded against this line. Blank is not zero: nothing is owed "
            "until the channel posts a receipt.",
        )

    # 3. GRN still open. The channel is mid-receipt. Quantities move until it closes,
    #    and a claim filed now is both wrong and spent: the window has not opened.
    if line.grn_status == "open":
        return Finding(
            line, "grn_open", NOBODY, 0, 0.0,
            f"GRN is still open. Received {line.grn_qty} of {line.invoice_qty} so far; "
            "quantities move until the channel closes it. Too early to claim.",
        )

    # 4. Cancelled. The channel withdrew the demand. Goods were never owed, so an
    #    unreceived quantity here is not a miss and must not be counted as one.
    if line.grn_status == "cancelled":
        return Finding(
            line, "cancelled", NOBODY, 0, 0.0,
            "Channel cancelled the line. Nothing was owed, so nothing is short.",
        )

    gap = line.gap_units

    # 5. Over-receipt. The channel recorded more than we invoiced. This happens, often.
    #    It is a book gap to investigate, never money to collect, and clamping it to
    #    zero hides a real inventory problem.
    if gap < 0:
        return Finding(
            line, "over_received", NOBODY, 0, 0.0,
            f"GRN records {abs(gap)} units more than invoiced. Book gap to reconcile, "
            "not a claim.",
        )

    if gap == 0:
        return Finding(line, "matched", NOBODY, 0, 0.0, "Invoice and GRN agree.")

    value = round(gap * line.unit_cost, 2)

    # 6. Transit damage or loss. The POD is the discriminator, and it is the only
    #    evidence that moves the defendant from the channel to the carrier. Boxes
    #    missing or damage noted at the gate means the goods left us and did not
    #    arrive intact, so the carrier owes, not the channel.
    if pod is not None and not pod.clean:
        if pod.boxes_missing > 0:
            why = (
                f"{pod.boxes_missing} of {pod.boxes_shipped} boxes were not delivered. "
                f"{gap} units short follows the missing boxes."
            )
        else:
            why = (
                f"POD records damage at delivery ({pod.remarks!r}). "
                f"{gap} units short is attributable to transit."
            )
        return Finding(line, "transit_damage", CARRIER, gap, value, why)

    # 7. Short received. Every box arrived, the POD is clean, the GRN is final, and
    #    the channel still recorded fewer units than we invoiced. The channel owes.
    pod_note = "clean POD, all boxes delivered" if pod else "no POD on file"
    return Finding(
        line, "short_received", CHANNEL, gap, value,
        f"GRN final at {line.grn_qty} against {line.invoice_qty} invoiced, {pod_note}. "
        f"{gap} units short-received by the channel.",
    )


def classify_all(lines: list[Line], pods: dict[str, Pod]) -> list[Finding]:
    return [classify(ln, pods.get(ln.consignment)) for ln in lines]
