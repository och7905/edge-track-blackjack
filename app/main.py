"""FastAPI 백엔드 서버 및 REST API."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.models import (
    CardInputRequest,
    PlayerActionRequest,
    ResetRequest,
    RulesUpdateRequest,
)
from app.shoe import BlackjackSession

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="EdgeTrack Blackjack",
    description="로컬 블랙잭 잔여 덱 추적 및 정밀 EV 기반 자동 진행 트레이닝 대시보드",
    version="1.1.0",
)

session = BlackjackSession()

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def read_index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="UI 파일을 찾을 수 없습니다.")
    return FileResponse(str(index_path))


@app.get("/api/state")
def get_state() -> dict:
    return session.get_state()


@app.post("/api/rules")
def update_rules(req: RulesUpdateRequest) -> dict:
    session.update_rules(req.model_dump(exclude_none=True))
    return session.get_state()


@app.post("/api/card")
def input_card(req: CardInputRequest) -> dict:
    try:
        resolved = session.add_card(req.card, req.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state = session.get_state()
    state["last_resolved_rank"] = resolved
    return state


@app.post("/api/action")
def perform_action(req: PlayerActionRequest) -> dict:
    try:
        session.perform_action(req.action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return session.get_state()


@app.post("/api/undo")
def undo_last() -> dict:
    desc = session.undo()
    state = session.get_state()
    state["undone_desc"] = desc
    return state


@app.post("/api/reset")
def reset_shoe(req: ResetRequest | None = None) -> dict:
    num_decks = req.num_decks if req else None
    session.reset_shoe(num_decks=num_decks)
    return session.get_state()
