import os

# "memory" (default) keeps every fixture/claim in-process, exactly as before --
# no AWS dependency, used by docker-compose, the README walkthrough, and
# tests/test_flow.py. "healthlake" reads/writes patient charts and submitted
# claims against a real AWS HealthLake FHIR R4 data store instead -- see
# README.md's "Running against real AWS HealthLake" section.
DATA_BACKEND = os.environ.get("DATA_BACKEND", "memory")

# e.g. https://healthlake.us-east-1.amazonaws.com/datastore/<datastore-id>/r4/
HEALTHLAKE_DATASTORE_ENDPOINT = os.environ.get("HEALTHLAKE_DATASTORE_ENDPOINT", "")
HEALTHLAKE_REGION = os.environ.get("HEALTHLAKE_REGION", "us-east-1")
