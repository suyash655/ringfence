"""SIMULATED partner agent: a water-and-sanitation NGO's agent that talks to RingFence over A2A.

It is a real A2A client (official `a2a-sdk`): it fetches RingFence's public agent card, then sends
JSON-RPC calls with its partner key. Everything it says is scripted DEMO content; no real
organisation, person or patient is involved.

Run it against any RingFence server (separate process, real network):
    uv run python scripts/partner_agent.py --url http://127.0.0.1:8000 --key rfp_...
The console's "Run partner agent" button runs the same code against its own server.
"""

from __future__ import annotations

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import new_data_part, new_text_message
from a2a.types import Role, SendMessageRequest, TaskState
from google.protobuf.json_format import MessageToDict

NAME = "Beira WASH partner agent (SIMULATED)"

# What the partner's own field volunteers "reported" (scripted, synthetic).
SCRIPT: list[dict] = [
    {
        "skill": "report_case",
        "text": "Water-point volunteer: a woman about 30 has acute watery diarrhoea, rice-water stools since this morning, "
        "and is very weak. She lives near the market in Munhava.",
    },
    {
        "skill": "report_case",
        "text": "Water-point volunteer: boy 4 years, watery diarrhoea and vomiting, sunken eyes. Family uses the "
        "Munhava standpipe.",
        "gps": {"lat": -19.8079, "lon": 34.8571, "accuracy_m": 12},
    },
    {"skill": "ring_status", "text": "status"},
]


def _state(task) -> str:
    return TaskState.Name(task.status.state).removeprefix("TASK_STATE_").lower()


async def run(base_url: str, key: str, script: list[dict] | None = None, *, transport=None) -> list[dict]:
    """Returns one entry per call: what was sent, the task state, RingFence's reply and its data."""
    log: list[dict] = []
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {key}"}, timeout=90.0, transport=transport
    ) as hc:
        card = await A2ACardResolver(httpx_client=hc, base_url=base_url).get_agent_card()
        log.append({"step": "discover", "agent": card.name, "skills": [s.id for s in card.skills],
                    "endpoint": card.supported_interfaces[0].url})  # fmt: skip
        client = await create_client(agent=card, client_config=ClientConfig(streaming=False, httpx_client=hc))
        try:
            for item in script or SCRIPT:
                msg = new_text_message(item["text"], role=Role.ROLE_USER)
                msg.metadata.update({"skill": item["skill"]})
                if item.get("gps"):
                    msg.parts.append(new_data_part(item["gps"]))
                entry: dict = {"step": item["skill"], "sent": item["text"], "gps": item.get("gps")}
                async for resp in client.send_message(SendMessageRequest(message=msg)):
                    if resp.HasField("task"):
                        t = resp.task
                        entry["task_id"] = t.id
                        entry["state"] = _state(t)
                        if t.status.HasField("message"):
                            entry["reply"] = " ".join(p.text for p in t.status.message.parts if p.text)
                        entry["data"] = [
                            MessageToDict(p.data) for a in t.artifacts for p in a.parts if p.HasField("data")
                        ]
                    elif resp.HasField("message"):
                        entry["reply"] = " ".join(p.text for p in resp.message.parts if p.text)
                log.append(entry)
        finally:
            await client.close()
    return log
