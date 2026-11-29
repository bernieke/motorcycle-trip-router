package router;

import com.graphhopper.reader.ReaderWay;
import com.graphhopper.routing.ev.EdgeIntAccess;
import com.graphhopper.routing.ev.EnumEncodedValue;
import com.graphhopper.routing.ev.IntEncodedValue;
import com.graphhopper.routing.util.parsers.TagParser;
import com.graphhopper.storage.IntsRef;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * jstop (per direction): what awaits at the end of the edge.
 * YIELD: equal road, our road ends, roundabout entry;
 * BUSY: yield to a busier road (secondary or above) without signals;
 * SIGNAL: traffic signals.
 * signals: traffic signals inside the edge that don't belong to a junction.
 * Junction node tags (router:arms, router:ranks, router:round, router:sig)
 * and router:atjunction on signal nodes come from the preprocessing step.
 */
public class JunctionParser implements TagParser {
    private final EnumEncodedValue<JStop> jstopEnc;
    private final IntEncodedValue signalsEnc;

    public JunctionParser(EnumEncodedValue<JStop> jstopEnc,
                          IntEncodedValue signalsEnc) {
        this.jstopEnc = jstopEnc;
        this.signalsEnc = signalsEnc;
    }

    /**
     * Ranks match prepare.py.
     * Slip roads rank as minor roads:
     * traffic on them yields to the road they join.
     */
    static int rank(String highway) {
        if (highway == null)
            return 0;
        if (highway.endsWith("_link"))
            return 1;
        switch (highway) {
            case "motorway": return 7;
            case "trunk": return 6;
            case "primary": return 5;
            case "secondary": return 4;
            case "tertiary": return 3;
            case "unclassified":
            case "residential":
            case "living_street":
            case "road": return 2;
            default: return 0;
        }
    }

    static JStop classify(Map<String, Object> tags, int own,
                          boolean onRoundabout) {
        if (tags == null)
            return JStop.NONE;
        if ("yes".equals(tags.get("router:sig"))
                || "traffic_signals".equals(tags.get("highway")))
            return JStop.SIGNAL;
        if (onRoundabout)
            return JStop.NONE;
        if ("yes".equals(tags.get("router:round")))
            return JStop.YIELD;
        Object arms = tags.get("router:arms");
        Object ranks = tags.get("router:ranks");
        if (arms == null || ranks == null
                || Integer.parseInt(arms.toString()) < 3)
            return JStop.NONE;
        List<Integer> other = new ArrayList<>();
        for (String r : ranks.toString().split(","))
            other.add(Integer.parseInt(r));
        other.remove(Integer.valueOf(own));
        int max = 0, sameCount = 0;
        for (int r : other) {
            max = Math.max(max, r);
            if (r == own)
                sameCount++;
        }
        if (max > own)
            return max >= 4 ? JStop.BUSY : JStop.YIELD;
        if (max == own)
            return sameCount >= 2 ? JStop.YIELD : JStop.NONE;
        return sameCount == 0 ? JStop.YIELD : JStop.NONE;
    }

    @Override
    public void handleWayTags(int edgeId, EdgeIntAccess edgeIntAccess,
                              ReaderWay way, IntsRef relationFlags) {
        // node_tags has one entry per original OSM node of the edge,
        // the first and last being the junctions at both ends
        List<Map<String, Object>> nodeTags = way.getTag("node_tags", null);
        if (nodeTags == null || nodeTags.isEmpty())
            return;
        int n = nodeTags.size();
        int inside = 0;
        for (int i = 1; i < n - 1; i++) {
            Map<String, Object> tags = nodeTags.get(i);
            if (tags != null
                    && "traffic_signals".equals(tags.get("highway"))
                    && !"yes".equals(tags.get("router:atjunction")))
                inside++;
        }
        int own = rank(way.getTag("highway"));
        boolean roundabout = "roundabout".equals(way.getTag("junction"));
        if (jstopEnc != null) {
            jstopEnc.setEnum(false, edgeId, edgeIntAccess,
                    classify(nodeTags.get(n - 1), own, roundabout));
            jstopEnc.setEnum(true, edgeId, edgeIntAccess,
                    classify(nodeTags.get(0), own, roundabout));
        }
        if (signalsEnc != null)
            signalsEnc.setInt(false, edgeId, edgeIntAccess,
                    Math.min(inside, 3));
    }
}
