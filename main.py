"""
ThinkNeuro ATS — public reference version.

This is a sanitized excerpt of our applicant-intake service. It demonstrates the
*plumbing* only:

  1. How we receive applicant payloads from our public intake websites via webhooks.
  2. How a single service exposes multiple endpoints so different intake forms
     (each on its own website) can route into the same backend.
  3. How every submission is written into a Google Sheet, with tabs and columns
     created on demand from whatever fields the payload contains.

Two webhook endpoints:
  POST /webhook/normal  – general program intake
  POST /webhook/hiring  – engineering-role intake (captures a resume URL too)

Each submission is routed into a tab for its program/cohort:

  "{program} ED"       – Early Decision
  "{program} RD"       – Regular Decision
  "{program} Fin Aid"  – applicant flagged needs_financial_aid

Financial aid (payload["needs_financial_aid"]) takes priority over the ED/RD
split. "{program}" comes from payload["cohort_name"]; ED vs RD comes from the
payload["ed"] boolean set by the intake site.

Sheet columns are built dynamically from whatever fields are in the incoming JSON
payload, so every program's own form fields show up automatically.

NOTE: applicant scoring/evaluation logic is intentionally omitted from this public
version — it lives in ThinkNeuro's private repository.
"""

import json
import logging
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse

from services.sheets_service import SheetsService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ats")

# All stored/logged timestamps use Pacific time (auto-adjusts PST/PDT).
PACIFIC_TZ = ZoneInfo("America/Los_Angeles")


def _now_pst() -> datetime:
    return datetime.now(PACIFIC_TZ)


app = FastAPI(title="ThinkNeuro ATS (public reference)", version="1.0.0")

sheets = SheetsService()


def _tab_name(program: str, category: str) -> str:
    return f"{program} {category}"


def _overwrite_existing_submission(program: str, category: str, submission_id: str) -> None:
    """
    A resubmission with the same submission_id replaces the old row instead of
    appending a duplicate.
    """
    if not submission_id:
        return
    tab = _tab_name(program, category)
    row_idx = sheets.find_submission_row(tab, submission_id)
    if row_idx:
        sheets.delete_row(tab, row_idx)
        logger.info("Overwrote submission_id=%s (was row %d in '%s')", submission_id, row_idx, tab)


# ── Structured per-ATS logging ────────────────────────────────────────────────
# Serverless function logs (stdout) are ephemeral and hard to query, so every
# webhook call also gets a row in a log tab, visible through /logs/{ats}.

LOG_TABS = {
    "normal": "Normal ATS Logs",
    "hiring": "Hiring ATS Logs",
}


def _log_event(ats: str, status: str, event: dict) -> None:
    row = {
        "Timestamp": _now_pst().isoformat(),
        "Status": status,  # "success" or "error"
        **event,
    }
    try:
        sheets.append_dynamic_row(LOG_TABS[ats], row)
    except Exception:
        logger.error("Failed to write log row for '%s': %s", ats, traceback.format_exc())


# ─────────────────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return JSONResponse(content={
        "status": "ok",
        "endpoints": {
            "normal_ats": "POST /webhook/normal",
            "hiring_ats": "POST /webhook/hiring",
        },
        "sheets": {
            "connected": sheets._spreadsheet is not None,
            "spreadsheet_id": sheets._spreadsheet_id or None,
        },
    })


@app.get("/tabs")
async def list_tabs():
    return JSONResponse(content={"tabs": sheets.list_tabs()})


@app.get("/logs")
async def logs_index():
    return JSONResponse(content={"available": {ats: tab for ats, tab in LOG_TABS.items()}})


@app.get("/logs/{ats}")
async def get_logs(ats: str, limit: int = 100):
    tab = LOG_TABS.get(ats)
    if not tab:
        raise HTTPException(status_code=404, detail=f"Unknown ATS '{ats}'. Valid: {list(LOG_TABS)}")
    rows = sheets.get_recent_rows(tab, limit=limit)
    return JSONResponse(content={"ats": ats, "tab": tab, "count": len(rows), "logs": rows})


@app.post("/debug/payload")
async def debug_payload(request: Request):
    """Echoes a posted JSON payload — handy while wiring up a new intake form."""
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return JSONResponse(content={"error": "invalid json"}, status_code=400)
    logger.info("DEBUG PAYLOAD: %s", json.dumps(payload, indent=2))
    return JSONResponse(content=payload)


# ── Normal ATS webhook ────────────────────────────────────────────────────────

@app.get("/webhook/normal")
async def normal_webhook_check():
    """Reachability sanity check — the real integration is POST with a JSON payload."""
    return JSONResponse(content={
        "status": "ok",
        "endpoint": "/webhook/normal",
        "method": "POST",
        "message": "Endpoint is reachable. Send a POST request with a JSON applicant payload.",
    })


@app.post("/webhook/normal")
async def normal_webhook(request: Request):
    """General program intake. Receives an applicant payload and files it into Sheets."""
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        _log_event("normal", "error", {
            "Error": "invalid_json",
            "Raw Body": raw.decode(errors="replace")[:2000],
        })
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    logger.info("Normal webhook received: %s", json.dumps(payload)[:2000])

    # Support both single submission and batch {"submissions": [...]}
    submissions = payload.get("submissions", [payload])
    results = []
    for sub in submissions:
        try:
            result = _process(sub)
            results.append(result)
            _log_event("normal", "success", {
                "Email": sub.get("user_email", ""),
                "Cohort Name": sub.get("cohort_name", ""),
                "Tab": result["tab"],
            })
        except Exception as exc:
            tb = traceback.format_exc()
            logger.error("Normal ATS error: %s", tb)
            results.append({"error": str(exc), "payload": str(sub)[:200]})
            _log_event("normal", "error", {
                "Email": sub.get("user_email", ""),
                "Cohort Name": sub.get("cohort_name", ""),
                "Error": str(exc),
                "Traceback": tb[:3000],
                "Payload Snippet": json.dumps(sub)[:1000],
            })

    return JSONResponse(content={"processed": len(results), "results": results})


# ── Hiring (engineering) ATS webhook ──────────────────────────────────────────

@app.get("/webhook/hiring")
async def hiring_webhook_check():
    """Reachability sanity check — the real integration is POST with a JSON payload."""
    return JSONResponse(content={
        "status": "ok",
        "endpoint": "/webhook/hiring",
        "method": "POST",
        "message": "Endpoint is reachable. Send a POST request with a JSON applicant payload.",
    })


@app.post("/webhook/hiring")
async def hiring_webhook(request: Request):
    """
    Engineering-role intake. Same intake→route→Sheets flow as /webhook/normal,
    exposed as a separate endpoint so a different intake website can post here.
    The payload additionally carries a resume URL.
    """
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        _log_event("hiring", "error", {
            "Error": "invalid_json",
            "Raw Body": raw.decode(errors="replace")[:2000],
        })
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    logger.info("Hiring webhook received: %s", json.dumps(payload)[:2000])

    submissions = payload.get("submissions", [payload])
    results = []
    for sub in submissions:
        try:
            result = _process(sub)
            results.append(result)
            _log_event("hiring", "success", {
                "Email": sub.get("user_email", ""),
                "Cohort Name": sub.get("cohort_name", ""),
                "Tab": result["tab"],
            })
        except Exception as exc:
            tb = traceback.format_exc()
            logger.error("Hiring ATS error: %s", tb)
            results.append({"error": str(exc), "payload": str(sub)[:200]})
            _log_event("hiring", "error", {
                "Email": sub.get("user_email", ""),
                "Cohort Name": sub.get("cohort_name", ""),
                "Error": str(exc),
                "Traceback": tb[:3000],
                "Payload Snippet": json.dumps(sub)[:1000],
            })

    return JSONResponse(content={"processed": len(results), "results": results})


# ─────────────────────────────────────────────────────────────────────────────
# Intake → route → Sheets
# ─────────────────────────────────────────────────────────────────────────────

def _process(payload: dict) -> dict:
    """
    Route one submission into a Google Sheet tab based on its program/cohort and
    ED / RD / Financial-Aid category, then append it as a row. The row is the raw
    payload plus a processing timestamp; the sheet header grows automatically to
    fit whatever fields the intake form sent.
    """
    processed_at = _now_pst().isoformat()

    program = str(payload.get("cohort_name") or "Unknown").strip() or "Unknown"
    is_ed = _truthy(payload.get("ed"))
    needs_fin_aid = _truthy(payload.get("needs_financial_aid"))

    if needs_fin_aid:
        category = "Fin Aid"
    else:
        category = "ED" if is_ed else "RD"

    row = dict(payload)
    row["Processed At"] = processed_at

    tab = _tab_name(program, category)
    _overwrite_existing_submission(program, category, payload.get("submission_id"))
    sheets.append_dynamic_row(tab, row)
    logger.info("ATS: %s → tab='%s'", payload.get("user_email"), tab)

    return {"tab": tab}


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in ("true", "yes", "1", "y")
    return bool(value)
