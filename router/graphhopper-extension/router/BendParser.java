package router;

import com.graphhopper.reader.ReaderWay;
import com.graphhopper.routing.ev.EdgeIntAccess;
import com.graphhopper.routing.ev.IntEncodedValue;
import com.graphhopper.routing.util.parsers.TagParser;
import com.graphhopper.storage.IntsRef;
import com.graphhopper.util.PointList;

/**
 * Bends inside an edge (junctions are handled by turn_penalty).
 * sweep: 0..15, share of the edge in curves
 * with a radius between SWEEP_MIN and SWEEP_MAX.
 * sharp: number of bends with a radius below SHARP_MAX (max 7),
 * ignoring the first and last JUNCTION_SKIP meters.
 */
public class BendParser implements TagParser {
    static final double STEP = 10;
    static final double WINDOW = 30;
    static final double SWEEP_MIN = 30;
    static final double SWEEP_MAX = 300;
    static final double SHARP_MAX = 20;
    static final double JUNCTION_SKIP = 20;

    private final IntEncodedValue sweepEnc;
    private final IntEncodedValue sharpEnc;

    public BendParser(IntEncodedValue sweepEnc, IntEncodedValue sharpEnc) {
        this.sweepEnc = sweepEnc;
        this.sharpEnc = sharpEnc;
    }

    @Override
    public void handleWayTags(int edgeId, EdgeIntAccess edgeIntAccess,
                              ReaderWay way, IntsRef relationFlags) {
        PointList points = way.getTag("point_list", null);
        if (points == null || points.size() < 3) {
            set(edgeId, edgeIntAccess, 0, 0);
            return;
        }
        double lat0 = points.getLat(0);
        double kx = 111320 * Math.cos(Math.toRadians(lat0));
        double ky = 110540;
        int n = points.size();
        double[] x = new double[n], y = new double[n];
        for (int i = 0; i < n; i++) {
            x[i] = (points.getLon(i) - points.getLon(0)) * kx;
            y[i] = (points.getLat(i) - lat0) * ky;
        }
        // resample at STEP meters
        double total = 0;
        for (int i = 1; i < n; i++)
            total += Math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]);
        int m = (int) (total / STEP) + 1;
        if (m < 4) {
            set(edgeId, edgeIntAccess, 0, 0);
            return;
        }
        double[] rx = new double[m], ry = new double[m];
        int seg = 1;
        double segStart = 0;
        double segLen = Math.hypot(x[1] - x[0], y[1] - y[0]);
        for (int k = 0; k < m; k++) {
            double d = k * STEP;
            while (seg < n - 1 && d > segStart + segLen) {
                segStart += segLen;
                seg++;
                segLen = Math.hypot(x[seg] - x[seg - 1], y[seg] - y[seg - 1]);
            }
            double t = segLen > 0
                    ? Math.min(1, (d - segStart) / segLen) : 0;
            rx[k] = x[seg - 1] + t * (x[seg] - x[seg - 1]);
            ry[k] = y[seg - 1] + t * (y[seg] - y[seg - 1]);
        }
        double[] heading = new double[m - 1];
        for (int k = 0; k < m - 1; k++)
            heading[k] = Math.atan2(ry[k + 1] - ry[k], rx[k + 1] - rx[k]);
        int w = (int) (WINDOW / STEP);
        double sweepLen = 0;
        int sharp = 0;
        boolean inSharp = false;
        for (int k = 0; k + w < m - 1; k++) {
            double change = Math.abs(angle(heading[k + w] - heading[k]));
            double radius = change > 1e-6
                    ? WINDOW / change : Double.POSITIVE_INFINITY;
            if (radius >= SWEEP_MIN && radius <= SWEEP_MAX)
                sweepLen += STEP;
            double pos = (k + w / 2.0) * STEP;
            boolean sharpHere = radius < SHARP_MAX
                    && pos > JUNCTION_SKIP && pos < total - JUNCTION_SKIP;
            if (sharpHere && !inSharp)
                sharp++;
            inSharp = sharpHere;
        }
        int sweep = (int) Math.round(15 * Math.min(1, sweepLen / total));
        set(edgeId, edgeIntAccess, sweep, Math.min(sharp, 7));
    }

    static double angle(double a) {
        while (a > Math.PI)
            a -= 2 * Math.PI;
        while (a < -Math.PI)
            a += 2 * Math.PI;
        return a;
    }

    private void set(int edgeId, EdgeIntAccess access, int sweep, int sharp) {
        if (sweepEnc != null)
            sweepEnc.setInt(false, edgeId, access, sweep);
        if (sharpEnc != null)
            sharpEnc.setInt(false, edgeId, access, sharp);
    }
}
