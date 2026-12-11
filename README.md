# xgroup-ehr-integrations
The EHR integrations XGroup repo, where we will push our lab tests and discoveries

## Proofs of Concept

| POC | Description |
|-----|-------------|
| [`medplum/`](medplum/) | Experimenting with a local Medplum setup. |
| [`prior-auth-fhir-poc/`](prior-auth-fhir-poc/) | Mock EHR (provider) + payer services implementing the Da Vinci CRD -> DTR -> PAS prior-authorization workflow end to end, with DTR documentation prepopulated by a real CQL engine evaluating payer-authored CQL against the patient's chart. |
| [`ehr-smart-on-fhir-poc/`](ehr-smart-on-fhir-poc/) | Minimal implementation of the SMART on FHIR standard on top of a simple Strands-based chatbot that can access FHIR records, using the EHR launch type. |
