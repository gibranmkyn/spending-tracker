"""Family Financials webapp — FastAPI + Jinja2 + HTMX."""
from __future__ import annotations

# Load .env before importing project modules — parsers/bri.py and
# app/ai_suggest.py both read env vars at import time.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import shutil
import tempfile
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates

from app.state import ROOT, state
from app import db as _db
from app import importers as _importers
from app import ai_suggest, rules as _rules
from report import _fmt_idr, build_report_context
from categorize import load_rules, UNCATEGORIZED

TEMPLATE_DIR = ROOT / "templates"


@asynccontextmanager
async def _lifespan(app: FastAPI):
    state.load(ROOT / "data")
    print(f"Loaded {len(state.transactions)} transactions, "
          f"{len(state.categories)} categories from {ROOT}")
    yield


app = FastAPI(title="Family Financials", lifespan=_lifespan)

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
templates.env.filters["idr"] = _fmt_idr


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    ctx = build_report_context(state.transactions, state.audits, webapp_mode=True)
    ctx["all_category_names"] = state.categories  # for the inline-edit dropdown
    ctx["today"] = date.today().isoformat()       # default for the Add form's date input
    return templates.TemplateResponse(request, "report.html.j2", ctx)


# ---------------------------------------------------------------------------
# HTMX endpoints — inline category edit
# ---------------------------------------------------------------------------

@app.get("/tx/{tx_id}/category-edit", response_class=HTMLResponse)
def category_edit(tx_id: str, request: Request) -> HTMLResponse:
    """Return the row with the category cell as a <select>."""
    tx = state.get(tx_id)
    if tx is None:
        raise HTTPException(status_code=404, detail="transaction not found")
    return templates.TemplateResponse(
        request,
        "partials/tx_row.html.j2",
        {
            "tx": _row_view(tx),
            "categories": state.categories,
            "editing": True,
        },
    )


@app.get("/tx/{tx_id}/view", response_class=HTMLResponse)
def view_row(tx_id: str, request: Request) -> HTMLResponse:
    """Return the row read-only — used to cancel an in-progress category edit."""
    tx = state.get(tx_id)
    if tx is None:
        raise HTTPException(status_code=404, detail="transaction not found")
    return templates.TemplateResponse(
        request,
        "partials/tx_row.html.j2",
        {
            "tx": _row_view(tx),
            "categories": state.categories,
            "editing": False,
        },
    )


@app.post("/reload-categories")
def reload_categories(request: Request):
    """Re-read categories.yaml and re-apply rules. Manual overrides preserved."""
    rules = load_rules(str(ROOT / "categories.yaml"))
    processed, changed = _db.recategorize_rule_rows(rules)
    all_cats = state.categories  # reads from DB
    manual = sum(
        1 for r in state.transactions if r.get("category_source") == "manual"
    )

    summary = {
        "rule_rows_processed": processed,
        "categories_changed": changed,
        "manual_preserved": manual,
        "total_categories": len(all_cats),
    }

    # If called from HTMX, force a full page refresh so all aggregates re-render.
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return summary


@app.post("/tx/{tx_id}/category", response_class=HTMLResponse)
def category_update(tx_id: str, request: Request, category: str = Form(...)) -> HTMLResponse:
    """Update the category and return the read-only row (HTMX swap target).

    If the row was previously `❓ uncategorized` and Gemini is configured, we
    also ask for a regex-rule suggestion and return an OOB toast next to the row.
    """
    prev = state.get(tx_id)
    prev_category = prev["category"] if prev else None

    tx = state.set_category(tx_id, category)
    if tx is None:
        raise HTTPException(status_code=400, detail="invalid transaction or category")

    suggestion_ctx = None
    if prev_category == UNCATEGORIZED and ai_suggest.is_enabled():
        suggestion_ctx = _maybe_suggest_rule(tx, category)

    return templates.TemplateResponse(
        request,
        "partials/tx_row.html.j2",
        {
            "tx": _row_view(tx),
            "categories": state.categories,
            "editing": False,
            "suggestion": suggestion_ctx,
        },
    )


@app.post("/rules/apply/{sid}", response_class=HTMLResponse)
def rules_apply(sid: str, request: Request) -> Response:
    """Append the suggested rule to categories.yaml, recategorize, refresh."""
    sugg = _db.get_suggestion(sid)
    if sugg is None or sugg["status"] != "pending":
        raise HTTPException(status_code=404, detail="suggestion not found or already decided")

    _rules.append_rule(
        ROOT / "categories.yaml",
        pattern=sugg["pattern"],
        category=sugg["category"],
    )
    rules = load_rules(str(ROOT / "categories.yaml"))
    _db.recategorize_rule_rows(rules)
    _db.set_suggestion_status(sid, "accepted")

    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return Response(status_code=200)


@app.post("/rules/dismiss/{sid}", response_class=HTMLResponse)
def rules_dismiss(sid: str) -> HTMLResponse:
    """Dismiss a suggestion. Returns empty body so HTMX OOB swap clears the toast."""
    _db.set_suggestion_status(sid, "dismissed")
    return HTMLResponse(
        '<div id="ai-suggestion-toast" hx-swap-oob="true"></div>'
    )


def _maybe_suggest_rule(tx: dict, chosen_category: str) -> dict | None:
    """Generate, validate, persist a Gemini suggestion. Returns toast context or None."""
    uncategorized = [
        r["description"] for r in state.transactions
        if r["category"] == UNCATEGORIZED and r["id"] != tx["id"]
    ]
    result = ai_suggest.suggest_rule(
        description=tx["description"],
        chosen_category=chosen_category,
        available_categories=state.categories,
        sample_uncategorized=uncategorized,
    )
    if result is None:
        return None

    match_count = ai_suggest.count_matches(result["pattern"], uncategorized)
    sid = _db.insert_suggestion(
        tx_id=tx["id"],
        pattern=result["pattern"],
        category=result["category"],
        reasoning=result["reasoning"],
        match_count=match_count,
    )
    return {
        "id": sid,
        "pattern": result["pattern"],
        "category": result["category"],
        "reasoning": result["reasoning"],
        "match_count": match_count,
    }


# ---------------------------------------------------------------------------
# Manual transactions — user-entered spending. Persisted to
# data/manual_transactions.json so entries survive restart.
# ---------------------------------------------------------------------------

@app.post("/transactions", response_class=HTMLResponse)
def add_transaction(
    request: Request,
    date: str = Form(...),
    description: str = Form(...),
    amount_idr: float = Form(...),
    category: str = Form(...),
) -> HTMLResponse:
    """Append a manual transaction; return the rendered row for HTMX swap."""
    try:
        row = state.add_manual(
            date=date,
            description=description,
            amount_idr=amount_idr,
            category=category,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return templates.TemplateResponse(
        request,
        "partials/tx_row.html.j2",
        {
            "tx": _row_view(row),
            "categories": state.categories,
            "editing": False,
        },
    )


@app.delete("/transactions/{tx_id}")
def delete_transaction(tx_id: str) -> Response:
    if not state.remove_manual(tx_id):
        raise HTTPException(status_code=404, detail="manual transaction not found")
    # Empty body → HTMX outerHTML swap removes the row.
    return Response(status_code=200, content="")


# ---------------------------------------------------------------------------
# Ingest — file upload, preview, commit
# ---------------------------------------------------------------------------

_PREVIEW_LIMIT = 25


@app.get("/ingest", response_class=HTMLResponse)
def ingest_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "ingest.html.j2", {})


@app.post("/ingest/upload", response_class=HTMLResponse)
async def ingest_upload(
    request: Request,
    source_type: str = Form(...),
    file: UploadFile = File(...),
) -> HTMLResponse:
    """Parse the uploaded file, stage the result, return a preview fragment."""
    suffix = Path(file.filename or "upload").suffix or ".bin"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        shutil.copyfileobj(file.file, tmp)

    try:
        staged = _importers.stage_file(tmp_path, file.filename or "upload", source_type)
    finally:
        tmp_path.unlink(missing_ok=True)

    ctx = _preview_ctx(staged)
    return templates.TemplateResponse(request, "partials/ingest_preview.html.j2", ctx)


@app.post("/ingest/commit", response_class=HTMLResponse)
def ingest_commit(request: Request) -> HTMLResponse:
    staged = _importers.commit_pending()
    if staged is None:
        return HTMLResponse("<p>Nothing to commit.</p>")

    count = len(staged.rows_to_insert)
    replaced = len(staged.db_rows_to_delete)

    msg = f"<div class='preview__success'>"
    msg += f"<strong>Committed.</strong> {count} row{'s' if count != 1 else ''} added"
    if replaced:
        msg += f", {replaced} old CC row{'s' if replaced != 1 else ''} replaced"
    msg += f". <a href='/'>View report →</a></div>"
    return HTMLResponse(msg)


@app.post("/ingest/cancel", response_class=HTMLResponse)
def ingest_cancel(request: Request) -> HTMLResponse:
    _importers.clear_pending()
    return HTMLResponse("")


@app.post("/ingest/reject-match", response_class=HTMLResponse)
def ingest_reject_match(
    request: Request,
    cc_tx_id: str = Form(...),
    order_id: str = Form(...),
) -> HTMLResponse:
    """Remove a proposed CC↔marketplace match; keep CC row, drop marketplace items."""
    _importers.reject_match(cc_tx_id, order_id)
    staged = _importers.get_pending()
    if staged is None:
        return HTMLResponse("")
    return templates.TemplateResponse(
        request,
        "partials/match_list.html.j2",
        {"proposed_matches": staged.proposed_matches},
    )


# ---------------------------------------------------------------------------
# Review page — CC rows with marketplace keywords but no marketplace match
# ---------------------------------------------------------------------------

@app.get("/review", response_class=HTMLResponse)
def review_page(request: Request) -> HTMLResponse:
    rows = _db.get_unmatched_marketplace_cc_rows()
    return templates.TemplateResponse(
        request, "review.html.j2",
        {"rows": rows},
    )


@app.post("/review/standalone/{tx_id}", response_class=HTMLResponse)
def review_standalone(tx_id: str, request: Request) -> HTMLResponse:
    """Mark a CC row as standalone (no marketplace order — dismiss from review queue)."""
    _db.save_match_decision(tx_id, "", "standalone")
    return HTMLResponse("")  # HTMX outerHTML swap removes the card


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _preview_ctx(staged: _importers.StagedImport) -> dict:
    rows = staged.rows_to_insert
    spend_rows = [r for r in rows if float(r.get("amount_idr", 0)) > 0]
    return {
        "file_name": staged.file_name,
        "error": staged.error,
        "already_imported": staged.already_imported,
        "already_imported_on": staged.already_imported_on,
        "rows_count": len(rows),
        "total_idr": sum(float(r.get("amount_idr", 0)) for r in spend_rows),
        "uncat_count": sum(1 for r in rows if r.get("category") == "❓ uncategorized"),
        "replace_count": len(staged.db_rows_to_delete),
        "dropped_count": staged.rows_dropped_count,
        "preview_rows": rows[:_PREVIEW_LIMIT],
        "preview_limit": _PREVIEW_LIMIT,
        "proposed_matches": staged.proposed_matches,
    }


def _row_view(tx: dict) -> dict:
    """Project a state row into the shape the row partial expects.

    Mirrors the per-tx dict produced by build_report_context, but for a single row
    and without recomputing the search blob (filtering re-runs after htmx:afterSwap).
    """
    desc = str(tx["description"])
    category = str(tx["category"])
    # The merchant_norm field is computed during context build; for a single-row view
    # we only need it as part of the search blob. Keep it simple.
    from report import normalize_merchant
    merchant_norm = normalize_merchant(desc)
    search_blob = f"{desc} {category} {merchant_norm}".lower()
    return {
        "id": tx["id"],
        "date": str(tx["date"])[:10],
        "ym": str(tx["date"])[:7],
        "description": desc,
        "merchant_norm": merchant_norm,
        "category": category,
        "category_source": tx.get("category_source", "rule"),
        "source": tx.get("source", ""),
        "amount_idr": float(tx["amount_idr"]),
        "search_blob": search_blob,
    }
