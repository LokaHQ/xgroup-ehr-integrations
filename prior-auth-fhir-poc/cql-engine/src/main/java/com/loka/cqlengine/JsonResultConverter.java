package com.loka.cqlengine;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.opencds.cqf.cql.engine.runtime.BaseTemporal;
import org.opencds.cqf.cql.engine.runtime.StructuredValue;
import org.opencds.cqf.cql.engine.runtime.Value;

/**
 * Converts raw CQL evaluation result {@link Value}s into JSON-friendly Java objects
 * (Map/List/String/Number/Boolean/null) that Jackson can serialize directly.
 *
 * Handles the primitive conversions required by the contract (Integer/Boolean/Decimal/String/null,
 * Date/DateTime as ISO-8601 strings) plus best-effort handling for structured CQL runtime types
 * (Tuple, Code, Quantity, Interval, FHIR class instances, lists) that a top-level define might
 * return.
 */
public class JsonResultConverter {

    public Object convert(Value value) {
        if (value == null) {
            return null;
        }
        if (value instanceof org.opencds.cqf.cql.engine.runtime.Boolean) {
            return ((org.opencds.cqf.cql.engine.runtime.Boolean) value).getValue();
        }
        if (value instanceof org.opencds.cqf.cql.engine.runtime.Integer) {
            return ((org.opencds.cqf.cql.engine.runtime.Integer) value).getValue();
        }
        if (value instanceof org.opencds.cqf.cql.engine.runtime.Long) {
            return ((org.opencds.cqf.cql.engine.runtime.Long) value).getValue();
        }
        if (value instanceof org.opencds.cqf.cql.engine.runtime.Decimal) {
            return ((org.opencds.cqf.cql.engine.runtime.Decimal) value).getValue();
        }
        if (value instanceof org.opencds.cqf.cql.engine.runtime.String) {
            return ((org.opencds.cqf.cql.engine.runtime.String) value).getValue();
        }
        if (value instanceof BaseTemporal) {
            // Date / DateTime / Time already format as ISO-8601 via their own toString().
            return value.toString();
        }
        if (value instanceof org.opencds.cqf.cql.engine.runtime.List) {
            List<Object> out = new ArrayList<>();
            for (Value item : (org.opencds.cqf.cql.engine.runtime.List) value) {
                out.add(convert(item));
            }
            return out;
        }
        if (value instanceof StructuredValue) {
            Map<String, Object> out = new LinkedHashMap<>();
            ((StructuredValue) value).getElements().forEach((k, v) -> out.put(k, convert(v)));
            return out;
        }
        // Fallback: best-effort string representation for anything unanticipated.
        return value.toString();
    }
}
