"""Curated offline universal sequencing primer library & classic plasmid vector presets."""
from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field

from . import constructs, engines, thermo
from .bio import StrictModel, oligo_biophysics, reverse_complement
from .sequences import normalized
from .storage import ApiError, sha256, store_for

router = APIRouter(tags=["Universal primers and vector presets"])


@lru_cache(maxsize=1)
def load_universal_primers() -> dict[str, Any]:
    raw = resources.files("openmollab").joinpath("data/universal_primers.json").read_text("utf-8")
    return json.loads(raw)


@lru_cache(maxsize=1)
def load_preset_vectors() -> dict[str, Any]:
    raw = resources.files("openmollab").joinpath("data/preset_vectors.json").read_text("utf-8")
    return json.loads(raw)


class UniversalPrimerMatchInput(constructs.SequenceSource):
    max_mismatches: int = Field(default=1, ge=0, le=3)
    three_prime_exact_bp: int = Field(default=6, ge=0, le=12)
    read_length_bp: int = Field(default=750, ge=150, le=1500)
    read_start_offset_bp: int = Field(default=35, ge=0, le=150)
    unique_only: bool = False
    categories: list[Literal["bacterial", "mammalian", "viral_crispr", "tag_reporter"]] | None = None
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)


class ImportVectorInput(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)


def _scan_primer_bindings(
    seq: str,
    primer_seq: str,
    *,
    circular: bool,
    max_mismatches: int,
    three_prime_exact_bp: int,
) -> list[dict[str, Any]]:
    """Find all binding sites (strand +1/-1, circular-aware) satisfying mismatch & 3' exact constraints."""
    n = len(seq)
    k = len(primer_seq)
    if k == 0 or n < k:
        return []
    rc_primer = reverse_complement(primer_seq)
    hay = (seq + seq[:k - 1]) if circular else seq
    limit = n if circular else (n - k + 1)
    exact_3p = min(three_prime_exact_bp, k)

    hits: list[dict[str, Any]] = []
    for strand, word in ((1, primer_seq), (-1, rc_primer)):
        for pos, mm in engines.find_mismatched_positions(hay, word, limit, max_mismatches):
            target_win = hay[pos:pos + k]
            if exact_3p > 0:
                if strand == 1:
                    if target_win[-exact_3p:] != word[-exact_3p:]:
                        continue
                else:
                    if target_win[:exact_3p] != word[:exact_3p]:
                        continue
            end_raw = pos + k
            wraps = circular and end_raw > n
            end_pos = (end_raw % n) if wraps else end_raw
            hits.append({
                "start": pos,
                "end": end_pos,
                "strand": strand,
                "wraps_origin": wraps,
                "mismatches": mm,
                "matched_template": target_win,
            })
    hits.sort(key=lambda h: (h["mismatches"], h["start"], -h["strand"]))
    return hits


def _predicted_read_coverage(
    start: int,
    end: int,
    strand: int,
    seq_len: int,
    *,
    circular: bool,
    read_length_bp: int,
    read_start_offset_bp: int,
) -> dict[str, Any]:
    """Compute effective Sanger sequencing read interval downstream of the primer's 3' end."""
    if strand == 1:
        if circular:
            cov_start = (end + read_start_offset_bp) % seq_len
            eff_len = min(read_length_bp, seq_len)
            cov_end = (cov_start + eff_len) % seq_len
            wraps = (cov_start + eff_len) > seq_len
        else:
            cov_start = min(seq_len, end + read_start_offset_bp)
            cov_end = min(seq_len, cov_start + read_length_bp)
            eff_len = max(0, cov_end - cov_start)
            wraps = False
    else:
        if circular:
            cov_end = (start - read_start_offset_bp) % seq_len
            eff_len = min(read_length_bp, seq_len)
            cov_start = (cov_end - eff_len) % seq_len
            wraps = cov_start > cov_end
        else:
            cov_end = max(0, start - read_start_offset_bp)
            cov_start = max(0, cov_end - read_length_bp)
            eff_len = max(0, cov_end - cov_start)
            wraps = False
    return {
        "coverage_start": cov_start,
        "coverage_end": cov_end,
        "effective_read_length_bp": eff_len,
        "wraps_origin": wraps,
    }


def _mark_coverage(mask: bytearray, cov: dict[str, Any], seq_len: int) -> None:
    eff = int(cov["effective_read_length_bp"])
    if eff <= 0 or seq_len <= 0:
        return
    if eff >= seq_len:
        for i in range(seq_len):
            mask[i] = 1
        return
    s = int(cov["coverage_start"])
    e = int(cov["coverage_end"])
    if cov["wraps_origin"] or s > e:
        for i in range(s, seq_len):
            mask[i] = 1
        for i in range(e):
            mask[i] = 1
    else:
        for i in range(s, e):
            mask[i] = 1


def match_universal_primers(body: UniversalPrimerMatchInput, store=None) -> dict[str, Any]:
    """Match the built-in universal sequencing primer library against any DNA/plasmid sequence."""
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    n = len(seq)
    topology = str(rec.get("topology") or "linear")
    circular = topology == "circular"
    lib = load_universal_primers()
    allowed_cats = set(body.categories) if body.categories else None

    matches: list[dict[str, Any]] = []
    fwd_cov = bytearray(n)
    rev_cov = bytearray(n)

    for entry in lib["primers"]:
        if allowed_cats is not None and entry["category"] not in allowed_cats:
            continue
        pseq = str(entry["sequence"]).upper()
        sites = _scan_primer_bindings(
            seq,
            pseq,
            circular=circular,
            max_mismatches=body.max_mismatches,
            three_prime_exact_bp=body.three_prime_exact_bp,
        )
        if not sites:
            continue
        hit_count = len(sites)
        is_unique = hit_count == 1
        if body.unique_only and not is_unique:
            continue
        primary = sites[0]
        cov = _predicted_read_coverage(
            int(primary["start"]),
            int(primary["end"]),
            int(primary["strand"]),
            n,
            circular=circular,
            read_length_bp=body.read_length_bp,
            read_start_offset_bp=body.read_start_offset_bp,
        )
        usable = is_unique and int(cov["effective_read_length_bp"]) >= 50
        tm_info = thermo.calc_polymerase_tm(pseq, body.conditions)
        bio = oligo_biophysics(pseq)

        if usable:
            _mark_coverage(fwd_cov if int(primary["strand"]) == 1 else rev_cov, cov, n)

        matches.append({
            "id": entry["id"],
            "name": entry["name"],
            "sequence": pseq,
            "length_bp": len(pseq),
            "category": entry["category"],
            "typical_vectors": entry.get("typical_vectors", []),
            "note": entry.get("note", ""),
            "gc_percent": bio["gc_percent"],
            "tm_c": tm_info["tm_c"],
            "tm_model": tm_info["tm_model"],
            "hit_count": hit_count,
            "unique": is_unique,
            "usable": usable,
            "usability_reason": (
                "unique_binding_site"
                if usable
                else ("multiple_binding_sites" if not is_unique else "insufficient_downstream_template")
            ),
            "start": primary["start"],
            "end": primary["end"],
            "strand": primary["strand"],
            "mismatches": primary["mismatches"],
            "wraps_origin": primary["wraps_origin"],
            **cov,
            "all_sites": sites[:10],
        })

    matches.sort(key=lambda m: (0 if m["usable"] else 1, 0 if m["unique"] else 1, m["mismatches"], m["start"], m["name"]))
    cov_1x = sum(1 for i in range(n) if fwd_cov[i] or rev_cov[i])
    cov_bi = sum(1 for i in range(n) if fwd_cov[i] and rev_cov[i])
    usable_count = sum(1 for m in matches if m["usable"])
    non_unique_count = sum(1 for m in matches if not m["unique"])

    return {
        "method": "universal_sequencing_primer_match_v1",
        "validation": "untested",
        "library_name": lib["library_name"],
        "library_primer_count": len(lib["primers"]),
        "template_name": rec.get("name", "sequence"),
        "template_topology": topology,
        "template_length_bp": n,
        "template_sha256": rec.get("sha256") or sha256(seq),
        "match_count": len(matches),
        "usable_primer_count": usable_count,
        "non_unique_primer_count": non_unique_count,
        "coverage_summary": {
            "read_length_bp": body.read_length_bp,
            "read_start_offset_bp": body.read_start_offset_bp,
            "covered_1x_bp": cov_1x,
            "covered_1x_fraction": round(cov_1x / n, 4) if n > 0 else 0.0,
            "bidirectional_bp": cov_bi,
            "bidirectional_fraction": round(cov_bi / n, 4) if n > 0 else 0.0,
        },
        "matches": matches,
    }


def _vector_provenance(v: dict[str, Any]) -> dict[str, Any]:
    seq = str(v["sequence"])
    return {
        "vector_id": v["id"],
        "name": v["name"],
        "reference_kind": v.get("reference_kind", "synthetic_demo_backbone"),
        "is_canonical_reference": bool(v.get("is_canonical_reference", False)),
        "source_version": v.get("source_version", "openmollab-demo-v1"),
        "canonical_reference": v.get("canonical_reference"),
        "provenance_warning": v.get("provenance_warning", ""),
        "length_bp": len(seq),
        "topology": v["topology"],
        "sha256": sha256(seq),
        "feature_count": len(v.get("features") or []),
    }


def list_preset_vectors_summary() -> dict[str, Any]:
    lib = load_preset_vectors()
    items = [
        {
            "id": v["id"],
            "name": v["name"],
            "reference_kind": v.get("reference_kind", "synthetic_demo_backbone"),
            "is_canonical_reference": bool(v.get("is_canonical_reference", False)),
            "source_version": v.get("source_version", "openmollab-demo-v1"),
            "canonical_reference": v.get("canonical_reference"),
            "provenance_warning": v.get("provenance_warning", ""),
            "category": v["category"],
            "host": v["host"],
            "resistance": v["resistance"],
            "topology": v["topology"],
            "length_bp": len(v["sequence"]),
            "sha256": sha256(v["sequence"]),
            "feature_count": len(v["features"]),
            "features_summary": [
                {
                    "type": f.get("type"),
                    "label": ((f.get("qualifiers") or {}).get("label") or [f.get("type")])[0],
                    "start": (f.get("segments") or [{}])[0].get("start"),
                    "end": (f.get("segments") or [{}])[-1].get("end"),
                }
                for f in v["features"][:24]
            ],
            "universal_primers": v.get("universal_primers", []),
            "description": v["description"],
        }
        for v in lib["vectors"]
    ]
    return {
        "library_name": lib["library_name"],
        "description": lib["description"],
        "vector_count": len(items),
        "items": items,
    }


def get_preset_vector_record(vector_id: str) -> dict[str, Any]:
    lib = load_preset_vectors()
    for v in lib["vectors"]:
        if v["id"] == vector_id:
            return {
                **v,
                "reference_kind": v.get("reference_kind", "synthetic_demo_backbone"),
                "is_canonical_reference": bool(v.get("is_canonical_reference", False)),
                "source_version": v.get("source_version", "openmollab-demo-v1"),
                "length_bp": len(v["sequence"]),
                "sha256": sha256(v["sequence"]),
                "provenance": _vector_provenance(v),
            }
    raise ApiError(404, "PRESET_VECTOR_NOT_FOUND", f"Preset vector '{vector_id}' was not found.")


def import_preset_vector(store, project_id: str, vector_id: str, *, name_override: str | None = None) -> dict[str, Any]:
    """Import a bundled plasmid backbone into an active project with full curated features and explicit provenance."""
    vec = get_preset_vector_record(vector_id)
    warn_text = str(vec.get("provenance_warning") or "").strip()
    desc = vec["description"] if not warn_text else f"{vec['description']} [{warn_text}]"
    saved = constructs.save_construct(
        store,
        project_id,
        name_override or vec["name"],
        vec["sequence"],
        vec["topology"],
        vec["features"],
        description=desc,
        organism=vec.get("host"),
    )
    return {
        "vector_id": vector_id,
        "provenance": vec["provenance"],
        "record": saved,
    }


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------


@router.get("/tools/universal-primers")
def api_list_universal_primers() -> dict[str, Any]:
    lib = load_universal_primers()
    items = []
    for p in lib["primers"]:
        bio = oligo_biophysics(p["sequence"])
        items.append({**p, "length_bp": len(p["sequence"]), "gc_percent": bio["gc_percent"]})
    return {
        "library_name": lib["library_name"],
        "description": lib["description"],
        "primer_count": len(items),
        "categories": sorted({p["category"] for p in items}),
        "items": items,
    }


@router.post("/tools/universal-primers/match")
def api_match_universal_primers(body: UniversalPrimerMatchInput, request: Request) -> dict[str, Any]:
    return match_universal_primers(body, store=store_for(request))


@router.get("/catalog/vectors")
def api_list_preset_vectors() -> dict[str, Any]:
    return list_preset_vectors_summary()


@router.get("/catalog/vectors/{vector_id}")
def api_get_preset_vector(vector_id: str) -> dict[str, Any]:
    return get_preset_vector_record(vector_id)


@router.post("/projects/{project_id}/sequences/from-vector/{vector_id}", status_code=201)
def api_import_preset_vector(
    project_id: str,
    vector_id: str,
    request: Request,
    body: ImportVectorInput | None = None,
) -> dict[str, Any]:
    return import_preset_vector(
        store_for(request),
        project_id,
        vector_id,
        name_override=body.name if body is not None else None,
    )
