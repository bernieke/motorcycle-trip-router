package router;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.dataformat.yaml.YAMLFactory;
import com.graphhopper.GraphHopper;
import com.graphhopper.GraphHopperConfig;
import io.dropwizard.jackson.Jackson;

import java.io.File;

/**
 * Imports a graph like `graphhopper-web import`,
 * but with the router encoded values available.
 * The stock server can load the result.
 *
 * Usage: RouterImport config.yml rasterDir viewpoints.csv
 */
public class RouterImport {
    public static void main(String[] args) throws Exception {
        ObjectMapper mapper = Jackson.newObjectMapper(new YAMLFactory());
        JsonNode root = mapper.readTree(new File(args[0]));
        GraphHopperConfig config = mapper.treeToValue(
                root.get("graphhopper"), GraphHopperConfig.class);
        GraphHopper hopper = new GraphHopper();
        hopper.setImportRegistry(new RouterImportRegistry(
                new Rasters(new File(args[1])),
                Viewpoints.load(new File(args[2]))));
        hopper.init(config);
        hopper.importAndClose();
    }
}
