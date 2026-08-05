"""EHR-side CDS Hooks client: fires the order-select hook against the payer's
CRD service when a provider places a draft order."""
from __future__ import annotations

import json
import uuid

import httpx
from fhir.resources.R4B.servicerequest import ServiceRequest

from provider.config import PAYER_BASE_URL
from shared.cds_hooks import CDSHooksResponse
from shared.fhir_utils import make_bundle


def build_draft_service_request(patient_id: str, code: str, display: str) -> ServiceRequest:
    return ServiceRequest(
        id=f"servicerequest-{uuid.uuid4().hex[:8]}",
        status="draft",
        intent="order",
        code={"coding": [{"system": "http://www.ama-assn.org/go/cpt", "code": code, "display": display}]},
        subject={"reference": f"Patient/{patient_id}"},
    )


async def fire_order_select(patient_id: str, service_request: ServiceRequest) -> CDSHooksResponse:
    draft_orders_bundle = make_bundle([service_request], bundle_type="collection")
    draft_orders = json.loads(draft_orders_bundle.json(exclude_none=True))

    hook_request = {
        "hook": "order-select",
        "hookInstance": str(uuid.uuid4()),
        "context": {
            "userId": "Practitioner/provider-1",
            "patientId": patient_id,
            "draftOrders": draft_orders,
        },
    }

    async with httpx.AsyncClient(base_url=PAYER_BASE_URL) as client:
        resp = await client.post("/cds-services/crd-order-select", json=hook_request)
        resp.raise_for_status()
        return CDSHooksResponse.model_validate(resp.json())
