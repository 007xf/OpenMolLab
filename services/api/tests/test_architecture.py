"""Machine-enforced architectural invariants and regression guardrails.

Marked ``contract`` so CI (``.github/workflows/backend.yml``) runs every check automatically.
Rules are added only once the codebase has zero violations for them.
"""
from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tokenize
import tomllib
from collections import defaultdict
from pathlib import Path

import pytest

from openmollab import __version__, cds, jobs, processes, references
from openmollab.app import create_app
from openmollab.storage import ApiError, Store

REPO_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = REPO_ROOT / "services" / "api"
PKG_ROOT = API_ROOT / "openmollab"


def _internal_import_graph() -> tuple[set[str], dict[str, set[str]]]:
    """Return all openmollab module stems and every internal import edge (relative, absolute, and lazy)."""
    mods = {p.stem for p in PKG_ROOT.glob("*.py") if p.stem != "__init__"}
    graph: dict[str, set[str]] = defaultdict(set)
    for path in sorted(PKG_ROOT.glob("*.py")):
        if path.stem == "__init__":
            continue
        tree = ast.parse(path.read_text("utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    if node.module:
                        target = node.module.split(".")[0]
                        if target in mods:
                            graph[path.stem].add(target)
                    else:
                        for alias in node.names:
                            if alias.name in mods:
                                graph[path.stem].add(alias.name)
                elif node.module == "openmollab":
                    for alias in node.names:
                        if alias.name in mods:
                            graph[path.stem].add(alias.name)
                elif node.module and node.module.startswith("openmollab."):
                    target = node.module.split(".")[1]
                    if target in mods:
                        graph[path.stem].add(target)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("openmollab."):
                        target = alias.name.split(".")[1]
                        if target in mods:
                            graph[path.stem].add(target)
    return mods, graph


def _strongly_connected_cycles(mods: set[str], graph: dict[str, set[str]]) -> list[list[str]]:
    index_counter = [0]
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    cycles: list[list[str]] = []

    def strongconnect(v: str) -> None:
        indices[v] = lowlinks[v] = index_counter[0]
        index_counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(graph[v]):
            if w not in indices:
                strongconnect(w)
                lowlinks[v] = min(lowlinks[v], lowlinks[w])
            elif w in on_stack:
                lowlinks[v] = min(lowlinks[v], indices[w])
        if lowlinks[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or (len(comp) == 1 and comp[0] in graph[comp[0]]):
                cycles.append(sorted(comp))

    for mod in sorted(mods):
        if mod not in indices:
            strongconnect(mod)
    return cycles


@pytest.mark.contract
def test_zero_circular_imports_including_function_local():
    """No circular dependencies are allowed across openmollab modules (top-level or lazy)."""
    mods, graph = _internal_import_graph()
    cycles = _strongly_connected_cycles(mods, graph)
    assert not cycles, f"Circular import SCC(s) detected: {cycles}"


@pytest.mark.contract
def test_foundation_and_transport_layer_boundaries():
    """Enforce strict unidirectional architectural boundaries established in ADR-0001..0010."""
    _, graph = _internal_import_graph()
    # Layer 0 foundations never import upward into domain modules.
    assert graph["schema"] == set(), f"schema.py must have zero internal imports: {graph['schema']}"
    assert graph["bio"] == set(), f"bio.py must have zero internal imports: {graph['bio']}"
    assert graph["storage"] <= {"schema"}, f"storage.py may only import schema: {graph['storage']}"
    # Layer 1 engines depend only on Layer-0 bio primitives.
    assert graph["cds"] <= {"bio"}, f"cds.py may only import bio: {graph['cds']}"
    assert graph["thermo"] <= {"bio"}, f"thermo.py may only import bio: {graph['thermo']}"
    # ADR-0002: Job queue engine depends only on foundation/process layers and uses publisher registry.
    assert graph["jobs"] <= {"processes", "schema", "storage"}, f"jobs.py unexpected imports: {graph['jobs']}"
    # ADR-0003: Layer 2 primer_library/evidence_runs and Layer 3 multiplex never depend on Layer 3 reports.
    assert "reports" not in graph["evidence_runs"], "evidence_runs.py must not import reports"
    assert "reports" not in graph["primer_library"], "primer_library.py must not import reports"
    assert "reports" not in graph["multiplex"], "multiplex.py must not import reports"
    # ADR-0004: Transports (CLI vs MCP) are isolated from each other; references stays below analysis.
    assert "mcp_server" not in graph["design_cli"], "design_cli.py must not import mcp_server"
    assert "design_cli" not in graph["mcp_server"], "mcp_server.py must not import design_cli"
    assert "analysis" not in graph["references"], "references.py must not import Layer-3 analysis"
    # ADR-0007: Only app.py may mount project_exchange; other modules use storage.load_strict_json.
    px_importers = {mod for mod, deps in graph.items() if "project_exchange" in deps}
    assert px_importers <= {"app"}, f"Unexpected project_exchange importers: {px_importers}"
    # ADR-0009: design_studio.py is a thin router; only app.py and mcp_server.py may import it.
    ds_importers = {mod for mod, deps in graph.items() if "design_studio" in deps}
    assert ds_importers <= {"app", "mcp_server"}, f"Unexpected design_studio importers: {ds_importers}"
    assert not (graph["constructs"] & {"cloning", "codon_opt", "orfs_restriction", "design_studio", "engines"})
    for domain_mod in ("orfs_restriction", "cloning", "codon_opt"):
        assert "engines" not in graph[domain_mod], f"{domain_mod}.py must use thermo/bio, not engines"


@pytest.mark.contract
def test_primer3_encapsulated_in_thermo():
    """ADR-0008: All primer3 imports and Primer3 condition-dict construction live solely in thermo.py."""
    for path in sorted(PKG_ROOT.glob("*.py")):
        if path.stem == "thermo":
            continue
        tree = ast.parse(path.read_text("utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and (
                node.module == "primer3" or node.module.startswith("primer3.")
            ):
                pytest.fail(f"Import primer3 helpers from thermo.py instead of {node.module} in {path.name}:{node.lineno}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "primer3" or alias.name.startswith("primer3."):
                        pytest.fail(f"Import primer3 helpers from thermo.py instead of {alias.name} in {path.name}:{node.lineno}")
            elif isinstance(node, ast.Dict):
                str_keys = {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
                if {"mv_conc", "dv_conc", "dntp_conc", "dna_conc"} <= str_keys:
                    pytest.fail(f"Use thermo.conditions_kwargs() instead of manual primer3 dict in {path.name}:{node.lineno}")


def _resolve_module_expr(node: ast.AST, mod_aliases: dict[str, str], pkg_aliases: set[str], mods: set[str]) -> str | None:
    """Resolve an AST expression to an internal openmollab module stem (handling aliases and dotted openmollab.<mod>)."""
    if isinstance(node, ast.Name) and node.id in mod_aliases:
        return mod_aliases[node.id]
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in pkg_aliases
        and node.attr in mods
    ):
        return node.attr
    return None


@pytest.mark.contract
def test_zero_cross_module_private_access():
    """No openmollab module may import, access, or getattr a private (_prefixed) symbol from another module."""
    mods = {p.stem for p in PKG_ROOT.glob("*.py") if p.stem != "__init__"}
    violations: list[str] = []
    for path in sorted(PKG_ROOT.glob("*.py")):
        if path.stem == "__init__":
            continue
        tree = ast.parse(path.read_text("utf-8"), filename=str(path))
        mod_aliases: dict[str, str] = {}
        pkg_aliases: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                target_mod: str | None = None
                if node.level > 0:
                    if not node.module:
                        for alias in node.names:
                            if alias.name in mods:
                                mod_aliases[alias.asname or alias.name] = alias.name
                    elif node.module.split(".")[0] in mods:
                        target_mod = node.module.split(".")[0]
                elif node.module == "openmollab":
                    for alias in node.names:
                        if alias.name in mods:
                            mod_aliases[alias.asname or alias.name] = alias.name
                elif node.module and node.module.startswith("openmollab."):
                    stem = node.module.split(".")[1]
                    if stem in mods:
                        target_mod = stem
                if target_mod and target_mod != path.stem:
                    for alias in node.names:
                        if alias.name.startswith("_") and not alias.name.startswith("__"):
                            violations.append(f"{path.name}:{node.lineno} imports private {target_mod}.{alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "openmollab":
                        pkg_aliases.add(alias.asname or "openmollab")
                    elif alias.name.startswith("openmollab."):
                        stem = alias.name.split(".")[1]
                        if stem in mods:
                            if alias.asname:
                                mod_aliases[alias.asname] = stem
                            else:
                                # `import openmollab.foo` binds `openmollab` in Python, accessed as `openmollab.foo`.
                                pkg_aliases.add("openmollab")
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr.startswith("_") and not node.attr.startswith("__"):
                target = _resolve_module_expr(node.value, mod_aliases, pkg_aliases, mods)
                if target and target != path.stem:
                    violations.append(f"{path.name}:{node.lineno} accesses private {target}.{node.attr}")
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and node.args[1].value.startswith("_")
                and not node.args[1].value.startswith("__")
            ):
                target = _resolve_module_expr(node.args[0], mod_aliases, pkg_aliases, mods)
                if target and target != path.stem:
                    violations.append(f"{path.name}:{node.lineno} getattr private {target}.{node.args[1].value}")
    assert not violations, "Cross-module private symbol accesses found:\n" + "\n".join(violations)


@pytest.mark.contract
def test_single_canonical_bio_and_storage_implementations():
    """Enforce Single Source of Truth for bio primitives, spreadsheet_cell, and load_strict_json."""
    for path in sorted(PKG_ROOT.glob("*.py")):
        src = path.read_text("utf-8")
        tree = ast.parse(src, filename=str(path))
        bio_aliases: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if (node.level > 0 and not node.module) or node.module == "openmollab":
                    for alias in node.names:
                        if alias.name == "bio":
                            bio_aliases.add(alias.asname or "bio")
                # Ban importing reverse_complement/complement from Bio.Seq anywhere in openmollab.
                if node.module and node.module.startswith("Bio.Seq"):
                    for alias in node.names:
                        if alias.name in {"reverse_complement", "complement"}:
                            pytest.fail(f"Use bio.reverse_complement instead of {node.module}.{alias.name} in {path.name}:{node.lineno}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "openmollab.bio" and alias.asname:
                        bio_aliases.add(alias.asname)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                if node.name in {"reverse_complement", "_reverse_complement"} and path.stem != "bio":
                    pytest.fail(f"Duplicate reverse_complement defined in {path.name}:{node.lineno}")
                if node.name in {"oligo_biophysics", "_oligo_biophysics"} and path.stem != "bio":
                    pytest.fail(f"Duplicate oligo_biophysics defined in {path.name}:{node.lineno}")
                if node.name in {"is_gt_wobble", "_is_gt_wobble"} and path.stem != "bio":
                    pytest.fail(f"Duplicate is_gt_wobble defined in {path.name}:{node.lineno}")
                if node.name in {"circular_slice", "_circular_slice"} and path.stem != "bio":
                    pytest.fail(f"Duplicate circular_slice defined in {path.name}:{node.lineno}")
                if node.name in {"spreadsheet_cell", "_spreadsheet_cell", "_csv_safe"} and path.stem != "storage":
                    pytest.fail(f"Duplicate spreadsheet sanitizer defined in {path.name}:{node.lineno}")
                if node.name in {"load_strict_json", "load_json"} and path.stem != "storage":
                    pytest.fail(f"Duplicate strict JSON loader defined in {path.name}:{node.lineno}")
            if isinstance(node, ast.Call):
                # Allow qualified bio.reverse_complement(...), ban Bio.Seq.reverse_complement() or Seq(...).reverse_complement()
                if isinstance(node.func, ast.Attribute) and node.func.attr == "reverse_complement":
                    is_bio_call = (
                        (isinstance(node.func.value, ast.Name) and node.func.value.id in bio_aliases)
                        or (
                            isinstance(node.func.value, ast.Attribute)
                            and isinstance(node.func.value.value, ast.Name)
                            and node.func.value.value.id == "openmollab"
                            and node.func.value.attr == "bio"
                        )
                    )
                    if not is_bio_call:
                        pytest.fail(f"Use bio.reverse_complement instead of .reverse_complement() in {path.name}:{node.lineno}")
                if isinstance(node.func, ast.Attribute) and node.func.attr == "maketrans" and path.stem != "bio":
                    pytest.fail(f"Use bio.reverse_complement instead of str.maketrans in {path.name}:{node.lineno}")
                if path.stem != "storage" and any(kw.arg in {"object_pairs_hook", "parse_constant"} for kw in node.keywords):
                    pytest.fail(f"Use storage.load_strict_json instead of raw json.loads hooks in {path.name}:{node.lineno}")


@pytest.mark.contract
def test_cds_full_knockout_mutagenesis_preserves_protein_effect():
    """Deleting an entire CDS in mutagenesis must still report mutant_length_aa=0 (never silently return None)."""
    ref = "CCCCCCCCCC" + "ATGGCTGCTTAA" + "GGGGGGGGGG"
    eff = cds.evaluate_mutagenesis_cds(ref, 10, 22, "", [], 1, cds_start=10, cds_end=22, cds_strand=1)
    assert eff == {"consequence": "in_frame_deletion", "cds_strand": 1, "wt_length_aa": 4, "mutant_length_aa": 0}
    # Auto-detect loop also returns full-knockout effect without skipping to a second overlapping CDS
    feats = [
        {"type": "CDS", "segments": [{"start": 10, "end": 22, "strand": 1}], "qualifiers": {"gene": ["First"]}},
        {"type": "CDS", "segments": [{"start": 7, "end": 25, "strand": 1}], "qualifiers": {"gene": ["Second"]}},
    ]
    eff_auto = cds.evaluate_mutagenesis_cds(ref, 10, 22, "", feats, 1)
    assert eff_auto == {"consequence": "in_frame_deletion", "cds_strand": 1, "wt_length_aa": 4, "mutant_length_aa": 0}


@pytest.mark.contract
def test_jobs_publisher_registry_guard(tmp_path, monkeypatch):
    """Unregistered special job kinds fail loudly instead of silently writing analysis_runs."""
    store = Store(tmp_path)
    store.initialize()
    submitted = jobs.submit(store, "report", None, {"snapshot": {}})
    claimed = jobs.claim(store)
    assert claimed is not None and claimed["id"] == submitted["job_id"]
    monkeypatch.setattr(jobs, "_PUBLISHERS", {})
    with pytest.raises(ApiError) as exc:
        jobs.finalize(store, claimed, result={"texts": {}})
    assert exc.value.status == 500
    assert exc.value.code == "PUBLISHER_NOT_REGISTERED"


@pytest.mark.contract
def test_openapi_snapshot_matches_live_app(tmp_path):
    """Checked-in services/api/openapi.json must stay in exact sync with FastAPI routes and schemas."""
    saved = json.loads((API_ROOT / "openapi.json").read_text("utf-8"))
    live = create_app(tmp_path, "contract-check-token", start_worker=False).openapi()
    assert saved == live, "services/api/openapi.json has drifted from live create_app().openapi()"


@pytest.mark.contract
def test_openmollab_mcp_delegates_to_openmollab_local(tmp_path):
    """ADR-0010: tools/openmollab-mcp delegates runtime discovery and CLI args to tools/openmollab-local."""
    mcp_path = REPO_ROOT / "tools" / "openmollab-mcp"
    local_path = REPO_ROOT / "tools" / "openmollab-local"
    assert os.access(mcp_path, os.X_OK), "tools/openmollab-mcp must remain executable"
    assert os.access(local_path, os.X_OK), "tools/openmollab-local must remain executable"
    code_lines = [
        line.strip()
        for line in mcp_path.read_text("utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert any(
        line.startswith("exec ") and "openmollab-local" in line and " mcp " in line and '"$@"' in line
        for line in code_lines
    ), f"tools/openmollab-mcp must exec openmollab-local mcp \"$@\"; got: {code_lines}"
    joined = "\n".join(code_lines)
    for forbidden in ("PythonRuntime", "Dev.app", "OPENMOLLAB_PYTHON", "OPENMOLLAB_DATA_DIR"):
        assert forbidden not in joined, f"tools/openmollab-mcp must not duplicate launcher logic ({forbidden})"

    # Live behavioral verification that "$@" forwards --data-dir over OPENMOLLAB_DATA_DIR.
    env_dir = tmp_path / "env-dir"
    cli_dir = tmp_path / "cli-dir"
    env = {**os.environ, "OPENMOLLAB_PYTHON": sys.executable, "OPENMOLLAB_DATA_DIR": str(env_dir)}
    req = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "create_project", "arguments": {"name": "ArgForwardingCheck"}},
    }) + "\n"
    proc = subprocess.run(
        [str(mcp_path), "--data-dir", str(cli_dir)],
        input=req,
        text=True,
        capture_output=True,
        timeout=20,
        env=env,
        check=True,
    )
    reply = json.loads(proc.stdout.splitlines()[0])
    assert "result" in reply and not reply["result"].get("isError")
    assert Store(cli_dir).database.is_file(), "--data-dir argument was not forwarded via \"$@\""
    assert not env_dir.exists(), "OPENMOLLAB_DATA_DIR should have been overridden by --data-dir"


@pytest.mark.contract
def test_source_archive_allowlist_covers_repository_sources(monkeypatch):
    """ADR-0010: tools/build-source-archive.py stays in 100% parity with all shipped source, asset, test, tool, and doc dirs."""
    archive_path = REPO_ROOT / "tools" / "build-source-archive.py"
    spec = importlib.util.spec_from_file_location("build_source_archive", archive_path)
    assert spec is not None and spec.loader is not None
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    listed_list = mod.source_files()
    listed = set(listed_list)
    assert len(listed) == len(listed_list), "Duplicate entries in tools/build-source-archive.py allowlist"

    unsafe_or_missing = [
        name
        for name in sorted(listed)
        if not (REPO_ROOT / name).is_file()
        or (REPO_ROOT / name).is_symlink()
        or not (REPO_ROOT / name).resolve().is_relative_to(REPO_ROOT)
    ]
    assert not unsafe_or_missing, f"Allowlist references missing/unsafe files: {unsafe_or_missing}"

    def _files(rel_dir: str, pattern: str = "*") -> set[str]:
        base = REPO_ROOT / rel_dir
        return {
            f"{rel_dir}/{p.name}"
            for p in base.glob(pattern)
            if p.is_file() and not p.name.startswith(".")
        }

    required = (
        _files("services/api/openmollab", "*.py")
        | _files("services/api/openmollab/data")
        | _files("services/api/scripts")
        | _files("services/api/tests", "*.py")
        | _files("apps/macos", "*.swift")
        | _files("tools")
        | _files("examples")
        | _files("docs", "*.md")
        | _files("docs/adr", "*.md")
        | _files("docs/architecture", "*.md")
        | _files("docs/refactor", "*.md")
        | _files(".github/workflows", "*.yml")
    )
    unlisted = sorted(required - listed)
    assert not unlisted, f"Tracked source files missing from tools/build-source-archive.py: {unlisted}"


@pytest.mark.contract
def test_subprocess_boundary_and_blast_usage_report_disabled(monkeypatch):
    """Process spawning stays bounded to allowlisted modules and enforces BLAST_USAGE_REPORT=false."""
    allowed = {"processes", "references", "engines", "terminal_workflow"}
    os_spawners = {
        "system", "popen",
        "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
        "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe",
    }
    asyncio_spawners = {"create_subprocess_exec", "create_subprocess_shell"}
    spawning_violations: list[str] = []

    for path in sorted(PKG_ROOT.glob("*.py")):
        if path.stem in allowed:
            continue
        tree = ast.parse(path.read_text("utf-8"), filename=str(path))
        os_aliases: set[str] = set()
        asyncio_aliases: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "subprocess" or alias.name.startswith("subprocess."):
                        spawning_violations.append(f"{path.name}:{node.lineno} imports {alias.name}")
                    elif alias.name == "os":
                        os_aliases.add(alias.asname or "os")
                    elif alias.name == "asyncio":
                        asyncio_aliases.add(alias.asname or "asyncio")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "subprocess" or node.module.startswith("subprocess."):
                    spawning_violations.append(f"{path.name}:{node.lineno} imports from {node.module}")
                elif node.module == "os":
                    for alias in node.names:
                        if alias.name == "*" or alias.name in os_spawners:
                            spawning_violations.append(f"{path.name}:{node.lineno} imports os.{alias.name}")
                elif node.module == "asyncio":
                    for alias in node.names:
                        if alias.name == "*" or alias.name in asyncio_spawners:
                            spawning_violations.append(f"{path.name}:{node.lineno} imports asyncio.{alias.name}")
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                if node.func.value.id in os_aliases and node.func.attr in os_spawners:
                    spawning_violations.append(f"{path.name}:{node.lineno} calls os.{node.func.attr}")
                elif node.func.value.id in asyncio_aliases and node.func.attr in asyncio_spawners:
                    spawning_violations.append(f"{path.name}:{node.lineno} calls asyncio.{node.func.attr}")
    assert not spawning_violations, "Unauthorized process spawners:\n" + "\n".join(spawning_violations)

    # In references.py, ONLY probe() may invoke subprocess directly, with explicit non-None env and no shell helpers.
    ref_tree = ast.parse((PKG_ROOT / "references.py").read_text("utf-8"), filename="references.py")
    sp_mod_aliases: set[str] = set()
    sp_fn_aliases: set[str] = set()
    sp_funcs = {"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"}
    shell_only = {"getoutput", "getstatusoutput"}
    for node in ast.walk(ref_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "subprocess":
                    sp_mod_aliases.add(alias.asname or "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            for alias in node.names:
                assert alias.name != "*", f"references.py:{node.lineno} must not wildcard-import subprocess"
                if alias.name in sp_funcs:
                    sp_fn_aliases.add(alias.asname or alias.name)
                    assert alias.name not in shell_only, f"references.py:{node.lineno} must not use subprocess.{alias.name}"

    def _find_sp_calls(subtree: ast.AST) -> list[tuple[int, str, ast.Call]]:
        found: list[tuple[int, str, ast.Call]] = []
        for n in ast.walk(subtree):
            if not isinstance(n, ast.Call):
                continue
            if (
                isinstance(n.func, ast.Attribute)
                and n.func.attr in sp_funcs
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id in sp_mod_aliases
            ):
                found.append((n.lineno, n.func.attr, n))
            elif isinstance(n.func, ast.Name) and n.func.id in sp_fn_aliases:
                found.append((n.lineno, n.func.id, n))
        return found

    all_ref_calls = _find_sp_calls(ref_tree)
    probe_nodes = [n for n in ref_tree.body if isinstance(n, ast.FunctionDef) and n.name == "probe"]
    assert len(probe_nodes) == 1, "references.py must define a single probe() function"
    probe_calls = _find_sp_calls(probe_nodes[0])
    assert len(all_ref_calls) == len(probe_calls) and len(probe_calls) >= 1, (
        "Only references.probe() may invoke subprocess directly in references.py; use processes.execute() elsewhere"
    )
    for lineno, fname, call in probe_calls:
        assert fname not in shell_only, f"references.py:{lineno} must not use subprocess.{fname}"
        env_kws = [kw for kw in call.keywords if kw.arg == "env"]
        assert env_kws, f"references.py:{lineno} invokes subprocess.{fname} without explicit env="
        env_val = env_kws[0].value
        assert not (isinstance(env_val, ast.Constant) and env_val.value is None), (
            f"references.py:{lineno} passes env=None to subprocess.{fname}"
        )
        assert not (
            isinstance(env_val, ast.Attribute)
            and isinstance(env_val.value, ast.Name)
            and env_val.value.id == "os"
            and env_val.attr == "environ"
        ), f"references.py:{lineno} passes raw os.environ without forcing BLAST_USAGE_REPORT=false"

    # Runtime verification: references.probe() forces BLAST_USAGE_REPORT=false whether unset or "true".
    captured_envs: list[dict] = []

    def _fake_run(args, **kwargs):
        captured_envs.append(dict(kwargs["env"]))
        return subprocess.CompletedProcess(args, 0, stdout="blastn: 2.17.0+\n", stderr="")

    references.probe.cache_clear()
    try:
        monkeypatch.setattr(references.subprocess, "run", _fake_run)
        monkeypatch.delenv("BLAST_USAGE_REPORT", raising=False)
        assert references.probe("/fake/blastn", 1) == "2.17.0+"
        monkeypatch.setenv("BLAST_USAGE_REPORT", "true")
        assert references.probe("/fake/blastn", 2) == "2.17.0+"
    finally:
        references.probe.cache_clear()
    assert len(captured_envs) == 2
    assert all(e.get("BLAST_USAGE_REPORT") == "false" for e in captured_envs)

    # Runtime verification: canonical bounded executor injects BLAST_USAGE_REPORT=false when unset.
    clean_env = {k: v for k, v in os.environ.items() if k != "BLAST_USAGE_REPORT"}
    out = processes.execute(
        [sys.executable, "-c", "import os; print(os.environ.get('BLAST_USAGE_REPORT', ''))"],
        env=clean_env,
    ).strip()
    assert out == "false"


@pytest.mark.contract
def test_macos_build_sh_compiles_every_swift_source_file():
    """ADR-0011: apps/macos/build.sh must compile 100% of apps/macos/*.swift with zero duplicates or drift."""
    macos_dir = REPO_ROOT / "apps" / "macos"
    # Join backslash-continued lines before scanning for the active swiftc command.
    joined_lines: list[str] = []
    buf = ""
    for raw_line in (macos_dir / "build.sh").read_text("utf-8").splitlines():
        stripped = raw_line.strip()
        if not buf and (not stripped or stripped.startswith("#")):
            continue
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
        else:
            joined_lines.append((buf + stripped).strip())
            buf = ""
    if buf.strip():
        joined_lines.append(buf.strip())

    swiftc_cmds: list[list[str]] = []
    for line in joined_lines:
        try:
            tokens = shlex.split(line, comments=True)
        except ValueError:
            continue
        if tokens and (tokens[0] == "swiftc" or (tokens[0] == "xcrun" and len(tokens) > 1 and tokens[1] == "swiftc")):
            swiftc_cmds.append(tokens)
    assert len(swiftc_cmds) == 1, f"Expected one active swiftc invocation in apps/macos/build.sh; found {len(swiftc_cmds)}"

    compiled: list[str] = []
    for tok in swiftc_cmds[0]:
        if tok.endswith(".swift"):
            m = re.fullmatch(r"(?:\$script|\$\{script\})/([A-Za-z0-9_]+\.swift)", tok)
            assert m is not None, f"Unexpected Swift source path in apps/macos/build.sh: {tok}"
            compiled.append(m.group(1))
    assert compiled, "Could not locate Swift source list in apps/macos/build.sh"
    assert len(compiled) == len(set(compiled)), f"Duplicate Swift entries in build.sh: {compiled}"
    on_disk = {p.name for p in macos_dir.glob("*.swift")}
    assert set(compiled) == on_disk, (
        f"apps/macos/build.sh Swift list drift: missing={sorted(on_disk - set(compiled))}, "
        f"extra={sorted(set(compiled) - on_disk)}"
    )


def _strip_swift_comments_and_strings(src: str) -> str:
    """Statefully strip Swift comments and string literals while keeping interpolated Swift expressions visible.

    Handles line comments (``//``), nested block comments (``/* ... /* ... */ ... */``),
    single-line/multiline strings (``"..."``, ``\"\"\"...\"\"\"``), extended raw delimiters
    (``#"..."#``, ``#\"\"\"...\"\"\"#``), and ``\\#*()`` string interpolations.
    """
    n = len(src)
    out: list[str] = []

    def scan_code(i: int, *, stop_on_rparen: bool = False) -> int:
        paren_depth = 0
        while i < n:
            ch = src[i]
            # Line comment
            if ch == "/" and i + 1 < n and src[i + 1] == "/":
                i += 2
                while i < n and src[i] != "\n":
                    i += 1
                out.append(" ")
                continue
            # Nested block comment
            if ch == "/" and i + 1 < n and src[i + 1] == "*":
                depth = 1
                i += 2
                while i < n and depth > 0:
                    if src[i] == "/" and i + 1 < n and src[i + 1] == "*":
                        depth += 1
                        i += 2
                    elif src[i] == "*" and i + 1 < n and src[i + 1] == "/":
                        depth -= 1
                        i += 2
                    else:
                        i += 1
                out.append(" ")
                continue
            # String literal (optional extended '#' delimiters)
            if ch == "#" or ch == '"':
                j = i
                while j < n and src[j] == "#":
                    j += 1
                hashes = j - i
                if j < n and src[j] == '"':
                    out.append(" ")
                    i = scan_string(j, hashes)
                    out.append(" ")
                    continue
            if stop_on_rparen:
                if ch == "(":
                    paren_depth += 1
                elif ch == ")":
                    if paren_depth == 0:
                        return i + 1
                    paren_depth -= 1
            out.append(ch)
            i += 1
        return i

    def scan_string(quote_pos: int, hashes: int) -> int:
        multiline = src[quote_pos:quote_pos + 3] == '"""'
        i = quote_pos + (3 if multiline else 1)
        close_hashes = "#" * hashes
        while i < n:
            ch = src[i]
            # Escape or interpolation: `\` followed by exact `hashes` `#` characters
            if ch == "\\" and src[i + 1:i + 1 + hashes] == close_hashes:
                after = i + 1 + hashes
                if after < n and src[after] == "(":
                    out.append(" ")
                    i = scan_code(after + 1, stop_on_rparen=True)
                    out.append(" ")
                    continue
                i = min(n, after + 1)
                continue
            if multiline:
                if src[i:i + 3] == '"""' and src[i + 3:i + 3 + hashes] == close_hashes:
                    return i + 3 + hashes
            else:
                if ch == '"' and src[i + 1:i + 1 + hashes] == close_hashes:
                    return i + 1 + hashes
            i += 1
        return i

    scan_code(0)
    return "".join(out)


_SWIFT_FORBIDDEN_MACRO_RE = re.compile(
    r"@\s*(?:[A-Za-z_][A-Za-z0-9_]*\s*\.\s*)?(?:State|Observable)\b|#\s*Preview\b"
)
_SWIFT_DEAD_SEQMAP_RE = re.compile(r"\bSequenceMap\b")
_SWIFT_DICT_EXT_RE = re.compile(
    r"\bextension\s+(?:(?:Swift\s*\.\s*)?Dictionary\b|Object\b|\[\s*(?:Swift\s*\.\s*)?String\s*:\s*(?:Swift\s*\.\s*)?Any\s*\])"
)


@pytest.mark.contract
def test_macos_swift_clt_safety_and_single_support_helpers():
    """ADR-0011: Zero @State/@Observable/#Preview macros (Xcode CLT safety), no SequenceMap, single Support.swift helpers."""
    # Self-verify the Swift lexical scanner on interpolation, raw strings, nested comments, and token edge cases.
    assert _SWIFT_FORBIDDEN_MACRO_RE.search(
        _strip_swift_comments_and_strings('let s = "url \\(str(r, "http://127.0.0.1"))"; @State var x = 0')
    )
    assert _SWIFT_FORBIDDEN_MACRO_RE.search(
        _strip_swift_comments_and_strings('let s = "glob \\(str(r, "/*"))"\n@SwiftUI.State var x = 0\n/* end */')
    )
    assert _SWIFT_FORBIDDEN_MACRO_RE.search(
        _strip_swift_comments_and_strings(r'let r = #"\"#; @ State var x = 0; let s = "ok"')
    )
    assert _SWIFT_FORBIDDEN_MACRO_RE.search(_strip_swift_comments_and_strings("#Preview { Text(\"hi\") }"))
    assert not _SWIFT_FORBIDDEN_MACRO_RE.search(
        _strip_swift_comments_and_strings('let s = "hint \\(label("@State"))"; /* outer /* inner */ @State */')
    )
    assert not _SWIFT_FORBIDDEN_MACRO_RE.search(
        _strip_swift_comments_and_strings('let doc = #"Do not use "@State" or #Preview here"#')
    )
    assert not _SWIFT_DICT_EXT_RE.search("extension ObjectIdentifier {} extension DictionaryLiteral {}")
    assert _SWIFT_DICT_EXT_RE.search("extension Swift.Dictionary where Key == String, Value == Any {}")
    assert _SWIFT_DICT_EXT_RE.search("extension [Swift.String: Any] {}")

    macos_dir = REPO_ROOT / "apps" / "macos"
    dict_ext_files: list[str] = []
    for path in sorted(macos_dir.glob("*.swift")):
        stripped = _strip_swift_comments_and_strings(path.read_text("utf-8"))
        assert not _SWIFT_FORBIDDEN_MACRO_RE.search(stripped), (
            f"{path.name} uses @State/@Observable/#Preview, which risks Xcode Command Line Tools swiftc failures; "
            "use @ObservedObject with an ObservableObject state class instead"
        )
        assert not _SWIFT_DEAD_SEQMAP_RE.search(stripped), (
            f"Dead SequenceMap symbol must not be reintroduced in {path.name}"
        )
        if _SWIFT_DICT_EXT_RE.search(stripped):
            dict_ext_files.append(path.name)
    assert dict_ext_files == ["Support.swift"], (
        f"Dictionary ID-key helpers must live exclusively in Support.swift; found in {dict_ext_files}"
    )


@pytest.mark.contract
def test_ci_enforces_ruff_and_contract_guardrails_without_suppressions():
    """ADR-0012: CI enforces zero-ignore ruff + contract tests, with zero new lint/type suppressions."""
    # 1. Single Source of Truth for Ruff config: pyproject.toml only, zero shadow ruff.toml/.ruff.toml files.
    skip_dirs = {".git", ".venv", ".pytest_cache", ".ruff_cache", "__pycache__"}
    shadow_configs = [
        str(p.relative_to(REPO_ROOT))
        for p in REPO_ROOT.rglob("*ruff.toml")
        if p.name in {"ruff.toml", ".ruff.toml"} and not (set(p.relative_to(REPO_ROOT).parts) & skip_dirs)
    ]
    assert not shadow_configs, f"Shadow Ruff configs override services/api/pyproject.toml: {shadow_configs}"

    pyproject = tomllib.loads((API_ROOT / "pyproject.toml").read_text("utf-8"))
    ruff_cfg = pyproject.get("tool", {}).get("ruff", {})
    assert ruff_cfg.get("target-version") == "py311"
    assert set(ruff_cfg.get("src", [])) >= {".", "tests"}
    lint_cfg = ruff_cfg.get("lint", {})
    assert "openmollab" in lint_cfg.get("isort", {}).get("known-first-party", [])
    forbidden_keys = (
        "ignore",
        "extend-ignore",
        "per-file-ignores",
        "extend-per-file-ignores",
        "select",
        "exclude",
        "extend-exclude",
    )
    for forbidden_key in forbidden_keys:
        assert forbidden_key not in ruff_cfg, f"pyproject.toml [tool.ruff] must not define {forbidden_key}"
        assert forbidden_key not in lint_cfg, f"pyproject.toml [tool.ruff.lint] must not define {forbidden_key}"

    # 2. CI workflow enforces push/PR triggers, working-directory, zero continue-on-error/if:false,
    #    and runs ruff check strictly before pytest -m 'contract or recovery' without suppression flags.
    workflow_lines = [
        line.strip()
        for line in (REPO_ROOT / ".github" / "workflows" / "backend.yml").read_text("utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    workflow_joined = "\n".join(workflow_lines)
    assert re.search(r"^on:\s*\[.*\bpush\b.*\bpull_request\b.*\]$", workflow_joined, re.MULTILINE) or (
        "push" in workflow_joined and "pull_request" in workflow_joined
    ), "backend.yml must trigger on push and pull_request"
    assert "working-directory: services/api" in workflow_lines, "backend.yml must run in services/api"
    assert not any(
        re.search(r"^(?:continue-on-error\s*:\s*true|if\s*:\s*false)\b", line, re.IGNORECASE)
        for line in workflow_lines
    ), "backend.yml must not disable or ignore failing steps"

    run_steps: list[str] = []
    for line in workflow_lines:
        m = re.match(r"^(?:-\s+)?run:\s*(.+)$", line)
        if m and m.group(1).strip() != "|":
            run_steps.append(m.group(1).strip())

    ruff_step_indices = [idx for idx, cmd in enumerate(run_steps) if "ruff check" in cmd]
    assert len(ruff_step_indices) == 1, f"Expected one ruff check - run step in backend.yml; got {ruff_step_indices}"
    ruff_idx = ruff_step_indices[0]
    ruff_cmd = run_steps[ruff_idx]
    assert not any(op in ruff_cmd for op in ("||", "&&", ";", "|", ">", "&")), (
        f"CI ruff step must not chain or redirect shell commands: {ruff_cmd}"
    )
    ruff_tokens = shlex.split(ruff_cmd)
    assert ruff_tokens[:4] == ["uv", "run", "ruff", "check"], f"Unexpected CI ruff command: {ruff_tokens}"
    assert "--no-cache" in ruff_tokens, f"CI ruff check must pass --no-cache: {ruff_tokens}"
    for target in ("openmollab", "tests", "scripts", "../../tools/build-source-archive.py", "../../tools/openmollab-ai"):
        assert target in ruff_tokens, f"CI ruff check must cover exact target {target}: {ruff_tokens}"
    forbidden_cli_flags = (
        "-e",
        "--exit-zero",
        "--ignore",
        "--extend-ignore",
        "--select",
        "--per-file-ignores",
        "--extend-per-file-ignores",
        "--exclude",
        "--extend-exclude",
        "--config",
        "--isolated",
    )
    for tok in ruff_tokens[4:]:
        assert tok not in forbidden_cli_flags and not any(tok.startswith(f + "=") for f in forbidden_cli_flags), (
            f"CI ruff check must not pass suppression/override flag {tok!r}: {ruff_tokens}"
        )

    contract_step_indices: list[int] = []
    for idx, cmd in enumerate(run_steps):
        if "pytest" in cmd and "contract" in cmd:
            assert not any(op in cmd for op in ("||", "&&", ";", "|", ">", "&")), (
                f"CI contract pytest step must not chain or suppress exit codes: {cmd}"
            )
            ptoks = shlex.split(cmd)
            if "-m" in ptoks:
                m_arg = ptoks[ptoks.index("-m") + 1]
                if "contract" in m_arg and "recovery" in m_arg:
                    contract_step_indices.append(idx)
    assert len(contract_step_indices) == 1, f"Expected one contract pytest step; found {contract_step_indices}"
    assert ruff_idx < contract_step_indices[0], "CI must run ruff check before pytest -m 'contract or recovery'"

    # 2b. CI enforces static type checking (mypy) before contract pytest and runs Web UI smoke_ui.mjs.
    dev_deps = pyproject.get("dependency-groups", {}).get("dev", [])
    assert any(str(dep).lower().startswith("mypy") for dep in dev_deps), "pyproject.toml dev group must include mypy"
    mypy_cfg = pyproject.get("tool", {}).get("mypy", {})
    assert mypy_cfg.get("packages") == ["openmollab"], "pyproject.toml [tool.mypy] must check openmollab"
    assert mypy_cfg.get("warn_unused_ignores") is True, "pyproject.toml [tool.mypy] must set warn_unused_ignores = true"
    mypy_step_indices = [idx for idx, cmd in enumerate(run_steps) if "mypy" in cmd]
    assert len(mypy_step_indices) == 1, f"Expected one mypy run step in backend.yml; got {mypy_step_indices}"
    mypy_idx = mypy_step_indices[0]
    mypy_cmd = run_steps[mypy_idx]
    assert not any(op in mypy_cmd for op in ("||", "&&", ";", "|", ">", "&")), (
        f"CI mypy step must not chain or suppress exit codes: {mypy_cmd}"
    )
    mypy_tokens = shlex.split(mypy_cmd)
    assert mypy_tokens == ["uv", "run", "mypy", "openmollab"], f"Unexpected CI mypy command: {mypy_tokens}"
    assert mypy_idx < contract_step_indices[0], "CI must run mypy before pytest -m 'contract or recovery'"

    smoke_ui_lines = [line for line in workflow_lines if "scripts/smoke_ui.mjs" in line]
    assert len(smoke_ui_lines) == 1, f"backend.yml must run scripts/smoke_ui.mjs; found {smoke_ui_lines}"
    assert not any(op in smoke_ui_lines[0] for op in ("||", ";")), (
        f"CI smoke_ui.mjs step must not suppress failures: {smoke_ui_lines[0]}"
    )

    # 3. Recursive Python comment token scan for all lint and type-checker suppression directives.
    suppression_re = re.compile(r"\bnoqa\b", re.IGNORECASE)
    ruff_directive_re = re.compile(r"\bruff\s*:\s*(?:ignore|disable|enable)\b", re.IGNORECASE)
    isort_directive_re = re.compile(r"\bisort\s*:\s*(?:off|skip|skip_file)\b", re.IGNORECASE)
    type_ignore_re = re.compile(
        r"\b(?:type\s*:\s*ignore|pyright\s*:\s*ignore|ty\s*:\s*ignore|mypy\s*:\s*ignore-errors)\b",
        re.IGNORECASE,
    )
    ble001_only_re = re.compile(r"^#\s*noqa:\s*BLE001(?:\s*-\s*[^#]*)?$")

    # Self-verify suppression regexes on Ruff 0.17.6 native directives, compound bypasses, and type ignores.
    assert ruff_directive_re.search("# ruff: ignore[F401]")
    assert ruff_directive_re.search("# ruff:disable[B023]")
    assert isort_directive_re.search("# isort: skip_file")
    assert type_ignore_re.search("# type: ignore[arg-type]")
    assert type_ignore_re.search("# pyright: ignore")
    assert type_ignore_re.search("# ty: ignore")
    assert type_ignore_re.search("# mypy: ignore-errors")
    assert not ble001_only_re.match("# noqa: BLE001 - # ruff: ignore[F401]")
    assert not ble001_only_re.match("# noqa: BLE001, F401")
    assert ble001_only_re.match("# noqa: BLE001 - Keep errors off the wire.")

    py_files = [
        *sorted(PKG_ROOT.rglob("*.py")),
        *sorted((API_ROOT / "tests").rglob("*.py")),
        *sorted((API_ROOT / "scripts").rglob("*.py")),
        REPO_ROOT / "tools" / "build-source-archive.py",
        REPO_ROOT / "tools" / "openmollab-ai",
    ]
    suppression_hits_by_file: dict[str, list[tuple[int, str]]] = defaultdict(list)
    forbidden_directive_hits: list[str] = []
    for path in py_files:
        rel = str(path.relative_to(REPO_ROOT))
        src = path.read_text("utf-8")
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type != tokenize.COMMENT:
                continue
            comment = tok.string.strip()
            if type_ignore_re.search(comment) or ruff_directive_re.search(comment) or isort_directive_re.search(comment):
                forbidden_directive_hits.append(f"{rel}:{tok.start[0]} {comment}")
            if suppression_re.search(comment):
                suppression_hits_by_file[rel].append((tok.start[0], comment))

    assert not forbidden_directive_hits, "Forbidden lint/type directives found:\n" + "\n".join(forbidden_directive_hits)
    # Only the two pre-existing top-level catch-all handlers (app.py, jobs.py) may carry 1 BLE001 suppression each.
    allowed_suppression_files = {
        "services/api/openmollab/app.py",
        "services/api/openmollab/jobs.py",
    }
    unexpected_suppressions: list[str] = []
    for rel, hits in sorted(suppression_hits_by_file.items()):
        if rel not in allowed_suppression_files:
            unexpected_suppressions.extend(f"{rel}:{line} {text}" for line, text in hits)
        else:
            if len(hits) > 1:
                unexpected_suppressions.append(f"{rel} has {len(hits)} suppressions (max 1 allowed): {hits}")
            for line, text in hits:
                if not ble001_only_re.match(text):
                    unexpected_suppressions.append(f"{rel}:{line} {text}")
    assert not unexpected_suppressions, "Unexpected lint suppressions:\n" + "\n".join(unexpected_suppressions)

    # 4. Version Single Source of Truth across Python package, pyproject.toml, and macOS bundle script.
    assert pyproject["project"]["version"] == __version__, "pyproject.toml version drifted from openmollab.__version__"
    build_sh = (REPO_ROOT / "apps" / "macos" / "build.sh").read_text("utf-8")
    assert f'"CFBundleShortVersionString":"{__version__}"' in build_sh, (
        "apps/macos/build.sh CFBundleShortVersionString drifted from openmollab.__version__"
    )


@pytest.mark.contract
def test_evidence_registry_ssot_and_facade_fanout_limits():
    """Lock declarative evidence modality registry SSOT and low fan-out facades after modular decoupling."""
    from typing import get_args

    from openmollab import evidence_registry

    kind_values = set(get_args(evidence_registry.Kind))
    assert set(evidence_registry.EVIDENCE_MODALITIES.keys()) == kind_values

    _, graph = _internal_import_graph()
    assert len(graph["pipelines"]) <= 6, f"pipelines.py facade fan-out regressed: {sorted(graph['pipelines'])}"
    assert len(graph["experiment_plans"]) <= 8, f"experiment_plans.py facade fan-out regressed: {sorted(graph['experiment_plans'])}"
    assert len(graph["design_cli"]) <= 7, f"design_cli.py facade fan-out regressed: {sorted(graph['design_cli'])}"
    assert len(graph["mcp_server"]) <= 14, f"mcp_server.py transport fan-out regressed: {sorted(graph['mcp_server'])}"

    mcp_mods = {"mcp_registry", "mcp_core_tools", "mcp_omics_tools", "mcp_design_tools", "mcp_workspace_tools", "mcp_server"}
    cli_mods = {"design_cli_common", "design_cli_workspace", "design_cli_molecular", "design_cli_evidence", "design_cli"}
    for mod in mcp_mods:
        assert not (graph[mod] & cli_mods), f"{mod} must stay isolated from design_cli modules: {graph[mod] & cli_mods}"
    for mod in cli_mods:
        assert not (graph[mod] & mcp_mods), f"{mod} must stay isolated from mcp modules: {graph[mod] & mcp_mods}"


@pytest.mark.contract
def test_macos_modular_architecture_and_design_system_guardrails():
    """Lock macOS SwiftUI modular decoupling (DesignTokens, AppRouter, APIServices, SmokeTestRunner, DesignStudioDemo)."""
    macos_dir = REPO_ROOT / "apps" / "macos"
    for name in ("DesignTokens.swift", "AppRouter.swift", "APIServices.swift", "SmokeTestRunner.swift", "DesignStudioDemo.swift"):
        assert (macos_dir / name).is_file(), f"Missing decoupled Swift module: {name}"

    workspace_src = (macos_dir / "WorkspaceView.swift").read_text("utf-8")
    assert ".sheet(item:" in workspace_src, "WorkspaceView must mount sheets via unified AppRouter .sheet(item:)"
    assert workspace_src.count(".sheet(") == 1, "WorkspaceView regressed to multiple scattered .sheet() modifiers"

    for prod_file in ("main.swift", "ProjectExchange.swift", "Advanced.swift"):
        src = (macos_dir / prod_file).read_text("utf-8")
        assert "func runFreeDesignSmoke" not in src
        assert "func runProjectExchangeSmoke" not in src
        assert "func runAdvancedSmoke" not in src

    mini_hits = [
        p.name for p in sorted(macos_dir.glob("*.swift"))
        if ".controlSize(.mini)" in p.read_text("utf-8")
    ]
    assert not mini_hits, f"Forbidden .controlSize(.mini) found in: {mini_hits}"

def _launcher_fixture(tmp_path):
    tools = tmp_path / "repository space" / "tools"
    tools.mkdir(parents=True)
    for filename in ("openmollab-local", "openmollab-mcp"):
        script = (REPO_ROOT / "tools" / filename).read_text("utf-8")
        # Substitute the installed-bundle path only in the test's launcher copy.
        script = script.replace("/Applications/OpenMolLab.app", "$FIXTURE_APPLICATIONS/OpenMolLab.app")
        copied = tools / filename
        copied.write_text(script, encoding="utf-8")
        copied.chmod(0o700)
    home = tmp_path / "fake home"
    home.mkdir()
    applications = tmp_path / "fake Applications"
    applications.mkdir()
    env = {"HOME": str(home), "PATH": os.defpath, "FIXTURE_APPLICATIONS": str(applications)}
    return tools, home, applications, env


def _fake_launcher_runtime(path, label, exit_code=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (
        "import json, os, sys; "
        f"print(json.dumps([{label!r}, os.environ.get('OPENMOLLAB_DATA_DIR'), sys.argv[1:]])); "
        f"sys.exit({exit_code})"
    )
    command = " ".join(shlex.quote(part) for part in (sys.executable, "-I", "-c", body))
    path.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
    path.chmod(0o700)


@pytest.mark.contract
@pytest.mark.parametrize("wrapper,command", [("openmollab-local", "tools"), ("openmollab-mcp", "mcp")])
def test_launcher_explicit_runtime_keeps_current_workspace_and_arguments(tmp_path, wrapper, command):
    tools, home, _, env = _launcher_fixture(tmp_path)
    runtime = tmp_path / "explicit path" / "fake runtime"
    _fake_launcher_runtime(runtime, "explicit", exit_code=37)
    tail = ["--label", "value with spaces", "", "*"]
    args = tail if command == "mcp" else [command, *tail]
    env["OPENMOLLAB_PYTHON"] = str(runtime)
    for override in ("", str(tmp_path / "custom workspace")):
        env["OPENMOLLAB_DATA_DIR"] = override
        result = subprocess.run([str(tools / wrapper), *args], env=env, capture_output=True, text=True, timeout=10, check=False)
        assert result.returncode == 37
        assert json.loads(result.stdout) == [
            "explicit", override or str(home / ".local/share/openmollab-dev-0.5"),
            ["-I", "-B", "-m", "openmollab.cli", command, *tail],
        ]
    assert not (home / ".local").exists()


@pytest.mark.contract
def test_launcher_discovery_order_and_explicit_invalid_runtime(tmp_path):
    tools, home, applications, env = _launcher_fixture(tmp_path)
    relative = "Contents/Resources/PythonRuntime/bin/python3.13"
    candidates = [
        (tools.parent / "OpenMolLab.app" / relative, "root", "0.5"),
        (applications / "OpenMolLab.app" / relative, "installed", "0.5"),
        (tools.parent / "OpenMolLab 0.6.1 Dev.app" / relative, "current-dev", "0.5"),
        (tools.parent / "OpenMolLab 0.5.3 Dev.app" / relative, "historical", "0.5"),
        (tools.parent / "OpenMolLab 0.6.0 Dev.app" / relative, "old-0.6.0", "0.6"),
    ]
    for path, label, _ in candidates:
        _fake_launcher_runtime(path, label)
    executable = [str(tools / "openmollab-local"), "tools", "check"]
    no_execute = tmp_path / "not executable"
    no_execute.write_text("no runtime", encoding="utf-8")
    for invalid in (tmp_path / "missing", no_execute, home):
        result = subprocess.run(
            executable, env={**env, "OPENMOLLAB_PYTHON": str(invalid)}, capture_output=True, text=True, timeout=10, check=False,
        )
        assert result.returncode != 0 and not result.stdout
        assert "OPENMOLLAB_PYTHON" in result.stderr
    for path, label, series in candidates:
        result = subprocess.run(executable, env=env, capture_output=True, text=True, timeout=10, check=True)
        selected, workspace, argv = json.loads(result.stdout)
        assert selected == label and workspace == str(home / f".local/share/openmollab-dev-{series}")
        assert argv[-2:] == ["tools", "check"]
        path.unlink()
    assert not (home / ".local").exists()


@pytest.mark.contract
def test_launcher_distinguishes_same_named_dev_bundles(tmp_path):
    tools, home, _, env = _launcher_fixture(tmp_path)
    resources = tools.parent / "OpenMolLab 0.6.0 Dev.app/Contents/Resources"
    runtime = "PythonRuntime/bin/python3.13"
    _fake_launcher_runtime(resources / runtime, "build-27")
    _fake_launcher_runtime(tools.parent / "OpenMolLab 0.5.3 Dev.app/Contents/Resources" / runtime, "older")
    (resources / "ToolCatalog.json").write_text("{}")
    result = subprocess.run([tools / "openmollab-mcp", "--compact"], env=env, capture_output=True,
                            text=True, timeout=10, check=True)
    selected, workspace, argv = json.loads(result.stdout)
    assert selected == "build-27" and workspace == str(home / ".local/share/openmollab-dev-0.5")
    assert argv[-2:] == ["mcp", "--compact"]
    assert not (home / ".local").exists()


_RELOCATED_SHIM_CASES = (
    ("openmollab-local", ("tools", "list"), ("tools", "list")),
    ("openmollab-mcp", ("--compact",), ("mcp", "--compact")),
)


def _relocated_shim_layout(tmp_path):
    tools, home, applications, env = _launcher_fixture(tmp_path)
    resources = tmp_path / "Renamed OpenMolLab's Copy.app" / "Contents/Resources"
    bin_dir = resources / "bin"
    bin_dir.mkdir(parents=True)
    for name, _, _ in _RELOCATED_SHIM_CASES:
        target = bin_dir / name
        target.write_bytes((tools / name).read_bytes())
        target.chmod(0o700)

    runtime_path = "PythonRuntime/bin/python3.13"
    embedded = resources / runtime_path
    embedded.parent.mkdir(parents=True)
    decoy = applications / "OpenMolLab.app" / "Contents/Resources" / runtime_path
    _fake_launcher_runtime(decoy, "installed-decoy")
    return bin_dir, embedded, home, env


@pytest.mark.contract
@pytest.mark.parametrize("name,args,expected_tail", _RELOCATED_SHIM_CASES)
@pytest.mark.parametrize("override_workspace", (False, True))
def test_relocated_bundle_shim_uses_adjacent_runtime_and_workspace(
    tmp_path, name, args, expected_tail, override_workspace,
):
    bin_dir, embedded, home, env = _relocated_shim_layout(tmp_path)
    _fake_launcher_runtime(embedded, "relocated")
    workspace = home / ".local/share/openmollab-dev-0.5"
    if override_workspace:
        workspace = tmp_path / "User's chosen workspace"
        env["OPENMOLLAB_DATA_DIR"] = str(workspace)

    result = subprocess.run(
        [str(bin_dir / name), *args], env=env, cwd=tmp_path,
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        "relocated", str(workspace), ["-I", "-B", "-m", "openmollab.cli", *expected_tail]
    ]
    assert not (home / ".local").exists()


@pytest.mark.contract
@pytest.mark.parametrize("embedded_present", (False, True))
def test_relocated_bundle_explicit_python_precedes_embedded_runtime(tmp_path, embedded_present):
    bin_dir, embedded, home, env = _relocated_shim_layout(tmp_path)
    if embedded_present:
        _fake_launcher_runtime(embedded, "relocated")
    override = tmp_path / "Explicit Python's executable"
    _fake_launcher_runtime(override, "explicit")
    env["OPENMOLLAB_PYTHON"] = str(override)

    result = subprocess.run(
        [str(bin_dir / "openmollab-local"), "tools", "list"], env=env, cwd=tmp_path,
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        "explicit", str(home / ".local/share/openmollab-dev-0.5"),
        ["-I", "-B", "-m", "openmollab.cli", "tools", "list"],
    ]
    assert not (home / ".local").exists()


@pytest.mark.contract
@pytest.mark.parametrize(("name", "args"), [(name, args) for name, args, _ in _RELOCATED_SHIM_CASES])
@pytest.mark.parametrize("invalid_runtime", ("missing", "directory", "not-executable"))
def test_relocated_bundle_invalid_runtime_never_uses_installed_decoy(tmp_path, name, args, invalid_runtime):
    bin_dir, embedded, home, env = _relocated_shim_layout(tmp_path)
    if invalid_runtime == "directory":
        embedded.mkdir(mode=0o700)
    elif invalid_runtime == "not-executable":
        _fake_launcher_runtime(embedded, "not-executable")
        embedded.chmod(0o600)

    result = subprocess.run(
        [str(bin_dir / name), *args], env=env, cwd=tmp_path,
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode != 0
    assert result.stdout == ""
    assert "Bundled OpenMolLab runtime" in result.stderr
    assert not (home / ".local").exists()
