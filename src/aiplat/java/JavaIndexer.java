import com.sun.source.tree.ClassTree;
import com.sun.source.tree.CompilationUnitTree;
import com.sun.source.tree.ImportTree;
import com.sun.source.tree.LineMap;
import com.sun.source.tree.MemberReferenceTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.tree.NewClassTree;
import com.sun.source.tree.Tree;
import com.sun.source.tree.VariableTree;
import com.sun.source.util.JavacTask;
import com.sun.source.util.SourcePositions;
import com.sun.source.util.TreePath;
import com.sun.source.util.TreePathScanner;
import com.sun.source.util.Trees;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.SimpleFileVisitor;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import javax.lang.model.element.Element;
import javax.lang.model.element.ElementKind;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.PackageElement;
import javax.lang.model.element.TypeElement;
import javax.lang.model.element.VariableElement;
import javax.lang.model.type.TypeMirror;
import javax.lang.model.util.Elements;
import javax.lang.model.util.Types;
import javax.tools.Diagnostic;
import javax.tools.DiagnosticCollector;
import javax.tools.JavaCompiler;
import javax.tools.JavaFileObject;
import javax.tools.StandardJavaFileManager;
import javax.tools.ToolProvider;

/**
 * Статический индексатор Java на JDK Compiler API.
 *
 * Запускается как отдельный процесс и отдаёт JSON. Ядро платформы ничего не
 * знает про Java: адаптер обязан соблюдать общий контракт (см. docs).
 */
public final class JavaIndexer {
    private static final int MAX_DIAGNOSTICS = 50;
    // walkFileTree не заходит в каталог на глубине maxDepth, поэтому реальная
    // граница — maxDepth - 1. 10 покрывает 9 уровней вложенности (монорепы).
    private static final int MAX_DISCOVERY_DEPTH = 10;
    /** Каталоги, в которых заведомо нет исходников; обход в них дорог и бесполезен. */
    private static final Set<String> HEAVY_DIRS = Set.of(
            ".git", ".hg", ".svn", ".venv", "venv", "node_modules", ".gradle", ".idea", ".cache");
    private static final Set<String> BUILD_DIRS = Set.of("target", "build", "out", "dist");

    public static void main(String[] args) throws Exception {
        Map<String, String> options = parseOptions(args);
        Path root = Paths.get(options.getOrDefault("root", ".")).toAbsolutePath().normalize();

        List<Path> sourceRoots = discoverSourceRoots(root, options);
        List<Path> classpath = discoverClasspath(root, options);
        boolean partial = options.containsKey("files");
        List<Path> files = partial ? requestedFiles(root, options) : discoverFiles(sourceRoots);
        Set<Path> requested = files.stream()
                .map(path -> path.toAbsolutePath().normalize())
                .collect(Collectors.toSet());
        Path out = Paths.get(options.getOrDefault("out", "java-index.json")).toAbsolutePath();

        List<Map<String, Object>> symbols = new ArrayList<>();
        List<Map<String, Object>> calls = new ArrayList<>();
        List<Map<String, Object>> relations = new ArrayList<>();
        List<Map<String, Object>> fileEntries = new ArrayList<>();
        List<Map<String, Object>> diagnosticsOut = new ArrayList<>();

        if (files.isEmpty()) {
            writeJson(out, envelope(root, options, sourceRoots, classpath, fileEntries, symbols, calls,
                    relations, diagnosticsOut, "нет .java файлов в источниковых каталогах"));
            return;
        }

        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        if (compiler == null) {
            throw new IllegalStateException("нужен JDK (ToolProvider.getSystemJavaCompiler вернул null)");
        }

        DiagnosticCollector<JavaFileObject> diagnostics = new DiagnosticCollector<>();
        StandardJavaFileManager fileManager =
                compiler.getStandardFileManager(diagnostics, null, StandardCharsets.UTF_8);
        boolean keepClasses = options.containsKey("classes-out");
        Path buildDir;
        if (keepClasses) {
            Path configured = Paths.get(options.get("classes-out"));
            if (!configured.isAbsolute()) {
                configured = root.resolve(configured);
            }
            buildDir = configured.toAbsolutePath().normalize();
            Files.createDirectories(buildDir);
        } else {
            buildDir = Files.createTempDirectory("aiplat-javac-");
        }

        List<String> compileOptions = new ArrayList<>(List.of("-proc:none", "-nowarn", "-d", buildDir.toString()));
        if (!classpath.isEmpty()) {
            compileOptions.add("-classpath");
            compileOptions.add(classpath.stream().map(Path::toString).collect(Collectors.joining(File.pathSeparator)));
        }
        // При частичной индексации явно переданы только изменённые файлы, но
        // javac должен видеть остальные исходники для разрешения ссылок.
        // Для многомодульной индексации адаптер задаёт sourcepath явно, чтобы
        // модуль не видел исходники независимых модулей.
        List<Path> sourcepath = options.containsKey("sourcepath")
                ? pathsFromOption(root, options.get("sourcepath"))
                : (partial ? sourceRoots : List.of());
        if (!sourcepath.isEmpty()) {
            compileOptions.add("-sourcepath");
            compileOptions.add(sourcepath.stream().map(Path::toString)
                    .collect(Collectors.joining(File.pathSeparator)));
        }

        JavacTask task = (JavacTask) compiler.getTask(
                null, fileManager, diagnostics, compileOptions, null,
                fileManager.getJavaFileObjectsFromPaths(files));

        trees = Trees.instance(task);
        types = task.getTypes();
        elements = task.getElements();
        positions = trees.getSourcePositions();

        Iterable<? extends CompilationUnitTree> units = task.parse();
        try {
            task.analyze();
        } catch (RuntimeException | Error attributionFailure) {
            diagnosticsOut.add(mapOf(
                    "severity", "error",
                    "message", "атрибуция прервана: " + attributionFailure.getClass().getSimpleName(),
                    "file", null,
                    "line", null));
        }
        Set<String> seenSymbols = new LinkedHashSet<>();
        for (CompilationUnitTree unit : units) {
            Path file = Paths.get(unit.getSourceFile().toUri()).toAbsolutePath().normalize();
            // javac с -sourcepath может разобрать зависимости; в частичный
            // payload попадают только явно запрошенные файлы.
            if (partial && !requested.contains(file)) {
                continue;
            }
            String rel = relative(root, file);
            String module = moduleFor(root, file, sourceRoots);
            fileEntries.add(mapOf(
                    "path", rel,
                    "module", module,
                    "hash", sha256(file),
                    "size", fileSize(file)));

            Collector collector = new Collector(unit, rel, module, seenSymbols);
            collector.scan(unit, null);
            symbols.addAll(collector.symbols);
            calls.addAll(collector.calls);
            relations.addAll(collector.relations);
        }

        for (Diagnostic<? extends JavaFileObject> diagnostic : diagnostics.getDiagnostics()) {
            if (diagnosticsOut.size() >= MAX_DIAGNOSTICS) {
                break;
            }
            String file = diagnostic.getSource() == null
                    ? null
                    : relative(root, Paths.get(diagnostic.getSource().toUri()));
            diagnosticsOut.add(mapOf(
                    "severity", diagnostic.getKind().name().toLowerCase(Locale.ROOT),
                    "message", truncate(diagnostic.getMessage(Locale.ROOT), 500),
                    "file", file,
                    "line", diagnostic.getLineNumber() > 0 ? diagnostic.getLineNumber() : null));
        }

        if (keepClasses) {
            try {
                task.generate();
            } catch (RuntimeException | Error generationFailure) {
                diagnosticsOut.add(mapOf(
                        "severity", "error",
                        "message", "генерация классов прервана: "
                                + generationFailure.getClass().getSimpleName(),
                        "file", null,
                        "line", null));
            }
        }

        writeJson(out, envelope(root, options, sourceRoots, classpath, fileEntries, symbols, calls,
                relations, diagnosticsOut, null));
        fileManager.close();
        if (!keepClasses) {
            deleteRecursively(buildDir);
        }
    }

    // ── сбор фактов ─────────────────────────────────────────────────────
    private static Trees trees;
    private static Types types;
    private static Elements elements;
    private static SourcePositions positions;

    private static final class Collector extends TreePathScanner<Void, Void> {
        final List<Map<String, Object>> symbols = new ArrayList<>();
        final List<Map<String, Object>> calls = new ArrayList<>();
        final List<Map<String, Object>> relations = new ArrayList<>();
        private final CompilationUnitTree unit;
        private final LineMap lineMap;
        private final String file;
        private final String module;
        private final Set<String> seen;

        Collector(CompilationUnitTree unit, String file, String module, Set<String> seen) {
            this.unit = unit;
            this.lineMap = unit.getLineMap();
            this.file = file;
            this.module = module;
            this.seen = seen;
        }

        @Override
        public Void visitClass(ClassTree node, Void unused) {
            Element element = trees.getElement(getCurrentPath());
            if (element instanceof TypeElement typeElement) {
                String id = typeId(typeElement);
                if (id != null && seen.add(id)) {
                    symbols.add(symbol(
                            id,
                            typeKind(typeElement),
                            typeElement.getSimpleName().toString(),
                            id,
                            null,
                            null,
                            file,
                            startLine(node),
                            endLine(node),
                            module,
                            modifiers(element)));
                }
                if (id != null) {
                    TypeMirror superclass = typeElement.getSuperclass();
                    if (superclass != null && !superclass.toString().equals("java.lang.Object")
                            && !superclass.getKind().name().equals("NONE")) {
                        relations.add(relation(id, safeErasure(superclass), "extends", file, startLine(node)));
                    }
                    for (TypeMirror implemented : typeElement.getInterfaces()) {
                        relations.add(relation(id, safeErasure(implemented), "implements", file, startLine(node)));
                    }
                }
            }
            return super.visitClass(node, unused);
        }

        @Override
        public Void visitMethod(MethodTree node, Void unused) {
            Element element = trees.getElement(getCurrentPath());
            if (element instanceof ExecutableElement method) {
                String owner = ownerId(method);
                String id = methodId(method);
                if (owner != null && id != null && seen.add(id)) {
                    symbols.add(symbol(
                            id,
                            method.getSimpleName().contentEquals("<init>") ? "constructor" : "method",
                            method.getSimpleName().toString(),
                            owner + "." + method.getSimpleName(),
                            owner,
                            signature(method),
                            file,
                            startLine(node),
                            endLine(node),
                            module,
                            modifiers(element)));
                }
            }
            return super.visitMethod(node, unused);
        }

        @Override
        public Void visitVariable(VariableTree node, Void unused) {
            Element element = trees.getElement(getCurrentPath());
            if (element instanceof VariableElement variable) {
                Element enclosing = variable.getEnclosingElement();
                if (enclosing instanceof TypeElement ownerType) {
                    String owner = typeId(ownerType);
                    if (owner != null) {
                        String id = owner + "#" + variable.getSimpleName();
                        if (seen.add(id)) {
                            symbols.add(symbol(
                                    id,
                                    "field",
                                    variable.getSimpleName().toString(),
                                    owner + "." + variable.getSimpleName(),
                                    owner,
                                    variable.asType().toString(),
                                    file,
                                    startLine(node),
                                    endLine(node),
                                    module,
                                    modifiers(variable)));
                        }
                    }
                }
            }
            return super.visitVariable(node, unused);
        }

        @Override
        public Void visitMethodInvocation(MethodInvocationTree node, Void unused) {
            recordCall(getCurrentPath(), node, node.getMethodSelect().toString());
            return super.visitMethodInvocation(node, unused);
        }

        @Override
        public Void visitNewClass(NewClassTree node, Void unused) {
            recordCall(getCurrentPath(), node, "new " + node.getIdentifier());
            return super.visitNewClass(node, unused);
        }

        @Override
        public Void visitMemberReference(MemberReferenceTree node, Void unused) {
            recordCall(getCurrentPath(), node, node.getQualifierExpression() + "::" + node.getName());
            return super.visitMemberReference(node, unused);
        }

        @Override
        public Void visitImport(ImportTree node, Void unused) {
            String name = node.getQualifiedIdentifier().toString();
            relations.add(relation("file:" + file, name, node.isStatic() ? "static_import" : "import",
                    file, startLine(node)));
            return super.visitImport(node, unused);
        }

        private void recordCall(TreePath path, Tree node, String hint) {
            String caller = enclosingCallable(path);
            if (caller == null) {
                return;
            }
            long position = positions.getStartPosition(unit, node);
            int line = position >= 0 ? (int) lineMap.getLineNumber(position) : 0;
            int column = position >= 0 ? (int) lineMap.getColumnNumber(position) : 0;

            Element target = trees.getElement(path);
            if (target instanceof ExecutableElement executable) {
                String callee = methodId(executable);
                if (callee != null) {
                    calls.add(call(caller, callee, "exact", dispatch(executable), file, line, column, null));
                    return;
                }
            }
            calls.add(call(caller, null, "unresolved", null, file, line, column, truncate(hint, 200)));
        }

        private String enclosingCallable(TreePath path) {
            for (TreePath current = path.getParentPath(); current != null; current = current.getParentPath()) {
                Tree.Kind kind = current.getLeaf().getKind();
                // Только настоящие границы исполнения: метод или лямбда.
                // Иначе дерево вложенного вызова (MethodInvocation) вернёт
                // элемент внешнего вызова и станет «вызывающим» ошибочно.
                if (kind != Tree.Kind.METHOD && kind != Tree.Kind.LAMBDA_EXPRESSION) {
                    continue;
                }
                Element element = trees.getElement(current);
                if (element instanceof ExecutableElement executable) {
                    return methodId(executable);
                }
            }
            return null;
        }

        private int startLine(Tree node) {
            long position = positions.getStartPosition(unit, node);
            return position < 0 ? 0 : (int) lineMap.getLineNumber(position);
        }

        private int endLine(Tree node) {
            long position = positions.getEndPosition(unit, node);
            return position < 0 ? startLine(node) : (int) lineMap.getLineNumber(position);
        }
    }

    // ── идентификаторы ──────────────────────────────────────────────────
    private static String typeId(TypeElement element) {
        String qualified = element.getQualifiedName().toString();
        if (qualified == null || qualified.isEmpty()) {
            Element enclosing = element.getEnclosingElement();
            if (enclosing instanceof TypeElement parent) {
                String parentId = typeId(parent);
                return parentId == null ? null : parentId + "." + element.getSimpleName();
            }
            return null;
        }
        return qualified;
    }

    private static String ownerId(ExecutableElement method) {
        Element enclosing = method.getEnclosingElement();
        if (enclosing instanceof TypeElement type) {
            return typeId(type);
        }
        return null;
    }

    private static String methodId(ExecutableElement method) {
        String owner = ownerId(method);
        if (owner == null) {
            return null;
        }
        return owner + "#" + method.getSimpleName() + "(" + parameterTypes(method) + ")";
    }

    private static String signature(ExecutableElement method) {
        String params = method.getParameters().stream()
                .map(parameter -> safeErasure(parameter.asType()))
                .collect(Collectors.joining(", "));
        return method.getSimpleName() + "(" + params + "): " + safeErasure(method.getReturnType());
    }

    private static String parameterTypes(ExecutableElement method) {
        return method.getParameters().stream()
                .map(parameter -> safeErasure(parameter.asType()))
                .collect(Collectors.joining(","));
    }

    private static String safeErasure(TypeMirror type) {
        try {
            return types.erasure(type).toString();
        } catch (RuntimeException ignored) {
            return type.toString();
        }
    }

    private static String dispatch(ExecutableElement method) {
        if (method.getKind() == ElementKind.CONSTRUCTOR) {
            return "direct";
        }
        Set<Modifier> modifiers = method.getModifiers();
        if (modifiers.contains(Modifier.STATIC)
                || modifiers.contains(Modifier.PRIVATE)
                || modifiers.contains(Modifier.FINAL)) {
            return "direct";
        }
        Element owner = method.getEnclosingElement();
        if (owner != null && owner.getKind() == ElementKind.INTERFACE) {
            return "interface";
        }
        return "virtual";
    }

    private static String typeKind(TypeElement element) {
        return switch (element.getKind()) {
            case INTERFACE -> "interface";
            case ENUM -> "enum";
            case ANNOTATION_TYPE -> "annotation";
            case RECORD -> "record";
            default -> "class";
        };
    }

    private static String modifiers(Element element) {
        return element.getModifiers().stream()
                .map(modifier -> modifier.name().toLowerCase(Locale.ROOT))
                .sorted()
                .collect(Collectors.joining(" "));
    }

    // ── файловая система ────────────────────────────────────────────────
    private static List<Path> discoverSourceRoots(Path root, Map<String, String> options) {
        if (options.containsKey("source")) {
            return splitPaths(options.get("source")).stream()
                    .map(path -> path.isAbsolute() ? path : root.resolve(path))
                    .map(Path::normalize)
                    .filter(Files::isDirectory)
                    .toList();
        }

        List<Path> conventional = new ArrayList<>();
        for (String candidate : List.of("src/main/java", "src/test/java")) {
            Path path = root.resolve(candidate);
            if (Files.isDirectory(path)) {
                conventional.add(path);
            }
        }
        if (!conventional.isEmpty()) {
            return conventional;
        }

        Set<String> skip = new LinkedHashSet<>(HEAVY_DIRS);
        skip.addAll(BUILD_DIRS);
        List<Path> discovered = new ArrayList<>();
        try {
            walkDirectories(root, skip, path -> {
                if (path.endsWith("src/main/java") || path.endsWith("src/test/java")) {
                    discovered.add(path);
                }
            });
        } catch (IOException ignored) {
            // fallback ниже
        }
        if (!discovered.isEmpty()) {
            discovered.sort(Comparator.naturalOrder());
            return discovered;
        }
        return List.of(root);
    }

    private static List<Path> discoverClasspath(Path root, Map<String, String> options) {
        Set<Path> entries = new LinkedHashSet<>();
        if (options.containsKey("classpath")) {
            entries.addAll(splitPaths(options.get("classpath")));
        }
        // Скомпилированные модули Maven/Gradle: сборщик не запускаем, но готовые
        // каталоги классов используем как classpath. Для многомодульного режима
        // адаптер сам передаёт classpath каждого модуля.
        if (!options.containsKey("no-auto-classpath")) {
            try {
                walkDirectories(root, HEAVY_DIRS, path -> {
                    if (isClassOutput(path)) {
                        entries.add(path);
                    }
                });
            } catch (IOException ignored) {
                // без автоclasspath индексация продолжится
            }
        }
        return new ArrayList<>(entries);
    }

    private static boolean isClassOutput(Path path) {
        String value = path.toString().replace('\\', '/');
        return value.endsWith("/target/classes")
                || value.endsWith("/target/test-classes")
                || value.endsWith("/build/classes/java/main")
                || value.endsWith("/build/classes/java/test");
    }

    private static void walkDirectories(Path root, Set<String> skipNames, Consumer<Path> visitor)
            throws IOException {
        Files.walkFileTree(root, Set.of(), MAX_DISCOVERY_DEPTH, new SimpleFileVisitor<Path>() {
            @Override
            public FileVisitResult preVisitDirectory(Path directory, BasicFileAttributes attributes) {
                Path name = directory.getFileName();
                if (!directory.equals(root) && name != null && skipNames.contains(name.toString())) {
                    return FileVisitResult.SKIP_SUBTREE;
                }
                visitor.accept(directory);
                return FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult visitFileFailed(Path file, IOException error) {
                // Нечитаемый каталог не должен валить индексацию целиком.
                return FileVisitResult.CONTINUE;
            }
        });
    }

    private static List<Path> splitPaths(String raw) {
        List<Path> result = new ArrayList<>();
        for (String candidate : raw.split(File.pathSeparator)) {
            if (!candidate.isBlank()) {
                result.add(Paths.get(candidate).toAbsolutePath().normalize());
            }
        }
        return result;
    }

    private static List<Path> pathsFromOption(Path root, String raw) {
        List<Path> result = new ArrayList<>();
        if (raw == null) {
            return result;
        }
        for (String candidate : raw.split(File.pathSeparator)) {
            if (candidate.isBlank()) {
                continue;
            }
            Path path = Paths.get(candidate);
            if (!path.isAbsolute()) {
                path = root.resolve(path);
            }
            result.add(path.toAbsolutePath().normalize());
        }
        return result;
    }

    private static List<Path> discoverFiles(List<Path> sourceRoots) throws IOException {
        List<Path> files = new ArrayList<>();
        for (Path sourceRoot : sourceRoots) {
            if (!Files.isDirectory(sourceRoot)) {
                continue;
            }
            try (Stream<Path> stream = Files.walk(sourceRoot)) {
                stream.filter(Files::isRegularFile)
                        .filter(path -> path.toString().endsWith(".java"))
                        .sorted()
                        .forEach(files::add);
            }
        }
        return files;
    }

    private static List<Path> requestedFiles(Path root, Map<String, String> options) {
        List<Path> files = new ArrayList<>();
        String raw = options.get("files");
        if (raw == null || raw.isBlank()) {
            return files;
        }
        for (String candidate : raw.split(File.pathSeparator)) {
            if (candidate.isBlank()) {
                continue;
            }
            Path path = Paths.get(candidate);
            if (!path.isAbsolute()) {
                path = root.resolve(path);
            }
            path = path.toAbsolutePath().normalize();
            if (Files.isRegularFile(path) && path.toString().endsWith(".java")) {
                files.add(path);
            }
        }
        files.sort(Comparator.naturalOrder());
        return files;
    }

    private static String moduleFor(Path root, Path file, List<Path> sourceRoots) {
        for (Path sourceRoot : sourceRoots) {
            if (file.startsWith(sourceRoot)) {
                Path relative = root.relativize(sourceRoot);
                String value = relative.toString().replace('\\', '/');
                value = value.replaceAll("/?src/(main|test)/java$", "");
                if (value.isBlank() || value.equals(".")) {
                    return "root";
                }
                return value;
            }
        }
        return "root";
    }

    private static String relative(Path root, Path file) {
        try {
            return root.relativize(file).toString().replace('\\', '/');
        } catch (IllegalArgumentException ignored) {
            return file.toString();
        }
    }

    private static String sha256(Path file) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] bytes = digest.digest(Files.readAllBytes(file));
            StringBuilder builder = new StringBuilder();
            for (byte value : bytes) {
                builder.append(String.format("%02x", value));
            }
            return builder.toString();
        } catch (Exception error) {
            return "";
        }
    }

    private static Long fileSize(Path file) {
        try {
            return Files.size(file);
        } catch (IOException ignored) {
            return null;
        }
    }

    private static void deleteRecursively(Path directory) {
        try (Stream<Path> stream = Files.walk(directory)) {
            stream.sorted((left, right) -> right.getNameCount() - left.getNameCount())
                    .forEach(path -> {
                        try {
                            Files.deleteIfExists(path);
                        } catch (IOException ignored) {
                            // временный каталог, мусор допустим
                        }
                    });
        } catch (IOException ignored) {
            // не критично
        }
    }

    // ── JSON ────────────────────────────────────────────────────────────
    private static Map<String, Object> envelope(
            Path root,
            Map<String, String> options,
            List<Path> sourceRoots,
            List<Path> classpath,
            List<Map<String, Object>> files,
            List<Map<String, Object>> symbols,
            List<Map<String, Object>> calls,
            List<Map<String, Object>> relations,
            List<Map<String, Object>> diagnostics,
            String note) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("schema_version", 1);
        payload.put("language", "java");
        payload.put("adapter", "jdk-compiler");
        payload.put("root", root.toString());
        payload.put("generated_at", Instant.now().toString());
        payload.put("source_roots", sourceRoots.stream().map(path -> relative(root, path)).toList());
        payload.put("classpath", classpath.stream().map(Path::toString).toList());
        payload.put("files", files);
        payload.put("symbols", symbols);
        payload.put("calls", calls);
        payload.put("relations", relations);
        payload.put("diagnostics", diagnostics);
        payload.put("note", note);
        return payload;
    }

    private static Map<String, Object> symbol(
            String id, String kind, String name, String qualifiedName, String ownerId,
            String signature, String file, int startLine, int endLine, String module, String modifiers) {
        Map<String, Object> value = new LinkedHashMap<>();
        value.put("id", id);
        value.put("kind", kind);
        value.put("name", name);
        value.put("qualified_name", qualifiedName);
        value.put("owner_id", ownerId);
        value.put("signature", signature);
        value.put("file_path", file);
        value.put("start_line", startLine);
        value.put("end_line", endLine);
        value.put("module", module);
        value.put("modifiers", modifiers);
        return value;
    }

    private static Map<String, Object> call(
            String caller, String callee, String resolution, String dispatchKind,
            String file, int line, int column, String hint) {
        Map<String, Object> value = new LinkedHashMap<>();
        value.put("caller_id", caller);
        value.put("callee_id", callee);
        value.put("resolution", resolution);
        value.put("dispatch", dispatchKind);
        value.put("file_path", file);
        value.put("line", line);
        value.put("column", column);
        value.put("callee_hint", hint);
        return value;
    }

    private static Map<String, Object> relation(String from, String to, String kind, String file, int line) {
        Map<String, Object> value = new LinkedHashMap<>();
        value.put("from_id", from);
        value.put("to_id", to);
        value.put("kind", kind);
        value.put("file_path", file);
        value.put("line", line);
        return value;
    }

    private static Map<String, Object> mapOf(Object... pairs) {
        Map<String, Object> value = new LinkedHashMap<>();
        for (int index = 0; index + 1 < pairs.length; index += 2) {
            value.put(String.valueOf(pairs[index]), pairs[index + 1]);
        }
        return value;
    }

    private static void writeJson(Path out, Object payload) throws IOException {
        if (out.getParent() != null) {
            Files.createDirectories(out.getParent());
        }
        Files.writeString(out, toJson(payload), StandardCharsets.UTF_8);
    }

    @SuppressWarnings("unchecked")
    private static String toJson(Object value) {
        StringBuilder builder = new StringBuilder();
        if (value == null) {
            return "null";
        }
        if (value instanceof String text) {
            return quote(text);
        }
        if (value instanceof Number || value instanceof Boolean) {
            return value.toString();
        }
        if (value instanceof Map<?, ?> map) {
            builder.append('{');
            boolean first = true;
            for (Map.Entry<String, Object> entry : ((Map<String, Object>) map).entrySet()) {
                if (!first) {
                    builder.append(',');
                }
                first = false;
                builder.append(quote(entry.getKey())).append(':').append(toJson(entry.getValue()));
            }
            return builder.append('}').toString();
        }
        if (value instanceof Iterable<?> iterable) {
            builder.append('[');
            boolean first = true;
            for (Object item : iterable) {
                if (!first) {
                    builder.append(',');
                }
                first = false;
                builder.append(toJson(item));
            }
            return builder.append(']').toString();
        }
        return quote(value.toString());
    }

    private static String quote(String text) {
        StringBuilder builder = new StringBuilder("\"");
        for (int index = 0; index < text.length(); index++) {
            char ch = text.charAt(index);
            switch (ch) {
                case '"' -> builder.append("\\\"");
                case '\\' -> builder.append("\\\\");
                case '\n' -> builder.append("\\n");
                case '\r' -> builder.append("\\r");
                case '\t' -> builder.append("\\t");
                default -> {
                    if (ch < 0x20) {
                        builder.append(String.format("\\u%04x", (int) ch));
                    } else {
                        builder.append(ch);
                    }
                }
            }
        }
        return builder.append('"').toString();
    }

    private static String truncate(String value, int max) {
        if (value == null) {
            return null;
        }
        String normalized = value.replaceAll("\\s+", " ").strip();
        return normalized.length() <= max ? normalized : normalized.substring(0, max) + "…";
    }

    private static Map<String, String> parseOptions(String[] args) {
        Map<String, String> options = new LinkedHashMap<>();
        for (int index = 0; index < args.length; index++) {
            String argument = args[index];
            if (!argument.startsWith("--")) {
                continue;
            }
            String key = argument.substring(2);
            if (index + 1 < args.length && !args[index + 1].startsWith("--")) {
                options.put(key, args[++index]);
            } else {
                options.put(key, "true");
            }
        }
        return options;
    }
}
