"""Construct I/O, part slicing/orientation, GenBank persistence, primer core helpers, and sequence composition."""
from __future__ import annotations

import io
import json
import re
from typing import Annotated, Literal

from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqFeature import CompoundLocation, SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord
from pydantic import Field, StringConstraints, model_validator

from .bio import StrictModel, reverse_complement
from .sequence_models import Feature, ImportInput, Name, Source, Topology
from .sequences import (
    commit_import,
    ensure_active_project,
    ensure_project,
    get_revision,
    normalized,
    parse_records,
)
from .storage import ApiError, canonical, now, sha256, uid
from .thermo import (
    Conditions,
    calc_polymerase_tm,
    conditions_kwargs,
    safe_calc_hairpin,
    safe_calc_homodimer,
)

MAX_TOOL_SEQ = 500_000


class SequenceSource(StrictModel):
    project_id: str | None = None
    sequence_id: str | None = None
    revision: int | None = Field(default=None, ge=1)
    sequence: str | None = Field(default=None, min_length=1, max_length=MAX_TOOL_SEQ)
    format: Literal["raw", "fasta", "genbank"] = "raw"
    topology: Topology | None = None
    name: str | None = None

    @model_validator(mode="after")
    def has_source(self):
        has_ref = bool(self.project_id or self.sequence_id)
        has_raw = self.sequence is not None
        if has_ref == has_raw:
            raise ValueError("Provide either (project_id + sequence_id) or inline sequence")
        if has_ref and not (self.project_id and self.sequence_id):
            raise ValueError("Both project_id and sequence_id are required")
        return self

class AssemblyPart(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    project_id: str | None = None
    sequence_id: str | None = None
    revision: int | None = Field(default=None, ge=1)
    sequence: str | None = Field(default=None, min_length=1, max_length=MAX_TOOL_SEQ)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=1)
    reverse_complement: bool = False
    cds_start: int | None = Field(default=None, ge=0)
    cds_end: int | None = Field(default=None, ge=1)
    cds_strand: Literal[1, -1] = 1
    topology: Topology | None = None

    @model_validator(mode="after")
    def valid_part(self):
        has_ref = bool(self.project_id or self.sequence_id)
        has_raw = self.sequence is not None
        if has_ref == has_raw:
            raise ValueError("Each part needs either (project_id + sequence_id) or inline sequence")
        if has_ref and not (self.project_id and self.sequence_id):
            raise ValueError("Both project_id and sequence_id are required")
        if (self.start is None) != (self.end is None):
            raise ValueError("Provide start and end together, or omit both")
        if self.start is not None and self.end is not None and self.end == self.start:
            raise ValueError("Part start and end cannot be equal")
        if (self.cds_start is None) != (self.cds_end is None):
            raise ValueError("Provide cds_start and cds_end together, or omit both")
        if self.cds_start is not None and self.cds_end is not None and self.cds_end <= self.cds_start:
            raise ValueError("Part cds_end must exceed cds_start")
        return self

class ComposeSegment(StrictModel):
    label: str = Field(min_length=1, max_length=120)
    feature_type: Annotated[str, StringConstraints(min_length=1, max_length=15, pattern=r"^[A-Za-z0-9_'-]+$")] = "misc_feature"
    project_id: str | None = None
    sequence_id: str | None = None
    revision: int | None = Field(default=None, ge=1)
    sequence: str | None = Field(default=None, min_length=1, max_length=MAX_TOOL_SEQ)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=1)
    reverse_complement: bool = False
    topology: Topology | None = None

    @model_validator(mode="after")
    def check_seg(self):
        has_ref = bool(self.project_id or self.sequence_id)
        has_raw = self.sequence is not None
        if has_ref == has_raw:
            raise ValueError("Each segment needs either (project_id + sequence_id) or inline sequence")
        if has_ref and not (self.project_id and self.sequence_id):
            raise ValueError("Both project_id and sequence_id are required")
        if (self.start is None) != (self.end is None):
            raise ValueError("Provide start and end together, or omit both")
        if self.start is not None and self.end is not None and self.end == self.start:
            raise ValueError("Segment start and end cannot be equal")
        return self

class ComposeInput(StrictModel):
    name: Name
    topology: Topology = "linear"
    segments: list[ComposeSegment] = Field(min_length=1, max_length=64)
    extra_features: list[Feature] = Field(default_factory=list, max_length=500)
    description: str = Field(default="", max_length=1000)
    organism: str | None = Field(default=None, max_length=200)
    save_to_project_id: str | None = None

def resolve_record(store, source: SequenceSource) -> dict:
    if source.project_id and source.sequence_id:
        if store is None:
            raise ApiError(422, "WORKSPACE_REQUIRED", "Project sequence lookup requires a local workspace")
        with store.tx() as db:
            rec = get_revision(db, source.sequence_id, source.revision, source.project_id)
        if source.topology:
            rec = {**rec, "topology": source.topology}
        return rec
    assert source.sequence is not None
    body = ImportInput(
        format=source.format,
        text=source.sequence,
        name=source.name,
        topology=source.topology,
    )
    records = parse_records(body)
    if len(records) != 1:
        raise ApiError(422, "SINGLE_SEQUENCE_REQUIRED", "Supply exactly one sequence record for this tool")
    return records[0]

def resolve_part(store, part: AssemblyPart | ComposeSegment) -> tuple[str, list[dict]]:
    if part.project_id and part.sequence_id:
        if store is None:
            raise ApiError(422, "WORKSPACE_REQUIRED", "Project sequence lookup requires a local workspace")
        with store.tx() as db:
            rec = get_revision(db, part.sequence_id, part.revision, part.project_id)
        seq = rec["sequence"]
        features = rec.get("features", [])
        topology = part.topology or rec.get("topology", "linear")
    else:
        assert part.sequence is not None
        seq = normalized(part.sequence)
        features = []
        topology = part.topology or "linear"
    if part.start is not None and part.end is not None:
        orig_n = len(seq)
        sub_start, sub_end = part.start, part.end
        if sub_start < sub_end:
            if sub_end > orig_n:
                raise ApiError(422, "INVALID_INTERVAL", f"Slice [{sub_start}, {sub_end}) exceeds length {orig_n}")
            seq = seq[sub_start:sub_end]
            clipped = []
            for f in features:
                segs = f.get("segments") or []
                if len(segs) == 1 and not segs[0].get("ref"):
                    s, e = segs[0]["start"], segs[0]["end"]
                    if s >= sub_start and e <= sub_end:
                        clipped.append({
                            **f,
                            "segments": [{**segs[0], "start": s - sub_start, "end": e - sub_start}],
                        })
            features = clipped
        else:
            # Cross-origin slice on a circular plasmid (e.g. linearize vector across MCS: [133..end] + [0..96]).
            if topology != "circular":
                raise ApiError(422, "INVALID_INTERVAL", f"Cross-origin slice [{sub_start}, {sub_end}) requires circular topology")
            if sub_start >= orig_n or sub_end > orig_n:
                raise ApiError(422, "INVALID_INTERVAL", f"Cross-origin slice [{sub_start}, {sub_end}) exceeds length {orig_n}")
            tail_len = orig_n - sub_start
            seq = seq[sub_start:] + seq[:sub_end]
            clipped = []
            for f in features:
                segs = f.get("segments") or []
                if len(segs) == 1 and not segs[0].get("ref"):
                    s, e = segs[0]["start"], segs[0]["end"]
                    if s >= sub_start and e <= orig_n:
                        clipped.append({
                            **f,
                            "segments": [{**segs[0], "start": s - sub_start, "end": e - sub_start}],
                        })
                    elif s >= 0 and e <= sub_end:
                        clipped.append({
                            **f,
                            "segments": [{**segs[0], "start": tail_len + s, "end": tail_len + e}],
                        })
            features = clipped
    if part.reverse_complement:
        n = len(seq)
        seq = reverse_complement(seq)
        flipped = []
        for f in features:
            segs = f.get("segments") or []
            if len(segs) == 1 and not segs[0].get("ref"):
                s, e = segs[0]["start"], segs[0]["end"]
                st = segs[0].get("strand")
                flipped.append({
                    **f,
                    "segments": [{**segs[0], "start": n - e, "end": n - s, "strand": -st if st in (-1, 1) else st}],
                })
        features = flipped
    return seq, features

def record_construct_lineage(
    store,
    project_id: str,
    sequence_id: str,
    *,
    sequence_revision: int = 1,
    operation: str,
    method: str,
    parents: list[dict],
    primers: list[dict] | None = None,
    parameters: dict | None = None,
) -> str:
    """Persist immutable cloning/assembly provenance for a derived construct sequence."""
    lin_id = uid()
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        db.execute(
            """INSERT INTO construct_lineage
               (id, project_id, sequence_id, sequence_revision, operation, method,
                parents_json, primers_json, parameters_json, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                lin_id,
                project_id,
                sequence_id,
                sequence_revision,
                operation,
                method,
                canonical(parents),
                canonical(primers or []),
                canonical(parameters or {}),
                now(),
            ),
        )
    return lin_id


def _deserialize_lineage_row(row) -> dict:
    item = dict(row)
    item["parents"] = json.loads(item.pop("parents_json"))
    item["primers"] = json.loads(item.pop("primers_json"))
    item["parameters"] = json.loads(item.pop("parameters_json"))
    return item


def get_sequence_lineage(store, sequence_id: str, *, max_depth: int = 8) -> dict:
    """Return full upstream ancestor provenance tree and direct downstream descendants for a sequence."""
    with store.tx() as db:
        rec = get_revision(db, sequence_id)
        project_id = rec["project_id"]
        all_rows = [
            _deserialize_lineage_row(r)
            for r in db.execute(
                "SELECT * FROM construct_lineage WHERE project_id=? ORDER BY created_at, id",
                (project_id,),
            ).fetchall()
        ]
        seq_meta: dict[str, dict] = {}
        for row in db.execute(
            """SELECT s.id, s.current_revision AS revision, r.name, r.length, r.topology, r.sha256
               FROM sequences s JOIN sequence_revisions r
                 ON r.sequence_id=s.id AND r.revision=s.current_revision
               WHERE s.project_id=?""",
            (project_id,),
        ).fetchall():
            seq_meta[row["id"]] = dict(row)

    by_seq: dict[str, list[dict]] = {}
    for entry in all_rows:
        by_seq.setdefault(entry["sequence_id"], []).append(entry)

    direct_records = by_seq.get(sequence_id, [])
    nodes: dict[str, dict] = {
        sequence_id: {
            "sequence_id": sequence_id,
            "name": rec["name"],
            "length": rec["length"],
            "topology": rec["topology"],
            "sha256": rec["sha256"],
            "depth": 0,
            "relation": "self",
        }
    }
    edges: list[dict] = []
    ancestors: list[dict] = []

    queue: list[tuple[str, int]] = [(sequence_id, 0)]
    visited = {sequence_id}
    while queue:
        cur_sid, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        for entry in by_seq.get(cur_sid, []):
            for p_idx, parent in enumerate(entry["parents"]):
                p_sid = parent.get("sequence_id")
                node_key = p_sid or f"inline:{entry['id']}:{p_idx}"
                edges.append({
                    "from_id": node_key,
                    "to_id": cur_sid,
                    "operation": entry["operation"],
                    "method": entry["method"],
                    "role": parent.get("role", "part"),
                    "lineage_id": entry["id"],
                })
                if node_key not in nodes:
                    meta = seq_meta.get(p_sid) if p_sid else None
                    node_obj = {
                        "sequence_id": p_sid,
                        "node_id": node_key,
                        "name": parent.get("name") or (meta["name"] if meta else "inline_dna"),
                        "length": parent.get("length_bp") or (meta["length"] if meta else None),
                        "topology": meta["topology"] if meta else None,
                        "sha256": parent.get("sha256") or (meta["sha256"] if meta else None),
                        "depth": depth + 1,
                        "relation": "ancestor",
                    }
                    nodes[node_key] = node_obj
                    ancestors.append(node_obj)
                if p_sid and p_sid not in visited:
                    visited.add(p_sid)
                    queue.append((p_sid, depth + 1))

    descendants: list[dict] = []
    for entry in all_rows:
        if any(p.get("sequence_id") == sequence_id for p in entry["parents"]):
            child_sid = entry["sequence_id"]
            c_meta = seq_meta.get(child_sid, {})
            desc = {
                "sequence_id": child_sid,
                "name": c_meta.get("name", child_sid),
                "operation": entry["operation"],
                "method": entry["method"],
                "lineage_id": entry["id"],
                "created_at": entry["created_at"],
            }
            descendants.append(desc)
            if child_sid not in nodes:
                nodes[child_sid] = {
                    "sequence_id": child_sid,
                    "name": c_meta.get("name", child_sid),
                    "length": c_meta.get("length"),
                    "topology": c_meta.get("topology"),
                    "sha256": c_meta.get("sha256"),
                    "depth": -1,
                    "relation": "descendant",
                }
            edges.append({
                "from_id": sequence_id,
                "to_id": child_sid,
                "operation": entry["operation"],
                "method": entry["method"],
                "role": "derived_construct",
                "lineage_id": entry["id"],
            })

    return {
        "sequence_id": sequence_id,
        "project_id": project_id,
        "name": rec["name"],
        "revision": rec["revision"],
        "sha256": rec["sha256"],
        "lineage_record_count": len(direct_records),
        "lineage_records": direct_records,
        "ancestors": ancestors,
        "descendants": descendants,
        "nodes": list(nodes.values()),
        "edges": edges,
    }


def list_project_lineage(store, project_id: str) -> dict:
    """List all construct cloning lineage records and graph edges within a project."""
    with store.tx() as db:
        ensure_project(db, project_id)
        rows = [
            _deserialize_lineage_row(r)
            for r in db.execute(
                "SELECT * FROM construct_lineage WHERE project_id=? ORDER BY created_at DESC, id DESC LIMIT 500",
                (project_id,),
            ).fetchall()
        ]
        names = {
            r["id"]: r["name"]
            for r in db.execute(
                """SELECT s.id, r.name FROM sequences s JOIN sequence_revisions r
                   ON r.sequence_id=s.id AND r.revision=s.current_revision
                   WHERE s.project_id=?""",
                (project_id,),
            ).fetchall()
        }
    for row in rows:
        row["sequence_name"] = names.get(row["sequence_id"], row["sequence_id"])
    return {"project_id": project_id, "count": len(rows), "items": rows}


def save_construct(
    store,
    project_id: str,
    name: str,
    seq: str,
    topology: str,
    features: list[dict],
    description: str = "",
    organism: str | None = None,
    *,
    lineage: dict | None = None,
) -> dict:
    with store.tx() as db:
        ensure_active_project(db, project_id)
    record_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:16] or "construct"
    gb_rec = SeqRecord(
        Seq(seq),
        id=record_id,
        name=record_id[:16],
        description=description or f"OpenMolLab designed construct ({name})",
        annotations={"molecule_type": "DNA", "topology": topology, **({"organism": organism} if organism else {})},
    )
    for feat in features:
        segs = feat.get("segments") or []
        if not segs or any(seg.get("ref") for seg in segs):
            continue
        locs = []
        for seg in segs:
            s, e = int(seg["start"]), int(seg["end"])
            if 0 <= s < e <= len(seq):
                strand = seg.get("strand")
                locs.append(SimpleLocation(s, e, strand=strand if strand in (-1, 1) else 1))
        if not locs:
            continue
        location = locs[0] if len(locs) == 1 else CompoundLocation(locs, operator=feat.get("operator") or "join")
        gb_rec.features.append(
            SeqFeature(
                location,
                type=feat.get("type", "misc_feature")[:15],
                qualifiers=feat.get("qualifiers") or {},
            )
        )
    buf = io.StringIO()
    SeqIO.write(gb_rec, buf, "genbank")
    gb_text = buf.getvalue()
    topo_lit: Literal["linear", "circular"] = "circular" if topology == "circular" else "linear"
    payload = ImportInput(
        format="genbank",
        text=gb_text,
        name=name,
        topology=topo_lit,
        source=Source(dataset="OpenMolLab Design Studio", organism=organism),
    )
    imported = commit_import(store, project_id, payload, gb_text.encode("utf-8"))
    saved = imported["records"][0]
    if lineage is not None:
        lin_id = record_construct_lineage(
            store,
            project_id,
            saved["id"],
            sequence_revision=saved["revision"],
            operation=str(lineage.get("operation", "construct")),
            method=str(lineage.get("method", "unknown")),
            parents=list(lineage.get("parents") or []),
            primers=list(lineage.get("primers") or []),
            parameters=dict(lineage.get("parameters") or {}),
        )
        saved = {**saved, "lineage_id": lin_id}
    return saved

def pick_core_primer(seq_3prime_direction: str, target_tm: float, min_len: int, max_len: int, conditions: Conditions) -> tuple[str, float]:
    """Extend a 5'->3' template-binding core from exact end until Tm is closest to target_tm."""
    hi = min(max_len, len(seq_3prime_direction))
    lo = min(min_len, hi)
    best_seq = seq_3prime_direction[:lo]
    best_tm = calc_polymerase_tm(best_seq, conditions)["tm_c"]
    best_diff = abs(best_tm - target_tm)
    for length in range(lo, hi + 1):
        cand = seq_3prime_direction[:length]
        tm = calc_polymerase_tm(cand, conditions)["tm_c"]
        diff = abs(tm - target_tm)
        # Prefer slight G/C clamp at 3' end on near ties (within 0.4 C)
        tie_bonus = -0.25 if cand[-1] in "GC" else 0.0
        best_bonus = -0.25 if best_seq[-1] in "GC" else 0.0
        if diff + tie_bonus < best_diff + best_bonus:
            best_seq, best_tm, best_diff = cand, tm, diff
        if tm >= target_tm + 2.0 and length >= lo:
            break
    return best_seq, round(best_tm, 3)

def primer_metrics(seq: str, conditions: Conditions) -> dict:
    cond = conditions_kwargs(conditions)
    hp = safe_calc_hairpin(seq, **cond)
    hd = safe_calc_homodimer(seq, **cond)
    gc = round(100.0 * (seq.count("G") + seq.count("C")) / len(seq), 2)
    tm_info = calc_polymerase_tm(seq, conditions)
    return {
        "length_bp": len(seq),
        "gc_percent": gc,
        "tm_c": round(tm_info["tm_c"], 3),
        "tm_model": tm_info["tm_model"],
        "hairpin_tm_c": round(hp.tm, 3) if hp.structure_found else 0.0,
        "homodimer_tm_c": round(hd.tm, 3) if hd.structure_found else 0.0,
    }

def clean_acgt_part(name: str, seq: str, min_len: int = 20) -> str:
    if len(seq) < min_len:
        raise ApiError(422, "PART_TOO_SHORT", f"Part '{name}' must be at least {min_len} bp")
    if not re.fullmatch(r"[ACGT]+", seq):
        raise ApiError(422, "AMBIGUOUS_PART", f"Part '{name}' must contain unambiguous ACGT bases for cloning design")
    return seq

def compose_construct(body: ComposeInput, store=None) -> dict:
    pieces = []
    features = []
    offset = 0
    layout = []
    for seg in body.segments:
        seq, existing_feats = resolve_part(store, seg)
        pieces.append(seq)
        features.append({
            "type": seg.feature_type,
            "segments": [{"start": offset, "end": offset + len(seq), "strand": -1 if seg.reverse_complement else 1}],
            "qualifiers": {"label": [seg.label]},
        })
        for f in existing_feats:
            segs = f.get("segments") or []
            if len(segs) == 1 and not segs[0].get("ref"):
                features.append({
                    **f,
                    "segments": [{**segs[0], "start": segs[0]["start"] + offset, "end": segs[0]["end"] + offset}],
                })
        layout.append({"label": seg.label, "start": offset, "end": offset + len(seq), "length_bp": len(seq)})
        offset += len(seq)

    full_seq = "".join(pieces)
    for extra in body.extra_features:
        dumped = extra.model_dump(exclude_none=True)
        for p in dumped.get("segments", []):
            if p["end"] > len(full_seq):
                raise ApiError(422, "INVALID_FEATURE_COORDINATES", "Extra feature exceeds composed sequence length")
        features.append(dumped)

    gc = full_seq.count("G") + full_seq.count("C")
    acgt = sum(full_seq.count(b) for b in "ACGT")
    gc_pct = round(100.0 * gc / acgt, 2) if acgt else None

    saved_record = None
    if body.save_to_project_id and store is not None:
        compose_parents = [
            {
                "role": f"segment_{idx + 1}",
                "name": seg.label,
                "project_id": seg.project_id,
                "sequence_id": seg.sequence_id,
                "revision": seg.revision,
                "start": seg.start,
                "end": seg.end,
                "reverse_complement": seg.reverse_complement,
                "length_bp": len(pieces[idx]),
                "sha256": sha256(pieces[idx]),
            }
            for idx, seg in enumerate(body.segments)
        ]
        saved_record = save_construct(
            store, body.save_to_project_id, body.name, full_seq, body.topology, features,
            description=body.description, organism=body.organism,
            lineage={
                "operation": "compose",
                "method": "modular_sequence_composer_v1",
                "parents": compose_parents,
                "primers": [],
                "parameters": {"topology": body.topology, "segment_count": len(body.segments)},
            },
        )

    return {
        "method": "modular_sequence_composer_v1",
        "name": body.name,
        "topology": body.topology,
        "length_bp": len(full_seq),
        "gc_percent": gc_pct,
        "sha256": sha256(full_seq),
        "sequence": full_seq,
        "layout": layout,
        "features": features,
        **({"saved_sequence": saved_record} if saved_record else {}),
    }
