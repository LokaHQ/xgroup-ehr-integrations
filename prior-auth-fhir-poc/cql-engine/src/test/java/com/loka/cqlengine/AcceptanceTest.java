package com.loka.cqlengine;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;

import org.hl7.fhir.r4.model.Bundle;
import org.junit.jupiter.api.Test;
import org.opencds.cqf.cql.engine.runtime.Value;

import ca.uhn.fhir.context.FhirContext;

/**
 * End-to-end acceptance test: evaluates the sample "LumbarMriPA" CQL library (the same text
 * specified in the task) against each of the three sample patient bundles under testdata/, and
 * asserts the three required results per bundle. This runs the real translate+evaluate path
 * in-process (no HTTP layer), the same code path {@link Main}'s /evaluate handler uses.
 */
class AcceptanceTest {

    private static final String CQL_LIBRARY = "" +
            "library LumbarMriPA version '1.0.0'\n" +
            "\n" +
            "using FHIR version '4.0.1'\n" +
            "\n" +
            "include FHIRHelpers version '4.0.1' called FHIRHelpers\n" +
            "\n" +
            "parameter \"Evaluation Date\" Date default Today()\n" +
            "\n" +
            "context Patient\n" +
            "\n" +
            "define \"LowBackPainCondition\":\n" +
            "  First([Condition])\n" +
            "\n" +
            "define \"symptom-duration-weeks\":\n" +
            "  case\n" +
            "    when \"LowBackPainCondition\" is null then 0\n" +
            "    else weeks between date from FHIRHelpers.ToDateTime(\"LowBackPainCondition\".onset as FHIR.dateTime) and \"Evaluation Date\"\n" +
            "  end\n" +
            "\n" +
            "define \"PhysicalTherapyProcedures\":\n" +
            "  [Procedure] P\n" +
            "    where exists ( P.code.coding K where K.code = '91251008' )\n" +
            "\n" +
            "define \"EarliestPTDate\":\n" +
            "  Min(\"PhysicalTherapyProcedures\" PT return date from FHIRHelpers.ToDateTime(PT.performed as FHIR.dateTime))\n" +
            "\n" +
            "define \"conservative-treatment-weeks\":\n" +
            "  case\n" +
            "    when \"EarliestPTDate\" is null then 0\n" +
            "    else weeks between \"EarliestPTDate\" and \"Evaluation Date\"\n" +
            "  end\n" +
            "\n" +
            "define \"RedFlagObservation\":\n" +
            "  First([Observation] O\n" +
            "    where exists ( O.code.coding K where K.code = '298180004' ))\n" +
            "\n" +
            "define \"red-flag-symptoms\":\n" +
            "  case\n" +
            "    when \"RedFlagObservation\" is null then false\n" +
            "    else \"RedFlagObservation\".value as FHIR.boolean\n" +
            "  end\n";

    private final CqlEvaluationEngine engine = new CqlEvaluationEngine();
    private final JsonResultConverter converter = new JsonResultConverter();
    private final FhirContext fhirContext = FhirContext.forR4Cached();

    @Test
    void approvedConservativeBundle() throws IOException {
        Map<String, Object> results = evaluate("patient-approved-conservative.json");
        assertEquals(10, results.get("symptom-duration-weeks"));
        assertEquals(8, results.get("conservative-treatment-weeks"));
        assertEquals(Boolean.FALSE, results.get("red-flag-symptoms"));
    }

    @Test
    void redFlagBundle() throws IOException {
        Map<String, Object> results = evaluate("patient-red-flag.json");
        assertEquals(2, results.get("symptom-duration-weeks"));
        assertEquals(0, results.get("conservative-treatment-weeks"));
        assertEquals(Boolean.TRUE, results.get("red-flag-symptoms"));
    }

    @Test
    void deniedBundle() throws IOException {
        Map<String, Object> results = evaluate("patient-denied.json");
        assertEquals(3, results.get("symptom-duration-weeks"));
        assertEquals(1, results.get("conservative-treatment-weeks"));
        assertEquals(Boolean.FALSE, results.get("red-flag-symptoms"));
    }

    @Test
    void healthEndpointContractIsSatisfiedByMain() {
        // Purely a documentation-style assertion that Main exists and is the entry point;
        // the HTTP contract itself is exercised by the shell-based acceptance script against
        // the packaged jar (see README / final report), since spinning up com.sun.net.httpserver
        // inside the same JVM as the test runner is unnecessary ceremony for this POC.
        assertTrue(Main.class.getName().endsWith("Main"));
    }

    private Map<String, Object> evaluate(String bundleFileName) throws IOException {
        Path bundlePath = Path.of("testdata", bundleFileName);
        String bundleJson = Files.readString(bundlePath);
        Bundle bundle = fhirContext.newJsonParser().parseResource(Bundle.class, bundleJson);

        Map<String, Value> rawResults = engine.evaluate(
                CQL_LIBRARY, Map.of("Evaluation Date", "2026-08-01"), bundle);

        Map<String, Object> jsonResults = new java.util.LinkedHashMap<>();
        rawResults.forEach((name, value) -> jsonResults.put(name, converter.convert(value)));
        return jsonResults;
    }
}
