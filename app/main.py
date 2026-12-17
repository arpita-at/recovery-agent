"""FastAPI wrapper. Returns a report and files nothing with anybody, ever.

The hard boundary of this service: it decides what is owed and by whom, assembles
the evidence list, and stops. No claim is filed, no email is sent, no credit note is
posted. A person approves every rupee that leaves this report.
"""
from __future__ import annotations

import hmac
import os
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

from .pipeline import run
from .settlement import load_orders
from .shortfall import load_lines, load_pods

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
MAX_BYTES = int(os.environ.get("RECOVERY_MAX_BYTES", 8 * 1024 * 1024))

# Row caps on top of the byte cap. Scoring is linear here, unlike an allocation
# engine, but a byte cap still lets a very large row count through and the report
# holds every claim in memory.
MAX_ROWS = int(os.environ.get("RECOVERY_MAX_ROWS", 100_000))

TOKEN = os.environ.get("RECOVERY_API_TOKEN")

app = FastAPI(
    title="recovery-agent",
    version="0.1.0",
    description="1P and 3P revenue recovery. Deterministic rules decide; nothing is filed automatically.",
)


def auth(authorization: str | None = Header(default=None)) -> None:
    """No token set means local use only. Set RECOVERY_API_TOKEN before exposing this."""
    if not TOKEN:
        return
    expected = f"Bearer {TOKEN}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="unauthorized")


async def _read(f: UploadFile | None) -> str:
    """Read at most MAX_BYTES, and refuse rather than absorb anything larger.

    Reading the whole upload and then checking its length is the wrong order: by the
    time the check runs the bytes are already in memory, so the cap protects nothing.
    Asking for one byte past the limit is enough to know the upload is too big without
    ever holding it.

    This is the last line of defence, not the first. Starlette has parsed the multipart
    body before this runs, so a deployment must also bound the request body at the
    reverse proxy. MAX_ROWS below bounds the work that follows.
    """
    if f is None:
        return ""
    data = await f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"file over {MAX_BYTES} bytes")
    return data.decode("utf-8", errors="replace")


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (Path(__file__).resolve().parent / "index.html").read_text()


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/sample")
def sample() -> JSONResponse:
    """The synthetic sample, scored. This is what the demo view renders."""
    return JSONResponse(
        run(
            load_lines((SAMPLES / "consignment_lines.csv").read_text()),
            load_pods((SAMPLES / "pods.csv").read_text()),
            load_orders((SAMPLES / "settlement_orders.csv").read_text()),
            on_hand=_all_evidence(),
        )
    )


def _all_evidence() -> set[str]:
    """The demo assumes every document is on hand, so that the view shows what the
    rules decided rather than what paperwork happens to be missing."""
    from .recovery import EVIDENCE, SETTLEMENT_EVIDENCE

    out: set[str] = set()
    for docs in EVIDENCE.values():
        out.update(docs)
    for docs in SETTLEMENT_EVIDENCE.values():
        out.update(docs)
    return out


@app.post("/api/report", dependencies=[Depends(auth)])
async def report(
    consignment_lines: UploadFile | None = File(default=None),
    pods: UploadFile | None = File(default=None),
    settlement_orders: UploadFile | None = File(default=None),
) -> JSONResponse:
    """Score any combination of the three inputs. 1P only, 3P only, or both."""
    lines_csv = await _read(consignment_lines)
    pods_csv = await _read(pods)
    orders_csv = await _read(settlement_orders)

    if not any((lines_csv, orders_csv)):
        raise HTTPException(
            status_code=400,
            detail="supply consignment_lines (1P), settlement_orders (3P), or both",
        )

    lines = load_lines(lines_csv) if lines_csv else []
    orders = load_orders(orders_csv) if orders_csv else []
    if len(lines) > MAX_ROWS or len(orders) > MAX_ROWS:
        raise HTTPException(status_code=413, detail=f"over {MAX_ROWS} rows")

    return JSONResponse(
        run(lines, load_pods(pods_csv) if pods_csv else {}, orders, on_hand=_all_evidence())
    )
