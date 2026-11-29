package router;

import com.bedatadriven.jackson.datatype.jts.JtsModule;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.graphhopper.reader.ReaderWay;
import com.graphhopper.routing.ev.EdgeIntAccess;
import com.graphhopper.routing.ev.EnumEncodedValue;
import com.graphhopper.routing.util.AreaIndex;
import com.graphhopper.routing.util.CustomArea;
import com.graphhopper.routing.util.parsers.TagParser;
import com.graphhopper.storage.IntsRef;
import com.graphhopper.util.GHUtility;
import com.graphhopper.util.JsonFeature;
import com.graphhopper.util.JsonFeatureCollection;
import com.graphhopper.util.PointList;

import java.io.IOException;
import java.io.InputStreamReader;
import java.io.Reader;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

/** Sets be_region from the Belgian region borders in GraphHopper's jar. */
public class RegionParser implements TagParser {
    static final Map<String, BeRegion> REGIONS = Map.of(
            "BE-VLG", BeRegion.FLANDERS,
            "BE-WAL", BeRegion.WALLONIA,
            "BE-BRU", BeRegion.BRUSSELS);

    private final EnumEncodedValue<BeRegion> regionEnc;
    private final AreaIndex<CustomArea> index;

    public RegionParser(EnumEncodedValue<BeRegion> regionEnc) {
        this.regionEnc = regionEnc;
        ObjectMapper mapper = new ObjectMapper();
        mapper.registerModule(new JtsModule());
        try (Reader reader = new InputStreamReader(
                GHUtility.class.getResourceAsStream(
                        "/com/graphhopper/countries/countries.geojson"),
                StandardCharsets.UTF_8)) {
            List<JsonFeature> features = mapper.readValue(
                    reader, JsonFeatureCollection.class).getFeatures();
            index = new AreaIndex<>(features.stream()
                    .filter(f -> REGIONS.containsKey(id(f)))
                    .map(f -> {
                        CustomArea area = CustomArea.fromJsonFeature(f);
                        area.getProperties().put("region", id(f));
                        return area;
                    })
                    .collect(Collectors.toList()));
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    static String id(JsonFeature feature) {
        if (feature.getId() != null)
            return feature.getId();
        Object id = feature.getProperties() == null
                ? null : feature.getProperties().get("id");
        return id == null ? null : id.toString();
    }

    @Override
    public void handleWayTags(int edgeId, EdgeIntAccess edgeIntAccess,
                              ReaderWay way, IntsRef relationFlags) {
        PointList points = way.getTag("point_list", null);
        if (points == null || points.isEmpty())
            return;
        int middle = points.size() / 2;
        BeRegion region = BeRegion.OTHER;
        for (CustomArea area : index.query(points.getLat(middle),
                points.getLon(middle)))
            region = REGIONS.getOrDefault(
                    (String) area.getProperties().get("region"), region);
        regionEnc.setEnum(false, edgeId, edgeIntAccess, region);
    }
}
