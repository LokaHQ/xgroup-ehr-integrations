"""Small helpers for assembling/inspecting FHIR Bundles and $operations.

Kept intentionally minimal for this POC -- just enough Bundle/Parameters
plumbing to move resources between the provider and payer services in the
shapes the Da Vinci PAS IG expects (a Bundle of resources wrapped in a
Parameters.resource for the $submit operation).
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi.responses import JSONResponse
from fhir.resources.R4B.bundle import Bundle, BundleEntry
from fhir.resources.R4B.parameters import Parameters, ParametersParameter

FHIR_MEDIA_TYPE = "application/fhir+json"

# Marks a ClaimResponse as not-yet-final. Per the Da Vinci PAS IG, a pended
# decision still carries ClaimResponse.outcome = "complete" (the item-level
# X12 review-action code is what actually signals "pending review" -- see
# the IG's PractitionerRequestorPendingResponseExample). This extension is a
# POC stand-in for that item-level signal, simple enough for both services
# to check without modeling the real X12 review-action codesystem.
PENDED_EXTENSION_URL = "http://prior-auth-fhir-poc.local/fhir/StructureDefinition/pended"


def urn_uuid() -> str:
    return f"urn:uuid:{uuid.uuid4()}"


def make_bundle(resources: list[Any], bundle_type: str = "collection") -> Bundle:
    """Wrap a list of fhir.resources model instances in a Bundle, giving each
    a urn:uuid fullUrl so they can reference each other before persistence."""
    entries = []
    for resource in resources:
        entries.append(
            BundleEntry(
                fullUrl=urn_uuid(),
                resource=resource,
            )
        )
    return Bundle(type=bundle_type, entry=entries)


def bundle_resources_of_type(bundle: Bundle, resource_type: str) -> list[Any]:
    if not bundle.entry:
        return []
    return [
        e.resource
        for e in bundle.entry
        if e.resource is not None and e.resource.resource_type == resource_type
    ]


def wrap_bundle_in_parameters(bundle: Bundle) -> Parameters:
    """PAS $submit / $inquire operations take a Parameters resource with a
    single 'resource' parameter carrying the Bundle."""
    return Parameters(
        parameter=[ParametersParameter(name="resource", resource=bundle)]
    )


def unwrap_bundle_from_parameters(parameters: Parameters) -> Bundle:
    for param in parameters.parameter or []:
        if param.name == "resource" and param.resource is not None:
            return param.resource
    raise ValueError("Parameters resource did not contain a 'resource' parameter with a Bundle")


def fhir_response(resource: Any, status_code: int = 200) -> JSONResponse:
    """fhir.resources models are pydantic v1 (compat layer) under the hood,
    so FastAPI can't treat them as a response_model directly -- serialize
    via the model's own .json() (which knows FHIR-specific quirks like
    value[x] choice types) and hand Starlette the resulting dict."""
    return JSONResponse(
        content=json.loads(resource.json(exclude_none=True)),
        status_code=status_code,
        media_type=FHIR_MEDIA_TYPE,
    )
