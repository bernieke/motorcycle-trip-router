package router;

import com.graphhopper.routing.ev.DefaultImportRegistry;
import com.graphhopper.routing.ev.EncodedValueLookup;
import com.graphhopper.routing.ev.EnumEncodedValue;
import com.graphhopper.routing.ev.ImportRegistry;
import com.graphhopper.routing.ev.ImportUnit;
import com.graphhopper.routing.ev.IntEncodedValue;
import com.graphhopper.routing.ev.IntEncodedValueImpl;

import java.util.List;

public class RouterImportRegistry implements ImportRegistry {
    static final List<String> SCENIC = List.of(
            "scenic", "forest", "water", "relief", "ridge", "built",
            "viewpoint");

    private final DefaultImportRegistry base = new DefaultImportRegistry();
    private final Rasters rasters;
    private final Viewpoints viewpoints;

    public RouterImportRegistry(Rasters rasters, Viewpoints viewpoints) {
        this.rasters = rasters;
        this.viewpoints = viewpoints;
    }

    static IntEncodedValue optional(EncodedValueLookup lookup, String key) {
        return lookup.hasEncodedValue(key)
                ? lookup.getIntEncodedValue(key) : null;
    }

    @Override
    public ImportUnit createImportUnit(String name) {
        switch (name) {
            case "jstop":
                return ImportUnit.create(name,
                        props -> new EnumEncodedValue<>(
                                name, JStop.class, true),
                        null, "junction_parser");
            case "signals":
                return ImportUnit.create(name,
                        props -> new IntEncodedValueImpl(name, 2, false),
                        null, "junction_parser");
            case "junction_parser":
                return ImportUnit.create(name, null,
                        (lookup, props) -> new JunctionParser(
                                lookup.hasEncodedValue("jstop")
                                        ? lookup.getEnumEncodedValue(
                                        "jstop", JStop.class) : null,
                                optional(lookup, "signals")));
            case "be_region":
                return ImportUnit.create(name,
                        props -> new EnumEncodedValue<>(
                                name, BeRegion.class),
                        (lookup, props) -> new RegionParser(
                                lookup.getEnumEncodedValue(
                                        name, BeRegion.class)));
            case "sweep":
                return ImportUnit.create(name,
                        props -> new IntEncodedValueImpl(name, 4, false),
                        null, "bend_parser");
            case "sharp":
                return ImportUnit.create(name,
                        props -> new IntEncodedValueImpl(name, 3, false),
                        null, "bend_parser");
            case "bend_parser":
                return ImportUnit.create(name, null,
                        (lookup, props) -> new BendParser(
                                optional(lookup, "sweep"),
                                optional(lookup, "sharp")));
            case "scenic_parser":
                return ImportUnit.create(name, null,
                        (lookup, props) -> new ScenicParser(
                                rasters, viewpoints,
                                SCENIC.stream()
                                        .map(k -> optional(lookup, k))
                                        .toArray(IntEncodedValue[]::new)));
            default:
                if (SCENIC.contains(name))
                    return ImportUnit.create(name,
                            props -> new IntEncodedValueImpl(name, 4, false),
                            null, "scenic_parser");
                return base.createImportUnit(name);
        }
    }
}
