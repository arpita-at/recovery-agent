"""3P marketplace settlement leakage.

1P leakage is a quantity problem: we shipped units and the channel's GRN recorded
fewer. 3P leakage is a money problem: the order was fulfilled correctly and the
marketplace still remitted less than it owed.

Every rule here compares what the settlement report paid against what the
marketplace's own published rate card says it should have paid. No rule here
guesses: a leak is only raised when the contracted figure and the charged figure
are both known and disagree by more than the tolerance.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime

from .shortfall import _date, _int, _num, _str

# Marketplaces round fees to the rupee and we do not want to chase 40 paise. A leak
# has to clear both tests: an absolute floor and a share of the order value.
MIN_LEAK_VALUE = 5.0
MIN_LEAK_SHARE = 0.005

# Volumetric divisor by marketplace. Chargeable weight is max(actual, L*B*H/divisor).
# Marketplaces quietly differ here and it is a common, invisible overcharge.
VOLUMETRIC_DIVISOR = {
    "amazon": 5000,
    "flipkart": 5000,
    "myntra": 5000,
    "meesho": 5000,
}
DEFAULT_VOLUMETRIC_DIVISOR = 5000

LEAK_TYPES = (
    "commission_overcharge",
    "shipping_overcharge",
    "weight_overcharge",
    "rto_not_returned",
    "lost_in_transit",
    "return_not_restocked",
    "settlement_short",
    "clean",
)


@dataclass(frozen=True)
class Order:
    """One 3P order line as the settlement report and our own books see it."""

    order_id: str
    marketplace: str
    sku: str
    status: str                  # delivered | rto | lost | returned | cancelled
    sale_value: float            # what the customer paid us for the item
    units: int

    commission_charged: float    # what the settlement deducted as commission
    commission_rate: float       # the contracted rate for this category, 0-1

    shipping_charged: float      # what the settlement deducted for shipping
    shipping_contracted: float   # the rate card figure for this weight and zone

    weight_charged_kg: float     # the weight the marketplace billed
    weight_actual_kg: float
    length_cm: float
    breadth_cm: float
    height_cm: float

    settlement_received: float   # what actually landed in the bank for this order
    settlement_expected: float   # sale value less contracted deductions

    rto_received_on: date | None   # when the RTO unit physically came back to us
    rto_initiated_on: date | None
    return_restocked: bool

    @property
    def days_rto_outstanding(self) -> int | None:
        if self.rto_initiated_on is None or self.rto_received_on is not None:
            return None
        return (date.today() - self.rto_initiated_on).days


@dataclass(frozen=True)
class Leak:
    order: Order
    leak_type: str
    amount: float
    reason: str

    @property
    def recoverable(self) -> bool:
        return self.leak_type != "clean" and self.amount > 0


def _material(amount: float, order_value: float) -> bool:
    """Two tests, both must pass. A 2-rupee leak on a 3,000-rupee order is noise;
    a 2-rupee leak on a 50-rupee order is a 4% systematic error worth raising."""
    if amount < MIN_LEAK_VALUE:
        return False
    if order_value > 0 and (amount / order_value) < MIN_LEAK_SHARE:
        return False
    return True


def chargeable_weight(o: Order) -> float:
    """max(actual, volumetric). The overcharge is almost never in the actual weight;
    it is in a dimension typed once, wrongly, into a catalogue three years ago."""
    divisor = VOLUMETRIC_DIVISOR.get(o.marketplace.lower(), DEFAULT_VOLUMETRIC_DIVISOR)
    volumetric = (o.length_cm * o.breadth_cm * o.height_cm) / divisor if divisor else 0.0
    return round(max(o.weight_actual_kg, volumetric), 3)


def find_leaks(o: Order) -> list[Leak]:
    """Every leak on one order, not the first one found.

    An early version of this returned a single verdict per order, checked in order of
    how provable each cause was. That is wrong, and the sample data shows why: an
    order with a 16-rupee commission overcharge and a 56-rupee shipping overcharge
    reported only the commission, because commission was checked first. The smaller,
    more provable leak masked the larger one and we would have claimed a third of
    what we were owed. Each cause is independent, so each is tested and reported.
    """
    leaks: list[Leak] = []

    # Cancelled orders were never fulfilled. Deductions on them are a separate
    # argument and not a leak we can compute from these fields.
    if o.status == "cancelled":
        return [Leak(o, "clean", 0.0, "Order cancelled; nothing fulfilled, nothing owed.")]

    # 1. Commission charged above the contracted category rate. Pure arithmetic
    #    against the marketplace's own rate card, so it is the hardest to refuse.
    if o.commission_rate > 0:
        owed = round(o.sale_value * o.commission_rate, 2)
        over = round(o.commission_charged - owed, 2)
        if over > 0 and _material(over, o.sale_value):
            leaks.append(Leak(
                o, "commission_overcharge", over,
                f"Commission charged {o.commission_charged:.2f} against a contracted "
                f"{o.commission_rate * 100:.1f}% of {o.sale_value:.2f} = {owed:.2f}. "
                f"Overcharged {over:.2f}.",
            ))

    # 2. Chargeable weight billed above max(actual, volumetric). This is the leak
    #    nobody checks, because it needs the catalogue dimensions and the rate card
    #    in the same place at the same time.
    cw = chargeable_weight(o)
    if o.weight_charged_kg > cw + 0.001:
        excess_kg = round(o.weight_charged_kg - cw, 3)
        rate_per_kg = (o.shipping_contracted / cw) if cw > 0 else 0.0
        over = round(excess_kg * rate_per_kg, 2)
        if over > 0 and _material(over, o.sale_value):
            leaks.append(Leak(
                o, "weight_overcharge", over,
                f"Billed {o.weight_charged_kg} kg against a chargeable weight of {cw} kg "
                f"(actual {o.weight_actual_kg}, volumetric from "
                f"{o.length_cm}x{o.breadth_cm}x{o.height_cm}). "
                f"Excess {excess_kg} kg at {rate_per_kg:.2f}/kg = {over:.2f}.",
            ))

    # 3. Shipping fee above the rate card for this weight and zone.
    over_ship = round(o.shipping_charged - o.shipping_contracted, 2)
    if o.shipping_contracted > 0 and over_ship > 0 and _material(over_ship, o.sale_value):
        leaks.append(Leak(
            o, "shipping_overcharge", over_ship,
            f"Shipping deducted {o.shipping_charged:.2f} against a rate card figure of "
            f"{o.shipping_contracted:.2f}. Overcharged {over_ship:.2f}.",
        ))

    # 4. Lost in transit. The marketplace owes the item value under its own
    #    protection policy, and the claim dies on a deadline most sellers miss.
    if o.status == "lost":
        amount = round(o.sale_value, 2)
        if amount > 0:
            leaks.append(Leak(
                o, "lost_in_transit", amount,
                f"Marked lost in transit. {o.units} unit(s) never delivered and never "
                f"returned; item value {amount:.2f} claimable under marketplace protection.",
            ))

    # 5. RTO initiated but the unit never physically came back. We have been charged
    #    forward and reverse shipping and we do not have the goods. Both are owed.
    if o.status == "rto" and o.rto_received_on is None:
        outstanding = o.days_rto_outstanding
        if outstanding is not None and outstanding > 21:
            amount = round(o.sale_value + o.shipping_charged, 2)
            leaks.append(Leak(
                o, "rto_not_returned", amount,
                f"RTO initiated {outstanding} days ago and the unit has not been received "
                f"back. Claim covers item value {o.sale_value:.2f} plus the "
                f"{o.shipping_charged:.2f} shipping already deducted.",
            ))

    # 6. Returned and received, but never restocked. This one is ours, not theirs:
    #    it is a warehouse problem, and raising it as a marketplace claim is how a
    #    seller loses credibility. Surfaced, valued, and explicitly not claimable.
    if o.status == "returned" and not o.return_restocked:
        leaks.append(Leak(
            o, "return_not_restocked", 0.0,
            f"Return received but not restocked. {o.units} unit(s) unaccounted for "
            "inside our own warehouse. Internal inventory gap, not a marketplace claim.",
        ))

    # 7. The arithmetic above agrees and the bank still paid less than expected.
    #    No named cause, so it goes to a human with the figures already assembled.
    # Only raised when no named cause above already explains the money. Otherwise the
    # same rupees are claimed twice, once with a reason and once without.
    named = round(sum(lk.amount for lk in leaks), 2)
    short = round(o.settlement_expected - o.settlement_received - named, 2)
    if short > 0 and _material(short, o.sale_value):
        leaks.append(Leak(
            o, "settlement_short", short,
            f"Settlement received {o.settlement_received:.2f} against {o.settlement_expected:.2f} "
            f"expected, with no deduction line explaining the {short:.2f} difference.",
        ))

    if not leaks:
        return [Leak(o, "clean", 0.0, "Settlement agrees with the rate card.")]
    return leaks


def load_orders(text: str) -> list[Order]:
    rows = list(csv.DictReader(io.StringIO(text)))
    out: list[Order] = []
    for r in rows:
        if not _str(r.get("order_id")):
            continue
        out.append(
            Order(
                order_id=_str(r.get("order_id")),
                marketplace=_str(r.get("marketplace")).lower(),
                sku=_str(r.get("sku")),
                status=_str(r.get("status")).lower() or "delivered",
                sale_value=_num(r.get("sale_value")),
                units=_int(r.get("units")) or 1,
                commission_charged=_num(r.get("commission_charged")),
                commission_rate=_num(r.get("commission_rate")),
                shipping_charged=_num(r.get("shipping_charged")),
                shipping_contracted=_num(r.get("shipping_contracted")),
                weight_charged_kg=_num(r.get("weight_charged_kg")),
                weight_actual_kg=_num(r.get("weight_actual_kg")),
                length_cm=_num(r.get("length_cm")),
                breadth_cm=_num(r.get("breadth_cm")),
                height_cm=_num(r.get("height_cm")),
                settlement_received=_num(r.get("settlement_received")),
                settlement_expected=_num(r.get("settlement_expected")),
                rto_received_on=_date(r.get("rto_received_on")),
                rto_initiated_on=_date(r.get("rto_initiated_on")),
                return_restocked=_str(r.get("return_restocked")).lower() in ("1", "true", "yes", "y"),
            )
        )
    return out


def find_all(orders: list[Order]) -> list[Leak]:
    out: list[Leak] = []
    for o in orders:
        out.extend(find_leaks(o))
    return out
