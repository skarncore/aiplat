from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from aiplat.codeintel import CodeIntel, JavaAdapter, reindex_project
from aiplat.codeintel.java_dependencies import resolve_external_dependencies

FIXTURE = Path(__file__).parent / "fixtures" / "java-external"
MODULES_FIXTURE = Path(__file__).parent / "fixtures" / "java-modules"

requires_jdk = pytest.mark.skipif(
    not (shutil.which("java") and shutil.which("javac")),
    reason="нужен JDK (java и javac)",
)


def _fake_jar(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not a real jar")
    return path


def _compile_greeter_jar(tmp_path: Path) -> Path:
    source = tmp_path / "libsrc" / "com" / "ext" / "Greeter.java"
    source.parent.mkdir(parents=True)
    source.write_text(
        "package com.ext;\n"
        "public class Greeter {\n"
        "    public String greet() { return \"hi\"; }\n"
        "}\n",
        encoding="utf-8",
    )
    classes = tmp_path / "libclasses"
    classes.mkdir()
    subprocess.run(
        ["javac", "-d", str(classes), str(source)],
        check=True,
        capture_output=True,
    )
    jar = tmp_path / "greeter-1.0.jar"
    with zipfile.ZipFile(jar, "w") as archive:
        for item in classes.rglob("*.class"):
            archive.write(item, item.relative_to(classes).as_posix())
    return jar


def _external_project(tmp_path: Path) -> Path:
    root = tmp_path / "java-external"
    shutil.copytree(FIXTURE, root)
    return root


def test_maven_resolver_uses_properties_and_dependency_management(tmp_path):
    root = _external_project(tmp_path)
    (root / "pom.xml").write_text(
        "<project>"
        "<groupId>com.acme</groupId><artifactId>app</artifactId><version>1.0</version>"
        "<properties><greeter.version>1.0</greeter.version></properties>"
        "<dependencyManagement><dependencies><dependency>"
        "<groupId>com.ext</groupId><artifactId>greeter</artifactId>"
        "<version>${greeter.version}</version>"
        "</dependency></dependencies></dependencyManagement>"
        "<dependencies><dependency>"
        "<groupId>com.ext</groupId><artifactId>greeter</artifactId>"
        "</dependency></dependencies>"
        "</project>",
        encoding="utf-8",
    )
    jar = _fake_jar(
        tmp_path / "m2" / "com" / "ext" / "greeter" / "1.0" / "greeter-1.0.jar"
    )

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "m2",
        gradle_cache=tmp_path / "gradle-cache",
    )

    assert result.paths == [jar]
    assert result.diagnostics == []


def test_maven_resolver_reports_missing_jar(tmp_path):
    root = _external_project(tmp_path)
    (root / "pom.xml").write_text(
        "<project><groupId>com.acme</groupId><artifactId>app</artifactId>"
        "<version>1.0</version><dependencies><dependency>"
        "<groupId>com.ext</groupId><artifactId>greeter</artifactId><version>1.0</version>"
        "</dependency></dependencies></project>",
        encoding="utf-8",
    )

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "empty-m2",
        gradle_cache=tmp_path / "gradle-cache",
    )

    assert result.paths == []
    assert any(
        "Maven-зависимость не найдена локально: com.ext:greeter:1.0"
        in str(item["message"])
        for item in result.diagnostics
    )


def test_maven_resolver_ignores_internal_module_dependency(tmp_path):
    root = tmp_path / "java-modules"
    shutil.copytree(MODULES_FIXTURE, root)

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "empty-m2",
        gradle_cache=tmp_path / "gradle-cache",
        internal_directories=[root / "core", root / "app"],
    )

    assert not [
        item
        for item in result.diagnostics
        if "com.acme:core" in str(item.get("message"))
    ]


def test_gradle_resolver_uses_local_cache_and_version_variable(tmp_path):
    root = _external_project(tmp_path)
    (root / "app" / "build.gradle").write_text(
        "plugins { id 'java' }\n"
        "def greeterVersion = '1.0'\n"
        "dependencies { implementation 'com.ext:greeter:$greeterVersion' }\n",
        encoding="utf-8",
    )
    jar = _fake_jar(
        tmp_path
        / "gradle-cache"
        / "com.ext"
        / "greeter"
        / "1.0"
        / "hash"
        / "greeter-1.0.jar"
    )

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "m2",
        gradle_cache=tmp_path / "gradle-cache",
    )

    assert result.paths == [jar]
    assert result.diagnostics == []


def test_gradle_resolver_uses_version_catalog_and_lockfile(tmp_path):
    root = _external_project(tmp_path)
    (root / "gradle").mkdir()
    (root / "gradle" / "libs.versions.toml").write_text(
        "[versions]\n"
        'greeter = "1.0"\n'
        "[libraries]\n"
        'greeter = { module = "com.ext:greeter", version.ref = "greeter" }\n',
        encoding="utf-8",
    )
    (root / "app" / "build.gradle").write_text(
        "dependencies {\n    implementation(libs.greeter)\n}\n",
        encoding="utf-8",
    )
    (root / "gradle.lockfile").write_text(
        "com.ext:greeter:1.0=compileClasspath\n",
        encoding="utf-8",
    )
    jar = _fake_jar(
        tmp_path
        / "gradle-cache"
        / "com.ext"
        / "greeter"
        / "1.0"
        / "hash"
        / "greeter-1.0.jar"
    )

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "m2",
        gradle_cache=tmp_path / "gradle-cache",
    )

    assert result.paths == [jar]
    assert result.diagnostics == []


@requires_jdk
def test_maven_dependency_is_added_to_classpath(tmp_path):
    root = _external_project(tmp_path)
    (root / "pom.xml").write_text(
        "<project><groupId>com.acme</groupId><artifactId>app</artifactId>"
        "<version>1.0</version><dependencies><dependency>"
        "<groupId>com.ext</groupId><artifactId>greeter</artifactId><version>1.0</version>"
        "</dependency></dependencies></project>",
        encoding="utf-8",
    )
    repo = tmp_path / "m2"
    jar = repo / "com" / "ext" / "greeter" / "1.0" / "greeter-1.0.jar"
    jar.parent.mkdir(parents=True)
    shutil.copy(_compile_greeter_jar(tmp_path), jar)

    payload = JavaAdapter(
        cache_dir=tmp_path / "cache",
        maven_repo=repo,
        gradle_cache=tmp_path / "gradle-cache",
    ).index(root)

    exact = [
        call
        for call in payload.calls
        if call.callee_id == "com.ext.Greeter#greet()"
        and call.resolution == "exact"
    ]
    assert exact, "Maven-зависимость не попала в classpath"
    assert any(str(jar) == entry for entry in payload.classpath)
    assert not [
        item
        for item in payload.diagnostics
        if "Maven-зависимость не найдена" in str(item.get("message"))
    ]


@requires_jdk
def test_missing_maven_dependency_is_honest_unresolved(tmp_path):
    root = _external_project(tmp_path)
    (root / "pom.xml").write_text(
        "<project><groupId>com.acme</groupId><artifactId>app</artifactId>"
        "<version>1.0</version><dependencies><dependency>"
        "<groupId>com.ext</groupId><artifactId>greeter</artifactId><version>1.0</version>"
        "</dependency></dependencies></project>",
        encoding="utf-8",
    )

    payload = JavaAdapter(
        cache_dir=tmp_path / "cache",
        maven_repo=tmp_path / "empty-m2",
        gradle_cache=tmp_path / "gradle-cache",
    ).index(root)

    assert any(
        "Maven-зависимость не найдена локально: com.ext:greeter:1.0"
        in str(item.get("message"))
        for item in payload.diagnostics
    )
    assert any(
        call.callee_hint and "greet" in call.callee_hint
        for call in payload.calls
        if call.resolution == "unresolved"
    )


@requires_jdk
def test_gradle_dependency_is_added_to_classpath(tmp_path):
    root = _external_project(tmp_path)
    (root / "app" / "build.gradle").write_text(
        "plugins { id 'java' }\n"
        "dependencies {\n"
        "    implementation 'com.ext:greeter:1.0'\n"
        "}\n",
        encoding="utf-8",
    )
    cache = tmp_path / "gradle-cache"
    jar = cache / "com.ext" / "greeter" / "1.0" / "hash" / "greeter-1.0.jar"
    jar.parent.mkdir(parents=True)
    shutil.copy(_compile_greeter_jar(tmp_path), jar)

    payload = JavaAdapter(
        cache_dir=tmp_path / "cache",
        maven_repo=tmp_path / "empty-m2",
        gradle_cache=cache,
    ).index(root)

    exact = [
        call
        for call in payload.calls
        if call.callee_id == "com.ext.Greeter#greet()"
        and call.resolution == "exact"
    ]
    assert exact, "Gradle-зависимость не попала в classpath"
    assert any(str(jar) == entry for entry in payload.classpath)


@requires_jdk
def test_gradle_lockfile_change_invalidates_index(tmp_path, repo, db):
    root = _external_project(tmp_path)
    (root / "app" / "build.gradle").write_text(
        "plugins { id 'java' }\n", encoding="utf-8"
    )
    project = repo.create_project("external", str(root))

    first = reindex_project(db, project.id, root)
    assert first["mode"] == "full"

    (root / "gradle.lockfile").write_text(
        "com.ext:greeter:1.0=compileClasspath\n", encoding="utf-8"
    )
    changes = CodeIntel(db).check_stale(project.id)

    assert changes["stale"] is True
    assert "gradle.lockfile" in changes["added"]


def test_android_sdk_jar_is_added_for_android_project(tmp_path):
    root = tmp_path / "android-project"
    (root / "app").mkdir(parents=True)
    (root / "app" / "AndroidManifest.xml").write_text(
        "<manifest />", encoding="utf-8"
    )
    sdk = tmp_path / "sdk"
    jar = sdk / "platforms" / "android-35" / "android.jar"
    jar.parent.mkdir(parents=True)
    jar.write_bytes(b"not a real jar")

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "empty-m2",
        gradle_cache=tmp_path / "empty-gradle",
        android_sdk=sdk,
    )

    assert jar in result.paths
    assert not [
        item
        for item in result.diagnostics
        if "Android SDK" in str(item.get("message"))
    ]


def test_android_sdk_missing_is_reported(tmp_path):
    root = tmp_path / "android-no-sdk"
    (root / "app").mkdir(parents=True)
    (root / "app" / "AndroidManifest.xml").write_text(
        "<manifest />", encoding="utf-8"
    )
    empty_sdk = tmp_path / "empty-sdk"
    empty_sdk.mkdir()

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "empty-m2",
        gradle_cache=tmp_path / "empty-gradle",
        android_sdk=empty_sdk,
    )

    assert any(
        "Android SDK" in str(item.get("message")) for item in result.diagnostics
    )


def test_gradle_aar_uses_transformed_classes_jar(tmp_path):
    root = tmp_path / "android-aar"
    (root / "app").mkdir(parents=True)
    (root / "app" / "AndroidManifest.xml").write_text(
        "<manifest />", encoding="utf-8"
    )
    (root / "app" / "build.gradle").write_text(
        "plugins { id 'com.android.application' }\n"
        "dependencies {\n"
        "    implementation 'androidx.media3:media3-exoplayer:1.9.4'\n"
        "}\n",
        encoding="utf-8",
    )
    cache = tmp_path / "gradle" / "caches" / "modules-2" / "files-2.1"
    aar = (
        cache
        / "androidx.media3"
        / "media3-exoplayer"
        / "1.9.4"
        / "hash"
        / "media3-exoplayer-1.9.4.aar"
    )
    aar.parent.mkdir(parents=True)
    aar.write_bytes(b"not a real aar")
    classes = (
        tmp_path
        / "gradle"
        / "caches"
        / "8.9"
        / "transforms"
        / "hash"
        / "transformed"
        / "media3-exoplayer-1.9.4"
        / "jars"
        / "classes.jar"
    )
    classes.parent.mkdir(parents=True)
    classes.write_bytes(b"not a real jar")
    sdk = tmp_path / "sdk"
    jar = sdk / "platforms" / "android-35" / "android.jar"
    jar.parent.mkdir(parents=True)
    jar.write_bytes(b"not a real jar")

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "empty-m2",
        gradle_cache=cache,
        android_sdk=sdk,
    )

    assert classes in result.paths
    assert not [
        item
        for item in result.diagnostics
        if "media3-exoplayer" in str(item.get("message"))
    ]


def _write_pom(path: Path, group: str, artifact: str, version: str, deps: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "<project>"
        f"<groupId>{group}</groupId><artifactId>{artifact}</artifactId>"
        f"<version>{version}</version>"
        f"<dependencies>{deps}</dependencies>"
        "</project>",
        encoding="utf-8",
    )


def _write_aar(cache: Path, group: str, artifact: str, version: str) -> Path:
    path = (
        cache
        / group
        / artifact
        / version
        / "hash"
        / f"{artifact}-{version}.aar"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not a real aar")
    return path


def _write_classes_jar(cache: Path, artifact: str, version: str) -> Path:
    path = (
        cache.parent.parent
        / "8.9"
        / "transforms"
        / "hash"
        / "transformed"
        / f"{artifact}-{version}"
        / "jars"
        / "classes.jar"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not a real jar")
    return path


def test_gradle_transitive_pom_scopes_cycle_and_kmp_variant(tmp_path):
    root = tmp_path / "android-transitive"
    (root / "app").mkdir(parents=True)
    (root / "app" / "AndroidManifest.xml").write_text(
        "<manifest />", encoding="utf-8"
    )
    (root / "app" / "build.gradle").write_text(
        "plugins { id 'com.android.application' }\n"
        "dependencies {\n"
        "    implementation 'com.example:parent:1.0'\n"
        "}\n",
        encoding="utf-8",
    )
    cache = tmp_path / "gradle" / "caches" / "modules-2" / "files-2.1"

    parent = _write_aar(cache, "com.example", "parent", "1.0")
    child = _write_aar(cache, "com.example", "child", "1.0")
    parent_jar = _write_classes_jar(cache, "parent", "1.0")
    child_jar = _write_classes_jar(cache, "child", "1.0")
    _write_pom(
        parent.parent / "parent-1.0.pom",
        "com.example",
        "parent",
        "1.0",
        "<dependency><groupId>com.example</groupId>"
        "<artifactId>child</artifactId><version>1.0</version>"
        "<scope>compile</scope></dependency>"
        "<dependency><groupId>com.example</groupId>"
        "<artifactId>optional</artifactId><version>1.0</version>"
        "<optional>true</optional></dependency>"
        "<dependency><groupId>com.example</groupId>"
        "<artifactId>testonly</artifactId><version>1.0</version>"
        "<scope>test</scope></dependency>"
        "<dependency><groupId>com.example</groupId>"
        "<artifactId>multi</artifactId><version>1.0</version>"
        "</dependency>",
    )
    _write_pom(
        child.parent / "child-1.0.pom",
        "com.example",
        "child",
        "1.0",
        "<dependency><groupId>com.example</groupId>"
        "<artifactId>parent</artifactId><version>1.0</version>"
        "</dependency>",
    )
    kmp = (
        cache
        / "com.example"
        / "multi-jvm"
        / "1.0"
        / "hash"
        / "multi-jvm-1.0.jar"
    )
    kmp.parent.mkdir(parents=True, exist_ok=True)
    kmp.write_bytes(b"not a real jar")
    sdk = tmp_path / "sdk"
    android_jar = sdk / "platforms" / "android-35" / "android.jar"
    android_jar.parent.mkdir(parents=True)
    android_jar.write_bytes(b"not a real jar")

    result = resolve_external_dependencies(
        root,
        [root / "app"],
        maven_repo=tmp_path / "empty-m2",
        gradle_cache=cache,
        android_sdk=sdk,
    )

    assert android_jar in result.paths
    assert parent_jar in result.paths
    assert child_jar in result.paths
    assert kmp in result.paths
    # optional и test-зависимости не должны попадать в classpath.
    assert not [item for item in result.paths if "optional" in str(item)]
    assert not [item for item in result.paths if "testonly" in str(item)]
    # Цикл parent -> child -> parent не должен давать предупреждений.
    assert not [
        item
        for item in result.diagnostics
        if "parent" in str(item.get("message"))
        or "child" in str(item.get("message"))
    ]
