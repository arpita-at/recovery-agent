"""End to end over the synthetic sample, and the report's own honesty metric."""
from datetime import date
from pathlib import Path

import pytest

from app.pipeline import run
from app.settlement import load_orders
from app.shortfall import load_lines, load_pods

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
TODAY = date(2026, 12, 17)

FULL_EVIDENCE = {
    "tax invoice", "signed POD", "channel GRN report", "PO copy",
    "signed POD with the exception noted", "carton manifest", "LR / AWB copy",
    "settlement report line", "contracted rate card", "order invoice",
    "catalogue dimensions", "weighbridge or packing slip", "settlement report",
    "bank credit advice", "carrier tracking showing no delivery",
    "marketplace claim form", "RTO initiation record",
    "inward register showing no receipt",
}


@pytest.fixture
def report():
    return run(
        load_lines((SAMPLES / "consignment_lines.csv").read_text()),
        load_pods((SAMPLES / "pods.csv").read_text()),
        load_orders((SAMPLES / "settlement_orders.csv").read_text()),
        on_hand=FULL_EVIDENCE,
        today=TODAY,
    )


def test_every_line_gets_exactly_one_cause(report):
    assert sum(report["cause_counts"].values()) == report["totals"]["consignment_lines"]


def test_the_report_declines_a_real_share_of_the_gaps_it_finds(report):
    """If this ever trends to zero the rules have stopped discriminating and the
    channel is about to stop trusting the claims we send it."""
    assert report["totals"]["declined_share"] > 0.2


def test_the_uom_mismatch_never_becomes_a_claim(report):
    refs = {c["reference"] for c in report["claims"]}
    assert "SO-88412/SKU-ALM-250G" not in refs


def test_an_expired_window_is_reported_and_not_filable(report):
    expired = [c for c in report["claims"] if c["expired"]]
    assert expired, "the sample carries one claim past its window on purpose"
    assert all(not c["filable"] for c in expired)


def test_claims_are_ranked_by_urgency_not_by_value(report):
    """A carrier claim with 3 days left must outrank patient marketplace claims
    that are smaller but have a month to run."""
    filable = [c for c in report["claims"] if c["filable"]]
    urgencies = [c["urgency_per_day"] for c in filable]
    assert urgencies == sorted(urgencies, reverse=True)


def test_defendants_are_split_not_merged(report):
    assert "channel" in report["owed_by"]
    assert "carrier" in report["owed_by"]


def test_missing_evidence_blocks_a_true_finding():
    """The finding is correct and the money is still not collectable today."""
    r = run(
        load_lines((SAMPLES / "consignment_lines.csv").read_text()),
        load_pods((SAMPLES / "pods.csv").read_text()),
        [],
        on_hand=set(),
        today=TODAY,
    )
    assert r["totals"]["recoverable_claims"] == 0
    assert r["totals"]["blocked_claims"] > 0


def test_empty_input_is_a_valid_empty_report():
    r = run([], {}, [], on_hand=set(), today=TODAY)
    assert r["totals"]["recoverable_value"] == 0
    assert r["claims"] == []
