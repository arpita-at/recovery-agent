"""The four ways a naive invoice-versus-GRN comparison raises a claim it should not."""
from datetime import date

import pytest

from app.classify import CARRIER, CHANNEL, NOBODY, classify
from app.shortfall import Line, Pod

CLEAN_POD = Pod("C1", 40, 40, "", date(2026, 11, 27))
SHORT_POD = Pod("C1", 50, 48, "2 ctn short at gate", date(2026, 11, 19))
DAMAGE_POD = Pod("C1", 20, 20, "box torn, contents wet", date(2026, 11, 19))


def line(**kw) -> Line:
    base = dict(
        consignment="C1", channel="amazon", sku="S1", invoice_qty=100, invoice_uom="ea",
        unit_cost=10.0, grn_qty=100, grn_uom="ea", grn_status="final",
        grn_date=date(2026, 12, 10), units_per_case=0,
    )
    base.update(kw)
    return Line(**base)


def test_case_pack_is_not_a_96_percent_short():
    """960 eaches invoiced, GRN says 40. That is 40 cases of 24, not a short."""
    f = classify(line(invoice_qty=960, grn_qty=40, grn_uom="cs", units_per_case=24), CLEAN_POD)
    assert f.cause == "uom_mismatch"
    assert f.claim_value == 0
    assert f.defendant == NOBODY


def test_blank_grn_is_not_a_zero_receipt():
    """The most expensive bug in the domain: blank means nothing was posted."""
    f = classify(line(grn_qty=None, grn_status="open", grn_date=None), CLEAN_POD)
    assert f.cause == "grn_not_recorded"
    assert f.claim_units == 0


def test_open_grn_does_not_claim_even_with_a_real_gap():
    """Quantities move until the channel closes the GRN. Claiming now spends the window."""
    f = classify(line(invoice_qty=300, grn_qty=276, grn_status="open"), CLEAN_POD)
    assert f.cause == "grn_open"
    assert f.claim_value == 0


def test_over_receipt_is_a_book_gap_never_money():
    f = classify(line(invoice_qty=180, grn_qty=192), CLEAN_POD)
    assert f.cause == "over_received"
    assert f.claim_value == 0


def test_cancelled_line_is_not_short():
    f = classify(line(invoice_qty=264, grn_qty=0, grn_status="cancelled"), CLEAN_POD)
    assert f.cause == "cancelled"
    assert f.claim_value == 0


def test_clean_pod_sends_the_claim_to_the_channel():
    f = classify(line(invoice_qty=480, grn_qty=456, unit_cost=286.0), CLEAN_POD)
    assert f.cause == "short_received"
    assert f.defendant == CHANNEL
    assert f.claim_units == 24
    assert f.claim_value == pytest.approx(6864.0)


def test_missing_boxes_send_the_same_gap_to_the_carrier():
    """Identical quantity gap, different defendant. The POD is the only discriminator."""
    f = classify(line(invoice_qty=600, grn_qty=540, unit_cost=74.5), SHORT_POD)
    assert f.cause == "transit_damage"
    assert f.defendant == CARRIER
    assert f.claim_units == 60


def test_damage_remark_without_missing_boxes_still_reaches_the_carrier():
    f = classify(line(invoice_qty=600, grn_qty=540), DAMAGE_POD)
    assert f.cause == "transit_damage"
    assert f.defendant == CARRIER


def test_no_pod_on_file_defaults_to_the_channel_and_says_so():
    f = classify(line(invoice_qty=600, grn_qty=540), None)
    assert f.cause == "short_received"
    assert "no POD on file" in f.reason


def test_partial_pack_factor_leaves_a_real_remainder():
    """38 cases of 24 is 912 against 960 invoiced: the factor explains most of it,
    and the 48-unit remainder is still a genuine short."""
    f = classify(line(invoice_qty=960, grn_qty=38, grn_uom="cs", units_per_case=24), CLEAN_POD)
    assert f.cause == "short_received"
    assert f.claim_units == 48


def test_matched_line_is_silent():
    assert classify(line(), CLEAN_POD).cause == "matched"
