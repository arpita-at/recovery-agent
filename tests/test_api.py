"""The API surface, and the promise that nothing is ever filed from here."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").json() == {"ok": True}


def test_index_renders():
    r = client.get("/")
    assert r.status_code == 200
    assert "recovery-agent" in r.text


def test_sample_report_has_both_sides():
    d = client.get("/api/sample").json()
    assert d["totals"]["consignment_lines"] == 10
    assert d["totals"]["settlement_orders"] == 10
    assert d["totals"]["recoverable_value"] > 0


def test_report_rejects_an_empty_submission():
    assert client.post("/api/report", files={}).status_code == 400


def test_report_accepts_1p_only():
    csv = (
        "consignment,channel,sku,invoice_qty,invoice_uom,unit_cost,grn_qty,grn_uom,grn_status,grn_date,units_per_case\n"
        "C1,amazon,S1,100,ea,10,90,ea,final,2026-12-10,0\n"
    )
    r = client.post("/api/report", files={"consignment_lines": ("l.csv", csv, "text/csv")})
    assert r.status_code == 200
    assert r.json()["totals"]["recoverable_claims"] == 1


def test_report_accepts_3p_only():
    csv = (
        "order_id,marketplace,sku,status,sale_value,units,commission_charged,commission_rate,"
        "shipping_charged,shipping_contracted,weight_charged_kg,weight_actual_kg,length_cm,breadth_cm,"
        "height_cm,settlement_received,settlement_expected,rto_received_on,rto_initiated_on,return_restocked\n"
        "O1,amazon,S1,delivered,1000,1,180,0.13,80,80,1,1,10,10,10,740,790,,,1\n"
    )
    r = client.post("/api/report", files={"settlement_orders": ("o.csv", csv, "text/csv")})
    assert r.status_code == 200
    assert r.json()["totals"]["recoverable_value"] > 0


def test_too_many_rows_is_refused():
    from app.main import MAX_ROWS
    head = ("consignment,channel,sku,invoice_qty,invoice_uom,unit_cost,grn_qty,"
            "grn_uom,grn_status,grn_date,units_per_case\n")
    rows = "".join(f"C{i},amazon,S{i},100,ea,10,90,ea,final,2026-12-10,0\n"
                   for i in range(MAX_ROWS + 1))
    r = client.post("/api/report", files={"consignment_lines": ("l.csv", head + rows, "text/csv")})
    assert r.status_code == 413
