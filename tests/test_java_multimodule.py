from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from aiplat.codeintel import (
    CodeIndexRepository,
    CodeIntel,
    JavaAdapter,
    reindex_project,
)

FIXTURES = Path(__file__).parent / "fixtures"

pytestmark = pytest.mark.skipif(
    not (shutil.which("java") and shutil.which("javac")),
    reason="нужен JDK (java и javac)",
)


def _project(tmp_path, repo, fixture: str):
    root = tmp_path / fixture
    shutil.copytree(FIXTURES / fixture, root)
    return root, repo.create_project(fixture, str(root))


def test_multi_module_index_resolves_cross_module_calls(tmp_path, repo, db):
    root, project = _project(tmp_path, repo, "java-multi")
    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)
    CodeIndexRepository(db).replace(project.id, payload)

    by_path = {item["path"]: item["module"] for item in payload.files}
    assert by_path["core/src/main/java/com/acme/core/Calculator.java"] == "core"
    assert by_path["app/src/main/java/com/acme/app/Main.java"] == "app"

    callee = "com.acme.core.Calculator#add(int,int)"
    cross_module = [call for call in payload.calls if call.callee_id == callee]
    assert cross_module, "вызов через границу модулей не разрешён"
    assert all(call.resolution == "exact" for call in cross_module)

    callers = CodeIntel(db).callers(project.id, callee)
    assert [item["caller"] for item in callers] == [
        "com.acme.app.Main#main(java.lang.String[])"
    ]


def test_maven_modules_isolate_same_fqcn_and_keep_cross_module_call(
    tmp_path, repo, db
):
    root, project = _project(tmp_path, repo, "java-modules")

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)
    CodeIndexRepository(db).replace(project.id, payload)

    modules = {item["path"]: item["module"] for item in payload.files}
    assert modules["app/src/main/java/com/acme/shared/Util.java"] == "app"
    assert modules["core/src/main/java/com/acme/shared/Util.java"] == "core"
    assert "многомодульная" in (payload.note or "")

    symbol_ids = {symbol.id for symbol in payload.symbols}
    assert "app:com.acme.shared.Util" in symbol_ids
    assert "core:com.acme.shared.Util" in symbol_ids
    assert "com.acme.shared.Util" not in symbol_ids
    assert "app:com.acme.shared.Util#appLabel()" in symbol_ids
    assert "core:com.acme.shared.Util#coreLabel()" in symbol_ids
    assert "com.acme.core.CoreService#run()" in symbol_ids

    app_calls = {
        (call.caller_id, call.callee_id)
        for call in payload.calls
        if call.file_path == "app/src/main/java/com/acme/app/Main.java"
    }
    assert (
        "com.acme.app.Main#run()",
        "app:com.acme.shared.Util#appLabel()",
    ) in app_calls
    assert (
        "com.acme.app.Main#run()",
        "com.acme.core.CoreService#run()",
    ) in app_calls
    assert not any(
        callee == "core:com.acme.shared.Util#coreLabel()"
        for _, callee in app_calls
    )

    core_calls = {
        (call.caller_id, call.callee_id)
        for call in payload.calls
        if call.file_path == "core/src/main/java/com/acme/core/CoreService.java"
    }
    assert (
        "com.acme.core.CoreService#run()",
        "core:com.acme.shared.Util#coreLabel()",
    ) in core_calls
    assert not any(
        callee == "app:com.acme.shared.Util#appLabel()"
        for _, callee in core_calls
    )

    intel = CodeIntel(db)
    assert [item["caller"] for item in intel.callers(
        project.id, "app:com.acme.shared.Util#appLabel()"
    )] == ["com.acme.app.Main#run()"]
    assert [item["caller"] for item in intel.callers(
        project.id, "core:com.acme.shared.Util#coreLabel()"
    )] == ["com.acme.core.CoreService#run()"]
    assert [item["caller"] for item in intel.callers(
        project.id, "com.acme.core.CoreService#run()"
    )] == ["com.acme.app.Main#run()"]

    imports = {
        (relation.file_path, relation.to_id)
        for relation in payload.relations
        if relation.kind == "import"
    }
    assert (
        "app/src/main/java/com/acme/app/Main.java",
        "app:com.acme.shared.Util",
    ) in imports
    assert (
        "core/src/main/java/com/acme/core/CoreService.java",
        "core:com.acme.shared.Util",
    ) in imports
    assert (
        "app/src/main/java/com/acme/app/Main.java",
        "com.acme.core.CoreService",
    ) in imports
    assert not [item for item in payload.diagnostics if item["severity"] == "error"]


def test_duplicate_fqcn_in_dependency_is_selected_by_module_graph(tmp_path, repo):
    root = tmp_path / "java-modules-dep"
    shutil.copytree(FIXTURES / "java-modules", root)

    (root / "app" / "src" / "main" / "java" / "com" / "acme" / "shared" / "Util.java").unlink()
    main = root / "app" / "src" / "main" / "java" / "com" / "acme" / "app" / "Main.java"
    main.write_text(
        main.read_text(encoding="utf-8").replace("appLabel", "coreLabel"),
        encoding="utf-8",
    )

    other = root / "other"
    source = other / "src" / "main" / "java" / "com" / "acme" / "shared"
    source.mkdir(parents=True)
    (source / "Util.java").write_text(
        "package com.acme.shared;\n"
        "public class Util {\n"
        "    public String otherLabel() { return \"other\"; }\n"
        "}\n",
        encoding="utf-8",
    )
    (other / "pom.xml").write_text(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<project xmlns=\"http://maven.apache.org/POM/4.0.0\">\n"
        "  <modelVersion>4.0.0</modelVersion>\n"
        "  <groupId>com.acme</groupId><artifactId>other</artifactId>\n"
        "  <version>1.0</version>\n"
        "</project>\n",
        encoding="utf-8",
    )
    root_pom = root / "pom.xml"
    root_pom.write_text(
        root_pom.read_text(encoding="utf-8").replace(
            "<module>app</module>",
            "<module>app</module>\n    <module>other</module>",
        ),
        encoding="utf-8",
    )

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)

    symbol_ids = {symbol.id for symbol in payload.symbols}
    assert "core:com.acme.shared.Util" in symbol_ids
    assert "other:com.acme.shared.Util" in symbol_ids
    assert "app:com.acme.shared.Util" not in symbol_ids

    app_calls = {
        (call.caller_id, call.callee_id)
        for call in payload.calls
        if call.file_path == "app/src/main/java/com/acme/app/Main.java"
    }
    assert (
        "com.acme.app.Main#run()",
        "core:com.acme.shared.Util#coreLabel()",
    ) in app_calls
    assert not any(
        callee == "other:com.acme.shared.Util#otherLabel()"
        for _, callee in app_calls
    )


def test_gradle_modules_use_declared_project_dependency(tmp_path, repo):
    root = tmp_path / "java-modules-gradle"
    shutil.copytree(FIXTURES / "java-modules", root)
    for pom in root.rglob("pom.xml"):
        pom.unlink()
    (root / "settings.gradle").write_text(
        "include ':core', ':app'\n", encoding="utf-8"
    )
    (root / "core" / "build.gradle").write_text(
        "plugins { id 'java' }\n", encoding="utf-8"
    )
    (root / "app" / "build.gradle").write_text(
        "plugins { id 'java' }\n"
        "dependencies { implementation project(':core') }\n",
        encoding="utf-8",
    )

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)

    exact = [
        call
        for call in payload.calls
        if call.caller_id == "com.acme.app.Main#run()"
        and call.callee_id == "com.acme.core.CoreService#run()"
    ]
    assert exact
    assert all(call.resolution == "exact" for call in exact)
    assert not [item for item in payload.diagnostics if item["severity"] == "error"]


def test_gradle_custom_project_dir_is_used_for_dependency(tmp_path, repo):
    root = tmp_path / "java-modules-gradle-custom"
    shutil.copytree(FIXTURES / "java-modules", root)
    for pom in root.rglob("pom.xml"):
        pom.unlink()
    (root / "libs").mkdir()
    shutil.move(str(root / "core"), str(root / "libs" / "core-lib"))
    (root / "settings.gradle").write_text(
        "include ':core', ':app'\n"
        "project(':core').projectDir = new File(settingsDir, 'libs/core-lib')\n",
        encoding="utf-8",
    )
    (root / "libs" / "core-lib" / "build.gradle").write_text(
        "plugins { id 'java' }\n", encoding="utf-8"
    )
    (root / "app" / "build.gradle").write_text(
        "plugins { id 'java' }\n"
        "dependencies { implementation project(':core') }\n",
        encoding="utf-8",
    )

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)

    exact = [
        call
        for call in payload.calls
        if call.caller_id == "com.acme.app.Main#run()"
        and call.callee_id == "com.acme.core.CoreService#run()"
    ]
    assert exact
    assert all(call.resolution == "exact" for call in exact)
    assert not [item for item in payload.diagnostics if item["severity"] == "error"]


def test_new_module_build_file_invalidates_index(tmp_path, repo, db):
    root = tmp_path / "java-modules-new-build"
    shutil.copytree(FIXTURES / "java-modules", root)
    (root / "core" / "pom.xml").unlink()
    project = repo.create_project("java-modules-new-build", str(root))

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)
    meta = CodeIndexRepository(db).replace(project.id, payload)
    assert "core/pom.xml" not in {item["path"] for item in payload.files}
    assert set(meta.extra["watch_dirs"]) >= {".", "app", "core"}
    assert CodeIntel(db).check_stale(project.id)["stale"] is False

    (root / "core" / "pom.xml").write_text(
        "<project><artifactId>core</artifactId></project>\n",
        encoding="utf-8",
    )
    changes = CodeIntel(db).check_stale(project.id)
    assert changes["stale"] is True
    assert changes["added"] == ["core/pom.xml"]

    result = reindex_project(db, project.id, root)
    assert result["mode"] == "full"
    assert result["changes"]["added"] == ["core/pom.xml"]
    assert "добавлены или удалены файлы" in result["fallback_reason"]


def test_multi_module_reindex_uses_full_fallback(tmp_path, repo, db):
    root, project = _project(tmp_path, repo, "java-modules")
    first = reindex_project(db, project.id, root)
    assert first["mode"] == "full"
    assert reindex_project(db, project.id, root)["mode"] == "noop"

    main = root / "app" / "src" / "main" / "java" / "com" / "acme" / "app" / "Main.java"
    main.write_text(
        main.read_text(encoding="utf-8") + "\n// изменение\n",
        encoding="utf-8",
    )
    result = reindex_project(db, project.id, root)

    assert result["mode"] == "full"
    assert "многомодульный" in result["fallback_reason"]
    assert result["files"] == first["files"]
    assert CodeIntel(db).check_stale(project.id)["stale"] is False


def test_build_file_change_invalidates_multi_module_index(tmp_path, repo, db):
    root, project = _project(tmp_path, repo, "java-modules")
    first = reindex_project(db, project.id, root)
    assert first["mode"] == "full"

    pom = root / "app" / "pom.xml"
    pom.write_text(
        pom.read_text(encoding="utf-8").replace(
            "</project>", "  <!-- changed -->\n</project>"
        ),
        encoding="utf-8",
    )

    changes = CodeIntel(db).check_stale(project.id)
    assert changes["stale"] is True
    assert "app/pom.xml" in changes["changed"]

    result = reindex_project(db, project.id, root)
    assert result["mode"] == "full"
    assert "многомодульный" in result["fallback_reason"]
    assert result["files"] == first["files"]


def test_classpath_turns_unresolved_call_into_exact(tmp_path, repo):
    root, project = _project(tmp_path, repo, "java-external")

    lib_source = tmp_path / "libsrc" / "com" / "ext" / "Greeter.java"
    lib_source.parent.mkdir(parents=True)
    lib_source.write_text(
        "package com.ext;\n"
        "public class Greeter {\n"
        "    public String greet() { return \"hi\"; }\n"
        "}\n",
        encoding="utf-8",
    )
    lib_classes = tmp_path / "libclasses"
    lib_classes.mkdir()
    subprocess.run(
        ["javac", "-d", str(lib_classes), str(lib_source)],
        check=True,
        capture_output=True,
    )

    adapter = JavaAdapter(cache_dir=tmp_path / "cache")

    without = adapter.index(root)
    broken = [call for call in without.calls if (call.callee_hint or "").find("greet") >= 0]
    assert broken, "вызов greet() не найден"
    assert all(call.resolution == "unresolved" for call in broken)
    assert any(item["severity"] == "error" for item in without.diagnostics)

    with_lib = adapter.index(root, classpath=[lib_classes])
    resolved = [call for call in with_lib.calls if call.callee_id == "com.ext.Greeter#greet()"]
    assert resolved, "classpath не разрешил внешний вызов"
    assert all(call.resolution == "exact" for call in resolved)


def test_broken_source_still_yields_symbols(tmp_path, repo):
    root, project = _project(tmp_path, repo, "java-broken")

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)

    assert payload.files, "файл не попал в индекс"
    assert any(item["severity"] == "error" for item in payload.diagnostics)
    assert "com.acme.Broken" in {symbol.id for symbol in payload.symbols}
    assert "com.acme.Broken#run()" in {symbol.id for symbol in payload.symbols}
    assert any(call.resolution == "unresolved" for call in payload.calls)


def test_deeply_nested_source_root_is_discovered_and_heavy_dirs_skipped(tmp_path, repo):
    root, project = _project(tmp_path, repo, "java-deep")

    junk = root / ".venv" / "src" / "main" / "java" / "junk"
    junk.mkdir(parents=True)
    (junk / "Junk.java").write_text("package junk;\npublic class Junk {}\n", encoding="utf-8")

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)

    assert [item["path"] for item in payload.files] == [
        "services/billing/modules/service/submodule/src/main/java/com/deep/Deep.java"
    ]
    assert [item["module"] for item in payload.files] == [
        "services/billing/modules/service/submodule"
    ]
    assert {"com.deep.Deep", "com.deep.Deep#ping()"} <= {
        symbol.id for symbol in payload.symbols
    }


def test_nested_build_output_is_used_as_classpath(tmp_path, repo):
    root, project = _project(tmp_path, repo, "java-build")
    adapter = JavaAdapter(cache_dir=tmp_path / "cache")

    before = adapter.index(root)
    unresolved = [
        call for call in before.calls if (call.callee_hint or "").find("ping") >= 0
    ]
    assert unresolved and all(call.resolution == "unresolved" for call in unresolved)

    lib_source = tmp_path / "libsrc" / "com" / "lib" / "Tool.java"
    lib_source.parent.mkdir(parents=True)
    lib_source.write_text(
        "package com.lib;\n"
        "public class Tool {\n"
        "    public int ping() { return 7; }\n"
        "}\n",
        encoding="utf-8",
    )
    lib_classes = root / "lib" / "target" / "classes"
    lib_classes.mkdir(parents=True)
    subprocess.run(
        ["javac", "-d", str(lib_classes), str(lib_source)],
        check=True,
        capture_output=True,
    )

    payload = adapter.index(root)

    exact = [
        call
        for call in payload.calls
        if call.callee_id == "com.lib.Tool#ping()" and call.resolution == "exact"
    ]
    assert exact, "готовый target/classes модуля не попал в classpath"
    assert any(str(lib_classes) in entry for entry in payload.classpath)
