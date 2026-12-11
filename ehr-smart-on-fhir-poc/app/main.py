import logging
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.agent import FHIR_STATE_KEY, build_agent
from app.smart.fhir import FhirClient, http_client
from app.smart.router import router as smart_router
from app.smart.session import (
    SESSION_ID_TO_SESSION_MAP,
    Session,
    require_patient,
    require_session,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="SMART on FHIR chatbot PoC")
app.include_router(smart_router)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ChatResponse(BaseModel):
    reply: str


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz", include_in_schema=False)
async def healthz() -> dict:
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    session: Annotated[Session, Depends(require_session)],
    client: Annotated[httpx.Client, Depends(http_client)],
) -> ChatResponse:
    """One-shot chat turn. No history: each request builds a fresh agent whose
    tools are bound to this session's token and patient."""
    patient_id = require_patient(session)
    agent = build_agent()
    fhir = FhirClient(
        client=client,
        iss=session.iss,
        access_token=session.access_token,
        patient_id=patient_id,
    )
    try:
        result = await agent.invoke_async(
            body.message, invocation_state={FHIR_STATE_KEY: fhir}
        )
    except Exception as exc:  # model or tool failure; keep the PoC debuggable
        log.exception("Agent run failed")
        raise HTTPException(status_code=502, detail="Agent error") from exc
    if fhir.expired:
        SESSION_ID_TO_SESSION_MAP.pop(session.id, None)
        raise HTTPException(status_code=401, detail="Session expired")
    return ChatResponse(reply=str(result))
