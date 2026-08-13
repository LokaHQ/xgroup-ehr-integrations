export function bundleResources(bundle) {
  return ((bundle && bundle.entry) || []).map((e) => e.resource).filter(Boolean);
}

export function decodeCql(library) {
  const attachment = (library.content || []).find((c) => c.contentType === "text/cql");
  return attachment ? atob(attachment.data) : "";
}

const INITIAL_EXPRESSION_URL = "http://hl7.org/fhir/uv/sdc/StructureDefinition/sdc-questionnaire-initialExpression";

export function initialExpressions(questionnaire) {
  const map = {};
  for (const item of questionnaire.item || []) {
    for (const ext of item.extension || []) {
      if (ext.url === INITIAL_EXPRESSION_URL && ext.valueExpression) {
        map[item.linkId] = { libraryUrl: ext.valueExpression.reference, expression: ext.valueExpression.expression };
      }
    }
  }
  return map;
}

// cql-engine sometimes serializes a FHIR-typed cast (e.g. `as FHIR.integer`) as a wrapper
// object ({value, id, extension}) rather than a plain value -- unlike a native
// System.Integer/Boolean result (e.g. from `weeks between`), which comes back plain.
// Unwrap defensively so either shape produces the right answer value.
export function unwrapCqlValue(value) {
  if (value !== null && typeof value === "object" && !Array.isArray(value) && "value" in value) {
    return value.value;
  }
  return value;
}
