import io
from urllib.parse import quote

from Bio import SeqIO
from Bio.Data import CodonTable
from Bio.Seq import Seq
from fastapi import APIRouter, Request, Response

from . import formats
from . import sequence_models as m
from .bio import reverse_complement
from .sequences import (
    RevisionQuery,
    add_revision,
    check_version,
    ensure_active_project,
    get_revision,
    invalid,
    normalized,
    validate_features,
)
from .storage import sha256, store_for

router = APIRouter()


@router.post("/sequences/{sequence_id}/inspect", response_model=m.InspectionResult)
def inspect(sequence_id: str, body: m.Inspection, request: Request):
    with store_for(request).tx() as db:
        row = get_revision(db, sequence_id, body.revision)
    if body.coordinates != "zero_based_half_open":
        raise invalid("Use zero-based half-open coordinates")
    length, sequence = row["length"], row["sequence"]
    if body.start is None:
        start, end = 0, length
    else:
        assert body.end is not None
        start, end = body.start, body.end
    if not (0 <= start <= length and 0 <= end <= length):
        raise invalid("Interval is outside the selected sequence revision")
    circular = row["topology"] == "circular"
    wraps = start > end
    if wraps and (not circular or start == length):
        raise invalid("Invalid cross-origin interval")
    segments = [(start, length), (0, end)] if wraps else [(start, end)]
    selected = "".join(sequence[a:b] for a, b in segments)
    if body.strand == -1:
        selected = reverse_complement(selected)
    gc = selected.count("G") + selected.count("C")
    total = sum(selected.count(base) for base in "ACGT")
    translation = search = None
    if body.translate:
        if body.genetic_code not in CodonTable.unambiguous_dna_by_id:
            raise invalid("Unknown translation table")
        coding = selected[body.frame:]
        residual = len(coding) % 3
        translation = {"amino_acids": str(Seq(coding[:len(coding)-residual]).translate(table=body.genetic_code)),
                       "trailing_bases": residual, "frame": body.frame, "genetic_code": body.genetic_code}
    if body.search is not None:
        word = normalized(body.search)
        hits: list[dict] = []
        # Report literal forward- and reverse-strand hits in the chosen interval.
        # On a full-length circular inspection, also detect motifs straddling the origin.
        wrap_search = circular and not wraps and start == 0 and end == length and 1 < len(word) <= length
        search_buf = (selected + selected[:len(word) - 1]) if wrap_search else selected
        search_limit = length if wrap_search else len(selected)

        def position_at(offset):
            if wrap_search:
                offset %= length
            if body.strand == -1:
                offset = len(selected) - 1 - offset
            first_start, first_end = segments[0]
            first_length = first_end - first_start
            return first_start + offset if offset < first_length else segments[1][0] + offset - first_length

        for strand, needle in ((body.strand, word), (-body.strand, reverse_complement(word))):
            if len(needle) > len(selected):
                continue
            offset = search_buf.find(needle)
            while 0 <= offset < search_limit and len(hits) <= body.max_hits:
                a, b = position_at(offset), position_at(offset + len(needle) - 1)
                if body.strand == -1:
                    a, b = b, a
                hits.append({"start": a, "end": b + 1, "strand": strand, "wraps_origin": a > b})
                offset = search_buf.find(needle, offset + 1)
        search = {"matching": "literal_iupac_symbols", "hits": hits[:body.max_hits],
                  "truncated": len(hits) > body.max_hits}
    return {"sequence_id": row["id"], "revision": row["revision"], "sha256": row["sha256"],
            "coordinate_system": "zero_based_half_open", "interval": {"start": start, "end": end, "wraps_origin": wraps},
            "strand": body.strand, "segments": [{"start": a, "end": b} for a, b in segments if a != b],
            "sequence": selected, "length": len(selected), "gc_numerator": gc, "gc_denominator": total,
            "gc_percent_known_acgt": 100 * gc / total if total else None, "ambiguous_bases": len(selected) - total,
            "translation": translation, "search": search}


def render_export(store, row: dict, format: str = "fasta") -> tuple[bytes, str]:
    if format == "original":
        data = store.get_blob(row["original_sha256"])
        extension = {
            "fasta": "fasta",
            "genbank": "gb",
            "raw": "txt",
            "embl": "embl",
            "snapgene": "dna",
            "gff3": "gff3",
        }[row["source"]["format"]]
    elif format in {"fasta", "genbank", "embl"}:
        record = formats.build_bio_record(row, include_features=(format != "fasta"))
        buffer = io.StringIO()
        SeqIO.write(record, buffer, format)
        data = buffer.getvalue().encode("utf-8")
        extension = "gb" if format == "genbank" else format
    elif format == "snapgene":
        flags = 2  # New DNA documents default to double stranded.
        if row["source"]["format"] == "snapgene":
            original = store.get_blob(row["original_sha256"])
            flags = formats.parse_snapgene_dna(original)["dna_flags"]
        data = formats.render_snapgene(row, flags)
        extension = "dna"
    elif format == "gff3":
        data = formats.render_gff3(row, include_fasta=True)
        extension = "gff3"
    else:
        raise invalid("Use fasta, genbank, embl, gff3, snapgene or original")
    return data, extension


@router.post("/sequences/{sequence_id}/features/import-gff3", response_model=m.SequenceRecord)
def import_gff3_features(sequence_id: str, body: m.GFF3ImportInput, request: Request):
    with store_for(request).tx(write=True) as db:
        rec = get_revision(db, sequence_id)
        ensure_active_project(db, rec["project_id"])
        check_version(body.expected_revision, rec["revision"])
        if rec["source"].get("molecule_type") == "mRNA":
            raise invalid("Imported mRNA annotations are read-only.")
        parsed = formats.parse_gff3(
            body.text,
            seq_length=rec["length"],
            target_seqid=body.seqid,
            require_fasta=False,
            topology=rec.get("topology"),
        )
        imported = parsed["features"]
        if not imported:
            raise invalid("GFF3 input contained no feature records to import.")
        merged = imported if body.mode == "replace" else [*rec["features"], *imported]
        validate_features(merged, rec["length"])
        rec["features"] = merged
        add_revision(db, sequence_id, rec["revision"] + 1, rec)
        return get_revision(db, sequence_id)


@router.get("/sequences/{sequence_id}/export")
def export(sequence_id: str, request: Request, revision: RevisionQuery = None, format: str = "fasta"):
    store = store_for(request)
    with store.tx() as db:
        row = get_revision(db, sequence_id, revision)
    data, extension = render_export(store, row, format)
    filename = quote(f"{row['id']}-r{row['revision']}.{extension}")
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename={filename}", "X-Content-SHA256": sha256(data),
                             "X-OpenMolLab-Export-Warnings": ",".join(row["warnings"])})
