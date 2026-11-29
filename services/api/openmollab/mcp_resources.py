"""Standard MCP Resources (read-only workspace URIs) and Molecular Biology SOP Prompts (Layer 4).

Strictly read-only access to the shared local SQLite workspace (projects, sequences, primer library,
and frozen report summaries) plus structured bilingual-ready SOP prompt templates.
"""
from __future__ import annotations

import json
import re
from typing import Any

from . import sequences
from .storage import ApiError, Store

RESOURCE_TEMPLATES: list[dict[str, Any]] = [
    {
        "uriTemplate": "openmollab://projects/{project_id}",
        "name": "Project Summary",
        "description": "Read project metadata and counts of sequences, saved primer pairs, frozen reports, and evidence archives.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "openmollab://projects/{project_id}/sequences",
        "name": "Project Sequences",
        "description": "Read active sequences in a project (latest revision summary, topology, length, SHA-256).",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "openmollab://projects/{project_id}/primer-pairs",
        "name": "Project Primer Library",
        "description": "Read saved primer pairs in a project (oligo sequences, tags, revision, creation time).",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "openmollab://projects/{project_id}/reports",
        "name": "Project Frozen Reports",
        "description": "Read frozen RUO report snapshots associated with a project.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "openmollab://projects/{project_id}/plans",
        "name": "Project Experiment Plans",
        "description": "Read saved end-to-end Experiment Plans (design + wet-lab mixes + plates + QC) in a project.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "openmollab://projects/{project_id}/plans/{plan_id}",
        "name": "Experiment Plan Detail",
        "description": "Read the full structured JSON of a saved Experiment Plan by project_id and plan_id.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "openmollab://sequences/{sequence_id}",
        "name": "Sequence Record (Latest Revision)",
        "description": "Read full sequence bases, SHA-256, topology, features, and provenance metadata for the latest revision.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "openmollab://sequences/{sequence_id}/revisions/{revision}",
        "name": "Sequence Record (Pinned Revision)",
        "description": "Read an exact historical immutable revision of a sequence record.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "openmollab://reports/{report_id}",
        "name": "Frozen Report Summary",
        "description": "Read a frozen RUO report summary JSON (never alters database state; preserves validation='untested').",
        "mimeType": "application/json",
    },
]

_URI_PROJECT = re.compile(r"^openmollab://projects/([A-Za-z0-9_-]{1,128})$")
_URI_PROJECT_SUB = re.compile(r"^openmollab://projects/([A-Za-z0-9_-]{1,128})/(sequences|primer-pairs|reports|plans)$")
_URI_PROJECT_PLAN = re.compile(r"^openmollab://projects/([A-Za-z0-9_-]{1,128})/plans/([A-Za-z0-9_-]{1,128})$")
_URI_SEQUENCE = re.compile(r"^openmollab://sequences/([A-Za-z0-9_-]{1,128})$")
_URI_SEQUENCE_REV = re.compile(r"^openmollab://sequences/([A-Za-z0-9_-]{1,128})/revisions/([1-9][0-9]{0,5})$")
_URI_REPORT = re.compile(r"^openmollab://reports/([A-Za-z0-9_-]{1,128})$")


def list_resources(store: Store) -> list[dict[str, Any]]:
    """Enumerate concrete read-only workspace URIs for projects, sequences, primer libraries, and reports."""
    resources: list[dict[str, Any]] = [
        {
            "uri": "openmollab://projects",
            "name": "Workspace Projects",
            "description": "Active projects in the local OpenMolLab SQLite workspace (read-only).",
            "mimeType": "application/json",
        }
    ]
    with store.tx() as db:
        proj_rows = db.execute(
            "SELECT id, name, description FROM projects WHERE archived=0 ORDER BY created_at DESC, id LIMIT 25"
        ).fetchall()
        for p in proj_rows:
            pid, pname = p["id"], p["name"]
            resources.append({
                "uri": f"openmollab://projects/{pid}",
                "name": f"Project: {pname}",
                "description": p["description"][:160] if p["description"] else f"Project summary for {pname}",
                "mimeType": "application/json",
            })
            resources.append({
                "uri": f"openmollab://projects/{pid}/sequences",
                "name": f"Sequences · {pname}",
                "description": f"Active DNA/mRNA sequences in project {pname}",
                "mimeType": "application/json",
            })
            resources.append({
                "uri": f"openmollab://projects/{pid}/primer-pairs",
                "name": f"Primer Library · {pname}",
                "description": f"Saved primer pairs in project {pname}",
                "mimeType": "application/json",
            })
            resources.append({
                "uri": f"openmollab://projects/{pid}/reports",
                "name": f"Reports · {pname}",
                "description": f"Frozen RUO report summaries in project {pname}",
                "mimeType": "application/json",
            })
            resources.append({
                "uri": f"openmollab://projects/{pid}/plans",
                "name": f"Experiment Plans · {pname}",
                "description": f"Saved end-to-end Experiment Plans in project {pname}",
                "mimeType": "application/json",
            })

        seq_rows = db.execute(
            """SELECT s.id, s.current_revision AS revision, r.name, r.topology, r.length
               FROM sequences s
               JOIN sequence_revisions r ON r.sequence_id=s.id AND r.revision=s.current_revision
               JOIN projects p ON p.id=s.project_id
               WHERE r.archived=0 AND p.archived=0
               ORDER BY r.created_at DESC, s.id LIMIT 40"""
        ).fetchall()
        for s in seq_rows:
            resources.append({
                "uri": f"openmollab://sequences/{s['id']}",
                "name": f"Sequence: {s['name']} (Rev {s['revision']})",
                "description": f"{s['topology']} · {s['length']} bp",
                "mimeType": "application/json",
            })

        rep_rows = db.execute(
            """SELECT rs.id, rs.created_at, COALESCE(sp.name, '') AS pair_name
               FROM report_snapshots rs
               JOIN projects p ON p.id=rs.project_id
               LEFT JOIN saved_pairs sp ON sp.id=rs.saved_pair_id
               WHERE p.archived=0
               ORDER BY rs.created_at DESC, rs.id LIMIT 25"""
        ).fetchall()
        for r in rep_rows:
            label = r["pair_name"] or r["id"][:12]
            resources.append({
                "uri": f"openmollab://reports/{r['id']}",
                "name": f"Report: {label}",
                "description": f"Frozen RUO report created at {r['created_at']}",
                "mimeType": "application/json",
            })
    return resources


def read_resource(store: Store, uri: str) -> dict[str, Any]:
    """Read one openmollab:// resource URI strictly read-only and return JSON-serializable data."""
    if not isinstance(uri, str) or not uri.startswith("openmollab://"):
        raise ApiError(422, "INVALID_RESOURCE_URI", "Resource URI must start with openmollab://")

    if uri == "openmollab://projects":
        with store.tx() as db:
            rows = db.execute(
                "SELECT id, name, description, revision, archived, created_at FROM projects WHERE archived=0 ORDER BY created_at DESC, id LIMIT 200"
            ).fetchall()
            return {"resource": uri, "total": len(rows), "projects": [dict(r) for r in rows]}

    m = _URI_PROJECT.match(uri)
    if m:
        pid = m.group(1)
        with store.tx() as db:
            proj = dict(sequences.ensure_project(db, pid))
            counts = {
                "sequences": db.execute(
                    "SELECT COUNT(*) FROM sequences s JOIN sequence_revisions r ON r.sequence_id=s.id AND r.revision=s.current_revision WHERE s.project_id=? AND r.archived=0",
                    (pid,),
                ).fetchone()[0],
                "primer_pairs": db.execute("SELECT COUNT(*) FROM saved_pairs WHERE project_id=?", (pid,)).fetchone()[0],
                "reports": db.execute("SELECT COUNT(*) FROM report_snapshots WHERE project_id=?", (pid,)).fetchone()[0],
                "evidence_runs": db.execute("SELECT COUNT(*) FROM evidence_runs WHERE project_id=?", (pid,)).fetchone()[0],
                "experiment_plans": db.execute("SELECT COUNT(*) FROM experiment_plans WHERE project_id=?", (pid,)).fetchone()[0],
            }
            return {"resource": uri, "project": proj, "counts": counts}

    m = _URI_PROJECT_PLAN.match(uri)
    if m:
        pid, plan_id = m.group(1), m.group(2)
        with store.tx() as db:
            sequences.ensure_project(db, pid)
            row = db.execute("SELECT plan_json FROM experiment_plans WHERE id=? AND project_id=?", (plan_id, pid)).fetchone()
        if row is None:
            raise ApiError(404, "PLAN_NOT_FOUND", f"Experiment plan {plan_id} was not found in project {pid}")
        return {"resource": uri, "plan": json.loads(row["plan_json"])}

    m = _URI_PROJECT_SUB.match(uri)
    if m:
        pid, section = m.group(1), m.group(2)
        with store.tx() as db:
            sequences.ensure_project(db, pid)
            if section == "plans":
                rows = db.execute(
                    """SELECT id AS plan_id, project_id, title, objective, summary, source_kind, created_by,
                              tags_json, plan_sha256, created_at, updated_at
                       FROM experiment_plans WHERE project_id=? ORDER BY created_at DESC, id DESC LIMIT 200""",
                    (pid,),
                ).fetchall()
                plans = [{**dict(r), "tags": json.loads(r["tags_json"] or "[]")} for r in rows]
                for item in plans:
                    item.pop("tags_json", None)
                return {"resource": uri, "project_id": pid, "total": len(plans), "plans": plans}
            if section == "sequences":
                rows = db.execute(
                    f"SELECT {sequences.SUMMARY} {sequences.RECORDS} WHERE s.project_id=? AND r.revision=s.current_revision AND r.archived=0 ORDER BY s.id LIMIT 200",
                    (pid,),
                ).fetchall()
                return {"resource": uri, "project_id": pid, "total": len(rows), "sequences": [dict(r) for r in rows]}
            if section == "primer-pairs":
                rows = db.execute(
                    """SELECT sp.id AS saved_pair_id, sp.name, sp.tags, sp.revision, sp.created_at,
                              sp.design_run_id, sp.candidate_id,
                              pf.sequence AS forward_sequence, pr.sequence AS reverse_sequence
                       FROM saved_pairs sp
                       LEFT JOIN primer_entities pf ON pf.id=sp.forward_id
                       LEFT JOIN primer_entities pr ON pr.id=sp.reverse_id
                       WHERE sp.project_id=? ORDER BY sp.created_at DESC, sp.id LIMIT 200""",
                    (pid,),
                ).fetchall()
                pairs = [{**dict(r), "tags": json.loads(r["tags"] or "[]")} for r in rows]
                return {"resource": uri, "project_id": pid, "total": len(pairs), "primer_pairs": pairs}
            rows = db.execute(
                """SELECT rs.id AS report_id, rs.saved_pair_id, rs.renderer, rs.created_at,
                          COALESCE(sp.name, '') AS pair_name
                   FROM report_snapshots rs
                   LEFT JOIN saved_pairs sp ON sp.id=rs.saved_pair_id
                   WHERE rs.project_id=? ORDER BY rs.created_at DESC, rs.id LIMIT 200""",
                (pid,),
            ).fetchall()
            return {"resource": uri, "project_id": pid, "total": len(rows), "reports": [dict(r) for r in rows]}

    m = _URI_SEQUENCE.match(uri)
    if m:
        sid = m.group(1)
        with store.tx() as db:
            rec = sequences.get_revision(db, sid)
        return {"resource": uri, "sequence": rec}

    m = _URI_SEQUENCE_REV.match(uri)
    if m:
        sid, rev = m.group(1), int(m.group(2))
        with store.tx() as db:
            rec = sequences.get_revision(db, sid, rev)
        return {"resource": uri, "sequence": rec}

    m = _URI_REPORT.match(uri)
    if m:
        rid = m.group(1)
        with store.tx() as db:
            row = db.execute("SELECT * FROM report_snapshots WHERE id=?", (rid,)).fetchone()
            if row is None:
                raise ApiError(404, "REPORT_NOT_FOUND", f"Report {rid} was not found")
            files = json.loads(row["files"] or "{}")
        json_meta = files.get("json")
        summary: dict[str, Any] = {}
        if isinstance(json_meta, dict) and json_meta.get("sha256"):
            raw = store.get_blob(str(json_meta["sha256"]))
            summary = json.loads(raw.decode("utf-8"))
        return {
            "resource": uri,
            "report_id": row["id"],
            "project_id": row["project_id"],
            "saved_pair_id": row["saved_pair_id"],
            "created_at": row["created_at"],
            "renderer": row["renderer"],
            "summary": summary,
            "validation": "untested",
        }

    raise ApiError(404, "RESOURCE_NOT_FOUND", f"Unsupported or unknown OpenMolLab resource URI: {uri}")


PROMPTS: list[dict[str, Any]] = [
    {
        "name": "pcr-primer-design-specificity",
        "description": "PCR 引物设计与特异性核验 SOP / PCR Primer Design & BLAST Specificity Verification SOP",
        "arguments": [
            {"name": "project_id", "description": "Target OpenMolLab project ID", "required": False},
            {"name": "sequence_id", "description": "Target DNA/mRNA sequence ID", "required": False},
            {"name": "polymerase", "description": "Polymerase Tm profile (standard, neb_q5, phusion_hf, taq, kapa_hifi)", "required": False},
            {"name": "target_region", "description": "Optional 0-based half-open interval start:end", "required": False},
        ],
    },
    {
        "name": "cloning-assembly-planning",
        "description": "分子克隆组装规划 SOP / Gibson, Golden Gate & Restriction-Ligation Assembly Planning SOP",
        "arguments": [
            {"name": "project_id", "description": "Target OpenMolLab project ID", "required": False},
            {"name": "cloning_method", "description": "gibson, golden_gate, or restriction_ligation", "required": False},
            {"name": "enzyme", "description": "Optional Type IIS (BsaI/BsmBI/BbsI) or double-digest enzymes", "required": False},
        ],
    },
    {
        "name": "sanger-construct-verification",
        "description": "Sanger 测序验证构筑物 SOP / Sanger Multi-Read Construct & CRISPR Indel Verification SOP",
        "arguments": [
            {"name": "project_id", "description": "Target OpenMolLab project ID", "required": False},
            {"name": "sequence_id", "description": "Reference construct sequence ID", "required": False},
            {"name": "guide_sequence", "description": "Optional 20-nt CRISPR guide spacer for ICE/TIDE deconvolution", "required": False},
        ],
    },
    {
        "name": "qpcr-qc-relative-quantification",
        "description": "qPCR 质控与相对定量 SOP / qPCR QC, Melt Curve & Biological-Group Quantification SOP",
        "arguments": [
            {"name": "project_id", "description": "Target OpenMolLab project ID", "required": False},
            {"name": "reference_assay", "description": "Reference housekeeping gene(s), e.g. ACTB or ACTB,GAPDH", "required": False},
            {"name": "calibrator_sample", "description": "Baseline/calibrator sample or control group name", "required": False},
        ],
    },
    {
        "name": "full-experiment-plan-protocol",
        "description": "全流程实验方案编排与分发 SOP / End-to-End Experiment Plan Composition & Distribution Pack SOP",
        "arguments": [
            {"name": "project_id", "description": "Target OpenMolLab project ID", "required": False},
            {"name": "project_name", "description": "Or new project name to create", "required": False},
            {"name": "experiment_goal", "description": "Goal (e.g. His-eGFP cloning into pET-28a + wet-lab mix + 96-well plate)", "required": False},
            {"name": "export_format", "description": "Preferred distribution format: zip, html, markdown, oligos_csv, reagents_csv", "required": False},
        ],
    },
]


def list_prompts() -> list[dict[str, Any]]:
    return [dict(p) for p in PROMPTS]


def get_prompt(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Render one built-in molecular biology SOP prompt with optional user arguments."""
    args = arguments if isinstance(arguments, dict) else {}
    entry = next((p for p in PROMPTS if p["name"] == name), None)
    if entry is None:
        raise ApiError(404, "PROMPT_NOT_FOUND", f"Unknown MCP prompt: {name}")

    pid = str(args.get("project_id") or "<PROJECT_ID>")
    sid = str(args.get("sequence_id") or "<SEQUENCE_ID>")

    if name == "pcr-primer-design-specificity":
        poly = str(args.get("polymerase") or "neb_q5")
        region = str(args.get("target_region") or "auto")
        text = (
            f"# SOP: PCR Primer Design & Specificity Verification (PCR 引物设计与特异性核验)\n\n"
            f"Context: project_id=`{pid}`, sequence_id=`{sid}`, polymerase=`{poly}`, target_region=`{region}`.\n\n"
            f"Follow these deterministic offline steps using OpenMolLab MCP tools & resources:\n"
            f"1. **Inspect Template**: Read `openmollab://sequences/{sid}` (or list `openmollab://projects/{pid}/sequences`). Confirm topology (linear/circular), molecule type (DNA vs mRNA), and CDS/exon coordinates.\n"
            f"2. **Template Secondary Structure Check**: Call `analyze_template_structure` to detect stable template hairpins that could block primer annealing.\n"
            f"3. **Design Primers**: Call `design_primers` with `conditions.polymerase='{poly}'` and `avoid_template_hairpins=true` (add `require_exon_junction=true` for mRNA/cDNA or `pick_internal_oligo=true` for TaqMan qPCR).\n"
            f"4. **Deep Thermo & In-Silico PCR**: Run `analyze_thermo` (inspecting polymerase-adjusted Tm, hairpin/homodimer/heterodimer ΔG, and 3′ stability) and `simulate_pcr` (with `max_mismatches=1` to catch off-site template binding).\n"
            f"5. **Local BLAST+ Specificity**: Ensure a local BLAST+ release exists via `index_reference` (bundled panel or project sequences), then run `check_specificity`.\n"
            f"6. **Wet-Lab Recipe & Proposal Handoff**: Compute N+1 master mix via `wetlab_pcr_mix`, optionally build an `openmollab.design-proposal/v1` JSON and run `preview_design_proposal` for human review.\n"
            f"7. **Honesty Boundary**: Explicitly state `validation: \"untested\"` — all predictions require wet-lab verification."
        )
    elif name == "cloning-assembly-planning":
        method = str(args.get("cloning_method") or "golden_gate")
        enzyme = str(args.get("enzyme") or "BsaI")
        text = (
            f"# SOP: Molecular Cloning Assembly Planning (分子克隆组装规划)\n\n"
            f"Context: project_id=`{pid}`, cloning_method=`{method}`, enzyme=`{enzyme}`.\n\n"
            f"Follow these deterministic offline steps using OpenMolLab MCP tools:\n"
            f"1. **Survey Parts**: Read `openmollab://projects/{pid}/sequences` and inspect candidate vector/insert sequences and features.\n"
            f"2. **Auto-Annotate & Check Cut Sites**: Run `auto_annotate_plasmid` on unannotated vectors and `analyze_restriction` to identify internal sites and unique cutters.\n"
            f"3. **Design Strategy**:\n"
            f"   - *Golden Gate*: Run `optimize_golden_gate_overhangs(enzyme='{enzyme}')` (Pryor 2020 256×256 matrix), then `design_golden_gate` and review silent domestication plans for internal sites.\n"
            f"   - *Gibson / HiFi*: Run `design_gibson` with `adaptive_overlap=true` (`target_overlap_tm_c=54`) and verify long-oligo (>60 bp) full-chain MFE folding via `analyze_thermo`.\n"
            f"   - *Restriction-Ligation*: Run `design_restriction_cloning` to verify compatible non-internal enzymes, reading-frame alignment (`in_frame`), and self-ligation risk.\n"
            f"4. **Verify Sequence Diff & Wet-Lab Mix**: Call `diff_sequences` between parent vector and assembled construct, compute molar pipetting volumes via `wetlab_assembly_mix`, and package the final construct + primers into an `openmollab.design-proposal/v1` validated by `preview_design_proposal` for human approval in the macOS app.\n"
            f"5. **Boundary**: Mark all designs `validation: \"untested\"`."
        )
    elif name == "sanger-construct-verification":
        guide = str(args.get("guide_sequence") or "")
        guide_note = f", guide_sequence=`{guide}`" if guide else ""
        text = (
            f"# SOP: Sanger Sequencing Construct Verification (Sanger 测序验证构筑物)\n\n"
            f"Context: project_id=`{pid}`, reference sequence_id=`{sid}`{guide_note}.\n\n"
            f"Follow these deterministic offline steps:\n"
            f"1. **Inspect Reference**: Read `openmollab://sequences/{sid}` to obtain expected length, topology, and CDS coordinates.\n"
            f"2. **Single-Read Trace QC**: For each `.ab1` file, call `analyze_sanger` (`secondary_peak_ratio=0.20`) to inspect Q20 fraction, heterozygous double peaks, and `mixed_clone_detected`.\n"
            f"3. **Multi-Read Construct Assembly**: Call `assemble_sanger_reads` with Mott trimming enabled (`enable_trimming=true`, `mott_error_cutoff=0.05`) to check 0× uncovered gaps, single-strand 1× regions, bidirectional ≥2× coverage, and CDS amino-acid consequences (silent/missense/nonsense/frameshift).\n"
            f"4. **CRISPR Mixed-Trace Deconvolution (if applicable)**: If dense downstream secondary peaks appear near a Cas9 cut site, run `analyze_crispr_sanger_edit` with WT control + edited `.ab1` and the 20-nt guide spacer.\n"
            f"5. **Reporting Honesty**: Separate observed sequencing facts, uncovered/low-Q20 gaps, and limitations; never declare experimental success automatically."
        )
    elif name == "full-experiment-plan-protocol":
        pname = str(args.get("project_name") or args.get("project_id") or "New Wet-Lab Protocol")
        goal = str(args.get("experiment_goal") or "Complete molecular cloning, PCR wet-lab mix, buffers, and verification plan")
        exp_fmt = str(args.get("export_format") or "zip")
        text = (
            f"# SOP: End-to-End Experiment Plan Composition & Distribution (全流程实验方案编排与多格式分发)\n\n"
            f"Context: project_id=`{pid}`, project=`{pname}`, goal=`{goal}`, export_format=`{exp_fmt}`.\n\n"
            f"Use OpenMolLab's offline deterministic engine so the user can immediately view the full protocol in `OpenMolLab.app` (`⌘5`) and distribute it:\n"
            f"1. **Choose Composition Mode**:\n"
            f"   - For standard cloning, mutagenesis, or qPCR assays, call `save_pipeline_as_plan` (`gene-to-plasmid`, `mutagenesis-to-verify`, or `qpcr-assay-to-qc`).\n"
            "   - For custom multi-step bench protocols, call `compose_experiment_plan` with declarative `steps` covering sequence prep (`preset_vector`, `import_sequence`, `codon_optimize`), design (`gibson`/`golden_gate`/`restriction_cloning`/`design_primers`/`crispr`), wet-lab mixes (`pcr_mix`, `assembly_mix`, `oligo_calc` with `auto_oligos_from_previous_steps: true`, `bench_buffer`, `bench_solution`, `plate_layout`), and verification (`universal_primers`, `primer_walking`). Use `{\"$ref\": \"step_id.field\"}` to wire outputs across steps.\n"
            f"2. **Verify Persistence**: Read `openmollab://projects/{{project_id}}/plans` to confirm the saved plan ID and linked constructs/oligos/reagent tables.\n"
            f"3. **Export Distribution Pack**: Call `export_experiment_plan(format='{exp_fmt}')` (with `format='zip'` producing printable `protocol.html`, `protocol.md`, `protocol.json`, `oligos.csv`, `reagents.csv`, `plate_*.csv/.svg`, `sequences/*.fasta/.gb`, and `MANIFEST.json`).\n"
            f"4. **Honesty Boundary**: Clearly state `validation: \"untested\"` — computational designs and pipetting plans must be verified at the bench."
        )
    else:
        ref_assay = str(args.get("reference_assay") or "ACTB")
        calibrator = str(args.get("calibrator_sample") or "Control")
        text = (
            f"# SOP: qPCR QC & Relative Quantification (qPCR 质控与相对定量)\n\n"
            f"Context: project_id=`{pid}`, reference_assay=`{ref_assay}`, calibrator_sample=`{calibrator}`.\n\n"
            f"Follow these deterministic offline steps:\n"
            f"1. **Format Inspection**: For `.xlsx` or `.rdml` exports, first run `preview_excel` or `preview_rdml` to verify columns, sample IDs, and assay labels without guessing.\n"
            f"2. **qPCR QC & Quantification**: Call `analyze_qpcr` and inspect NTC/RT-minus controls, replicate Cq SD flags, multi-reference geometric mean normalization (`{ref_assay}`), and between-group biological replicate statistics (Welch t-test, exact Mann-Whitney U, 95% CI vs `{calibrator}`).\n"
            f"3. **Melt Curve Verification**: Call `analyze_qpcr_melt` with `enable_smoothing=true`, `baseline_correction=true`, and `expected_amplicon_sequence` to compare observed melt peaks against theoretical amplicon Tm.\n"
            f"4. **Strict Scientific Guardrails**: Never conflate technical replicate wells with independent biological replicates (`n`); never replace missing/undetermined Cq with `0`; list all QC blocking flags and limitations before interpreting fold changes."
        )

    return {
        "description": entry["description"],
        "messages": [
            {
                "role": "user",
                "content": {"type": "text", "text": text},
            }
        ],
    }
