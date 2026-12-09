"""Interactive sequence feature CRUD (immutable revisions) and offline plasmid auto-annotation."""
from __future__ import annotations

import json
from collections.abc import Sequence
from functools import lru_cache
from importlib import resources
from typing import Literal

from fastapi import APIRouter, Query, Request
from pydantic import Field

from . import sequence_models as m
from .bio import StrictModel, reverse_complement
from .sequences import (
    add_revision,
    check_version,
    ensure_active_project,
    get_revision,
    invalid,
    normalized,
    validate_features,
)
from .storage import ApiError, sha256, store_for

router = APIRouter(tags=["Sequence features and auto-annotation"])


@lru_cache(maxsize=1)
def load_plasmid_feature_library() -> dict:
    raw = resources.files("openmollab").joinpath("data/plasmid_features.json").read_text("utf-8")
    return json.loads(raw)


class FeatureAddInput(StrictModel):
    expected_revision: m.Revision
    feature: m.Feature


class FeatureUpdateInput(StrictModel):
    expected_revision: m.Revision
    feature: m.Feature


class AutoAnnotateInput(StrictModel):
    expected_revision: m.Revision | None = None
    apply: bool = False
    min_identity: float = Field(default=0.92, ge=0.80, le=1.0)
    min_coverage: float = Field(default=0.85, ge=0.50, le=1.0)
    categories: list[Literal["origin", "resistance", "promoter", "terminator", "regulatory", "tag", "reporter"]] | None = None
    merge_mode: Literal["skip_overlapping", "append"] = "skip_overlapping"


class DirectAutoAnnotateInput(StrictModel):
    project_id: str | None = None
    sequence_id: str | None = None
    revision: m.Revision | None = None
    sequence: str | None = Field(default=None, min_length=10, max_length=500_000)
    topology: m.Topology | None = None
    name: m.Name | None = None
    min_identity: float = Field(default=0.92, ge=0.80, le=1.0)
    min_coverage: float = Field(default=0.85, ge=0.50, le=1.0)
    categories: list[Literal["origin", "resistance", "promoter", "terminator", "regulatory", "tag", "reporter"]] | None = None


def _iupac_match(a: str, b: str) -> bool:
    if a == b:
        return True
    iupac = {
        "A": "A", "C": "C", "G": "G", "T": "T",
        "R": "AG", "Y": "CT", "S": "GC", "W": "AT", "K": "GT", "M": "AC",
        "B": "CGT", "D": "AGT", "H": "ACT", "V": "ACG", "N": "ACGT",
    }
    return bool(set(iupac.get(a, a)) & set(iupac.get(b, b)))


def _scan_feature_on_strand(
    haystack: str,
    seq_len: int,
    circular: bool,
    query: str,
    strand: Literal[1, -1],
    min_identity: float,
    min_coverage: float,
) -> list[tuple[int, int, float, float, bool]]:
    """Return matches as (start, end, identity, coverage, wraps_origin) in forward-strand coordinates."""
    qlen = len(query)
    if qlen == 0 or qlen > seq_len:
        return []
    hits: list[tuple[int, int, float, float, bool]] = []
    search_limit = seq_len if circular else (seq_len - qlen + 1)

    # 1. Exact full-length scan (handles short motifs, promoters, tags with zero false positives).
    pos = haystack.find(query)
    seen_starts: set[int] = set()
    while 0 <= pos < search_limit:
        seen_starts.add(pos)
        raw_end = pos + qlen
        wraps = circular and raw_end > seq_len
        end_coord = (raw_end % seq_len) if wraps else raw_end
        hits.append((pos, end_coord, 1.0, 1.0, wraps))
        pos = haystack.find(query, pos + 1)

    # 2. Seed-anchored high-identity ungapped matching for longer plasmid elements (>= 45 bp)
    #    so point mutations or minor sub-variants of Ori / AmpR / KanR / GFP / CMV are detected.
    if qlen >= 45 and min_identity < 1.0:
        seed_len = 15
        n_anchors = min(8, max(3, qlen // 60))
        step = max(1, (qlen - seed_len) // max(1, n_anchors - 1))
        anchor_offsets = sorted({min(qlen - seed_len, i * step) for i in range(n_anchors)})
        cand_starts: set[int] = set()
        for off in anchor_offsets:
            seed = query[off:off + seed_len]
            if any(ch not in "ACGT" for ch in seed):
                continue
            s_pos = haystack.find(seed)
            while s_pos != -1:
                est_start = s_pos - off
                if 0 <= est_start < search_limit and est_start not in seen_starts:
                    cand_starts.add(est_start)
                s_pos = haystack.find(seed, s_pos + 1)

        min_cov_bp = int(qlen * min_coverage)
        for st in sorted(cand_starts):
            # Avoid duplicate nearby candidate shifts within 10 bp of an already recorded hit.
            if any(abs(st - prev_s) <= 10 for prev_s in seen_starts):
                continue
            if st + qlen > len(haystack):
                continue
            window = haystack[st:st + qlen]
            matches = sum(1 for a, b in zip(window, query) if _iupac_match(a, b))
            ident = matches / qlen
            if ident >= min_identity and qlen >= min_cov_bp:
                seen_starts.add(st)
                raw_end = st + qlen
                wraps = circular and raw_end > seq_len
                end_coord = (raw_end % seq_len) if wraps else raw_end
                hits.append((st, end_coord, round(ident, 4), 1.0, wraps))

    # Convert reverse-strand coordinates back to forward-strand 0-based half-open intervals.
    if strand == -1:
        mapped: list[tuple[int, int, float, float, bool]] = []
        for s_rev, e_rev, ident, cov, wraps in hits:
            if wraps:
                # Reverse-strand interval [s_rev..seq_len) + [0..e_rev) maps to forward [seq_len-e_rev..seq_len) + [0..seq_len-s_rev)
                f_start = (seq_len - e_rev) % seq_len
                f_end = (seq_len - s_rev) % seq_len
                mapped.append((f_start, f_end, ident, cov, f_start >= f_end))
            else:
                f_start = seq_len - e_rev
                f_end = seq_len - s_rev
                mapped.append((f_start, f_end, ident, cov, False))
        return mapped
    return hits


def _to_feature_model(entry: dict, start: int, end: int, strand: Literal[1, -1], wraps: bool, seq_len: int, identity: float) -> dict:
    if wraps:
        segs = [
            m.Part(start=start, end=seq_len, strand=strand),
            m.Part(start=0, end=end, strand=strand),
        ]
        operator: Literal["join", "order"] | None = "join"
    else:
        segs = [m.Part(start=start, end=end, strand=strand)]
        operator = None
    note = f"Auto-annotated ({entry['id']}, {identity * 100:.1f}% identity). {entry.get('note', '')}".strip()
    feat = m.Feature(
        type=entry["type"],
        segments=segs,
        operator=operator,
        qualifiers={
            "label": [entry["name"]],
            "note": [note],
        },
    )
    return feat.model_dump(exclude_none=True)


def auto_annotate_sequence(
    sequence: str,
    *,
    topology: str = "linear",
    min_identity: float = 0.92,
    min_coverage: float = 0.85,
    categories: Sequence[str] | None = None,
) -> dict:
    """Match an offline curated plasmid feature library against both strands of a linear or circular DNA sequence."""
    seq = normalized(sequence)
    n = len(seq)
    circular = topology == "circular"
    lib = load_plasmid_feature_library()
    allowed_cats = set(categories) if categories else None
    max_feat_len = max((len(item["sequence"]) for item in lib["features"]), default=0)
    pad = min(n, max_feat_len) if circular else 0
    fwd_hay = seq + seq[:pad] if circular else seq
    rc_seq = reverse_complement(seq)
    rev_hay = rc_seq + rc_seq[:pad] if circular else rc_seq

    raw_matches: list[dict] = []
    strand_haystacks: tuple[tuple[Literal[1, -1], str], ...] = ((1, fwd_hay), (-1, rev_hay))
    for entry in lib["features"]:
        if allowed_cats is not None and entry["category"] not in allowed_cats:
            continue
        qseq = entry["sequence"].upper()
        for strand, hay in strand_haystacks:
            for st, en, ident, cov, wraps in _scan_feature_on_strand(
                hay, n, circular, qseq, strand, min_identity, min_coverage
            ):
                length_bp = (n - st + en) if wraps else (en - st)
                raw_matches.append({
                    "library_id": entry["id"],
                    "name": entry["name"],
                    "type": entry["type"],
                    "category": entry["category"],
                    "start": st,
                    "end": en,
                    "length_bp": length_bp,
                    "strand": strand,
                    "wraps_origin": wraps,
                    "identity": ident,
                    "coverage": cov,
                    "feature": _to_feature_model(entry, st, en, strand, wraps, n, ident),
                })

    # Deduplicate overlapping hits of the same category/region by keeping highest identity then longest feature.
    raw_matches.sort(key=lambda h: (-h["identity"], -h["length_bp"], h["start"], -h["strand"]))
    kept: list[dict] = []
    for cand in raw_matches:
        duplicate = False
        for prev in kept:
            if prev["category"] == cand["category"] and prev["strand"] == cand["strand"] and prev["wraps_origin"] == cand["wraps_origin"]:
                if not cand["wraps_origin"]:
                    ov = min(prev["end"], cand["end"]) - max(prev["start"], cand["start"])
                    if ov > 0 and ov >= 0.7 * min(prev["length_bp"], cand["length_bp"]):
                        duplicate = True
                        break
                elif abs(prev["start"] - cand["start"]) <= 12 and abs(prev["end"] - cand["end"]) <= 12:
                    duplicate = True
                    break
        if not duplicate:
            kept.append(cand)

    kept.sort(key=lambda h: (h["start"], -h["length_bp"], h["name"]))
    return {
        "method": "offline_plasmid_auto_annotate_v1",
        "library_name": lib["library_name"],
        "library_feature_count": len(lib["features"]),
        "topology": topology,
        "sequence_length_bp": n,
        "sequence_sha256": sha256(seq),
        "match_count": len(kept),
        "matches": kept,
        "validation": "untested",
    }


def _feature_bounds(feature: dict) -> tuple[int, int, int] | None:
    segs = feature.get("segments") or []
    if not segs or any(seg.get("ref") for seg in segs):
        return None
    s = min(int(seg["start"]) for seg in segs)
    e = max(int(seg["end"]) for seg in segs)
    st = -1 if segs[0].get("strand") == -1 else 1
    return s, e, st


def _overlaps_existing(existing: list[dict], candidate: dict) -> bool:
    cb = _feature_bounds(candidate)
    if cb is None:
        return False
    cs, ce, cst = cb
    c_type = candidate.get("type")
    c_len = max(1, ce - cs)
    for feat in existing:
        if feat.get("type") != c_type:
            continue
        eb = _feature_bounds(feat)
        if eb is None:
            continue
        es, ee, est = eb
        if est != cst:
            continue
        ov = min(ee, ce) - max(es, cs)
        if ov > 0 and ov >= 0.8 * min(c_len, max(1, ee - es)):
            return True
    return False


def add_feature_to_sequence(store, sequence_id: str, body: FeatureAddInput) -> dict:
    with store.tx(write=True) as db:
        rec = get_revision(db, sequence_id)
        ensure_active_project(db, rec["project_id"])
        check_version(body.expected_revision, rec["revision"])
        if rec["source"].get("molecule_type") == "mRNA":
            raise invalid("Imported mRNA annotations are read-only.")
        if body.feature.original_index is not None:
            raise invalid("New features cannot declare an opaque original_index.")
        new_feat = body.feature.model_dump(exclude_none=True)
        updated = [*rec["features"], new_feat]
        validate_features(updated, rec["length"])
        rec["features"] = updated
        add_revision(db, sequence_id, rec["revision"] + 1, rec)
        return get_revision(db, sequence_id)


def update_feature_on_sequence(store, sequence_id: str, feature_index: int, body: FeatureUpdateInput) -> dict:
    with store.tx(write=True) as db:
        rec = get_revision(db, sequence_id)
        ensure_active_project(db, rec["project_id"])
        check_version(body.expected_revision, rec["revision"])
        if rec["source"].get("molecule_type") == "mRNA":
            raise invalid("Imported mRNA annotations are read-only.")
        if not 0 <= feature_index < len(rec["features"]):
            raise ApiError(404, "FEATURE_NOT_FOUND", f"Feature index {feature_index} does not exist.")
        if body.feature.original_index is not None:
            raise invalid("Edited features cannot reassign an opaque original_index.")
        updated = list(rec["features"])
        updated[feature_index] = body.feature.model_dump(exclude_none=True)
        validate_features(updated, rec["length"])
        rec["features"] = updated
        add_revision(db, sequence_id, rec["revision"] + 1, rec)
        return get_revision(db, sequence_id)


def delete_feature_from_sequence(store, sequence_id: str, feature_index: int, expected_revision: int) -> dict:
    with store.tx(write=True) as db:
        rec = get_revision(db, sequence_id)
        ensure_active_project(db, rec["project_id"])
        check_version(expected_revision, rec["revision"])
        if rec["source"].get("molecule_type") == "mRNA":
            raise invalid("Imported mRNA annotations are read-only.")
        if not 0 <= feature_index < len(rec["features"]):
            raise ApiError(404, "FEATURE_NOT_FOUND", f"Feature index {feature_index} does not exist.")
        updated = [f for idx, f in enumerate(rec["features"]) if idx != feature_index]
        rec["features"] = updated
        add_revision(db, sequence_id, rec["revision"] + 1, rec)
        return get_revision(db, sequence_id)


def auto_annotate_project_sequence(
    store, sequence_id: str, body: AutoAnnotateInput, *, revision: int | None = None, project_id: str | None = None,
) -> dict:
    with store.tx() as db:
        rec = get_revision(db, sequence_id, revision, project_id)
        if body.apply:
            ensure_active_project(db, rec["project_id"])
            if body.expected_revision is None:
                raise invalid("expected_revision is required when apply=true.")
            check_version(body.expected_revision, rec["revision"])
    scan = auto_annotate_sequence(
        rec["sequence"],
        topology=rec["topology"],
        min_identity=body.min_identity,
        min_coverage=body.min_coverage,
        categories=body.categories,
    )
    if not body.apply:
        return {**scan, "sequence_id": sequence_id, "revision": rec["revision"], "applied": False}

    with store.tx(write=True) as db:
        current = get_revision(db, sequence_id, project_id=project_id)
        ensure_active_project(db, current["project_id"])
        # Never apply observations from an older revision to the current one.
        check_version(rec["revision"], current["revision"])
        if current["source"].get("molecule_type") == "mRNA":
            raise invalid("Imported mRNA annotations are read-only.")
        merged = list(current["features"])
        added = 0
        for hit in scan["matches"]:
            cand = hit["feature"]
            if body.merge_mode == "skip_overlapping" and _overlaps_existing(merged, cand):
                continue
            merged.append(cand)
            added += 1
        validate_features(merged, current["length"])
        if added > 0:
            current["features"] = merged
            add_revision(db, sequence_id, current["revision"] + 1, current)
        latest = get_revision(db, sequence_id)
    return {
        **scan,
        "sequence_id": sequence_id,
        "applied": True,
        "added_feature_count": added,
        "revision": latest["revision"],
        "record": latest,
    }


@router.get("/tools/plasmid-features")
def list_plasmid_feature_library() -> dict:
    lib = load_plasmid_feature_library()
    items = [
        {
            "id": item["id"],
            "name": item["name"],
            "type": item["type"],
            "category": item["category"],
            "length_bp": len(item["sequence"]),
            "note": item.get("note", ""),
        }
        for item in lib["features"]
    ]
    return {
        "library_name": lib["library_name"],
        "description": lib["description"],
        "feature_count": len(items),
        "categories": sorted({i["category"] for i in items}),
        "items": items,
    }


@router.post("/tools/auto-annotate")
def tool_auto_annotate(body: DirectAutoAnnotateInput, request: Request) -> dict:
    if body.sequence is not None:
        seq = body.sequence
        topology = body.topology or "linear"
        name = body.name or "sequence"
    elif body.sequence_id:
        with store_for(request).tx() as db:
            rec = get_revision(db, body.sequence_id, body.revision, body.project_id)
        seq = rec["sequence"]
        topology = body.topology or rec["topology"]
        name = rec["name"]
    else:
        raise invalid("Provide either sequence or sequence_id.")
    return {
        "name": name,
        **auto_annotate_sequence(
            seq,
            topology=topology,
            min_identity=body.min_identity,
            min_coverage=body.min_coverage,
            categories=body.categories,
        ),
    }


@router.post("/sequences/{sequence_id}/features", response_model=m.SequenceRecord, status_code=201)
def create_sequence_feature(sequence_id: str, body: FeatureAddInput, request: Request):
    return add_feature_to_sequence(store_for(request), sequence_id, body)


@router.patch("/sequences/{sequence_id}/features/{feature_index}", response_model=m.SequenceRecord)
def edit_sequence_feature(sequence_id: str, feature_index: int, body: FeatureUpdateInput, request: Request):
    return update_feature_on_sequence(store_for(request), sequence_id, feature_index, body)


@router.delete("/sequences/{sequence_id}/features/{feature_index}", response_model=m.SequenceRecord)
def remove_sequence_feature(
    sequence_id: str,
    feature_index: int,
    request: Request,
    expected_revision: int = Query(..., ge=1),
):
    return delete_feature_from_sequence(store_for(request), sequence_id, feature_index, expected_revision)


@router.post("/sequences/{sequence_id}/features/auto-annotate")
def auto_annotate_saved_sequence(sequence_id: str, body: AutoAnnotateInput, request: Request) -> dict:
    return auto_annotate_project_sequence(store_for(request), sequence_id, body)
