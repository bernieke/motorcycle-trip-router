package router;

import com.graphhopper.reader.ReaderWay;
import com.graphhopper.routing.ev.EdgeIntAccess;
import com.graphhopper.routing.ev.IntEncodedValue;
import com.graphhopper.routing.util.parsers.TagParser;
import com.graphhopper.storage.IntsRef;
import com.graphhopper.util.DistanceCalcEarth;
import com.graphhopper.util.PointList;

/**
 * Averages the scenic rasters along the edge (every STEP meters)
 * into 0..15 values, in the order of RouterImportRegistry.SCENIC:
 * scenic (combined), forest, water, relief, ridge, built, viewpoint.
 */
public class ScenicParser implements TagParser {
    static final double STEP = 50;
    static final double VIEWPOINT_NEAR = 200;
    static final double VIEWPOINT_FAR = 1000;

    private final Rasters rasters;
    private final Viewpoints viewpoints;
    private final IntEncodedValue[] encs;

    public ScenicParser(Rasters rasters, Viewpoints viewpoints,
                        IntEncodedValue[] encs) {
        this.rasters = rasters;
        this.viewpoints = viewpoints;
        this.encs = encs;
    }

    @Override
    public void handleWayTags(int edgeId, EdgeIntAccess edgeIntAccess,
                              ReaderWay way, IntsRef relationFlags) {
        PointList points = way.getTag("point_list", null);
        if (points == null || points.isEmpty())
            return;
        double[] sum = new double[Rasters.LAYERS];
        int[] values = new int[Rasters.LAYERS];
        int samples = 0;
        double nearestViewpoint = Double.POSITIVE_INFINITY;
        for (int i = 0; i < points.size(); i++) {
            double lat = points.getLat(i), lon = points.getLon(i);
            int steps = 1;
            double nextLat = lat, nextLon = lon;
            if (i + 1 < points.size()) {
                nextLat = points.getLat(i + 1);
                nextLon = points.getLon(i + 1);
                double d = DistanceCalcEarth.DIST_EARTH.calcDist(
                        lat, lon, nextLat, nextLon);
                steps = Math.max(1, (int) (d / STEP));
            }
            for (int s = 0; s < steps; s++) {
                double t = (double) s / steps;
                double sLat = lat + t * (nextLat - lat);
                double sLon = lon + t * (nextLon - lon);
                if (rasters.sample(sLat, sLon, values)) {
                    for (int l = 0; l < Rasters.LAYERS; l++)
                        sum[l] += values[l];
                    samples++;
                }
                nearestViewpoint = Math.min(nearestViewpoint,
                        viewpoints.nearest(sLat, sLon));
            }
        }
        double[] f = new double[Rasters.LAYERS];
        if (samples > 0)
            for (int l = 0; l < Rasters.LAYERS; l++)
                f[l] = sum[l] / samples / 255.0;
        double viewpoint = nearestViewpoint <= VIEWPOINT_NEAR ? 1
                : Math.max(0, (VIEWPOINT_FAR - nearestViewpoint)
                / (VIEWPOINT_FAR - VIEWPOINT_NEAR));
        double scenic = (0.30 * f[Rasters.FOREST] + 0.25 * f[Rasters.WATER]
                + 0.20 * f[Rasters.RELIEF] + 0.10 * f[Rasters.RIDGE]
                + 0.15 * viewpoint) * (1 - 0.7 * f[Rasters.BUILT]);
        double[] out = {
                Math.min(1, scenic * 1.6), f[Rasters.FOREST], f[Rasters.WATER],
                f[Rasters.RELIEF], f[Rasters.RIDGE], f[Rasters.BUILT],
                viewpoint};
        for (int k = 0; k < encs.length; k++)
            if (encs[k] != null)
                encs[k].setInt(false, edgeId, edgeIntAccess,
                        (int) Math.round(15 * Math.min(1, out[k])));
    }
}
