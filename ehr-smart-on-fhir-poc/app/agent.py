import logging
import os
from typing import Any

from strands import Agent, tool
from strands.models.ollama import OllamaModel
from strands.types.tools import ToolContext

from app.smart.fhir import FhirClient

logger = logging.getLogger(__name__)

FHIR_STATE_KEY = "fhir"
_NO_CLIENT = {
    "error": (
        "No FHIR session is attached to this conversation. "
        "The caller must launch and authorize first."
    )
}

SYSTEM_PROMPT = """\
You are a clinical data assistant answering questions about one patient's
record on a live FHIR server. Use the tools to look up data instead of
guessing. Start by searching a resource type you expect to be relevant —
Condition, Observation, MedicationRequest, Procedure,
AllergyIntolerance, Immunization, Encounter, DiagnosticReport, CarePlan —
then narrow with the category, code, date, and status filters, and fetch
details with read_resource. If a search reports a total larger than the
results returned, you are seeing a truncated view: narrow the filters rather
than drawing conclusions. Cite resource ids and dates when reporting
findings, and say clearly when the record holds no answer.
"""


def _client(tool_context: ToolContext) -> FhirClient | None:
    client = tool_context.invocation_state.get(FHIR_STATE_KEY)
    return client if isinstance(client, FhirClient) else None


@tool(context=True)
def search_resources(
    resource_type: str,
    category: str | None = None,
    code: str | None = None,
    date: str | None = None,
    status: str | None = None,
    limit: int = 10,
    tool_context: ToolContext = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Search the patient's record on the FHIR server for one resource type.

    Always scoped to the patient this conversation was authorized for. The
    optional filters map to FHIR search parameters and are not valid on every
    resource type; if one is rejected, the error says so and you should retry
    without it or with a different one.

    Args:
        resource_type: FHIR resource type, e.g. "Condition", "Observation",
            "MedicationRequest", "Procedure", "AllergyIntolerance".
        category: Optional category filter, e.g. "laboratory",
            "social-history", "vital-signs".
        code: Optional code or code text, e.g. "Tobacco smoking status".
        date: Optional date filter, e.g. "2006" or "ge2020-01-01".
        status: Optional status filter, e.g. "final", "active".
        limit: Maximum number of results to return. Clamped server-side to
            50, regardless of what is requested.

    Returns:
        `{"total": n, "results": [...]}` where `total` is how many the server
        matched in all — if it exceeds the number returned, you are seeing a
        truncated view and should narrow the filters. Each result has
        `resourceType`, `id`, `date`, and `display`; use `read_resource` with
        an id for the full detail. On failure, `{"error": ...}`.
    """
    client = _client(tool_context)
    if client is None:
        return _NO_CLIENT
    return client.search(
        resource_type,
        category=category,
        code=code,
        date=date,
        status=status,
        limit=limit,
    )


@tool(context=True)
def read_resource(
    resource_type: str,
    resource_id: str,
    tool_context: ToolContext = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Read one full resource from the patient's record on the FHIR server.

    Args:
        resource_type: FHIR resource type, e.g. "Observation".
        resource_id: The resource id, as returned by search_resources.

    Returns:
        The full resource JSON with the narrative stripped, or
        `{"error": ...}` if it could not be read.
    """
    client = _client(tool_context)
    if client is None:
        return _NO_CLIENT
    return client.read(resource_type, resource_id)


def build_agent() -> Agent:
    """Build the chatbot agent with the live FHIR tools attached.

    Uses the Strands default model provider (Amazon Bedrock) unless
    OLLAMA_HOST is set, in which case it targets a local Ollama server
    running the model named by OLLAMA_MODEL (default: llama3.1).
    """
    model = None
    if ollama_host := os.environ.get("OLLAMA_HOST"):
        model = OllamaModel(
            host=ollama_host,
            model_id=os.environ.get("OLLAMA_MODEL", "llama3.1"),
        )
    return Agent(
        model=model,
        system_prompt=SYSTEM_PROMPT,
        tools=[search_resources, read_resource],
    )
