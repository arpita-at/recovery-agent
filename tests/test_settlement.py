"""3P settlement leakage, including the masking bug that one-verdict-per-order caused."""
from datetime import date, timedelta

import pytest

from app.settlement import Order, chargeable_weight, find_leaks


def order(**kw) -> Order:
    base = dict(
        order_id="O1", marketplace="amazon", sku="S1", status="delivered",
        sale_value=1000.0, units=1,
        commission_charged=130.0, commission_rate=0.13,
        shipping_charged=80.0, shipping_contracted=80.0,
        weight_charged_kg=1.0, weight_actual_kg=1.0,
        length_cm=10, breadth_cm=10, height_cm=10,
        settlement_received=790.0, settlement_expected=790.0,
        rto_received_on=None, rto_initiated_on=None, return_restocked=True,
    )
    base.update(kw)
    return Order(**base)


def causes(o: Order) -> set[str]:
    return {lk.leak_type for lk in find_leaks(o)}


def test_clean_order_raises_nothing():
    assert causes(order()) == {"clean"}


def test_commission_above_the_contracted_rate():
    leaks = find_leaks(order(commission_charged=180.0))
    assert "commission_overcharge" in {lk.leak_type for lk in leaks}
    assert next(lk for lk in leaks if lk.leak_type == "commission_overcharge").amount == pytest.approx(50.0)


def test_a_larger_leak_is_not_masked_by_a_smaller_one():
    """The regression this file exists for. Commission is checked before shipping, so
    a single-verdict implementation reported the 16 and lost the 56."""
    o = order(commission_charged=146.0, shipping_charged=140.0, shipping_contracted=84.0)
    found = causes(o)
    assert "commission_overcharge" in found
    assert "shipping_overcharge" in found
    assert round(sum(lk.amount for lk in find_leaks(o)), 2) == pytest.approx(72.0)


def test_volumetric_weight_beats_actual_when_the_box_is_large():
    o = order(length_cm=40, breadth_cm=30, height_cm=20, weight_actual_kg=1.0)
    assert chargeable_weight(o) == pytest.approx(4.8)


def test_weight_billed_above_chargeable_is_an_overcharge():
    o = order(weight_charged_kg=2.4, weight_actual_kg=1.0, length_cm=10, breadth_cm=10, height_cm=10)
    leaks = [lk for lk in find_leaks(o) if lk.leak_type == "weight_overcharge"]
    assert leaks and leaks[0].amount > 0


def test_billing_the_correct_chargeable_weight_is_not_a_leak():
    o = order(weight_charged_kg=4.8, length_cm=40, breadth_cm=30, height_cm=20,
              shipping_contracted=80.0, shipping_charged=80.0)
    assert "weight_overcharge" not in causes(o)


def test_lost_in_transit_claims_the_item_value():
    leaks = [lk for lk in find_leaks(order(status="lost")) if lk.leak_type == "lost_in_transit"]
    assert leaks and leaks[0].amount == pytest.approx(1000.0)


def test_rto_not_returned_only_after_the_grace_period():
    recent = order(status="rto", rto_initiated_on=date.today() - timedelta(days=5))
    assert "rto_not_returned" not in causes(recent)
    aged = order(status="rto", rto_initiated_on=date.today() - timedelta(days=40))
    assert "rto_not_returned" in causes(aged)


def test_rto_received_back_is_not_a_claim():
    o = order(status="rto", rto_initiated_on=date.today() - timedelta(days=40),
              rto_received_on=date.today() - timedelta(days=30))
    assert "rto_not_returned" not in causes(o)


def test_unrestocked_return_is_our_problem_and_carries_no_claim_value():
    leaks = [lk for lk in find_leaks(order(status="returned", return_restocked=False))
             if lk.leak_type == "return_not_restocked"]
    assert leaks and leaks[0].amount == 0.0
    assert not leaks[0].recoverable


def test_settlement_short_does_not_double_count_a_named_cause():
    """The named overcharge already explains the gap; a residual claim would bill twice."""
    o = order(commission_charged=180.0, settlement_received=740.0, settlement_expected=790.0)
    assert "settlement_short" not in causes(o)


def test_unexplained_settlement_gap_still_reaches_a_human():
    o = order(settlement_received=700.0, settlement_expected=790.0)
    assert "settlement_short" in causes(o)


def test_sub_rupee_rounding_is_not_a_leak():
    assert "commission_overcharge" not in causes(order(commission_charged=130.4))


def test_cancelled_order_is_out_of_scope():
    assert causes(order(status="cancelled", commission_charged=900.0)) == {"clean"}
