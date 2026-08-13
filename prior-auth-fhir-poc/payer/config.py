import os

CQL_ENGINE_BASE_URL = os.environ.get("CQL_ENGINE_BASE_URL", "http://localhost:8082")
# This payer's own externally-reachable base url -- used to build the Questionnaire/Library
# canonical urls (payer/questionnaires.py, payer/cql_libraries.py) and the mock SMART-on-FHIR
# server's `iss` (payer/smart_fhir.py). Override when the payer is reachable somewhere other
# than local dev (e.g. behind a tunnel).
PAYER_PUBLIC_BASE_URL = os.environ.get("PAYER_PUBLIC_BASE_URL", "http://localhost:8001")
# The DTR SMART app's own externally-reachable base url -- it runs as its own container
# (see dtr-app/), not served by the payer. Used only to build the card's `type: "smart"`
# link (payer/crd.py).
DTR_APP_PUBLIC_BASE_URL = os.environ.get("DTR_APP_PUBLIC_BASE_URL", "http://localhost:8003")
