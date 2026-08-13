import { useEffect, useRef, useState } from "react";
import { startLaunch, exchangeCode, fetchJson, fetchQuestionnairePackage, evaluateCql } from "./api";
import { bundleResources, decodeCql, initialExpressions, unwrapCqlValue } from "./cql";
import QuestionnaireForm from "./QuestionnaireForm";

// Fixed to match payer/smart_patient_data.py's ANCHOR_DATE, same as every other CQL
// evaluation in this POC -- keeps results reproducible regardless of the real date.
const EVALUATION_DATE = "2026-08-01";

async function loadAndRender(iss, token) {
  const payerBase = iss.replace(/\/fhir\/?$/, "");

  const [patientBundle, coverageBundle, conditionBundle, procedureBundle, observationBundle] = await Promise.all([
    fetchJson(`${iss}/Patient?patient=${token.patient}`, token.access_token),
    fetchJson(`${iss}/Coverage?patient=${token.patient}`, token.access_token),
    fetchJson(`${iss}/Condition?patient=${token.patient}`, token.access_token),
    fetchJson(`${iss}/Procedure?patient=${token.patient}`, token.access_token),
    fetchJson(`${iss}/Observation?patient=${token.patient}`, token.access_token),
  ]);

  const patient = bundleResources(patientBundle)[0];
  const coverage = bundleResources(coverageBundle)[0];
  const chartResources = [
    patient,
    ...bundleResources(conditionBundle),
    ...bundleResources(procedureBundle),
    ...bundleResources(observationBundle),
  ];

  if (!token.questionnaireCanonical) {
    throw new Error(
      "No Questionnaire mapped for this launch (missing appContext) -- launch this app from the CRD card, not directly."
    );
  }

  const questionnairePackage = await fetchQuestionnairePackage(payerBase, coverage, token.questionnaireCanonical);
  const packageResources = bundleResources(questionnairePackage);
  const questionnaire = packageResources.find((r) => r.resourceType === "Questionnaire");
  const libraries = packageResources.filter((r) => r.resourceType === "Library");

  const expressions = initialExpressions(questionnaire);
  const libraryTextByUrl = {};
  for (const library of libraries) libraryTextByUrl[library.url] = decodeCql(library);

  const resultsByLibrary = {};
  for (const [url, cqlText] of Object.entries(libraryTextByUrl)) {
    resultsByLibrary[url] = await evaluateCql(payerBase, cqlText, EVALUATION_DATE, chartResources);
  }

  const answers = {};
  for (const [linkId, { libraryUrl, expression }] of Object.entries(expressions)) {
    const results = resultsByLibrary[libraryUrl];
    if (results && results[expression] !== null && results[expression] !== undefined) {
      answers[linkId] = unwrapCqlValue(results[expression]);
    }
  }

  return { payerBase, token, questionnaire, answers, patient, coverage };
}

export default function App() {
  const [status, setStatus] = useState("loading"); // redirecting | exchanging | loading | ready | error
  const [error, setError] = useState(null);
  const [data, setData] = useState(null);
  const ranOnce = useRef(false);

  useEffect(() => {
    // Guards against a double-invoke in dev (e.g. React.StrictMode) re-using an
    // already-consumed, single-use authorization code against the OAuth token endpoint.
    if (ranOnce.current) return;
    ranOnce.current = true;

    (async () => {
      const params = new URLSearchParams(window.location.search);
      const code = params.get("code");
      const state = params.get("state");
      const iss = params.get("iss");
      const launch = params.get("launch");

      try {
        if (code) {
          setStatus("exchanging");
          const savedIss = sessionStorage.getItem("dtr.iss");
          const token = await exchangeCode(savedIss, code, state);
          setStatus("loading");
          setData(await loadAndRender(savedIss, token));
          setStatus("ready");
          return;
        }

        if (iss && launch) {
          setStatus("redirecting");
          startLaunch(iss, launch);
          return;
        }

        throw new Error(
          "Missing launch context: expected ?iss=...&launch=... in the URL. Launch this app from a CDS Hooks card, not directly."
        );
      } catch (e) {
        setError(e.message || String(e));
        setStatus("error");
      }
    })();
  }, []);

  return (
    <div>
      <h1>DTR Documentation</h1>
      {status === "redirecting" && <p>Redirecting to authorize&hellip;</p>}
      {status === "exchanging" && <p>Exchanging authorization code&hellip;</p>}
      {status === "loading" && <p>Loading patient chart and Questionnaire package&hellip;</p>}
      {status === "error" && <p className="error">{error}</p>}
      {status === "ready" && data && (
        <QuestionnaireForm
          payerBase={data.payerBase}
          token={data.token}
          questionnaire={data.questionnaire}
          initialAnswers={data.answers}
          patient={data.patient}
          coverage={data.coverage}
        />
      )}
    </div>
  );
}
