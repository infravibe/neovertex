"""FastAPI backend serving the operator console and the query/audit API.

Launch with:  uvicorn console.app:app --reload --port 8000
Console UI:   http://localhost:8000/
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from governance.config import get_settings
from governance.entry_point import GovernanceLayer
from governance.identity import IdentityNotFoundError
from governance.models import QueryRequest, QueryResult

app = FastAPI(title="Kestrel Governance Console", version="1.0.0")

_STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

_settings = get_settings()
_layer = GovernanceLayer(_settings)


@app.get("/")
def index():
    return FileResponse(str(_STATIC_DIR / "index.html"))


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/api/identities")
def list_identities():
    return [i.model_dump() for i in _layer.identity_resolver.list_all()]


@app.post("/api/query", response_model=QueryResult)
def submit_query(req: QueryRequest):
    strictness = req.strictness if req.strictness is not None else _settings.default_strictness
    try:
        result = _layer.handle_query(
            identity_id=req.identity_id,
            query=req.query,
            session_id=req.session_id,
            strictness=strictness,
        )
        return result
    except IdentityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/audit/{query_id}")
def get_audit(query_id: str):
    record = _layer.audit_logger.get(query_id)
    if record is None:
        raise HTTPException(status_code=404, detail="No audit record for that query_id")
    return record.model_dump()


@app.get("/api/audit")
def list_audit(session_id: str | None = None, limit: int = 50):
    if session_id:
        records = _layer.audit_logger.list_for_session(session_id)
    else:
        records = _layer.audit_logger.list_recent(limit=limit)
    return [r.model_dump() for r in records]


@app.get("/api/strictness")
def get_strictness():
    return {"strictness": _settings.default_strictness}
