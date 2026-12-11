import logging
from dataclasses import dataclass
from typing import Any, Iterator

import httpx

logger = logging.getLogger(__name__)

_FHIR_JSON = "application/fhir+json"
_ID_MAX_LENGTH = 64
_CODE_FIELDS = ("code", "medicationCodeableConcept", "vaccineCode")
_DATE_FIELDS = (
    "effectiveDateTime",
    "onsetDateTime",
    "authoredOn",
    "occurrenceDateTime",
    "date",
    "recordedDate",
)
_PERIOD_FIELDS = ("period", "onsetPeriod", "effectivePeriod", "performedPeriod")
_LIMIT_FLOOR = 1
_LIMIT_CEILING = 50


def http_client() -> Iterator[httpx.Client]:
    """Yield the HTTP client used to talk to the FHIR/authorization server."""
    with httpx.Client(timeout=10.0, follow_redirects=True) as client:
        yield client


def _is_resource_type(value: str) -> bool:
    """True when `value` is a syntactically valid FHIR resource type name."""
    return value.isascii() and value.isalpha() and value[:1].isupper()


def _is_resource_id(value: str) -> bool:
    """True when `value` is a syntactically valid FHIR logical id."""
    return 0 < len(value) <= _ID_MAX_LENGTH and all(
        c.isascii() and (c.isalnum() or c in "-.") for c in value
    )


def _status_code(exc: httpx.HTTPError) -> int | None:
    """The HTTP status code carried by an httpx error, if any.

    Transport-level errors (timeouts, connection failures) have no response
    and return None.
    """
    response = getattr(exc, "response", None)
    return response.status_code if response is not None else None


def _belongs_to_patient(resource: dict[str, Any], patient_id: str) -> bool:
    """True unless `resource` explicitly identifies a different patient.

    Defense in depth for `read`: `search` scopes every request with
    `patient={patient_id}`, but a `read` targets a resource by id directly,
    so nothing stops the model from asking for someone else's resource by
    guessing or misusing an id. This checks the resource itself, rather than
    trusting the server to have enforced scoping.

    Args:
        resource: The resource as returned by the server.
        patient_id: The session's authorized patient id.

    Returns:
        False when the resource is a `Patient` other than `patient_id`, or
        carries a `subject`/`patient` reference to another patient. True
        otherwise, including for resources that carry neither field (e.g.
        Medication, Organization, Practitioner) since those are not
        patient-compartment resources.
    """
    if resource.get("resourceType") == "Patient":
        return resource.get("id") == patient_id
    for key in ("subject", "patient"):
        reference = resource.get(key)
        if isinstance(reference, dict) and "reference" in reference:
            return str(reference["reference"]).endswith(f"/{patient_id}")
    return True


def _resolve_date(resource: dict[str, Any]) -> Any:
    """Best-effort point-in-time date, falling back to a Period's `start`."""
    for field in _DATE_FIELDS:
        if field in resource:
            return resource[field]
    for field in _PERIOD_FIELDS:
        period = resource.get(field)
        if isinstance(period, dict) and period.get("start"):
            return period["start"]
    return None


def summarize(resource: dict[str, Any]) -> dict[str, Any]:
    """Reduce a resource to the compact form the agent sees in search results.

    Args:
        resource: A FHIR resource.

    Returns:
        Mapping with `resourceType`, `id`, a best-effort `date`, and a
        best-effort `display`. `date` and `display` are None when the
        resource carries neither in a recognised field. Never raises, even
        on malformed input (e.g. a `code` field holding a list, or a missing
        `resourceType`).
    """
    display = None
    for field in _CODE_FIELDS:
        value = resource.get(field)
        if not isinstance(value, dict):
            continue
        display = (
            value.get("text")
            or next(
                (c["display"] for c in value.get("coding", []) if "display" in c), None
            )
            or value.get("display")
        )
        if display:
            break
    return {
        "resourceType": resource.get("resourceType"),
        "id": resource.get("id"),
        "date": _resolve_date(resource),
        "display": display,
    }


@dataclass
class FhirClient:
    """Reads one authorized patient's data from a live FHIR server.

    Mutable rather than frozen because `expired` is set when the server
    rejects the access token; `/chat` reads it after the agent turn to
    translate an expired session into an HTTP 401.
    """

    client: httpx.Client
    iss: str
    access_token: str
    patient_id: str
    expired: bool = False

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a FHIR path, returning parsed JSON or raising for any failure.

        Args:
            path: Path relative to `iss`, e.g. "Patient/123".
            params: Query params to send.

        Returns:
            The decoded JSON body.

        Raises:
            httpx.HTTPStatusError: The server returned a non-2xx status.
            httpx.HTTPError: The request could not be completed.
        """
        response = self.client.get(
            f"{self.iss.rstrip('/')}/{path}",
            params=params,
            headers={
                "Accept": _FHIR_JSON,
                "Authorization": f"Bearer {self.access_token}",
            },
        )
        if response.status_code in (401, 403):
            self.expired = True
        response.raise_for_status()
        return response.json()

    def read(self, resource_type: str, resource_id: str) -> dict[str, Any]:
        """Read one resource in full, with the narrative stripped.

        Args:
            resource_type: FHIR resource type, e.g. "Observation".
            resource_id: The resource's logical id.

        Returns:
            The resource without its `text` narrative, or `{"error": ...}`
            when the read failed, the id was malformed, or the resource does
            not belong to this session's patient. Never raises: the agent
            has to be able to recover from a bad id.
        """
        if not _is_resource_type(resource_type):
            return {"error": f"{resource_type!r} is not a valid FHIR resource type."}
        if not _is_resource_id(resource_id):
            return {"error": f"{resource_id!r} is not a valid FHIR resource id."}
        try:
            resource = self._get(f"{resource_type}/{resource_id}")
        except httpx.HTTPError as exc:
            logger.warning(
                "read failed: resource_type=%s status=%s",
                resource_type,
                _status_code(exc),
            )
            return {"error": f"Could not read {resource_type}/{resource_id}: {exc}"}
        if not _belongs_to_patient(resource, self.patient_id):
            return {
                "error": (
                    f"{resource_type}/{resource_id} does not belong to the "
                    "authorized patient."
                )
            }
        resource.pop("text", None)
        return resource

    def search(
        self,
        resource_type: str,
        category: str | None = None,
        code: str | None = None,
        date: str | None = None,
        status: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Search one resource type within the authorized patient's record.

        Args:
            resource_type: FHIR resource type, e.g. "Condition".
            category: Optional `category` search param.
            code: Optional `code` search param.
            date: Optional `date` search param.
            status: Optional `status` search param.
            limit: Page size, sent as `_count`. Clamped to
                [`_LIMIT_FLOOR`, `_LIMIT_CEILING`].

        Returns:
            `{"total": int, "results": [summary, ...]}` where `total` is the
            server's untruncated match count, or `{"error": ...}` when the
            search failed. Never raises.
        """
        if not _is_resource_type(resource_type):
            return {"error": f"{resource_type!r} is not a valid FHIR resource type."}
        if resource_type == "Patient":
            resource = self.read("Patient", self.patient_id)
            if "error" in resource:
                return resource
            return {"total": 1, "results": [summarize(resource)]}

        limit = max(_LIMIT_FLOOR, min(limit, _LIMIT_CEILING))
        params: dict[str, Any] = {"patient": self.patient_id, "_count": limit}
        for name, value in (
            ("category", category),
            ("code", code),
            ("date", date),
            ("status", status),
        ):
            if value is not None:
                params[name] = value

        try:
            bundle = self._get(resource_type, params=params)
        except httpx.HTTPError as exc:
            logger.warning(
                "search failed: resource_type=%s status=%s",
                resource_type,
                _status_code(exc),
            )
            return {"error": f"Could not search {resource_type}: {exc}"}

        entries = bundle.get("entry") or []
        return {
            "total": bundle.get("total", len(entries)),
            "results": [summarize(e["resource"]) for e in entries],
        }
