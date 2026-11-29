"""A headless owner-authorized workflow for existing measurement files."""
import hmac
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

from .conversion_cli import (
    MAX_SOURCE,
    build_package,
    measurement,
    preview_conversion,
    prompt_for,
    write_new,
)
from .local_cli import LocalClient, read_bounded
from .storage import canonical, load_strict_json, sha256

SCHEMA = "openmollab.terminal-workflow/v1"
DIGEST_HEADER = "X-OpenMolLab-Lab-Import-SHA256"
MAX_ZIP = 6 * 1024 * 1024


@contextmanager
def running_workspace(root):
    """Connect to the owner's service or launch a bounded, local headless sidecar."""
    root = root.expanduser().resolve()
    endpoint = root / "session-endpoint.json"
    token = root / "session-token"
    if endpoint.is_file() and token.is_file():
        active = LocalClient(root)
        try:
            active.request("GET", "/capabilities")
        except ValueError as error:
            if "Cannot reach" not in str(error):
                raise
        else:
            yield active
            return
    with tempfile.TemporaryFile() as log:
        flags = ["-I", "-B"] if sys.flags.isolated else ["-B"]
        child = subprocess.Popen([sys.executable, *flags, "-m", "openmollab.cli", "--data-dir", str(root),
                                  "serve", "--port", "0"], stdout=log, stderr=log,
                                 stdin=subprocess.DEVNULL, close_fds=True)
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise ValueError("Cannot start the headless local service; check workspace ownership or start it separately.")
                log.seek(0)
                if b"OpenMolLab ready at" in log.read(8192):
                    break
                time.sleep(.1)
            else:
                raise ValueError("The local headless service did not become ready.")
            yield LocalClient(root)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def flat_zip(name, payload):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, payload)
    return output.getvalue()


def contract():
    return {"schema": SCHEMA, "known_inputs": [".json qPCR", ".ab1 Sanger", ".zip laboratory batch",
                                               ".xlsx mapped qPCR", ".rdml/.rdm acquired qPCR"],
            "required_flags": ["--out-dir NEW_DIRECTORY", "--project-name NAME or --project ID"],
            "unknown_input": {"status": "needs_conversion", "exit_code": 3,
                              "next": "Read conversion-prompt.md locally; stage honest qPCR JSON and rerun with "
                                      "--converted LOCAL_JSON --allow-ai-converted and a new --out-dir. "
                                      "Do not invent or upload data; if exact values cannot be read, report blocked."},
            "writes": "Only the named destination project and new output directory; no GUI or cloud connection.",
            "assessment": "Numbers are measured data summaries, not automated experimental conclusions."}


def options(sub):
    sub.add_parser("workflow-contract", help="Show the headless agent interface and recovery states.")
    p = sub.add_parser("workflow", help="Validate, analyze, archive and export already measured data with no GUI.")
    p.add_argument("source", type=Path)
    p.add_argument("--out-dir", type=Path, required=True)
    owner = p.add_mutually_exclusive_group(required=True)
    owner.add_argument("--project-name")
    owner.add_argument("--project")
    p.add_argument("--mapping", type=Path, help="Explicit column mapping or an RDML run selection.")
    p.add_argument("--converted", type=Path, help="Agent-prepared measured qPCR JSON for an unknown format.")
    p.add_argument("--allow-ai-converted", action="store_true", help="Pre-authorize archiving an unverified conversion.")
    p.add_argument("--expect-source-sha256", help="Required when resuming an AI conversion; use the initial source SHA.")


def valid_project(project):
    if not re.fullmatch(r"[a-f0-9]{32}", project):
        raise ValueError("Invalid local project ID.")
    return project


def run(root, args):
    raw = read_bounded(args.source, MAX_SOURCE)
    provenance = {"source_sha256": sha256(raw), "source_bytes": len(raw)}
    suffix = args.source.suffix.lower()
    if args.converted:
        if not args.allow_ai_converted or not args.expect_source_sha256:
            raise ValueError("Resuming an agent conversion requires --allow-ai-converted and the initial source hash.")
        if not hmac.compare_digest(args.expect_source_sha256, provenance["source_sha256"]):
            raise ValueError("The original source changed after handoff.")
        # Binding to a new project's eventual ID is not required here: the destination is explicit
        # in this single invocation. Validate content, provenance and immutable artifact bytes.
        temp_id = valid_project(args.project) if args.project else "0" * 32
        checked, converted = preview_conversion(temp_id, args.source, args.converted)
        if checked["source_sha256"] != provenance["source_sha256"]:
            raise ValueError("The original source changed during validation.")
        provenance.update({k: checked[k] for k in ("converted_sha256", "measurement_sha256", "well_count")})
        provenance["conversion"] = "agent_converted_unverified_against_original"
        archive = build_package(converted, provenance["source_sha256"])
    else:
        if args.allow_ai_converted or args.expect_source_sha256:
            raise ValueError("Conversion flags require --converted.")
        if suffix == ".zip":
            if len(raw) > MAX_ZIP:
                raise ValueError("Laboratory batch exceeds 6 MiB.")
            archive = raw
        elif suffix == ".ab1":
            archive = flat_zip("trace.ab1", raw)
        elif suffix == ".json":
            try:
                measurement(raw)
            except (ValueError, TypeError):
                archive = None
            else:
                archive = flat_zip("measurement.json", raw)
        elif suffix in {".xlsx", ".rdml", ".rdm"}:
            if args.mapping is None:
                return {"schema": SCHEMA, "status": "needs_mapping", **provenance,
                        "next": "Provide an explicit mapping for measured columns or approved RDML run/controls."}
            m = load_strict_json(read_bounded(args.mapping, 64 * 1024))
            if suffix == ".xlsx":
                from .lab_excel import convert_qpcr_xlsx
                result = convert_qpcr_xlsx(raw, m)
            else:
                from .lab_instruments import convert_rdml
                keys = {"experiment", "run", "reference_assay", "calibrator_sample_id"}
                if not isinstance(m, dict) or set(m) != keys:
                    raise ValueError("Invalid RDML mapping fields.")
                result = convert_rdml(raw, **m)
            provenance["converter_provenance"] = result["provenance"]
            archive = build_package(result["measurement"], provenance["source_sha256"])
        else:
            archive = None
    if archive is None:
        args.out_dir.mkdir(mode=0o700)
        prompt = prompt_for(args.source, digest=provenance["source_sha256"])
        write_new(args.out_dir / "conversion-prompt.md", prompt.encode())
        result = {"schema": SCHEMA, **provenance, "status": "needs_conversion", "prompt_file": "conversion-prompt.md",
                  "next": contract()["unknown_input"]["next"]}
        write_new(args.out_dir / "result.json", (canonical(result) + "\n").encode())
        return result

    if args.project:
        valid_project(args.project)
    # Validate archive and run size before creating a new project or writing any measurements.
    from .lab_import import prepare
    prepare(archive)
    args.out_dir.mkdir(mode=0o700)
    with running_workspace(root) as client:
        def value(method, path, body=None):
            return json.loads(client.request(method, path, body=body))
        if args.project:
            project = value("GET", "/projects/" + args.project)
        else:
            project = value("POST", "/projects", canonical({"name": args.project_name}).encode())
        lab = "/projects/" + project["id"] + "/lab-import/"
        info = json.loads(client.request("POST", lab + "preview", body=archive, content_type="application/zip"))
        imported = json.loads(client.request("POST", lab + "commit", body=archive, content_type="application/zip",
                                            headers={DIGEST_HEADER: info["sha256"]}))
        measurements = [value("GET", entry["detail_url"]) for entry in imported["runs"]]
        result = {"schema": SCHEMA, "status": "completed", "project_id": project["id"], **provenance,
                  "archived_count": len(measurements), "measurements": measurements,
                  "interpretation": "Measured QC only. No generated calls or automatic experiment verdict."}
        write_new(args.out_dir / "result.json", (canonical(result) + "\n").encode())
        text = ("# OpenMolLab measurement workflow\n\n"
                f"- Archived: {len(measurements)} acquired files\n"
                f"- Input SHA-256: {provenance['source_sha256']}\n"
                f"- Source format: {suffix if suffix in {'.json','.rdml','.rdm','.xlsx','.ab1','.zip'} else 'unknown'}\n"
                "- Details, QC flags and provenance: result.json\n"
                "- This is a measurement summary, not an experimental verdict.\n")
        if args.converted:
            text += "- **Agent conversion: schema validated; source fidelity not independently verified.**\n"
        text += "\n## Measurement checks\n"
        for i, entry in enumerate(measurements, 1):
            analysis = entry["result"]["analysis"]
            label = re.sub(r"[^A-Za-z0-9_ .,·\u3400-\u9fff-]", "_", entry["label"])[:150]
            text += f"\n### {i}. {label} ({entry['kind']})\n\n"
            if entry["kind"] == "qpcr":
                groups = analysis.get("groups", [])
                flags = analysis.get("flags", [])
                text += f"- {len(groups)} groups; {len(analysis.get('controls', []))} control groups.\n"
                if flags:
                    text += "- Flags: " + ", ".join(re.sub(r"[^A-Z0-9_]", "_", str(flag)) for flag in flags[:15]) + "\n"
                text += "\n| Group | Detected / measured | Mean Cq |\n| --- | ---: | ---: |\n"
                for group in groups[:25]:
                    sample = re.sub(r"[^A-Za-z0-9_ .,·\u3400-\u9fff-]", "_", str(group.get("sample_id", "")))[:80]
                    assay = re.sub(r"[^A-Za-z0-9_ .,·\u3400-\u9fff-]", "_", str(group.get("assay", "")))[:80]
                    average = group.get("mean_cq")
                    display = f"{average:.2f}" if isinstance(average, (int, float)) else "—"
                    text += f"| {sample} · {assay} | {group['detected_wells']} / {group['total_wells']} | {display} |\n"
                if len(groups) > 25:
                    text += "\nAdditional groups are in result.json.\n"
            else:
                text += f"- {len(analysis.get('base_calls', ''))} called bases; trace and quality values in result.json.\n"
        write_new(args.out_dir / "REPORT.md", text.encode())
        summary = {"schema": SCHEMA, "status": "completed", "project_id": project["id"],
                   "archived_count": len(measurements), "result_file": "result.json", "report_file": "REPORT.md",
                   "conversion": provenance.get("conversion")}
        try:
            portable = client.request("GET", "/projects/" + project["id"] + "/sequence-package?include_archive=true")
            write_new(args.out_dir / "project.omlp", portable)
            summary["project_package"] = "project.omlp"
        except ValueError as error:
            summary["package_status"] = {"status": "not_exported", "message": str(error)}
        return summary
