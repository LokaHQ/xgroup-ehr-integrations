"""
Pydantic models for the CDS Hooks wire format (https://cds-hooks.org/).

CDS Hooks is not a FHIR resource -- it's its own small JSON spec used here to
implement the CRD (Coverage Requirements Discovery) step: the EHR calls a
hook, the payer's CDS service responds with "cards" telling the clinician
whether prior authorization is required and, if so, where to find the DTR
Questionnaire that documents the requirement.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class CoverageInformation(BaseModel):
    """
    Simplified stand-in for the CRD IG's "coverage-information" card extension.
    Real IG has more fields (covered, documentation-needed, info-link, etc.);
    this POC keeps only what the DTR/PAS steps need to proceed.
    """

    covered: bool
    pa_needed: Literal["not-required", "required"] = Field(alias="pa-needed")
    questionnaire_url: str | None = Field(default=None, alias="questionnaireUrl")
    reason: str | None = None

    model_config = {"populate_by_name": True}


class Link(BaseModel):
    label: str
    url: str
    type: Literal["absolute", "smart"] = "absolute"
    appContext: str | None = None


class Source(BaseModel):
    label: str


class Card(BaseModel):
    summary: str
    indicator: Literal["info", "warning", "critical"]
    detail: str | None = None
    source: Source
    links: list[Link] = Field(default_factory=list)
    extension: dict[str, Any] = Field(default_factory=dict)


class CDSHooksResponse(BaseModel):
    cards: list[Card] = Field(default_factory=list)


class CDSHooksContext(BaseModel):
    userId: str
    patientId: str
    encounterId: str | None = None
    draftOrders: dict[str, Any]
    """FHIR Bundle (as dict) of draft ServiceRequest/MedicationRequest resources."""


class CDSHooksRequest(BaseModel):
    hook: Literal["order-select"] = "order-select"
    hookInstance: str
    context: CDSHooksContext
    fhirServer: str | None = None


class ServiceDescriptor(BaseModel):
    hook: str
    title: str
    description: str
    id: str
    prefetch: dict[str, str] = Field(default_factory=dict)


class DiscoveryResponse(BaseModel):
    services: list[ServiceDescriptor]
