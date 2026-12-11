/* Isolated invocation of the actual installed SNAP Average method.
 * No GPF graph, operator initialize(), product reads, or JAR modifications.
 * Launch as a Java source file; dependency paths are read as a UTF-8 list.
 */
import java.io.*;
import java.lang.reflect.*;
import java.net.URI;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;

class SnapAverageProbe {
    static final String CLASS_NAME = "eu.esa.sar.sentinel1.gpf.SpectralDiversityOp";
    static String stage = "process_started";
    static final Map<String,Object> report = new LinkedHashMap<>();

    static void progress(String value) {
        stage = value;
        System.err.println("PROBE_STAGE " + System.currentTimeMillis() + " " + value);
        System.err.flush();
    }
    static String sha256(Path path) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream in = Files.newInputStream(path)) {
            byte[] buffer = new byte[65536];
            for (int n; (n = in.read(buffer)) >= 0;) digest.update(buffer, 0, n);
        }
        StringBuilder out = new StringBuilder();
        for (byte b : digest.digest()) out.append(String.format("%02x", b & 255));
        return out.toString();
    }
    static String quote(String value) {
        StringBuilder out = new StringBuilder("\"");
        for (char c : value.toCharArray()) {
            if (c == '\\' || c == '"') out.append('\\').append(c);
            else if (c < 32) out.append(String.format("\\u%04x", (int)c));
            else out.append(c);
        }
        return out.append('"').toString();
    }
    static String json(Object value) {
        if (value == null) return "null";
        if (value instanceof String) return quote((String)value);
        if (value instanceof Number || value instanceof Boolean) return value.toString();
        if (value instanceof Map) {
            List<String> parts = new ArrayList<>();
            for (Object item : ((Map<?,?>)value).entrySet()) {
                Map.Entry<?,?> entry = (Map.Entry<?,?>)item;
                parts.add(quote(entry.getKey().toString()) + ":" + json(entry.getValue()));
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
    static class Sample {
        String name; double dt; double[] phase, weight, separation;
    }
    static List<Sample> readCases(Path path) throws Exception {
        try (DataInputStream in = new DataInputStream(new BufferedInputStream(Files.newInputStream(path)))) {
            if (!Arrays.equals(in.readNBytes(8), "P0820AVG".getBytes(StandardCharsets.US_ASCII)))
                throw new IOException("Wrong binary fixture signature");
            if (in.readInt() != 1) throw new IOException("Unsupported fixture version");
            int count = in.readInt();
            if (count < 1 || count > 16) throw new IOException("Invalid case count");
            List<Sample> result = new ArrayList<>();
            for (int i = 0; i < count; i++) {
                Sample sample = new Sample();
                int nameLength = in.readInt();
                if (nameLength < 1 || nameLength > 256) throw new IOException("Invalid case name length");
                byte[] name = in.readNBytes(nameLength);
                if (name.length != nameLength) throw new EOFException();
                sample.name = new String(name, StandardCharsets.UTF_8);
                sample.dt = in.readDouble();
                int n = in.readInt();
                if (n < 1 || n > 1000000 || !Double.isFinite(sample.dt) || sample.dt <= 0)
                    throw new IOException("Invalid sample count or dt");
                sample.phase = new double[n]; sample.weight = new double[n]; sample.separation = new double[n];
                for (double[] array : new double[][]{sample.phase, sample.weight, sample.separation})
                    for (int j = 0; j < n; j++) {
                        array[j] = in.readDouble();
                        if (!Double.isFinite(array[j])) throw new IOException("Nonfinite fixture value");
                    }
                result.add(sample);
            }
            if (in.read() != -1) throw new IOException("Unexpected trailing fixture bytes");
            return result;
        }
    }
    public static void main(String[] args) throws Exception {
        progress("process_started");
        Map<String,String> options = new LinkedHashMap<>();
        for (int i = 0; i + 1 < args.length; i += 2) options.put(args[i], args[i+1]);
        Path output = options.containsKey("--output") ? Path.of(options.get("--output")) : null;
        report.put("mode", options.getOrDefault("--mode", "method_only_sparse_replay"));
        report.put("scientific_acceptance", false);
        report.put("dense_block_capture", false);
        report.put("live_operator_capture", false);
        report.put("java_version", System.getProperty("java.version"));
        report.put("java_home", System.getProperty("java.home"));
        report.put("pid", ProcessHandle.current().pid());
        List<Map<String,Object>> results = new ArrayList<>(); report.put("cases", results);
        int exit = 0;
        try {
            for (String required : List.of("--operator-jar", "--expected-sha256", "--input", "--output", "--jar-list"))
                if (!options.containsKey(required)) throw new IllegalArgumentException("Missing " + required);
            Path requestedJar = Path.of(options.get("--operator-jar")).toRealPath();
            String expectedHash = options.get("--expected-sha256");
            if (!sha256(requestedJar).equalsIgnoreCase(expectedHash))
                throw new SecurityException("Requested operator JAR does not match expected hash");
            Path input = Path.of(options.get("--input")).toRealPath();
            List<Sample> cases = readCases(input);
            report.put("binary_input_sha256", sha256(input));
            progress("input_read");
            List<String> jarPaths = Files.readAllLines(Path.of(options.get("--jar-list")), StandardCharsets.UTF_8);
            if (jarPaths.isEmpty() || !Files.isSameFile(Path.of(jarPaths.get(0)), requestedJar))
                throw new SecurityException("Requested operator JAR must be first in the dependency list");
            List<URL> urls = new ArrayList<>();
            for (String value : jarPaths) {
                Path dependency = Path.of(value).toRealPath();
                if (!Files.isRegularFile(dependency)) throw new IOException("Invalid dependency path: " + dependency);
                urls.add(dependency.toUri().toURL());
            }
            URLClassLoader loader = new URLClassLoader(urls.toArray(new URL[0]), ClassLoader.getPlatformClassLoader());
            Thread.currentThread().setContextClassLoader(loader);
            report.put("dependency_jar_count", urls.size());
            report.put("dependency_list_sha256", sha256(Path.of(options.get("--jar-list"))));
            progress("class_loading");
            Class<?> type = Class.forName(CLASS_NAME, false, loader);
            progress("class_loaded");
            if (type.getProtectionDomain().getCodeSource() == null)
                throw new SecurityException("Actual loaded class has no code-source identity");
            URI location = type.getProtectionDomain().getCodeSource().getLocation().toURI();
            Path loadedJar = Path.of(location).toRealPath();
            report.put("actual_class_code_source", location.toString());
            report.put("actual_class_jar_sha256", sha256(loadedJar));
            if (!Files.isSameFile(requestedJar, loadedJar) || !sha256(loadedJar).equalsIgnoreCase(expectedHash))
                throw new SecurityException("Class was not loaded from the requested hash-matched operator JAR");
            progress("constructing_instance");
            Object operator = type.getDeclaredConstructor().newInstance();
            progress("instance_created");
            Field dt = type.getDeclaredField("azimuthTimeInterval"); dt.setAccessible(true);
            Method method = type.getMethod("estimateAzimuthShiftWithAverage", double[].class, double[].class, double[].class);
            for (Sample sample : cases) {
                dt.setDouble(operator, sample.dt);
                progress("dt_set:" + sample.name);
                progress("method_call:" + sample.name);
                double value = ((Number)method.invoke(operator, sample.phase, sample.weight, sample.separation)).doubleValue();
                if (!Double.isFinite(value)) throw new ArithmeticException("Nonfinite method return for " + sample.name);
                Map<String,Object> row = new LinkedHashMap<>();
                row.put("name", sample.name); row.put("n", sample.phase.length);
                row.put("dt_seconds", sample.dt); row.put("java_block_offset_pixels", value);
                results.add(row);
                progress("method_return:" + sample.name);
            }
            report.put("status", "method_calls_completed");
            report.put("actual_installed_method_calls", results.size());
            progress("completed");
        } catch (Throwable problem) {
            if (problem instanceof InvocationTargetException && problem.getCause() != null) problem = problem.getCause();
            report.put("status", "failed"); report.put("failure_stage", stage);
            report.put("error_class", problem.getClass().getName()); report.put("error_message", problem.toString());
            report.put("actual_installed_method_calls", results.size());
            problem.printStackTrace(System.err); System.err.flush(); exit = 2;
        }
        String encoded = json(report);
        if (output != null) Files.writeString(output, encoded + "\n", StandardCharsets.UTF_8);
        System.out.println(encoded); System.out.flush();
        System.exit(exit);
    }
}
