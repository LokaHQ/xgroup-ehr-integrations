package com.loka.cqlengine;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.Executors;

import org.hl7.fhir.r4.model.Bundle;

import org.opencds.cqf.cql.engine.runtime.Value;

import ca.uhn.fhir.context.FhirContext;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpHandler;
import com.sun.net.httpserver.HttpServer;

/**
 * Entry point for the cql-engine sidecar: a small, domain-agnostic HTTP service that translates
 * arbitrary CQL library text to ELM and evaluates it against an inline FHIR R4 Bundle.
 *
 * Endpoints:
 *   GET  /health   -> {"status": "ok", "service": "cql-engine"}
 *   POST /evaluate -> {"results": {...}} or, on error, HTTP 400 {"error": "..."}
 */
public final class Main {

    private static final int PORT = 8082;

    private Main() {
    }

    public static void main(String[] args) throws IOException {
        ObjectMapper objectMapper = new ObjectMapper();
        FhirContext fhirContext = FhirContext.forR4Cached();
        CqlEvaluationEngine evaluationEngine = new CqlEvaluationEngine();
        JsonResultConverter resultConverter = new JsonResultConverter();

        HttpServer server = HttpServer.create(new InetSocketAddress(PORT), 0);
        server.createContext("/health", new HealthHandler(objectMapper));
        server.createContext("/evaluate", new EvaluateHandler(objectMapper, fhirContext, evaluationEngine, resultConverter));
        server.setExecutor(Executors.newFixedThreadPool(4));
        server.start();

        System.out.println("cql-engine listening on port " + PORT);
    }

    private static class HealthHandler implements HttpHandler {
        private final ObjectMapper objectMapper;

        HealthHandler(ObjectMapper objectMapper) {
            this.objectMapper = objectMapper;
        }

        @Override
        public void handle(HttpExchange exchange) throws IOException {
            if (!"GET".equalsIgnoreCase(exchange.getRequestMethod())) {
                writeJson(exchange, 405, objectMapper.writeValueAsBytes(mapOf("error", "method not allowed")));
                return;
            }
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("status", "ok");
            body.put("service", "cql-engine");
            writeJson(exchange, 200, objectMapper.writeValueAsBytes(body));
        }
    }

    private static class EvaluateHandler implements HttpHandler {
        private final ObjectMapper objectMapper;
        private final FhirContext fhirContext;
        private final CqlEvaluationEngine evaluationEngine;
        private final JsonResultConverter resultConverter;

        EvaluateHandler(ObjectMapper objectMapper, FhirContext fhirContext, CqlEvaluationEngine evaluationEngine,
                JsonResultConverter resultConverter) {
            this.objectMapper = objectMapper;
            this.fhirContext = fhirContext;
            this.evaluationEngine = evaluationEngine;
            this.resultConverter = resultConverter;
        }

        @Override
        public void handle(HttpExchange exchange) throws IOException {
            if (!"POST".equalsIgnoreCase(exchange.getRequestMethod())) {
                writeJson(exchange, 405, objectMapper.writeValueAsBytes(mapOf("error", "method not allowed")));
                return;
            }

            try {
                JsonNode requestNode;
                try (InputStream is = exchange.getRequestBody()) {
                    requestNode = objectMapper.readTree(is);
                }
                if (requestNode == null || requestNode.isMissingNode()) {
                    throw new CqlEvaluationException("Request body must be a JSON object.");
                }

                JsonNode libraryNode = requestNode.get("library");
                if (libraryNode == null || !libraryNode.isTextual()) {
                    throw new CqlEvaluationException("Field \"library\" (CQL source text) is required.");
                }
                String cqlText = libraryNode.asText();

                Map<String, Object> parameters = new LinkedHashMap<>();
                JsonNode parametersNode = requestNode.get("parameters");
                if (parametersNode != null && !parametersNode.isNull()) {
                    parameters = objectMapper.convertValue(parametersNode, Map.class);
                }

                JsonNode bundleNode = requestNode.get("patientBundle");
                if (bundleNode == null || bundleNode.isNull()) {
                    throw new CqlEvaluationException("Field \"patientBundle\" (a FHIR R4 Bundle) is required.");
                }
                String bundleJson = objectMapper.writeValueAsString(bundleNode);

                Bundle patientBundle;
                try {
                    patientBundle = fhirContext.newJsonParser().parseResource(Bundle.class, bundleJson);
                } catch (RuntimeException e) {
                    throw new CqlEvaluationException("Failed to parse \"patientBundle\" as a FHIR R4 Bundle: "
                            + e.getMessage(), e);
                }

                Map<String, Value> rawResults = evaluationEngine.evaluate(cqlText, parameters, patientBundle);

                Map<String, Object> jsonResults = new LinkedHashMap<>();
                for (Map.Entry<String, Value> entry : rawResults.entrySet()) {
                    jsonResults.put(entry.getKey(), resultConverter.convert(entry.getValue()));
                }

                Map<String, Object> response = new LinkedHashMap<>();
                response.put("results", jsonResults);
                writeJson(exchange, 200, objectMapper.writeValueAsBytes(response));
            } catch (CqlEvaluationException e) {
                writeJson(exchange, 400, objectMapper.writeValueAsBytes(mapOf("error", e.getMessage())));
            } catch (Exception e) {
                String message = e.getMessage() != null ? e.getMessage() : e.toString();
                writeJson(exchange, 400, objectMapper.writeValueAsBytes(mapOf("error", message)));
            }
        }
    }

    private static Map<String, Object> mapOf(String key, Object value) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put(key, value);
        return m;
    }

    private static void writeJson(HttpExchange exchange, int statusCode, byte[] body) throws IOException {
        exchange.getResponseHeaders().add("Content-Type", "application/json; charset=utf-8");
        exchange.sendResponseHeaders(statusCode, body.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(body);
        }
    }
}
