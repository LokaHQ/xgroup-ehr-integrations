import os

PAYER_BASE_URL = os.environ.get("PAYER_BASE_URL", "http://localhost:8001")
CQL_ENGINE_BASE_URL = os.environ.get("CQL_ENGINE_BASE_URL", "http://localhost:8082")
# Where the payer should push its rest-hook Subscription notifications for
# pended claims (POST {PROVIDER_BASE_URL}/pas-updates) -- see provider/pas_client.py.
PROVIDER_BASE_URL = os.environ.get("PROVIDER_BASE_URL", "http://localhost:8000")
