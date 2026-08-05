package com.loka.cqlengine;

import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.hl7.elm.r1.VersionedIdentifier;
import org.hl7.fhir.r4.model.Bundle;
import org.cqframework.cql.cql2elm.StringLibrarySourceProvider;
import org.opencds.cqf.cql.engine.execution.CqlEngine;
import org.opencds.cqf.cql.engine.execution.EvaluationParams;
import org.opencds.cqf.cql.engine.execution.EvaluationResult;
import org.opencds.cqf.cql.engine.execution.EvaluationResults;
import org.opencds.cqf.cql.engine.runtime.Value;
import org.opencds.cqf.fhir.cql.EvaluationSettings;
import org.opencds.cqf.fhir.cql.Engines;
import org.opencds.cqf.fhir.utility.repository.InMemoryFhirRepository;

import ca.uhn.fhir.context.FhirContext;
import ca.uhn.fhir.context.support.DefaultProfileValidationSupport;
import kotlin.Pair;
import kotlin.Unit;

/**
 * Generic CQL library evaluator: translates arbitrary CQL source to ELM and evaluates it against
 * a supplied in-memory FHIR R4 Bundle, using cqframework's clinical-reasoning wrapper
 * (Engines.forRepository) around the CQL-to-ELM translator and cql-engine. No knowledge of any
 * specific clinical domain lives here.
 */
public class CqlEvaluationEngine {

    // Matches a CQL library header, e.g.: library LumbarMriPA version '1.0.0'
    private static final Pattern LIBRARY_HEADER = Pattern.compile(
            "library\\s+\"?([A-Za-z0-9_.]+)\"?(?:\\s+version\\s+'([^']+)')?", Pattern.CASE_INSENSITIVE);

    /**
     * Translates and evaluates the given CQL library text against the given FHIR bundle.
     *
     * @param cqlText       full CQL library source text
     * @param parameters    flat map of CQL parameter name -> raw JSON-ish value (String/Number/Boolean)
     * @param patientBundle parsed FHIR R4 Bundle, the sole data source for all retrieves
     * @return a flat map of every top-level define name -> its raw CQL runtime Value
     * @throws CqlEvaluationException on translation or evaluation failure, with a debug-friendly message
     */
    public Map<String, Value> evaluate(String cqlText, Map<String, Object> parameters, Bundle patientBundle) {
        VersionedIdentifier libraryIdentifier = parseLibraryIdentifier(cqlText);

        FhirContext fhirContext = FhirContext.forR4Cached();
        // HAPI's FHIRPath engine (used internally by Engines.forRepository, e.g. by the
        // terminology provider) requires validation support to be configured on the FhirContext;
        // forR4Cached() doesn't wire this up on its own.
        synchronized (FhirContext.class) {
            if (fhirContext.getValidationSupport() == null) {
                fhirContext.setValidationSupport(new DefaultProfileValidationSupport(fhirContext));
            }
        }
        InMemoryFhirRepository repository = new InMemoryFhirRepository(fhirContext, patientBundle);

        EvaluationSettings settings = EvaluationSettings.getDefault();
        settings.getLibrarySourceProviders().add(new StringLibrarySourceProvider(List.of(cqlText)));

        CqlEngine engine;
        try {
            engine = Engines.forRepository(repository, settings);
        } catch (RuntimeException e) {
            throw new CqlEvaluationException("Failed to build the CQL engine: " + e.getMessage(), e);
        }

        String patientId = extractPatientId(patientBundle);
        Pair<String, String> contextParameter = patientId != null ? new Pair<>("Patient", patientId) : null;

        Map<String, Value> engineParameters = convertParameters(parameters);

        EvaluationParams.Builder paramsBuilder = new EvaluationParams.Builder();
        paramsBuilder.setParameters(engineParameters);
        paramsBuilder.setContextParameter(contextParameter);
        paramsBuilder.library(libraryIdentifier, builder -> Unit.INSTANCE);

        EvaluationResults results;
        try {
            results = engine.evaluate(paramsBuilder.build());
        } catch (RuntimeException e) {
            throw new CqlEvaluationException("CQL evaluation failed: " + e.getMessage(), e);
        }

        if (results.hasExceptions()) {
            RuntimeException ex = results.getExceptionFor(libraryIdentifier);
            if (ex != null) {
                throw new CqlEvaluationException("CQL evaluation failed: " + ex.getMessage(), ex);
            }
        }

        EvaluationResult result = results.getResultFor(libraryIdentifier);
        if (result == null) {
            throw new CqlEvaluationException(
                    "CQL evaluation produced no result for library " + libraryIdentifier.getId());
        }

        Map<String, Value> resultMap = new LinkedHashMap<>();
        result.getExpressionResults().forEach((name, expressionResult) -> resultMap.put(name, expressionResult.getValue()));
        return resultMap;
    }

    private static VersionedIdentifier parseLibraryIdentifier(String cqlText) {
        Matcher matcher = LIBRARY_HEADER.matcher(cqlText);
        if (!matcher.find()) {
            throw new CqlEvaluationException(
                    "Could not find a \"library <Name> [version '<Version>']\" header in the supplied CQL text.");
        }
        VersionedIdentifier identifier = new VersionedIdentifier().withId(matcher.group(1));
        if (matcher.group(2) != null) {
            identifier = identifier.withVersion(matcher.group(2));
        }
        return identifier;
    }

    private static String extractPatientId(Bundle bundle) {
        if (bundle == null || bundle.getEntry() == null) {
            return null;
        }
        for (Bundle.BundleEntryComponent entry : bundle.getEntry()) {
            if (entry.getResource() != null && "Patient".equals(entry.getResource().fhirType())) {
                return entry.getResource().getIdElement().getIdPart();
            }
        }
        return null;
    }

    private static Map<String, Value> convertParameters(Map<String, Object> rawParameters) {
        Map<String, Value> converted = new HashMap<>();
        if (rawParameters == null) {
            return converted;
        }
        for (Map.Entry<String, Object> entry : rawParameters.entrySet()) {
            Value value = convertParameterValue(entry.getValue());
            if (value != null) {
                converted.put(entry.getKey(), value);
            }
        }
        return converted;
    }

    private static Value convertParameterValue(Object value) {
        if (value == null) {
            return null;
        }
        if (value instanceof String) {
            String s = (String) value;
            if (s.matches("\\d{4}-\\d{2}-\\d{2}")) {
                return new org.opencds.cqf.cql.engine.runtime.Date(s);
            }
            return new org.opencds.cqf.cql.engine.runtime.String(s);
        }
        if (value instanceof Boolean) {
            return new org.opencds.cqf.cql.engine.runtime.Boolean((Boolean) value);
        }
        if (value instanceof Integer) {
            return new org.opencds.cqf.cql.engine.runtime.Integer((Integer) value);
        }
        if (value instanceof Long) {
            return new org.opencds.cqf.cql.engine.runtime.Long((Long) value);
        }
        if (value instanceof Number) {
            return new org.opencds.cqf.cql.engine.runtime.Decimal(
                    new java.math.BigDecimal(value.toString()));
        }
        // Supporting more parameter types (lists, tuples, ...) is out of scope for this POC.
        throw new CqlEvaluationException("Unsupported parameter value type: " + value.getClass());
    }
}
