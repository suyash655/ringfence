"""Inbound messages (judge mode and webhooks), the message log and people."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ringfence import inbound
from ringfence.db import rows
from ringfence.routes._shared import paged
from ringfence.web import (
    current_user,
    get_db,
    page,
)

router = APIRouter(prefix="/api")


# ---- inbound messages (judge mode and webhooks) --------------------------------------------------


class InboundIn(BaseModel):
    sender_id: str = Field(min_length=2, max_length=40, description="judge mode: which persona is speaking")
    text: str = Field(min_length=1, max_length=2000)
    external_id: str | None = Field(default=None, max_length=80)


@router.post("/inbound/judge", status_code=202)
def inbound_judge(body: InboundIn, db=Depends(get_db), user=Depends(current_user)):
    return inbound.receive(
        db,
        user["district_id"],
        channel="judge",
        sender_id=body.sender_id,
        text=body.text,
        external_id=body.external_id,
    )


@router.get("/messages")
def list_messages(pg=Depends(page), db=Depends(get_db), user=Depends(current_user)):
    """Inbox and outbox. Inbound rows carry the guardrail flags of their event."""
    return paged(
        db,
        "SELECT m.*, CASE WHEN m.direction='in' THEN json_extract(e.payload_json, '$.flags') END AS flags FROM messages m"
        " LEFT JOIN events e ON e.id = m.event_id WHERE m.district_id=?",
        [user["district_id"]],
        pg,
        "m.created_at DESC, m.rowid DESC",
    )


@router.get("/people")
def list_people(db=Depends(get_db), user=Depends(current_user)):
    return {
        "items": rows(
            db,
            "SELECT id, name, role, channel, synthetic FROM people WHERE district_id=? AND deleted_at IS NULL ORDER BY role, name",
            (user["district_id"],),
        )
    }
