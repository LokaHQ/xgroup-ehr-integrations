"""
Minimal async FHIR R4 REST client for AWS HealthLake, SigV4-signed against the
default AWS credential chain (respects the AWS_PROFILE env var for local dev;
an instance/task role in a real deployment needs no code change).

Deals only in plain dicts, never fhir.resources models -- callers convert
to/from fhir.resources themselves (this module stays transport-focused, the
same split shared/fhir_utils.py keeps between Bundle plumbing and transport).

Reference: the AWS HealthLake dev guide's "Creating a FHIR resource" and
"Bundling FHIR resources" pages (SigV4 signing service name is "healthlake").
Verified live against a real datastore: GET (read + search), PUT
(create-as-update), DELETE, and POST transaction Bundles all confirmed
working with SigV4 auth under this profile's permissions.
"""
from __future__ import annotations

import json
from urllib.parse import urlencode

import boto3
import httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from shared.healthlake_config import HEALTHLAKE_DATASTORE_ENDPOINT, HEALTHLAKE_REGION

_SERVICE_NAME = "healthlake"
_FHIR_MEDIA_TYPE = "application/fhir+json"
_session = boto3.Session()


def _signed_headers(method: str, url: str, body: bytes | None) -> dict[str, str]:
    headers = {"Accept": _FHIR_MEDIA_TYPE}
    if body is not None:
        headers["Content-Type"] = _FHIR_MEDIA_TYPE
    request = AWSRequest(method=method, url=url, data=body, headers=headers)
    SigV4Auth(_session.get_credentials(), _SERVICE_NAME, HEALTHLAKE_REGION).add_auth(request)
    return dict(request.headers)


async def _request(method: str, url: str, body: dict | None = None) -> httpx.Response:
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = _signed_headers(method, url, payload)
    async with httpx.AsyncClient() as client:
        response = await client.request(method, url, content=payload, headers=headers, timeout=30.0)
    response.raise_for_status()
    return response


async def read(resource_type: str, resource_id: str) -> dict | None:
    """GET {resourceType}/{id}. Returns None on 404, matching the
    memory-backend fixtures' get_chart(...) -> None convention."""
    url = f"{HEALTHLAKE_DATASTORE_ENDPOINT}{resource_type}/{resource_id}"
    try:
        response = await _request("GET", url)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise
    return response.json()


async def search_all(resource_type: str, params: dict[str, str]) -> list[dict]:
    """GET {resourceType}?... and return every resource in the (first-page)
    searchset Bundle. Our per-patient searches always return a handful of
    resources -- well under one page -- so pagination isn't handled."""
    url = f"{HEALTHLAKE_DATASTORE_ENDPOINT}{resource_type}?{urlencode(params)}"
    response = await _request("GET", url)
    bundle = response.json()
    return [entry["resource"] for entry in bundle.get("entry", []) if "resource" in entry]


async def put(resource_type: str, resource_id: str, resource: dict) -> dict:
    """PUT {resourceType}/{id} -- create-as-update, idempotent."""
    url = f"{HEALTHLAKE_DATASTORE_ENDPOINT}{resource_type}/{resource_id}"
    response = await _request("PUT", url, resource)
    return response.json()


async def transaction(bundle: dict) -> dict:
    """POST a type=transaction Bundle to the data store root -- all-or-nothing."""
    response = await _request("POST", HEALTHLAKE_DATASTORE_ENDPOINT, bundle)
    return response.json()
