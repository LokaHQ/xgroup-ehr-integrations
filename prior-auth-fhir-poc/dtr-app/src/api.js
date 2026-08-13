import { bundleResources } from "./cql";

const CLIENT_ID = "dtr-demo-app";

export function ownUrl() {
  return window.location.origin + window.location.pathname;
}

export function startLaunch(iss, launch) {
  sessionStorage.setItem("dtr.iss", iss);
  const state = crypto.randomUUID();
  sessionStorage.setItem("dtr.state", state);
  const authUrl = `${iss}/oauth/authorize?${new URLSearchParams({
    response_type: "code",
    client_id: CLIENT_ID,
    redirect_uri: ownUrl(),
    scope: "launch patient/*.read",
    state,
    launch,
  })}`;
  window.location.href = authUrl;
}

export async function exchangeCode(iss, code, state) {
  if (state !== sessionStorage.getItem("dtr.state")) {
    throw new Error("State mismatch on return from authorize -- possible CSRF, aborting.");
  }
  const resp = await fetch(`${iss}/oauth/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code,
      redirect_uri: ownUrl(),
      client_id: CLIENT_ID,
    }),
  });
  if (!resp.ok) throw new Error(`Token exchange failed: ${await resp.text()}`);
  return resp.json();
}

export async function fetchJson(url, accessToken) {
  const resp = await fetch(url, { headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {} });
  if (!resp.ok) throw new Error(`GET ${url} -> ${resp.status}`);
  return resp.json();
}

export async function fetchQuestionnairePackage(payerBase, coverage, questionnaireCanonical) {
  const resp = await fetch(`${payerBase}/Questionnaire/$questionnaire-package`, {
    method: "POST",
    headers: { "Content-Type": "application/fhir+json" },
    body: JSON.stringify({
      resourceType: "Parameters",
      parameter: [
        { name: "coverage", resource: coverage },
        { name: "questionnaire", valueCanonical: questionnaireCanonical },
      ],
    }),
  });
  const body = await resp.json();
  const packageParam = (body.parameter || []).find((p) => p.name === "packagebundle");
  if (!packageParam) {
    const outcome = (body.parameter || []).find((p) => p.name === "outcome");
    throw new Error(`$questionnaire-package returned no package: ${JSON.stringify(outcome)}`);
  }
  return packageParam.resource;
}

export async function evaluateCql(payerBase, cqlText, evaluationDate, chartResources) {
  const patientBundle = {
    resourceType: "Bundle",
    type: "collection",
    entry: chartResources.map((r) => ({ resource: r })),
  };
  const resp = await fetch(`${payerBase}/_services/cql/evaluate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ library: cqlText, parameters: { "Evaluation Date": evaluationDate }, patientBundle }),
  });
  if (!resp.ok) throw new Error(`CQL evaluation failed: ${await resp.text()}`);
  const body = await resp.json();
  return body.results;
}

export async function submitClaim(payerBase, claim, questionnaireResponse, patient, coverage) {
  const bundle = {
    resourceType: "Bundle",
    type: "collection",
    entry: [claim, questionnaireResponse, patient, coverage].map((r) => ({ resource: r })),
  };
  const resp = await fetch(`${payerBase}/Claim/$submit`, {
    method: "POST",
    headers: { "Content-Type": "application/fhir+json" },
    body: JSON.stringify({ resourceType: "Parameters", parameter: [{ name: "resource", resource: bundle }] }),
  });
  if (!resp.ok) throw new Error(`Claim/$submit -> ${resp.status}: ${await resp.text()}`);
  const body = await resp.json();
  const resourceParam = (body.parameter || []).find((p) => p.name === "resource");
  const responseBundle = resourceParam && resourceParam.resource;
  const claimResponse = responseBundle && bundleResources(responseBundle).find((r) => r.resourceType === "ClaimResponse");
  if (!claimResponse) throw new Error("Claim/$submit response did not include a ClaimResponse");
  return claimResponse;
}
