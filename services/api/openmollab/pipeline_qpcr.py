"""Automated Pipeline 3: qPCR Assay Design -> Plate QC & Frozen Report (Layer 3)."""
from __future__ import annotations

import base64
import binascii
import re
from typing import Any, Literal

from pydantic import Field, model_validator

from . import (
    __version__,
    engines,
    evidence_runs,
    isoform_pcr,
    lab_excel,
    lab_instruments,
    melt,
    primer_library,
    qpcr_experiment,
    quality,
    references,
    reports,
    sequences,
    thermo,
    wetlab,
)
from .bio import StrictModel
from .pipeline_common import (
    PIPELINE_SCHEMA,
    ensure_active_project_if_set,
    primers_to_csv,
    render_pipeline_html,
    run_tool,
    step_record,
)
from .sequence_models import Name
from .storage import ApiError, Store, sha256


class QpcrAssayToQcInput(StrictModel):
    stage: Literal["design", "qc", "full"] = "full"

    # Stage A (Design) inputs — single gene/mRNA OR multi-isoform RT-PCR
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    sequence_id: str | None = Field(default=None, min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    catalog_accession: str | None = Field(default=None, min_length=2, max_length=64)
    sequence: str | None = Field(default=None, min_length=40, max_length=100_000)
    name: Name = "qPCR_Target"
    exon_boundaries: list[int] | None = Field(default=None, max_length=200)
    require_exon_junction: bool = False
    pick_internal_oligo: bool = False
    product_min: int = Field(default=70, ge=40, le=5000)
    product_max: int = Field(default=200, ge=50, le=8000)
    tm_min: float = Field(default=58.0, ge=40.0, le=78.0)
    tm_opt: float = Field(default=60.0, ge=42.0, le=80.0)
    tm_max: float = Field(default=63.0, ge=45.0, le=85.0)
    max_candidates: int = Field(default=5, ge=1, le=20)

    # Multi-isoform RT-PCR mode
    isoforms: list[dict[str, Any]] | None = Field(default=None, min_length=2, max_length=12)
    isoform_mode: Literal["specific", "discriminating"] = "specific"
    target_isoform_index: int = Field(default=0, ge=0, le=11)

    # Local BLAST+ specificity screening
    reference_release_id: str | None = Field(default=None, min_length=1, max_length=128)
    max_off_target_mismatches: int = Field(default=2, ge=0, le=3)

    # Wet-lab & saving preferences
    polymerase: Literal["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"] = "Taq"
    reaction_count: int = Field(default=12, ge=1, le=384)
    save_to_project_id: str | None = Field(default=None, min_length=1, max_length=128)
    save_pair_name: Name | None = None
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    # Stage B (QC) inputs
    qpcr_experiment: dict[str, Any] | None = None
    xlsx_base64: str | None = Field(default=None, min_length=16, max_length=12_000_000)
    xlsx_mapping: dict[str, Any] | None = None
    rdml_base64: str | None = Field(default=None, min_length=16, max_length=12_000_000)
    rdml_selection: dict[str, Any] | None = None

    # Melt curves & theoretical Tm comparison
    melt_curves: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=48)
    expected_amplicon_sequence: str | None = Field(default=None, min_length=10, max_length=20_000)
    expected_amplicon_tm_c: float | None = Field(default=None, ge=40.0, le=105.0)
    melt_tm_tolerance_c: float = Field(default=3.0, ge=0.5, le=10.0)
    target_assay_name: str | None = Field(default=None, min_length=1, max_length=100)

    # Standard curve efficiency (optional)
    standard_curve: dict[str, Any] | None = None

    # Evidence archiving, status gating & frozen report generation
    archive_evidence: bool = True
    archive_label: str = Field(default="", max_length=200)
    saved_pair_id: str | None = Field(default=None, min_length=1, max_length=128)
    generate_frozen_report: bool = True
    require_quantification: bool = Field(
        default=False,
        description="If true, require complete non-calibrator relative quantification before archiving measurements.",
    )
    sort_melt_by_temperature: bool = Field(
        default=False,
        description="Opt-in temperature sorting for raw instrument melt exports with minor temperature order reversals.",
    )

    @model_validator(mode="after")
    def validate_stage_inputs(self):
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max.")
        if not (self.tm_min <= self.tm_opt <= self.tm_max):
            raise ValueError("Require tm_min <= tm_opt <= tm_max.")
        if self.stage in {"design", "full"}:
            has_single = bool((self.project_id and self.sequence_id) or self.catalog_accession or self.sequence)
            has_iso = bool(self.isoforms)
            if has_single == has_iso:
                raise ValueError("Design stage requires either single-gene template OR isoforms list (not both).")
        if self.stage in {"qc", "full"}:
            plate_sources = sum(bool(x) for x in (self.qpcr_experiment, self.xlsx_base64, self.rdml_base64))
            if plate_sources != 1:
                raise ValueError("QC stage requires exactly one measured plate source: qpcr_experiment, xlsx_base64, or rdml_base64.")
            if self.xlsx_base64 and not self.xlsx_mapping:
                raise ValueError("xlsx_base64 requires xlsx_mapping.")
            if self.rdml_base64 and not self.rdml_selection:
                raise ValueError("rdml_base64 requires rdml_selection.")
        return self


def _resolve_qpcr_template(body: QpcrAssayToQcInput, store: Store | None) -> dict[str, Any]:
    if body.catalog_accession:
        for entry in engines.templates():
            if entry["accession"] == body.catalog_accession:
                exons = entry.get("exons") or []
                return {
                    "id": entry["accession"],
                    "name": entry["name"],
                    "revision": 1,
                    "sequence": entry["sequence"],
                    "sha256": entry["sha256"],
                    "topology": "linear",
                    "features": [
                        {"type": "exon", "segments": [{"start": ex["start"], "end": ex["end"], "strand": 1}], "qualifiers": {}}
                        for ex in exons
                    ],
                    "source": {"accession_version": entry["accession"], "molecule_type": "mRNA"},
                }
        raise ApiError(404, "CATALOG_ACCESSION_NOT_FOUND", f"Catalog transcript '{body.catalog_accession}' was not found.")
    if body.project_id and body.sequence_id:
        if store is None:
            raise ApiError(422, "WORKSPACE_REQUIRED", "A local workspace is required to load project sequence_id.")
        with store.tx() as db:
            return sequences.get_revision(db, body.sequence_id, body.revision, body.project_id)
    assert body.sequence is not None
    clean = sequences.normalized(body.sequence.replace("U", "T").replace("u", "t"))
    return {
        "id": f"inline-{sha256(clean)[:12]}",
        "name": body.name,
        "revision": 1,
        "sequence": clean,
        "sha256": sha256(clean),
        "topology": "linear",
        "features": [],
        "source": {},
    }


def _extract_amplicon_from_pair(seq: str, fwd: str, rev: str, prod_min: int, prod_max: int) -> tuple[str | None, int | None]:
    sim = engines.simulate_pcr(
        seq,
        fwd,
        rev,
        topology="linear",
        product_min=max(20, prod_min - 20),
        product_max=min(20_000, prod_max + 200),
        max_mismatches=0,
        include_amplicon_sequence=True,
    )
    prods = sim.get("products") or []
    if prods:
        p0 = prods[0]
        return p0.get("amplicon_sequence"), int(p0["length_bp"])
    return None, None


def run_qpcr_assay_to_qc(body: QpcrAssayToQcInput, store: Store | None = None) -> dict[str, Any]:
    """Execute Pipeline 3: qPCR/isoform primer design -> BLAST+ specificity -> measured plate QC & frozen report."""
    if body.rdml_selection is not None and not isinstance(
        body.rdml_selection.get("estimate_cq_from_raw_adp", False), bool
    ):
        raise ApiError(422, "INVALID_RDML_SELECTION", "estimate_cq_from_raw_adp must be a boolean.")
    effective_pid = body.save_to_project_id or body.project_id
    needs_write = bool(
        body.save_to_project_id
        or (body.stage in {"qc", "full"} and (body.archive_evidence or body.generate_frozen_report) and effective_pid)
    )
    if needs_write and effective_pid:
        ensure_active_project_if_set(store, effective_pid, purpose="save qPCR assay, evidence, or report")

    steps: list[dict[str, Any]] = []
    warnings: list[str] = []
    order_primers: list[dict[str, Any]] = []

    design_payload: dict[str, Any] | None = None
    qc_payload: dict[str, Any] | None = None

    top_fwd: str | None = None
    top_rev: str | None = None
    top_probe: str | None = None
    amplicon_seq: str | None = body.expected_amplicon_sequence
    amplicon_len: int | None = len(amplicon_seq) if amplicon_seq else None
    theo_amplicon: dict[str, Any] | None = None
    theo_tm_c: float | None = body.expected_amplicon_tm_c
    saved_pair_id: str | None = body.saved_pair_id
    spec_run_id: str | None = None
    template_meta_for_report: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # Stage A: qPCR / Isoform Primer Design + BLAST+ Specificity + Thermo + Mix
    # ------------------------------------------------------------------
    if body.stage in {"design", "full"}:
        design_res: dict[str, Any] | None = None
        design_mode = "isoform_rt_pcr" if body.isoforms is not None else "single_gene_qpcr"
        target_seq_for_amp = ""
        design_error: str | None = None

        if body.isoforms is not None:
            iso_in = isoform_pcr.IsoformPCRInput.model_validate({
                "isoforms": body.isoforms,
                "mode": body.isoform_mode,
                "target_isoform_index": body.target_isoform_index,
                "product_min": body.product_min,
                "product_max": body.product_max,
                "target_tm_c": body.tm_opt,
                "max_candidates": body.max_candidates,
                "conditions": body.conditions.model_dump(mode="json"),
            })
            design_res = isoform_pcr.design_isoform_rt_pcr(iso_in, store=store)
            cands = design_res.get("candidates") or []
            # Resolve target isoform sequence to extract amplicon sequence for theoretical Tm.
            target_iso_entry = body.isoforms[body.target_isoform_index]
            if target_iso_entry.get("sequence"):
                target_seq_for_amp = sequences.normalized(str(target_iso_entry["sequence"]).replace("U", "T"))
            elif target_iso_entry.get("project_id") and target_iso_entry.get("sequence_id") and store is not None:
                with store.tx() as db:
                    r_iso = sequences.get_revision(
                        db, str(target_iso_entry["sequence_id"]), target_iso_entry.get("revision"), str(target_iso_entry["project_id"])
                    )
                target_seq_for_amp = sequences.normalized(r_iso["sequence"])
            template_meta_for_report = {
                "id": f"isoform-{body.target_isoform_index}",
                "name": design_res["isoforms"][body.target_isoform_index]["name"],
                "revision": 1,
                "sha256": design_res["isoforms"][body.target_isoform_index]["sha256"],
            }
            if cands:
                top = cands[0]
                top_fwd = top["forward"]["sequence"]
                top_rev = top["reverse"]["sequence"]
                if target_seq_for_amp:
                    amplicon_seq, amplicon_len = _extract_amplicon_from_pair(
                        target_seq_for_amp, top_fwd, top_rev, body.product_min, body.product_max
                    )
                order_primers.append({
                    "name": f"{body.name}_Iso_F", "role": "qpcr_isoform", "direction": "forward",
                    "sequence": top_fwd, "tm_c": top["forward"]["tm_c"], "gc_percent": top["forward"]["gc_percent"],
                    "notes": f"Isoform {body.isoform_mode} rank 1",
                })
                order_primers.append({
                    "name": f"{body.name}_Iso_R", "role": "qpcr_isoform", "direction": "reverse",
                    "sequence": top_rev, "tm_c": top["reverse"]["tm_c"], "gc_percent": top["reverse"]["gc_percent"],
                    "notes": f"Isoform {body.isoform_mode} rank 1",
                })
        else:
            rec = _resolve_qpcr_template(body, store)
            target_seq_for_amp = rec["sequence"]
            template_meta_for_report = {
                "id": rec.get("id"),
                "name": rec.get("name", body.name),
                "revision": rec.get("revision", 1),
                "sha256": rec["sha256"],
            }
            p_params = engines.DesignParams(
                profile="short-qpcr-v1",
                product_size_bp=engines.ProductRange(min=body.product_min, max=body.product_max),
                tm_celsius=engines.TmRange(min=body.tm_min, opt=body.tm_opt, max=body.tm_max),
                require_exon_junction=body.require_exon_junction,
                exon_boundaries=body.exon_boundaries,
                pick_internal_oligo=body.pick_internal_oligo,
                candidate_count=body.max_candidates,
                conditions=body.conditions,
            )
            cap = engines.capabilities()["primer3"]
            if not cap["available"]:
                raise ApiError(503, "PRIMER3_UNAVAILABLE", "Local Primer3 is unavailable", {"missing": cap["missing"]})
            try:
                engines.validate_design(rec, p_params)
                design_res = engines.design(rec, p_params, run_tool)
                design_res.pop("raw_input", None)
                design_res.pop("raw_output", None)
            except (ValueError, RuntimeError) as exc:
                design_error = str(exc)
                design_res = {"candidates": [], "error": design_error}

            cands = design_res.get("candidates") or []
            if cands:
                top = cands[0]
                top_fwd = top["forward"].get("order_sequence") or top["forward"]["sequence"]
                top_rev = top["reverse"].get("order_sequence") or top["reverse"]["sequence"]
                top_probe = top.get("probe", {}).get("sequence")
                amplicon_len = int(top["product_length"])
                amp_s = int(top["forward"]["start"])
                amp_e = int(top["reverse"]["end"])
                if 0 <= amp_s < amp_e <= len(target_seq_for_amp):
                    amplicon_seq = target_seq_for_amp[amp_s:amp_e]
                else:
                    amplicon_seq, _ = _extract_amplicon_from_pair(
                        target_seq_for_amp, top_fwd, top_rev, body.product_min, body.product_max
                    )
                order_primers.append({
                    "name": f"{body.name}_qPCR_F", "role": "qpcr_primer", "direction": "forward",
                    "sequence": top_fwd, "tm_c": top["forward"]["tm_c"], "gc_percent": top["forward"]["gc_percent"],
                    "notes": f"Product {amplicon_len} bp" + (" (exon-junction)" if body.require_exon_junction else ""),
                })
                order_primers.append({
                    "name": f"{body.name}_qPCR_R", "role": "qpcr_primer", "direction": "reverse",
                    "sequence": top_rev, "tm_c": top["reverse"]["tm_c"], "gc_percent": top["reverse"]["gc_percent"],
                    "notes": f"Product {amplicon_len} bp",
                })
                if top_probe:
                    order_primers.append({
                        "name": f"{body.name}_TaqMan_P", "role": "qpcr_probe", "direction": "probe",
                        "sequence": top_probe, "tm_c": top["probe"]["tm_c"], "gc_percent": top["probe"]["gc_percent"],
                        "notes": "5'-FAM / 3'-BHQ1 TaqMan hydrolysis probe",
                    })

        if top_fwd and top_rev:
            # Optional persistence of top candidate pair to project library
            saved_design_run_id: str | None = None
            if body.save_to_project_id and store is not None and design_res is not None:
                pair_label = body.save_pair_name or f"{body.name}_qPCR"
                if design_mode == "single_gene_qpcr":
                    saved_design_run_id, saved_pair_id = primer_library.save_sync_design_pair(
                        store,
                        body.save_to_project_id,
                        template_meta_for_report or {"name": body.name, "revision": 1, "sha256": sha256(target_seq_for_amp)},
                        design_res,
                        pair_label,
                        ["qpcr", "pipeline"],
                    )
                else:
                    # Wrap isoform top candidate in primer_design structure so saved_pairs + frozen reports work seamlessly.
                    iso_cand = design_res["candidates"][0]
                    compat_result = {
                        "engine": {"name": "isoform_rt_pcr", "version": __version__},
                        "parameters": {"mode": body.isoform_mode, "target_isoform_index": body.target_isoform_index},
                        "candidates": [{
                            "rank": 1,
                            "forward": iso_cand["forward"],
                            "reverse": iso_cand["reverse"],
                            "product_length": amplicon_len or body.product_min,
                        }],
                    }
                    saved_design_run_id, saved_pair_id = primer_library.save_sync_design_pair(
                        store,
                        body.save_to_project_id,
                        template_meta_for_report or {"name": body.name, "revision": 1, "sha256": sha256(top_fwd + top_rev)},
                        compat_result,
                        pair_label,
                        ["qpcr", "isoform", "pipeline"],
                    )
            steps.append(step_record(
                "qpcr_primer_design",
                f"qPCR Primer Design ({design_mode})",
                "ok",
                f"Selected rank-1 qPCR pair ({len(design_res['candidates'])} candidates; amplicon {amplicon_len or '?'} bp"
                + (", +TaqMan probe" if top_probe else "")
                + (f", saved pair {saved_pair_id})." if saved_pair_id else ")."),
                metrics={
                    "mode": design_mode,
                    "candidate_count": len(design_res["candidates"]),
                    "amplicon_length_bp": amplicon_len,
                    "has_probe": bool(top_probe),
                    "saved_pair_id": saved_pair_id,
                    "design_run_id": saved_design_run_id,
                },
            ))
        else:
            d_warn = "NO_PRIMER_CANDIDATES_FOUND"
            warnings.append(d_warn)
            steps.append(step_record(
                "qpcr_primer_design",
                f"qPCR Primer Design ({design_mode})",
                "degraded",
                f"No primer pairs satisfied the constraints ({design_error or 'relax Tm, product range, or exon constraints'}).",
                warnings=[d_warn],
                metrics={"mode": design_mode, "candidate_count": 0},
            ))

        # Step A2: Local BLAST+ Specificity Check
        spec_res: dict[str, Any] | None = None
        if top_fwd and top_rev and body.reference_release_id:
            if store is None:
                warnings.append("SPECIFICITY_SKIPPED_NO_WORKSPACE")
                steps.append(step_record(
                    "specificity_blast",
                    "Local BLAST+ Specificity Screening",
                    "skipped",
                    "Skipped BLAST+ screening because no local workspace was supplied.",
                    warnings=["SPECIFICITY_SKIPPED_NO_WORKSPACE"],
                ))
            elif not references.capability(store=store)["available"]:
                warnings.append("BLAST_UNAVAILABLE")
                steps.append(step_record(
                    "specificity_blast",
                    "Local BLAST+ Specificity Screening",
                    "degraded",
                    "Local BLAST+ executables are unavailable; specificity not screened.",
                    warnings=["BLAST_UNAVAILABLE"],
                ))
            else:
                spec_args: dict[str, Any] = {
                    "reference_release_id": body.reference_release_id,
                    "forward": top_fwd,
                    "reverse": top_rev,
                    "product_min": max(30, body.product_min - 30),
                    "product_max": max(2000, body.product_max + 500),
                    "max_mismatches": body.max_off_target_mismatches,
                    "max_gaps": 0,
                }
                if body.save_to_project_id:
                    spec_args["project_id"] = body.save_to_project_id
                    if template_meta_for_report is not None:
                        spec_args["template"] = template_meta_for_report
                spec_res = references.check_specificity_sync(store, spec_args, run_tool)
                spec_run_id = spec_res.get("saved_run_id")
                prods = spec_res.get("products") or []
                sp_warns: list[str] = []
                if len(prods) > 1:
                    sp_warns.append("MULTIPLE_BLAST_AMPLICONS_DETECTED")
                elif len(prods) == 0:
                    sp_warns.append("NO_BLAST_PRODUCT_IN_REFERENCE_PANEL")
                warnings.extend(sp_warns)
                steps.append(step_record(
                    "specificity_blast",
                    "Local BLAST+ Specificity Screening",
                    "warn" if sp_warns else "ok",
                    f"BLAST+ ({spec_res['engine']['version']}) observed {len(spec_res['hits'])} hit(s) and "
                    f"{len(prods)} predicted amplicon(s) against release {body.reference_release_id}.",
                    warnings=sp_warns,
                    metrics={
                        "hit_count": len(spec_res["hits"]),
                        "product_count": len(prods),
                        "saved_run_id": spec_run_id,
                    },
                ))
        else:
            reason = "No primer pair available" if not (top_fwd and top_rev) else "No reference_release_id provided"
            steps.append(step_record(
                "specificity_blast",
                "Local BLAST+ Specificity Screening",
                "skipped",
                f"Skipped BLAST+ screening ({reason}).",
            ))

        # Step A3: Theoretical Amplicon Tm + Wet-lab PCR Mix
        pcr_mix_res: dict[str, Any] | None = None
        if amplicon_seq and re.fullmatch(r"[ACGT]+", amplicon_seq.upper()):
            theo_amplicon = thermo.predict_amplicon_thermo(amplicon_seq.upper(), body.conditions)
            theo_tm_c = float(theo_amplicon["amplicon_tm_c"])
        if top_fwd and top_rev:
            pcr_mix_res = wetlab.calculate_pcr_mix(
                wetlab.PCRMixInput(
                    polymerase=body.polymerase,
                    forward_primer=top_fwd,
                    reverse_primer=top_rev,
                    amplicon_length_bp=max(50, min(30_000, amplicon_len or body.product_max)),
                    reaction_count=body.reaction_count,
                )
            )
            steps.append(step_record(
                "amplicon_thermo_and_mix",
                "Theoretical Amplicon Tm & Master Mix",
                "ok",
                f"Predicted amplicon Tm={f'{theo_tm_c:.2f} °C' if theo_tm_c is not None else 'N/A'}; "
                f"{body.polymerase} master mix ready ({body.reaction_count} rxns, Ta={pcr_mix_res['recommended_anneal_tm_c']} °C).",
                metrics={
                    "theoretical_amplicon_tm_c": theo_tm_c,
                    "amplicon_gc_percent": theo_amplicon.get("amplicon_gc_percent") if theo_amplicon else None,
                    "recommended_anneal_tm_c": pcr_mix_res["recommended_anneal_tm_c"],
                },
            ))
        else:
            steps.append(step_record(
                "amplicon_thermo_and_mix",
                "Theoretical Amplicon Tm & Master Mix",
                "skipped",
                "Skipped theoretical amplicon Tm & PCR mix because no primer pair was designed.",
            ))

        design_payload = {
            "mode": design_mode,
            "design_result": design_res,
            "selected_pair": (
                {"forward": top_fwd, "reverse": top_rev, **({"probe": top_probe} if top_probe else {}), "amplicon_length_bp": amplicon_len}
                if (top_fwd and top_rev)
                else None
            ),
            "specificity": spec_res,
            "theoretical_amplicon": theo_amplicon,
            "theoretical_amplicon_tm_c": theo_tm_c,
            "pcr_mix": pcr_mix_res,
            "saved_pair_id": saved_pair_id,
        }

    # ------------------------------------------------------------------
    # Stage B: Measured Plate QC + Melt Tm Match + Standard Curve + Archive/Report
    # ------------------------------------------------------------------
    if body.stage in {"qc", "full"}:
        # Resolve theoretical amplicon Tm if running QC-only with expected_amplicon_sequence
        if theo_tm_c is None and amplicon_seq and re.fullmatch(r"[ACGT]+", amplicon_seq.strip().upper()):
            theo_amplicon = thermo.predict_amplicon_thermo(amplicon_seq.strip().upper(), body.conditions)
            theo_tm_c = float(theo_amplicon["amplicon_tm_c"])

        # Step B1: Import & analyze measured plate (.xlsx / .rdml / direct JSON)
        import_provenance: dict[str, Any] = {"source": "direct_json"}
        raw_source_bytes: bytes | None = None
        raw_source_filename: str | None = None
        raw_source_format: str | None = None
        if body.xlsx_base64 is not None:
            assert body.xlsx_mapping is not None
            try:
                raw_xlsx = base64.b64decode(body.xlsx_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ApiError(422, "INVALID_BASE64", "xlsx_base64 is not valid base64.") from exc
            conv = lab_excel.convert_qpcr_xlsx(raw_xlsx, body.xlsx_mapping)
            measurement = conv["measurement"]
            import_provenance = {"source": "xlsx", **conv["provenance"]}
            raw_source_bytes = raw_xlsx
            raw_source_filename = f"{body.name}_plate.xlsx"
            raw_source_format = "xlsx"
        elif body.rdml_base64 is not None:
            assert body.rdml_selection is not None
            try:
                raw_rdml = base64.b64decode(body.rdml_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ApiError(422, "INVALID_BASE64", "rdml_base64 is not valid base64.") from exc
            sel = body.rdml_selection
            allowed_rdml_keys = {
                "experiment",
                "run",
                "reference_assay",
                "reference_assays",
                "calibrator_sample_id",
                "assume_equal_doubling",
                "reference_stability_confirmed",
                "efficiency_percent",
                "qc",
                "biological_groups",
                "control_biological_group",
                "estimate_cq_from_raw_adp",
            }
            unknown_rdml_keys = sorted(set(sel) - allowed_rdml_keys)
            if unknown_rdml_keys:
                raise ApiError(
                    422,
                    "INVALID_RDML_SELECTION",
                    f"Unsupported rdml_selection field(s): {', '.join(unknown_rdml_keys)}.",
                    {"unknown_fields": unknown_rdml_keys},
                )
            try:
                conv = lab_instruments.convert_rdml(
                    raw_rdml,
                    experiment=str(sel["experiment"]),
                    run=str(sel["run"]),
                    reference_assay=str(sel["reference_assay"]) if sel.get("reference_assay") is not None else None,
                    reference_assays=list(sel["reference_assays"]) if sel.get("reference_assays") is not None else None,
                    calibrator_sample_id=str(sel["calibrator_sample_id"]),
                    assume_equal_doubling=sel.get("assume_equal_doubling"),
                    reference_stability_confirmed=sel.get("reference_stability_confirmed"),
                    efficiency_percent=sel.get("efficiency_percent"),
                    qc=sel.get("qc"),
                    biological_groups=sel.get("biological_groups"),
                    control_biological_group=sel.get("control_biological_group"),
                    estimate_cq_from_raw_adp=sel.get("estimate_cq_from_raw_adp", False),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ApiError(422, "INVALID_RDML", str(exc)) from None
            measurement = dict(conv["measurement"])
            import_provenance = {"source": "rdml", **conv["provenance"]}
            raw_source_bytes = raw_rdml
            raw_source_filename = f"{body.name}_plate.rdml"
            raw_source_format = "rdml"
        else:
            assert body.qpcr_experiment is not None
            measurement = dict(body.qpcr_experiment)

        requested_refs: list[str] = []
        if isinstance(measurement.get("reference_assays"), list) and measurement["reference_assays"]:
            requested_refs = [str(r) for r in measurement["reference_assays"]]
        elif measurement.get("reference_assay"):
            requested_refs = [str(measurement["reference_assay"])]

        validated_exp = qpcr_experiment.QpcrExperiment.model_validate(measurement)
        exp_res = qpcr_experiment.analyze_experiment(validated_exp)
        applied_refs = list(exp_res["reference_assays_used"])
        if requested_refs and set(applied_refs) != set(requested_refs):
            raise ApiError(
                422,
                "REFERENCE_ASSAYS_MISMATCH",
                f"Requested reference assays {requested_refs} do not match applied reference assays {applied_refs}.",
            )

        plate_anomalies = qpcr_experiment.plate_qc_anomalies(exp_res)
        warnings.extend(plate_anomalies)
        steps.append(step_record(
            "measured_plate_qc",
            f"Measured qPCR Plate Analysis ({import_provenance['source']})",
            "failed" if plate_anomalies else "ok",
            f"Analyzed {len(validated_exp.wells)} wells across {len(exp_res['groups'])} sample/assay group(s) "
            f"and {len(exp_res['comparisons'])} relative comparison(s); {len(plate_anomalies)} blocking anomaly(ies).",
            warnings=plate_anomalies,
            metrics={
                "source": import_provenance["source"],
                "well_count": len(validated_exp.wells),
                "comparison_count": len(exp_res["comparisons"]),
                "blocking_anomaly_count": len(plate_anomalies),
            },
        ))

        # Step B2: Measured Melt Curve vs Theoretical Amplicon Tm Comparison
        melt_res_dict: dict[str, Any] | None = None
        melt_anomalies: list[str] = []
        melt_comparisons: list[dict[str, Any]] = []
        tol = float(body.melt_tm_tolerance_c)
        ref_set = set(exp_res["reference_assays_used"])
        sample_wells = [well for well in validated_exp.wells if well.kind == "sample"]
        target_wells = [
            well for well in sample_wells
            if well.assay == body.target_assay_name or (body.target_assay_name is None and well.assay not in ref_set)
        ]
        if body.target_assay_name is not None and not target_wells:
            raise ApiError(422, "MELT_TARGET_NOT_FOUND", "The selected target assay has no sample wells on this plate.")
        measured_melt_assays = {well.assay for well in target_wells if well.melt_peaks_c}
        if body.melt_curves is not None:
            assays_by_well: dict[str, list[str]] = {}
            for well in target_wells:
                well_id = qpcr_experiment.canonical_well_id(well.well_id)
                assays_by_well.setdefault(well_id, []).append(well.assay)
            melt_payload: dict[str, Any] = {
                "curves": body.melt_curves,
                "enable_smoothing": True,
                "baseline_correction": True,
                "sort_by_temperature": body.sort_melt_by_temperature,
            }
            if amplicon_seq and re.fullmatch(r"[ACGT]+", amplicon_seq.strip().upper()):
                melt_payload["expected_amplicon_sequence"] = amplicon_seq.strip().upper()
                melt_payload["expected_amplicon_conditions"] = body.conditions.model_dump(mode="json")
            melt_input = melt.MeltInput.model_validate(melt_payload)
            curve_assays: dict[str, str] = {}
            curve_wells: set[str] = set()
            for curve in melt_input.curves:
                well_id = qpcr_experiment.canonical_well_id(curve.well_id)
                if well_id in curve_wells:
                    raise ApiError(422, "DUPLICATE_MELT_WELL", f"Multiple melt curves refer to well {well_id!r}.")
                curve_wells.add(well_id)
                assays = assays_by_well.get(well_id, [])
                if len(assays) != 1:
                    raise ApiError(
                        422, "MELT_WELL_NOT_UNIQUE",
                        f"Melt curve {curve.well_id!r} must match exactly one target sample observation on this plate.",
                        {"well_id": curve.well_id, "matching_assays": assays},
                    )
                curve_assays[curve.well_id] = assays[0]
            measured_melt_assays.update(curve_assays.values())
            m_res = melt.summarize_curves(melt_input).model_dump(mode="json")
            melt_res_dict = m_res
            for c_sum in m_res["curves"]:
                wid = c_sum["well_id"]
                sm_peaks = c_sum.get("smoothed_peaks") or c_sum.get("observed_local_peaks") or []
                primary = max(sm_peaks, key=lambda pk: pk["height"]) if sm_peaks else None
                obs_tm = float(primary["temperature_c"]) if primary is not None else None
                # Count major secondary peaks (>= 25% of primary peak height) as nonspecific/primer-dimer risk.
                major_peaks = (
                    [pk for pk in sm_peaks if pk["height"] >= 0.25 * primary["height"]]
                    if primary is not None
                    else []
                )
                delta = round(obs_tm - theo_tm_c, 2) if (obs_tm is not None and theo_tm_c is not None) else None
                within = (abs(delta) <= tol) if delta is not None else None
                if obs_tm is None:
                    melt_anomalies.append(f"MELT_{wid}:NO_PEAK_DETECTED")
                if len(major_peaks) > 1:
                    melt_anomalies.append(f"MELT_{wid}:MULTIPLE_MELT_PEAKS_{len(major_peaks)}")
                if within is False:
                    melt_anomalies.append(
                        f"MELT_{wid}:TM_DEVIATION_{delta:+.2f}C_EXCEEDS_{tol:.1f}C"
                    )
                melt_comparisons.append({
                    "well_id": wid,
                    "assay": curve_assays[wid],
                    "observed_primary_tm_c": obs_tm,
                    "theoretical_amplicon_tm_c": theo_tm_c,
                    "delta_tm_c": delta,
                    "within_tolerance": within,
                    "major_peak_count": len(major_peaks),
                })

        # Also check instrument-reported melt_peaks_c on target assay wells if present and theo_tm_c is known.
        if theo_tm_c is not None:
            if len(measured_melt_assays) > 1:
                raise ApiError(
                    422, "MELT_TARGET_REQUIRED", "Choose one target assay before comparing melt data to a single expected Tm."
                )
            compared = {
                (qpcr_experiment.canonical_well_id(mc["well_id"]), mc["assay"]) for mc in melt_comparisons
            }
            for w in target_wells:
                if not w.melt_peaks_c:
                    continue
                obs_tm = float(w.melt_peaks_c[0])
                delta = round(obs_tm - theo_tm_c, 2)
                within = abs(delta) <= tol
                if (qpcr_experiment.canonical_well_id(w.well_id), w.assay) not in compared:
                    melt_comparisons.append({
                        "well_id": w.well_id,
                        "assay": w.assay,
                        "observed_primary_tm_c": obs_tm,
                        "theoretical_amplicon_tm_c": theo_tm_c,
                        "delta_tm_c": delta,
                        "within_tolerance": within,
                        "major_peak_count": len(w.melt_peaks_c),
                    })
                if len(w.melt_peaks_c) > 1:
                    melt_anomalies.append(f"MELT_{w.well_id}:MULTIPLE_INSTRUMENT_PEAKS_{len(w.melt_peaks_c)}")
                if not within:
                    melt_anomalies.append(f"MELT_{w.well_id}:TM_DEVIATION_{delta:+.2f}C_EXCEEDS_{tol:.1f}C")

        melt_anomalies = sorted(set(melt_anomalies))
        warnings.extend(melt_anomalies)
        if melt_comparisons:
            steps.append(step_record(
                "melt_curve_tm_check",
                "Melt Curve vs Theoretical Amplicon Tm",
                "failed" if melt_anomalies else "ok",
                f"Compared {len(melt_comparisons)} melt profile(s) against theoretical Tm "
                f"{f'{theo_tm_c:.2f} °C' if theo_tm_c is not None else 'N/A'} (±{tol:.1f} °C); "
                f"{len(melt_anomalies)} anomaly(ies).",
                warnings=melt_anomalies,
                metrics={
                    "theoretical_amplicon_tm_c": theo_tm_c,
                    "tolerance_c": tol,
                    "checked_wells": len(melt_comparisons),
                    "anomaly_count": len(melt_anomalies),
                },
            ))
        else:
            steps.append(step_record(
                "melt_curve_tm_check",
                "Melt Curve vs Theoretical Amplicon Tm",
                "skipped",
                "No raw melt curves or instrument melt peaks supplied for Tm comparison.",
            ))

        # Step B3: Standard Curve Efficiency Check (optional)
        sc_res: dict[str, Any] | None = None
        sc_anomalies: list[str] = []
        if body.standard_curve is not None:
            sc_res = quality.standard_curve(quality.StandardCurve.model_validate(body.standard_curve))
            eff = float(sc_res["efficiency_percent"])
            r2 = float(sc_res["r_squared"])
            if not (90.0 <= eff <= 110.0):
                sc_anomalies.append(f"STANDARD_CURVE_EFFICIENCY_{eff:.1f}%_OUTSIDE_MIQE_90_110")
            if r2 < 0.98:
                sc_anomalies.append(f"STANDARD_CURVE_R2_{r2:.4f}_BELOW_0.98")
            warnings.extend(sc_anomalies)
            steps.append(step_record(
                "standard_curve_efficiency",
                "Standard Curve Efficiency & Linearity (MIQE)",
                "warn" if sc_anomalies else "ok",
                f"Efficiency={eff:.2f}%, R²={r2:.5f}, slope={sc_res['slope']:.3f}.",
                warnings=sc_anomalies,
                metrics={"efficiency_percent": round(eff, 2), "r_squared": round(r2, 5), "slope": round(sc_res["slope"], 4)},
            ))
        else:
            steps.append(step_record(
                "standard_curve_efficiency",
                "Standard Curve Efficiency & Linearity (MIQE)",
                "skipped",
                "No standard curve levels supplied.",
            ))

        non_cal_comparisons = [
            comp for comp in exp_res["comparisons"]
            if comp.get("sample_id") != validated_exp.calibrator_sample_id
        ]
        quantified_non_cal = sum(1 for comp in non_cal_comparisons if comp.get("fold_change") is not None)
        quant_blocking_reasons = sorted({
            str(r)
            for comp in non_cal_comparisons
            for r in (comp.get("blocking_reasons") or [])
        })
        quantification_status: Literal["ok", "partial", "blocked", "not_applicable"]
        if not non_cal_comparisons:
            quantification_status = "not_applicable"
        elif quantified_non_cal == 0:
            quantification_status = "blocked"
        elif quantified_non_cal < len(non_cal_comparisons):
            quantification_status = "partial"
        else:
            quantification_status = "ok"

        quant_gate_failed = body.require_quantification and quantification_status != "ok"
        quant_warns: list[str] = []
        if quantification_status == "blocked":
            quant_warns.append("QUANTIFICATION_BLOCKED")
            quant_warns.extend(f"QUANT_{r}" for r in quant_blocking_reasons)
        elif quantification_status == "partial":
            quant_warns.append("QUANTIFICATION_PARTIAL")
            quant_warns.extend(f"QUANT_{r}" for r in quant_blocking_reasons)
        elif quant_gate_failed:
            quant_warns.append("QUANTIFICATION_NOT_APPLICABLE")
        warnings.extend(quant_warns)

        # Retain the analysis for diagnosis while a failed strict gate blocks archiving.
        archived_ev: dict[str, Any] | None = None
        frozen_rep: dict[str, Any] | None = None
        if not quant_gate_failed and body.archive_evidence and store is not None and effective_pid:
            archived_ev = evidence_runs.archive_qpcr_measurement_run(
                store,
                effective_pid,
                validated_exp.model_dump(mode="json", exclude_none=False),
                label=body.archive_label or f"qPCR_{body.name}",
                saved_pair_id=saved_pair_id,
                instrument=import_provenance["source"],
                source_bytes=raw_source_bytes,
                source_filename=raw_source_filename,
                source_format=raw_source_format,
                converter_provenance=import_provenance if raw_source_bytes is not None else None,
            )
            if body.generate_frozen_report and saved_pair_id:
                rep_in = reports.ReportInput(
                    saved_pair_id=saved_pair_id,
                    specificity_run_id=spec_run_id,
                    evidence_run_ids=[archived_ev["id"]],
                )
                frozen_rep = reports.create_sync_report(store, effective_pid, rep_in)

        all_qc_anomalies = sorted(set(plate_anomalies + melt_anomalies + sc_anomalies + quant_warns))
        has_blocking_qc = bool(plate_anomalies or melt_anomalies)
        qc_status: Literal["pass", "warn", "incomplete", "fail"] = (
            "fail"
            if (has_blocking_qc or quant_gate_failed)
            else ("incomplete" if quantification_status in {"blocked", "partial"} else ("warn" if sc_anomalies else "pass"))
        )
        stage_statuses = {
            "intake": "ok",
            "plate_qc": "failed" if plate_anomalies else "ok",
            "quantification": quantification_status,
            "melt_qc": ("failed" if melt_anomalies else "ok") if melt_comparisons else "skipped",
            "standard_curve": ("warn" if sc_anomalies else "ok") if sc_res else "skipped",
            "archiving": "ok" if archived_ev else "skipped",
            "frozen_report": "ok" if frozen_rep else "skipped",
        }
        requested_norm = {
            "reference_assays": requested_refs,
            "calibrator_sample_id": validated_exp.calibrator_sample_id,
            "reference_stability_confirmed": validated_exp.reference_stability_confirmed,
            "assume_equal_doubling": validated_exp.assume_equal_doubling,
            "efficiency_percent": dict(validated_exp.efficiency_percent),
        }
        applied_norm = {
            "reference_assays_used": applied_refs,
            "calibrator_sample_id": validated_exp.calibrator_sample_id,
            "reference_stability_confirmed": validated_exp.reference_stability_confirmed,
            "assume_equal_doubling": validated_exp.assume_equal_doubling,
            "efficiency_percent": dict(validated_exp.efficiency_percent),
        }
        steps.append(step_record(
            "qc_archive_and_report",
            "QC Rollup, Evidence Archive & Frozen Report",
            "failed" if qc_status == "fail" else ("warn" if qc_status in {"warn", "incomplete"} else "ok"),
            f"QC status={qc_status} · quantification={quantification_status} ({len(all_qc_anomalies)} anomaly/notice(s))"
            + (f" · archived evidence={archived_ev['id']}" if archived_ev else "")
            + (f" · frozen report={frozen_rep['report_id']}" if frozen_rep else "")
            + ".",
            warnings=all_qc_anomalies,
            metrics={
                "qc_status": qc_status,
                "quantification_status": quantification_status,
                "quantified_comparisons": quantified_non_cal,
                "total_non_calibrator_comparisons": len(non_cal_comparisons),
                "anomaly_count": len(all_qc_anomalies),
                "archived_evidence_id": archived_ev["id"] if archived_ev else None,
                "frozen_report_id": frozen_rep["report_id"] if frozen_rep else None,
            },
        ))

        qc_payload = {
            "qc_status": qc_status,
            "quantification_status": quantification_status,
            "quantification_blocking_reasons": quant_blocking_reasons,
            "stage_statuses": stage_statuses,
            "requested_normalization": requested_norm,
            "applied_normalization": applied_norm,
            "import_provenance": import_provenance,
            "experiment": exp_res,
            "melt_analysis": melt_res_dict,
            "melt_tm_comparisons": melt_comparisons,
            "standard_curve": sc_res,
            "qc_anomalies": all_qc_anomalies,
            "archived_evidence_run": archived_ev,
            "frozen_report": frozen_rep,
            "validation": "not_assessed",
        }

    primers_csv = primers_to_csv(order_primers) if order_primers else ""
    overall_status: Literal["ok", "warn", "degraded", "failed"] = (
        "failed"
        if any(s["status"] == "failed" for s in steps)
        else ("degraded" if any(s["status"] == "degraded" for s in steps) else ("warn" if any(s["status"] == "warn" for s in steps) else "ok"))
    )
    qc_note = f" · qc={qc_payload['qc_status']}" if qc_payload else ""
    tm_note = f" · theo_Tm={theo_tm_c:.2f}°C" if theo_tm_c is not None else ""
    result: dict[str, Any] = {
        "schema": PIPELINE_SCHEMA,
        "pipeline": "qpcr-assay-to-qc",
        "stage": body.stage,
        "overall_status": overall_status,
        "validation": "untested",
        "summary_text": f"qPCR pipeline (stage={body.stage}, overall={overall_status}{tm_note}{qc_note}).",
        "overview": {
            "stage": body.stage,
            "overall_status": overall_status,
            "theoretical_amplicon_tm_c": theo_tm_c,
            "saved_pair_id": saved_pair_id,
            "qc_status": qc_payload["qc_status"] if qc_payload else None,
            "quantification_status": qc_payload["quantification_status"] if qc_payload else None,
            "stage_statuses": qc_payload["stage_statuses"] if qc_payload else None,
            "qc_anomaly_count": len(qc_payload["qc_anomalies"]) if qc_payload else 0,
            "archived_evidence_id": (
                qc_payload["archived_evidence_run"]["id"]
                if qc_payload and qc_payload.get("archived_evidence_run")
                else None
            ),
            "frozen_report_id": (
                qc_payload["frozen_report"]["report_id"]
                if qc_payload and qc_payload.get("frozen_report")
                else None
            ),
        },
        "steps": steps,
        "design": design_payload,
        "qc": qc_payload,
        "order_primers": order_primers,
        "primers_csv": primers_csv,
        "warnings": sorted(set(warnings)),
    }
    result["report_html"] = render_pipeline_html(result)
    return result
