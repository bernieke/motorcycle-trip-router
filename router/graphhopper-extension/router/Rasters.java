package router;

import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Scenic raster tiles written by code/rasters.py:
 * one file per 1x1 degree (e.g. N50E005.bin),
 * LAYERS planes of SIZE x SIZE unsigned bytes,
 * row 0 at the north edge, column 0 at the west edge.
 * Empty for tiles without data.
 */
public class Rasters {
    static final int SIZE = 1200;
    static final int LAYERS = 5;
    static final int FOREST = 0, WATER = 1, RELIEF = 2, RIDGE = 3, BUILT = 4;
    static final byte[] MISSING = new byte[0];

    private final File dir;
    private final Map<Integer, byte[]> cache =
            new LinkedHashMap<>(64, 0.75f, true) {
                @Override
                protected boolean removeEldestEntry(
                        Map.Entry<Integer, byte[]> eldest) {
                    return size() > 64;
                }
            };

    public Rasters(File dir) {
        this.dir = dir;
    }

    static String tileName(int lat, int lon) {
        return String.format("%s%02d%s%03d.bin",
                lat < 0 ? "S" : "N", Math.abs(lat),
                lon < 0 ? "W" : "E", Math.abs(lon));
    }

    private synchronized byte[] tile(int lat, int lon) {
        int key = (lat + 90) * 360 + (lon + 180);
        byte[] data = cache.get(key);
        if (data == null) {
            File file = new File(dir, tileName(lat, lon));
            try {
                // empty files mark tiles without source data (sea)
                data = file.exists() && file.length() > 0
                        ? Files.readAllBytes(file.toPath()) : MISSING;
            } catch (IOException e) {
                throw new RuntimeException(e);
            }
            cache.put(key, data);
        }
        return data;
    }

    /**
     * Fills values (length LAYERS) with 0..255;
     * returns false where no tile exists.
     */
    public boolean sample(double lat, double lon, int[] values) {
        int tlat = (int) Math.floor(lat), tlon = (int) Math.floor(lon);
        byte[] data = tile(tlat, tlon);
        if (data == MISSING)
            return false;
        int row = Math.min(SIZE - 1, (int) ((tlat + 1 - lat) * SIZE));
        int col = Math.min(SIZE - 1, (int) ((lon - tlon) * SIZE));
        int offset = row * SIZE + col;
        for (int layer = 0; layer < LAYERS; layer++)
            values[layer] = data[layer * SIZE * SIZE + offset] & 0xff;
        return true;
    }
}
