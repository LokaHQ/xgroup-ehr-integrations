package com.loka.cqlengine;

/**
 * Raised when CQL translation or evaluation fails. Carries a debug-friendly message that the
 * HTTP layer surfaces verbatim in a 400 response.
 */
public class CqlEvaluationException extends RuntimeException {

    public CqlEvaluationException(String message) {
        super(message);
    }

    public CqlEvaluationException(String message, Throwable cause) {
        super(message, cause);
    }
}
