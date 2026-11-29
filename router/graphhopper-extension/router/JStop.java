package router;

/**
 * What awaits at the end of an edge, see JunctionParser.
 * An enum because turn_penalty can only use enum values
 * of the previous edge (prev_jstop).
 */
public enum JStop {
    NONE, YIELD, BUSY, SIGNAL
}
