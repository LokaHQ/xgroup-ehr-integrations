"""Mock payer service: CRD (CDS Hooks) + DTR (Questionnaire) + PAS ($submit)."""
from fastapi import FastAPI

from payer.crd import router as crd_router
from payer.dtr import router as dtr_router
from payer.pas import router as pas_router

app = FastAPI(title="Mock Payer", version="0.1.0")

app.include_router(crd_router, tags=["CRD"])
app.include_router(dtr_router, tags=["DTR"])
app.include_router(pas_router, tags=["PAS"])


@app.get("/health")
def health():
    return {"status": "ok", "service": "payer"}
