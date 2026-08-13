"""Mock payer service: CRD (CDS Hooks) + DTR (Questionnaire) + PAS ($submit)."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from payer.crd import router as crd_router
from payer.dtr import router as dtr_router
from payer.pas import router as pas_router
from payer.smart_fhir import router as smart_fhir_router

app = FastAPI(title="Mock Payer", version="0.1.0")

# The public CDS Hooks sandbox (https://sandbox.cds-hooks.org) calls a CDS service's
# /cds-services endpoints directly from the browser, cross-origin -- the CDS Hooks
# quickstart's own testing guidance is to allow this kind of open access first, and only
# layer on the CDS Hooks security model (OAuth) afterwards, which this POC doesn't model
# for any of its services. Wide open here for that same reason -- and it's also what lets
# the DTR SMART app (its own container, see dtr-app/) call this payer cross-origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(crd_router, tags=["CRD"])
app.include_router(dtr_router, tags=["DTR"])
app.include_router(pas_router, tags=["PAS"])
app.include_router(smart_fhir_router, tags=["SMART"])


@app.get("/health")
def health():
    return {"status": "ok", "service": "payer"}
