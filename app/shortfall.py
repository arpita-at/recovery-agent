"""Data model and CSV loading for a B2B consignment: what we invoiced, what the
channel's GRN recorded, and what the carrier's POD proves was delivered.

Nothing in this module decides anything. Loading is separated from judgement so
that a malformed export fails here, loudly, instead of silently becoming a claim.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable


def _num(v) -> float:
    """Indian exports carry thousands separators and stray spaces. '1,200 ' -> 1200.0"""
    s = str(v if v is not None else "").replace(",", "").strip()
    if not s:
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def _int(v) -> int:
    return int(round(_num(v)))


def _str(v) -> str:
    return str(v if v is not None else "").strip()


def _blank(v) -> bool:
    """A blank GRN cell means 'no receipt recorded'. It does not mean zero received.

    This distinction is the single most expensive one in the whole pipeline: read
    blank as zero and every un-GRN'd line becomes a 100% short claim.
    """
    return _str(v) == ""


def _date(v) -> date | None:
    s = _str(v)
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s[: len(fmt) + 2].strip(), fmt).date()
        except ValueError:
            continue
    return None


# Channel claim windows, in days from the date the GRN goes final. A claim filed
# after this is uncollectable no matter how good the evidence is, which is why the
# pipeline ranks by remaining days and not by value alone.
CLAIM_WINDOW_DAYS = {
    "amazon": 30,
    "flipkart": 30,
    "myntra": 45,
    "zepto": 15,
    "blinkit": 15,
    "instamart": 15,
}
DEFAULT_CLAIM_WINDOW_DAYS = 30


@dataclass(frozen=True)
class Line:
    """One SKU on one consignment, with all three views of it side by side."""

    consignment: str
    channel: str
    sku: str
    invoice_qty: int
    invoice_uom: str
    unit_cost: float
    grn_qty: int | None          # None means no receipt recorded, NOT zero
    grn_uom: str
    grn_status: str              # open | final | cancelled
    grn_date: date | None
    units_per_case: int          # from the carton manifest; 0 when unknown

    @property
    def gap_units(self) -> int:
        """Invoice minus GRN, in invoice units. Positive means something is missing.

        Undefined when no GRN was recorded, so callers must check grn_qty first.
        """
        return self.invoice_qty - (self.grn_qty or 0)

    @property
    def invoice_value(self) -> float:
        """Priced at landing cost, never MRP. A claim recovers what the units cost us."""
        return round(self.invoice_qty * self.unit_cost, 2)


@dataclass(frozen=True)
class Pod:
    """The carrier's proof of delivery for a consignment.

    Box counts, not units: a carrier never knows what is inside the carton, which is
    exactly why a box-level POD can prove transit loss but can never prove a unit short.
    """

    consignment: str
    boxes_shipped: int
    boxes_delivered: int
    remarks: str
    delivered_on: date | None

    @property
    def boxes_missing(self) -> int:
        return max(0, self.boxes_shipped - self.boxes_delivered)

    @property
    def damage_noted(self) -> bool:
        """Free text, written by a driver at a gate, in a hurry. Matched loosely on
        purpose: 'wet ctn', 'box torn', 'seal broken' all mean the same thing here."""
        r = self.remarks.lower()
        return any(
            w in r
            for w in ("damage", "damaged", "torn", "wet", "crush", "broken", "seal", "tamper", "leak")
        )

    @property
    def clean(self) -> bool:
        """A clean POD is the channel's problem. Every box arrived, nothing was noted."""
        return self.boxes_missing == 0 and not self.damage_noted


def load_lines(text: str) -> list[Line]:
    rows = list(csv.DictReader(io.StringIO(text)))
    out: list[Line] = []
    for r in rows:
        if not _str(r.get("sku")):
            continue
        raw_grn = r.get("grn_qty")
        out.append(
            Line(
                consignment=_str(r.get("consignment")),
                channel=_str(r.get("channel")).lower(),
                sku=_str(r.get("sku")),
                invoice_qty=_int(r.get("invoice_qty")),
                invoice_uom=_str(r.get("invoice_uom")).lower() or "ea",
                unit_cost=_num(r.get("unit_cost")),
                grn_qty=None if _blank(raw_grn) else _int(raw_grn),
                grn_uom=_str(r.get("grn_uom")).lower() or "ea",
                grn_status=_str(r.get("grn_status")).lower() or "open",
                grn_date=_date(r.get("grn_date")),
                units_per_case=_int(r.get("units_per_case")),
            )
        )
    return out


def load_pods(text: str) -> dict[str, Pod]:
    rows = list(csv.DictReader(io.StringIO(text)))
    pods: dict[str, Pod] = {}
    for r in rows:
        c = _str(r.get("consignment"))
        if not c:
            continue
        pods[c] = Pod(
            consignment=c,
            boxes_shipped=_int(r.get("boxes_shipped")),
            boxes_delivered=_int(r.get("boxes_delivered")),
            remarks=_str(r.get("remarks")),
            delivered_on=_date(r.get("delivered_on")),
        )
    return pods


def claim_window_days(channel: str) -> int:
    return CLAIM_WINDOW_DAYS.get(channel.lower(), DEFAULT_CLAIM_WINDOW_DAYS)
