import eu.esa.sar.commons.OrbitStateVectors;
import org.esa.snap.core.datamodel.ProductData;
import org.esa.snap.engine_utilities.datamodel.OrbitStateVector;
import org.esa.snap.engine_utilities.datamodel.PosVector;
import org.w3c.dom.*;
import javax.xml.parsers.DocumentBuilderFactory;
import java.io.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.time.*;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeFormatterBuilder;

class OrbitVelocityProbe {
    static String quote(String value) {
        return "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"")
                .replace("\n", "\\n").replace("\r", "\\r") + "\"";
    }
    static String json(Object value) {
        if (value == null) return "null";
        if (value instanceof String) return quote((String)value);
        if (value instanceof Number || value instanceof Boolean) return value.toString();
        if (value instanceof Map) {
            List<String> parts = new ArrayList<>();
            for (Object item : ((Map<?,?>)value).entrySet()) {
                Map.Entry<?,?> e = (Map.Entry<?,?>)item;
                parts.add(quote(e.getKey().toString()) + ":" + json(e.getValue()));
            }
            return "{" + String.join(",", parts) + "}";
        }
        if (value instanceof Iterable) {
            List<String> parts = new ArrayList<>();
            for (Object item : (Iterable<?>)value) parts.add(json(item));
            return "[" + String.join(",", parts) + "]";
        }
        return quote(value.toString());
    }
    static Element find(Element root, String wanted) {
        NodeList all = root.getElementsByTagName("MDElem");
        for (int i = 0; i < all.getLength(); i++) {
            Element e = (Element) all.item(i);
            if (wanted.equals(e.getAttribute("name"))) return e;
        }
        return null;
    }
    static List<Element> children(Element root) {
        List<Element> out = new ArrayList<>();
        NodeList nodes = root.getChildNodes();
        for (int i = 0; i < nodes.getLength(); i++) if (nodes.item(i) instanceof Element)
            out.add((Element) nodes.item(i));
        return out;
    }
    static String attr(Element root, String wanted) {
        for (Element e : children(root)) if ("MDATTR".equals(e.getTagName()) && wanted.equals(e.getAttribute("name")))
            return e.getTextContent().trim();
        return null;
    }
    static Element child(Element root, String wanted) {
        for (Element e : children(root)) if ("MDElem".equals(e.getTagName()) && wanted.equals(e.getAttribute("name")))
            return e;
        return null;
    }
    static double number(Element root, String key) { return Double.parseDouble(attr(root, key)); }
    static String sha256(Path path) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream in = Files.newInputStream(path)) {
            byte[] b = new byte[65536];
            for (int n; (n = in.read(b)) >= 0;) digest.update(b, 0, n);
        }
        StringBuilder out = new StringBuilder();
        for (byte b : digest.digest()) out.append(String.format("%02x", b & 255));
        return out.toString();
    }
    static ProductData.UTC utc(String text) throws Exception {
        if (text.contains("T")) {
            LocalDateTime value = LocalDateTime.parse(text, DateTimeFormatter.ISO_LOCAL_DATE_TIME);
            text = value.format(new DateTimeFormatterBuilder().appendPattern("dd-MMM-yyyy HH:mm:ss.SSSSSS")
                    .toFormatter(Locale.ENGLISH)).toUpperCase(Locale.ENGLISH);
        }
        return ProductData.UTC.parse(text);
    }
    static Map<String,Object> velocity(OrbitStateVectors orbit, double timeMjd, String label) {
        OrbitStateVectors.PositionVelocity pv = orbit.getPositionVelocity(timeMjd);
        PosVector v = pv.velocity;
        double speed = Math.sqrt(v.x*v.x + v.y*v.y + v.z*v.z);
        Map<String,Object> out = new LinkedHashMap<>();
        out.put("time", label); out.put("time_mjd", timeMjd);
        out.put("velocity_mps", List.of(v.x, v.y, v.z)); out.put("speed_mps", speed);
        return out;
    }
    public static void main(String[] args) throws Exception {
        if (args.length != 2) throw new IllegalArgumentException("usage: OrbitVelocityProbe input.dim output.json");
        Path dim = Path.of(args[0]).toRealPath(), output = Path.of(args[1]);
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        Element doc = factory.newDocumentBuilder().parse(dim.toFile()).getDocumentElement();
        Element abs = find(doc, "Abstracted_Metadata");
        Element orig = find(doc, "Original_Product_Metadata");
        Element vectorsRoot = find(abs, "Orbit_State_Vectors");
        Element annotation = child(orig, "annotation");
        Element swath = null;
        for (Element e : children(annotation)) if ("MDElem".equals(e.getTagName()) && e.getAttribute("name").toLowerCase().contains("iw2-slc-vv")) { swath = e; break; }
        Element product = child(swath, "product");
        Element imageAnnotation = child(product, "imageAnnotation");
        Element imageInformation = child(imageAnnotation, "imageInformation");
        ProductData.UTC first = utc(attr(imageInformation, "productFirstLineUtcTime"));
        ProductData.UTC last = utc(attr(imageInformation, "productLastLineUtcTime"));
        double secondsPerDay = 86400.0;
        double sourceMidMjd = ((first.getMJD()*secondsPerDay + last.getMJD()*secondsPerDay)/2.0)/secondsPerDay;
        ProductData.UTC roiReference = utc("2024-08-08T05:14:44.434829");
        List<OrbitStateVector> state = new ArrayList<>();
        for (Element e : children(vectorsRoot)) if ("MDElem".equals(e.getTagName()) && e.getAttribute("name").startsWith("orbit_vector")) {
            state.add(new OrbitStateVector(utc(attr(e, "time")), number(e,"x_pos"), number(e,"y_pos"), number(e,"z_pos"),
                                           number(e,"x_vel"), number(e,"y_vel"), number(e,"z_vel")));
        }
        OrbitStateVectors orbit = new OrbitStateVectors(state.toArray(new OrbitStateVector[0]));
        Map<String,Object> result = new LinkedHashMap<>();
        result.put("method", "SNAP OrbitStateVectors.getPositionVelocity at midpoint from productFirstLineUtcTime/productLastLineUtcTime");
        result.put("input_dim", dim.toString()); result.put("input_dim_sha256", sha256(dim));
        result.put("orbit_state_vector_count", state.size());
        result.put("orbit_class_code_source", OrbitStateVectors.class.getProtectionDomain().getCodeSource().getLocation().toString());
        Path sourceJar = Path.of(OrbitStateVectors.class.getProtectionDomain().getCodeSource().getLocation().toURI()).toRealPath();
        result.put("orbit_class_jar", sourceJar.toString()); result.put("orbit_class_jar_sha256", sha256(sourceJar));
        result.put("first_line_time", first.format()); result.put("last_line_time", last.format());
        result.put("source_orbit_velocity", velocity(orbit, sourceMidMjd, "product line-time midpoint"));
        result.put("preregistered_roi_reference_time", velocity(orbit, roiReference.getMJD(), "2024-08-08T05:14:44.434829"));
        String encoded = json(result);
        Files.writeString(output, encoded + "\n");
        System.out.println(encoded);
    }
}
