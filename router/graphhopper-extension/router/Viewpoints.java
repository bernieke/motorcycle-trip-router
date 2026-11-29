package router;

import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * OSM viewpoints (lat,lon per line) in a grid of CELL degree cells.
 */
public class Viewpoints {
    static final double CELL = 0.01;

    private final Map<Long, List<double[]>> grid = new HashMap<>();

    static long key(int row, int col) {
        return ((long) row << 32) ^ (col & 0xffffffffL);
    }

    public static Viewpoints load(File file) throws IOException {
        Viewpoints viewpoints = new Viewpoints();
        if (!file.exists())
            return viewpoints;
        for (String line : Files.readAllLines(file.toPath())) {
            String[] parts = line.split(",");
            if (parts.length < 2)
                continue;
            double lat = Double.parseDouble(parts[0]);
            double lon = Double.parseDouble(parts[1]);
            viewpoints.grid.computeIfAbsent(
                    key((int) Math.floor(lat / CELL),
                            (int) Math.floor(lon / CELL)),
                    k -> new ArrayList<>()).add(new double[]{lat, lon});
        }
        return viewpoints;
    }

    /** Distance in meters to the nearest viewpoint, up to about 1 km. */
    public double nearest(double lat, double lon) {
        int row = (int) Math.floor(lat / CELL);
        int col = (int) Math.floor(lon / CELL);
        double kx = 111320 * Math.cos(Math.toRadians(lat));
        double best = Double.POSITIVE_INFINITY;
        for (int r = row - 1; r <= row + 1; r++)
            for (int c = col - 1; c <= col + 1; c++)
                for (double[] p : grid.getOrDefault(key(r, c), List.of()))
                    best = Math.min(best, Math.hypot(
                            (p[0] - lat) * 110540, (p[1] - lon) * kx));
        return best;
    }
}
