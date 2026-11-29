"""Sequence Diff (DNA + spliced-CDS protein consequences) and Cross-Project Global Search (Layer 3)."""
from __future__ import annotations

import json
import re

from Bio.Align import PairwiseAligner
from fastapi import APIRouter, Query, Request
from pydantic import Field

from . import cds, constructs
from .bio import StrictModel
from .storage import ApiError, store_for

router = APIRouter(tags=["Workspace discovery & comparison"])

MAX_EXACT_DP_CELLS = 4_000_000
MAX_DIFF_SEQ_LEN = 200_000


class SequenceDiffInput(StrictModel):
    left: constructs.SequenceSource
    right: constructs.SequenceSource
    genetic_code: int = Field(default=1, ge=1, le=33)
    block_width: int = Field(default=60, ge=20, le=120)
    max_blocks: int = Field(default=250, ge=10, le=2000)


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _align_pair_global(left_seq: str, right_seq: str) -> tuple[str, str, str]:
    """Deterministically align two DNA strings, trimming common prefix/suffix to keep large plasmid diffs fast."""
    n_l, n_r = len(left_seq), len(right_seq)
    if left_seq == right_seq:
        return left_seq, right_seq, "exact_identical"

    # Trim identical prefix & suffix first so point mutations / local indels on 50 kb plasmids solve in O(L).
    pre = 0
    lim = min(n_l, n_r)
    while pre < lim and left_seq[pre] == right_seq[pre]:
        pre += 1
    suf = 0
    while suf < (lim - pre) and left_seq[n_l - 1 - suf] == right_seq[n_r - 1 - suf]:
        suf += 1

    mid_l = left_seq[pre:n_l - suf]
    mid_r = right_seq[pre:n_r - suf]
    prefix = left_seq[:pre]
    suffix = left_seq[n_l - suf:] if suf else ""

    if not mid_l or not mid_r:
        if not mid_l:
            return prefix + ("-" * len(mid_r)) + suffix, prefix + mid_r + suffix, "prefix_suffix_exact"
        return prefix + mid_l + suffix, prefix + ("-" * len(mid_l)) + suffix, "prefix_suffix_exact"

    if len(mid_l) * len(mid_r) <= MAX_EXACT_DP_CELLS:
        aligner = PairwiseAligner(
            mode="global",
            match_score=2.0,
            mismatch_score=-1.5,
            open_gap_score=-4.0,
            extend_gap_score=-0.5,
        )
        aln = next(iter(aligner.align(mid_l, mid_r)))
        coords = aln.coordinates
        out_l: list[str] = [prefix]
        out_r: list[str] = [prefix]
        for k in range(coords.shape[1] - 1):
            l0, l1 = int(coords[0, k]), int(coords[0, k + 1])
            r0, r1 = int(coords[1, k]), int(coords[1, k + 1])
            dl, dr = l1 - l0, r1 - r0
            if dl > 0 and dr > 0:
                out_l.append(mid_l[l0:l1])
                out_r.append(mid_r[r0:r1])
            elif dl > 0:
                out_l.append(mid_l[l0:l1])
                out_r.append("-" * dl)
            elif dr > 0:
                out_l.append("-" * dr)
                out_r.append(mid_r[r0:r1])
        out_l.append(suffix)
        out_r.append(suffix)
        return "".join(out_l), "".join(out_r), "global_affine_dp"

    # Large divergent sequences: deterministic chunked global alignment along the diagonal
    chunk = 1500
    aligner = PairwiseAligner(
        mode="global",
        match_score=2.0,
        mismatch_score=-1.5,
        open_gap_score=-4.0,
        extend_gap_score=-0.5,
    )
    out_l = [prefix]
    out_r = [prefix]
    i, j = 0, 0
    while i < len(mid_l) or j < len(mid_r):
        sl = mid_l[i:i + chunk]
        sr = mid_r[j:j + chunk]
        if not sl:
            out_l.append("-" * len(sr))
            out_r.append(sr)
        elif not sr:
            out_l.append(sl)
            out_r.append("-" * len(sl))
        else:
            aln = next(iter(aligner.align(sl, sr)))
            coords = aln.coordinates
            for k in range(coords.shape[1] - 1):
                l0, l1 = int(coords[0, k]), int(coords[0, k + 1])
                r0, r1 = int(coords[1, k]), int(coords[1, k + 1])
                dl, dr = l1 - l0, r1 - r0
                if dl > 0 and dr > 0:
                    out_l.append(sl[l0:l1])
                    out_r.append(sr[r0:r1])
                elif dl > 0:
                    out_l.append(sl[l0:l1])
                    out_r.append("-" * dl)
                elif dr > 0:
                    out_l.append("-" * dr)
                    out_r.append(sr[r0:r1])
        i += chunk
        j += chunk
    out_l.append(suffix)
    out_r.append(suffix)
    return "".join(out_l), "".join(out_r), "chunked_global_affine_dp"


def diff_sequences(body: SequenceDiffInput, *, store=None) -> dict:
    """Compare two sequences (or two revisions of one sequence) at base and CDS amino-acid levels."""
    left_rec = constructs.resolve_record(store, body.left)
    right_rec = constructs.resolve_record(store, body.right)
    left_seq = str(left_rec["sequence"]).upper()
    right_seq = str(right_rec["sequence"]).upper()
    if len(left_seq) > MAX_DIFF_SEQ_LEN or len(right_seq) > MAX_DIFF_SEQ_LEN:
        raise ApiError(422, "SEQUENCE_TOO_LONG_FOR_DIFF", f"Sequences must be <= {MAX_DIFF_SEQ_LEN} bp for diff comparison.")

    aln_l, aln_r, aln_mode = _align_pair_global(left_seq, right_seq)
    aln_len = len(aln_l)
    left_features = left_rec.get("features") or []

    # Build contiguous variant events (substitution / insertion / deletion) and summary counters
    matches = 0
    mismatches = 0
    insertions_bp = 0
    deletions_bp = 0
    differences: list[dict] = []

    l_pos = 0
    r_pos = 0
    col = 0
    while col < aln_len:
        a, b = aln_l[col], aln_r[col]
        if a == b and a != "-":
            matches += 1
            l_pos += 1
            r_pos += 1
            col += 1
            continue

        if a == "-":
            r_start = r_pos
            ins_chars: list[str] = []
            while col < aln_len and aln_l[col] == "-":
                ins_chars.append(aln_r[col])
                r_pos += 1
                col += 1
            ins_str = "".join(ins_chars)
            insertions_bp += len(ins_str)
            cds_eff = cds.annotate_variant_on_cds(left_seq, l_pos, l_pos, ins_str, left_features, body.genetic_code)
            differences.append({
                "kind": "insertion",
                "left_span": [l_pos, l_pos],
                "right_span": [r_start, r_pos],
                "left_bases": "",
                "right_bases": ins_str,
                "length_bp": len(ins_str),
                "cds_effects": cds_eff,
            })
            continue

        if b == "-":
            l_start = l_pos
            del_chars: list[str] = []
            while col < aln_len and aln_r[col] == "-":
                del_chars.append(aln_l[col])
                l_pos += 1
                col += 1
            del_str = "".join(del_chars)
            deletions_bp += len(del_str)
            cds_eff = cds.annotate_variant_on_cds(left_seq, l_start, l_pos, "", left_features, body.genetic_code)
            differences.append({
                "kind": "deletion",
                "left_span": [l_start, l_pos],
                "right_span": [r_pos, r_pos],
                "left_bases": del_str,
                "right_bases": "",
                "length_bp": len(del_str),
                "cds_effects": cds_eff,
            })
            continue

        # Contiguous substitution (SNP or MNV)
        l_start, r_start = l_pos, r_pos
        sub_l: list[str] = []
        sub_r: list[str] = []
        while col < aln_len and aln_l[col] != "-" and aln_r[col] != "-" and aln_l[col] != aln_r[col]:
            sub_l.append(aln_l[col])
            sub_r.append(aln_r[col])
            l_pos += 1
            r_pos += 1
            col += 1
        l_str = "".join(sub_l)
        r_str = "".join(sub_r)
        mismatches += len(l_str)
        cds_eff = cds.annotate_variant_on_cds(left_seq, l_start, l_pos, r_str, left_features, body.genetic_code)
        differences.append({
            "kind": "substitution",
            "left_span": [l_start, l_pos],
            "right_span": [r_start, r_pos],
            "left_bases": l_str,
            "right_bases": r_str,
            "length_bp": len(l_str),
            "cds_effects": cds_eff,
        })

    # Build aligned display blocks with coordinate headers
    blocks: list[dict] = []
    width = body.block_width
    lc = 0
    rc = 0
    for offset in range(0, aln_len, width):
        sl = aln_l[offset:offset + width]
        sr = aln_r[offset:offset + width]
        match_line = "".join("|" if (ca == cb and ca != "-") else (" " if (ca == "-" or cb == "-") else "·") for ca, cb in zip(sl, sr))
        has_diff = any(ch != "|" for ch in match_line)
        dl = len(sl) - sl.count("-")
        dr = len(sr) - sr.count("-")
        if len(blocks) < body.max_blocks:
            blocks.append({
                "alignment_start": offset,
                "left_start": lc,
                "left_end": lc + dl,
                "right_start": rc,
                "right_end": rc + dr,
                "left_seq": sl,
                "match_line": match_line,
                "right_seq": sr,
                "has_difference": has_diff,
            })
        lc += dl
        rc += dr

    protein_altering = sum(
        1 for d in differences
        if any(e.get("consequence") != "silent" for e in d.get("cds_effects", []))
    )
    identity = round(matches / aln_len, 4) if aln_len else 1.0

    def _meta(rec: dict) -> dict:
        return {
            "sequence_id": rec.get("id"),
            "project_id": rec.get("project_id"),
            "revision": rec.get("revision"),
            "name": rec.get("name", "sequence"),
            "topology": rec.get("topology", "linear"),
            "length_bp": len(rec["sequence"]),
            "sha256": rec.get("sha256"),
        }

    return {
        "method": "sequence_diff_v1",
        "alignment_mode": aln_mode,
        "identical": len(differences) == 0,
        "left": _meta(left_rec),
        "right": _meta(right_rec),
        "alignment_length": aln_len,
        "identity_fraction": identity,
        "match_count": matches,
        "mismatch_count": mismatches,
        "insertion_bp": insertions_bp,
        "deletion_bp": deletions_bp,
        "difference_count": len(differences),
        "protein_altering_count": protein_altering,
        "differences": differences[:500],
        "differences_truncated": len(differences) > 500,
        "blocks_total": (aln_len + width - 1) // width if aln_len else 0,
        "blocks_truncated": ((aln_len + width - 1) // width) > body.max_blocks if aln_len else False,
        "alignment_blocks": blocks,
        "validation": "not_assessed",
    }


def search_workspace(
    store,
    query: str,
    *,
    project_id: str | None = None,
    entity_types: list[str] | None = None,
    include_archived: bool = False,
    limit: int = 80,
) -> dict:
    """Unified cross-project search over projects, sequences/features, primer pairs, reports, and evidence runs."""
    q_clean = query.strip()
    if not q_clean:
        raise ApiError(422, "EMPTY_SEARCH_QUERY", "Provide a non-empty search query.")
    if len(q_clean) > 200:
        raise ApiError(422, "SEARCH_QUERY_TOO_LONG", "Search query must be <= 200 characters.")

    allowed_types = {"project", "sequence", "primer_pair", "report", "evidence_run"}
    wanted = set(entity_types) & allowed_types if entity_types else allowed_types
    like_pat = f"%{_escape_like(q_clean.lower())}%"
    q_lower = q_clean.lower()
    per_kind_cap = max(10, min(100, limit))

    results: list[dict] = []
    counts = {k: 0 for k in ("project", "sequence", "primer_pair", "report", "evidence_run")}

    with store.tx() as db:
        proj_names = {
            r["id"]: r["name"]
            for r in db.execute("SELECT id, name FROM projects").fetchall()
        }

        # 1. Projects
        if "project" in wanted:
            sql = "SELECT id, name, description, archived, created_at FROM projects WHERE (lower(name) LIKE ? ESCAPE '\\' OR lower(description) LIKE ? ESCAPE '\\' OR lower(id) LIKE ? ESCAPE '\\')"
            params: list = [like_pat, like_pat, like_pat]
            if project_id:
                sql += " AND id = ?"
                params.append(project_id)
            if not include_archived:
                sql += " AND archived = 0"
            sql += " ORDER BY created_at DESC LIMIT ?"
            params.append(per_kind_cap)
            for row in db.execute(sql, params).fetchall():
                counts["project"] += 1
                matched_in = "name" if q_lower in row["name"].lower() else ("description" if q_lower in row["description"].lower() else "id")
                results.append({
                    "entity_type": "project",
                    "id": row["id"],
                    "project_id": row["id"],
                    "project_name": row["name"],
                    "title": row["name"],
                    "subtitle": row["description"][:140] if row["description"] else f"Project · {row['id'][:10]}",
                    "matched_in": matched_in,
                    "created_at": row["created_at"],
                    "metadata": {"archived": bool(row["archived"])},
                })

        # 2. Sequences (latest revision, including feature/qualifier JSON & SHA-256)
        if "sequence" in wanted:
            sql = """
                SELECT s.id, s.project_id, s.current_revision AS revision, r.name, r.topology,
                       r.length, r.sha256, r.features, r.source, r.archived, r.created_at
                FROM sequences s
                JOIN sequence_revisions r ON r.sequence_id = s.id AND r.revision = s.current_revision
                JOIN projects p ON p.id = s.project_id
                WHERE (
                    lower(r.name) LIKE ? ESCAPE '\\'
                    OR lower(s.id) LIKE ? ESCAPE '\\'
                    OR lower(r.sha256) LIKE ? ESCAPE '\\'
                    OR lower(r.features) LIKE ? ESCAPE '\\'
                    OR lower(r.source) LIKE ? ESCAPE '\\'
                )
            """
            params = [like_pat, like_pat, like_pat, like_pat, like_pat]
            if project_id:
                sql += " AND s.project_id = ?"
                params.append(project_id)
            if not include_archived:
                sql += " AND r.archived = 0 AND p.archived = 0"
            sql += " ORDER BY r.created_at DESC LIMIT ?"
            params.append(per_kind_cap)
            for row in db.execute(sql, params).fetchall():
                counts["sequence"] += 1
                if q_lower in row["name"].lower():
                    matched_in = "name"
                elif q_lower in row["features"].lower():
                    matched_in = "feature_annotation"
                elif q_lower in row["source"].lower():
                    matched_in = "source_metadata"
                else:
                    matched_in = "id_or_sha256"
                results.append({
                    "entity_type": "sequence",
                    "id": row["id"],
                    "project_id": row["project_id"],
                    "project_name": proj_names.get(row["project_id"], ""),
                    "title": row["name"],
                    "subtitle": f"Rev {row['revision']} · {row['topology']} · {row['length']} bp",
                    "matched_in": matched_in,
                    "created_at": row["created_at"],
                    "metadata": {
                        "revision": row["revision"],
                        "topology": row["topology"],
                        "length": row["length"],
                        "sha256": row["sha256"],
                    },
                })

        # 3. Saved Primer Pairs (name, tags, forward/reverse oligo sequences)
        if "primer_pair" in wanted:
            sql = """
                SELECT sp.id, sp.project_id, sp.name, sp.tags, sp.created_at,
                       pf.sequence AS forward_sequence, pr.sequence AS reverse_sequence
                FROM saved_pairs sp
                JOIN projects p ON p.id = sp.project_id
                LEFT JOIN primer_entities pf ON pf.id = sp.forward_id
                LEFT JOIN primer_entities pr ON pr.id = sp.reverse_id
                WHERE (
                    lower(sp.name) LIKE ? ESCAPE '\\'
                    OR lower(sp.tags) LIKE ? ESCAPE '\\'
                    OR lower(COALESCE(pf.sequence, '')) LIKE ? ESCAPE '\\'
                    OR lower(COALESCE(pr.sequence, '')) LIKE ? ESCAPE '\\'
                )
            """
            params = [like_pat, like_pat, like_pat, like_pat]
            if project_id:
                sql += " AND sp.project_id = ?"
                params.append(project_id)
            if not include_archived:
                sql += " AND p.archived = 0"
            sql += " ORDER BY sp.created_at DESC LIMIT ?"
            params.append(per_kind_cap)
            for row in db.execute(sql, params).fetchall():
                counts["primer_pair"] += 1
                fwd = row["forward_sequence"] or ""
                rev = row["reverse_sequence"] or ""
                if q_lower in row["name"].lower():
                    matched_in = "name"
                elif q_lower in fwd.lower() or q_lower in rev.lower():
                    matched_in = "oligo_sequence"
                else:
                    matched_in = "tags"
                results.append({
                    "entity_type": "primer_pair",
                    "id": row["id"],
                    "project_id": row["project_id"],
                    "project_name": proj_names.get(row["project_id"], ""),
                    "title": row["name"],
                    "subtitle": f"F: {fwd[:26]} / R: {rev[:26]}",
                    "matched_in": matched_in,
                    "created_at": row["created_at"],
                    "metadata": {
                        "forward_sequence": fwd,
                        "reverse_sequence": rev,
                        "tags": json.loads(row["tags"] or "[]"),
                    },
                })

        # 4. Frozen Reports
        if "report" in wanted:
            sql = """
                SELECT rs.id, rs.project_id, rs.saved_pair_id, rs.created_at,
                       COALESCE(sp.name, '') AS pair_name
                FROM report_snapshots rs
                JOIN projects p ON p.id = rs.project_id
                LEFT JOIN saved_pairs sp ON sp.id = rs.saved_pair_id
                WHERE (
                    lower(rs.id) LIKE ? ESCAPE '\\'
                    OR lower(COALESCE(sp.name, '')) LIKE ? ESCAPE '\\'
                    OR lower(rs.created_at) LIKE ? ESCAPE '\\'
                )
            """
            params = [like_pat, like_pat, like_pat]
            if project_id:
                sql += " AND rs.project_id = ?"
                params.append(project_id)
            if not include_archived:
                sql += " AND p.archived = 0"
            sql += " ORDER BY rs.created_at DESC LIMIT ?"
            params.append(per_kind_cap)
            for row in db.execute(sql, params).fetchall():
                counts["report"] += 1
                title = f"Report · {row['pair_name']}" if row["pair_name"] else f"Report {row['id'][:12]}"
                results.append({
                    "entity_type": "report",
                    "id": row["id"],
                    "project_id": row["project_id"],
                    "project_name": proj_names.get(row["project_id"], ""),
                    "title": title,
                    "subtitle": f"ID {row['id'][:12]} · {row['created_at']}",
                    "matched_in": "pair_name" if q_lower in row["pair_name"].lower() else "report_id",
                    "created_at": row["created_at"],
                    "metadata": {"saved_pair_id": row["saved_pair_id"]},
                })

        # 5. Evidence Archives (Sanger, qPCR, Sanger Assembly)
        if "evidence_run" in wanted:
            sql = """
                SELECT er.id, er.project_id, er.kind, er.label, er.filename, er.created_at
                FROM evidence_runs er
                JOIN projects p ON p.id = er.project_id
                WHERE (
                    lower(er.label) LIKE ? ESCAPE '\\'
                    OR lower(er.filename) LIKE ? ESCAPE '\\'
                    OR lower(er.kind) LIKE ? ESCAPE '\\'
                    OR lower(er.id) LIKE ? ESCAPE '\\'
                )
            """
            params = [like_pat, like_pat, like_pat, like_pat]
            if project_id:
                sql += " AND er.project_id = ?"
                params.append(project_id)
            if not include_archived:
                sql += " AND p.archived = 0"
            sql += " ORDER BY er.created_at DESC LIMIT ?"
            params.append(per_kind_cap)
            for row in db.execute(sql, params).fetchall():
                counts["evidence_run"] += 1
                results.append({
                    "entity_type": "evidence_run",
                    "id": row["id"],
                    "project_id": row["project_id"],
                    "project_name": proj_names.get(row["project_id"], ""),
                    "title": row["label"] or row["filename"] or row["id"],
                    "subtitle": f"{row['kind']} · {row['filename']} · {row['created_at']}",
                    "matched_in": "label" if q_lower in row["label"].lower() else ("filename" if q_lower in row["filename"].lower() else "kind_or_id"),
                    "created_at": row["created_at"],
                    "metadata": {"kind": row["kind"], "filename": row["filename"]},
                })

    # Rank exact/prefix title matches first, then newest created_at
    def _sort_key(item: dict) -> tuple[int, str]:
        t = item["title"].lower()
        rank = 0 if t == q_lower else (1 if t.startswith(q_lower) else (2 if q_lower in t else 3))
        return (rank, "")

    results.sort(key=lambda item: item["created_at"], reverse=True)
    results.sort(key=_sort_key)
    trimmed = results[:limit]

    return {
        "query": q_clean,
        "project_id": project_id,
        "total": sum(counts.values()),
        "returned": len(trimmed),
        "counts": counts,
        "results": trimmed,
    }


@router.post("/tools/sequence-diff")
def api_sequence_diff(body: SequenceDiffInput, request: Request):
    return diff_sequences(body, store=store_for(request))


@router.get("/search")
def api_workspace_search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=200),
    project_id: str | None = Query(default=None),
    types: str | None = Query(default=None, description="Comma-separated filter: project,sequence,primer_pair,report,evidence_run"),
    include_archived: bool = Query(default=False),
    limit: int = Query(default=80, ge=1, le=250),
):
    entity_types = [t.strip() for t in types.split(",") if t.strip()] if types else None
    if entity_types and any(not re.fullmatch(r"[a-z_]+", t) for t in entity_types):
        raise ApiError(422, "INVALID_ENTITY_TYPES", "Invalid entity type filter.")
    return search_workspace(
        store_for(request),
        q,
        project_id=project_id,
        entity_types=entity_types,
        include_archived=include_archived,
        limit=limit,
    )
