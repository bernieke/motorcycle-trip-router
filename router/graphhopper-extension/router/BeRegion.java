package router;

/**
 * Belgian region of an edge.
 * GraphHopper 11.1 has the Belgian states commented out,
 * so its default speeds don't work for Belgium
 * (the legal defaults differ per region):
 * the custom model uses this instead.
 */
public enum BeRegion {
    OTHER, FLANDERS, WALLONIA, BRUSSELS
}
