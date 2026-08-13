import { useState } from "react";
import { submitClaim } from "./api";

const PENDED_EXTENSION_URL = "http://prior-auth-fhir-poc.local/fhir/StructureDefinition/pended";

function displayName(patient) {
  const name = patient.name && patient.name[0];
  return name ? `${(name.given || []).join(" ")} ${name.family || ""}`.trim() : patient.id;
}

function buildClaim(patient, coverage, procedureCode, procedureCodeSystem, procedureDisplay) {
  return {
    resourceType: "Claim",
    id: `claim-${crypto.randomUUID().replace(/-/g, "").slice(0, 8)}`,
    status: "active",
    type: { coding: [{ system: "http://terminology.hl7.org/CodeSystem/claim-type", code: "professional" }] },
    use: "preauthorization",
    priority: { coding: [{ system: "http://terminology.hl7.org/CodeSystem/processpriority", code: "normal" }] },
    patient: { reference: `Patient/${patient.id}` },
    provider: { display: "Acme Medical Group" },
    insurer: { display: "Acme Payer" },
    created: new Date().toISOString(),
    insurance: [{ sequence: 1, focal: true, coverage: { reference: `Coverage/${coverage.id}` } }],
    item: [
      {
        sequence: 1,
        productOrService: {
          coding: [{ system: procedureCodeSystem, code: procedureCode, display: procedureDisplay }],
        },
      },
    ],
  };
}

function buildQuestionnaireResponse(questionnaire, patient, answers) {
  const items = (questionnaire.item || [])
    .map((item) => {
      const value = answers[item.linkId];
      if (value === undefined || value === "") return null;
      let answer;
      if (item.type === "boolean") answer = { valueBoolean: !!value };
      else if (item.type === "integer") answer = { valueInteger: parseInt(value, 10) };
      else answer = { valueString: String(value) };
      return { linkId: item.linkId, answer: [answer] };
    })
    .filter(Boolean);

  return {
    resourceType: "QuestionnaireResponse",
    id: `qr-${crypto.randomUUID().replace(/-/g, "").slice(0, 8)}`,
    questionnaire: questionnaire.url ? `${questionnaire.url}|${questionnaire.version || ""}` : `Questionnaire/${questionnaire.id}`,
    status: "completed",
    subject: { reference: `Patient/${patient.id}` },
    authored: new Date().toISOString(),
    item: items,
  };
}

function ItemInput({ item, value, onChange }) {
  if (item.type === "boolean") {
    return <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} />;
  }
  if (item.type === "integer") {
    return (
      <input
        type="number"
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value === "" ? undefined : parseInt(e.target.value, 10))}
      />
    );
  }
  return <input type="text" value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
}

export default function QuestionnaireForm({ payerBase, token, questionnaire, initialAnswers, patient, coverage }) {
  const [answers, setAnswers] = useState(initialAnswers);
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState(null);

  function setAnswer(linkId, value) {
    setAnswers((prev) => ({ ...prev, [linkId]: value }));
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setSubmitting(true);
    const questionnaireResponse = buildQuestionnaireResponse(questionnaire, patient, answers);
    try {
      const claim = buildClaim(
        patient,
        coverage,
        token.procedureCode,
        token.procedureCodeSystem,
        token.procedureDisplay
      );
      const claimResponse = await submitClaim(payerBase, claim, questionnaireResponse, patient, coverage);
      setResult({ questionnaireResponse, claimResponse });
    } catch (err) {
      setResult({ questionnaireResponse, error: err.message || String(err) });
    } finally {
      setSubmitting(false);
    }
  }

  const pended = (result?.claimResponse?.extension || []).some(
    (ext) => ext.url === PENDED_EXTENSION_URL && ext.valueBoolean
  );

  return (
    <div>
      <div className="banner">
        Patient: <strong>{displayName(patient)}</strong> ({patient.id})
      </div>
      <h2>{questionnaire.title || questionnaire.id}</h2>
      <form onSubmit={handleSubmit}>
        {(questionnaire.item || []).map((item) => (
          <div className="item" key={item.linkId}>
            <label>
              {item.text}
              {item.required ? " *" : ""}
            </label>
            <ItemInput item={item} value={answers[item.linkId]} onChange={(value) => setAnswer(item.linkId, value)} />
            {initialAnswers[item.linkId] !== undefined && (
              <div className="prepop">Prepopulated by CQL: {JSON.stringify(initialAnswers[item.linkId])}</div>
            )}
          </div>
        ))}
        <button type="submit" disabled={submitting}>
          Complete Documentation &amp; Submit
        </button>
      </form>

      {result && (
        <div id="result">
          <h3>QuestionnaireResponse</h3>
          <pre>{JSON.stringify(result.questionnaireResponse, null, 2)}</pre>
          {result.error && <p className="error">{result.error}</p>}
          {result.claimResponse && (
            <>
              <h3>Prior Authorization Decision</h3>
              <div className="banner">
                <strong>{result.claimResponse.disposition}</strong>
              </div>
              {pended && (
                <p className="prepop">
                  Pended: a real deployment would register a rest-hook Subscription here to learn the final outcome
                  asynchronously; this demo stops at the immediate response.
                </p>
              )}
              <pre>{JSON.stringify(result.claimResponse, null, 2)}</pre>
            </>
          )}
        </div>
      )}
    </div>
  );
}
