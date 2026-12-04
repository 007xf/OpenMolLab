"""Cross-software nucleotide format codecs: SnapGene (.dna), EMBL, and GFF3 (Layer 1, zero upward imports)."""
from __future__ import annotations

import base64
import io
import re
import struct
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote

from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqFeature import (
    AfterPosition,
    BeforePosition,
    CompoundLocation,
    ExactPosition,
    SeqFeature,
    SimpleLocation,
)
from Bio.SeqRecord import SeqRecord
from pydantic import ValidationError

from . import sequence_models as m
from .storage import ApiError

MAX_IMPORT_BYTES = 4_000_000
MAX_SNAPGENE_PACKETS = 10_000
MAX_FEATURES = 10_000

SNAPGENE_COOKIE_TYPE = 0x09
SNAPGENE_DNA_TYPE = 0x00
SNAPGENE_NOTES_TYPE = 0x06
SNAPGENE_FEATURES_TYPE = 0x0A

BOUNDS = {"exact": ExactPosition, "before": BeforePosition, "after": AfterPosition}

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SAFE_FTYPE_RE = re.compile(r"^[A-Za-z0-9_'-]+$")
_SAFE_QKEY_RE = re.compile(r"^[a-zA-Z0-9_]+$")
_UNSAFE_XML_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_GFF3_UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._:-+()[]/ "


def _invalid(message: str, details: dict | None = None) -> ApiError:
    return ApiError(422, "INVALID_SEQUENCE_INPUT", message, details or {})


def _clean_line(text: str) -> str:
    stripped = _HTML_TAG_RE.sub("", text or "")
    return _CTRL_RE.sub(" ", stripped).strip()[:4096]


def _clean_feature_type(raw_type: str) -> tuple[str, str | None]:
    candidate = re.sub(r"\s+", "_", (raw_type or "").strip())
    if _SAFE_FTYPE_RE.fullmatch(candidate) and 1 <= len(candidate) <= 32:
        return candidate, None
    sanitized = re.sub(r"[^A-Za-z0-9_'-]", "_", candidate)[:32].strip("_")
    if sanitized and _SAFE_FTYPE_RE.fullmatch(sanitized):
        return sanitized, raw_type.strip() if raw_type.strip() != sanitized else None
    return "misc_feature", raw_type.strip() or None


def _parse_xml_safe(payload: bytes, label: str) -> ET.Element:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _invalid(f"SnapGene {label} packet is not valid UTF-8.") from exc
    if _UNSAFE_XML_RE.search(text):
        raise _invalid(f"SnapGene {label} XML contains forbidden DOCTYPE or ENTITY declarations.")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise _invalid(f"Malformed SnapGene {label} XML.", {"reason": str(exc)[:200]}) from exc


def decode_base64_import(b64_text: str) -> bytes:
    """Decode strict base64 import data with a hard 4 MB decoded size bound."""
    try:
        raw = base64.b64decode(b64_text.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise _invalid("Invalid base64 payload for binary sequence import.") from exc
    if not raw:
        raise _invalid("Binary sequence payload is empty.")
    if len(raw) > MAX_IMPORT_BYTES:
        raise ApiError(413, "IMPORT_TOO_LARGE", "Import exceeds 4 MB.")
    return raw


def parse_snapgene_dna(
    raw: bytes,
    *,
    name_override: str | None = None,
    topology_override: str | None = None,
) -> dict:
    """Parse a binary SnapGene ``.dna`` file into normalized DNA metadata and 0-based half-open features."""
    if not raw:
        raise _invalid("SnapGene .dna file is empty.")
    if len(raw) > MAX_IMPORT_BYTES:
        raise ApiError(413, "IMPORT_TOO_LARGE", "Import exceeds 4 MB.")
    if len(raw) < 19:
        raise _invalid("SnapGene .dna file is truncated (shorter than 19-byte cookie packet).")

    cookie_type, cookie_len = struct.unpack(">BI", raw[0:5])
    if cookie_type != SNAPGENE_COOKIE_TYPE or cookie_len != 14:
        raise _invalid(
            "Invalid SnapGene .dna header (expected 0x09 cookie packet of length 14).",
            {"packet_type": cookie_type, "packet_length": cookie_len},
        )
    if raw[5:13] != b"SnapGene":
        raise _invalid("Invalid SnapGene .dna magic bytes.")
    doc_type, _export_ver, _import_ver = struct.unpack(">HHH", raw[13:19])
    if doc_type != 1:
        raise _invalid("Only SnapGene DNA (.dna) construct documents are supported.", {"document_type": doc_type})

    offset = 19
    packets_seen = 0
    dna_raw: str | None = None
    flags = 0
    file_topology: str | None = None
    features_xml_blobs: list[bytes] = []
    notes_xml_blobs: list[bytes] = []

    while offset < len(raw):
        packets_seen += 1
        if packets_seen > MAX_SNAPGENE_PACKETS:
            raise _invalid("SnapGene .dna file exceeds maximum packet limit.")
        if offset + 5 > len(raw):
            raise _invalid("Truncated SnapGene packet header.", {"offset": offset})
        ptype, plen = struct.unpack(">BI", raw[offset:offset + 5])
        offset += 5
        if plen > MAX_IMPORT_BYTES or offset + plen > len(raw):
            raise _invalid(
                "Truncated SnapGene packet payload (declared length exceeds file size).",
                {"packet_type": ptype, "declared_length": plen, "remaining": len(raw) - offset},
            )
        payload = raw[offset:offset + plen]
        offset += plen

        if ptype == SNAPGENE_DNA_TYPE:
            if len(payload) < 2:
                raise _invalid("SnapGene DNA packet is empty.")
            flags = payload[0]
            file_topology = "circular" if (flags & 0x01) else "linear"
            try:
                dna_raw = payload[1:].decode("ascii")
            except UnicodeDecodeError as exc:
                raise _invalid("SnapGene DNA packet contains non-ASCII bytes.") from exc
        elif ptype == SNAPGENE_FEATURES_TYPE:
            features_xml_blobs.append(payload)
        elif ptype == SNAPGENE_NOTES_TYPE:
            notes_xml_blobs.append(payload)

    if dna_raw is None or file_topology is None:
        raise _invalid("SnapGene .dna file does not contain a DNA sequence packet (0x00).")

    if topology_override and topology_override != file_topology:
        raise _invalid("Topology conflicts with the SnapGene .dna record.")

    seq_len = len(re.sub(r"[ \t\r\n\f\v]+", "", dna_raw))
    if seq_len == 0:
        raise _invalid("SnapGene DNA sequence is empty.")

    description = ""
    notes_name: str | None = None
    for blob in notes_xml_blobs:
        root = _parse_xml_safe(blob, "Notes")
        desc_el = root.find("Description")
        if desc_el is not None and desc_el.text and not description:
            description = _clean_line(desc_el.text)
        label_el = root.find("CustomMapLabel")
        if label_el is not None and label_el.text and not notes_name:
            notes_name = _clean_line(label_el.text)[:256] or None

    features: list[dict] = []
    warnings: list[str] = []
    for blob in features_xml_blobs:
        root = _parse_xml_safe(blob, "Features")
        for f_el in root.findall("Feature"):
            if len(features) >= MAX_FEATURES:
                raise _invalid("SnapGene record exceeds 10,000 features.")
            fname = _clean_line(f_el.attrib.get("name", ""))
            ftype, orig_type = _clean_feature_type(f_el.attrib.get("type", "misc_feature"))
            dir_val = f_el.attrib.get("directionality", "1")
            strand: m.Strand = -1 if dir_val == "2" else 1

            parts: list[m.Part] = []
            # The packet orders segments along the forward map; stored features use biological order.
            segments = [seg for seg in f_el.findall("Segment") if seg.get("type") != "gap"]
            for seg_el in (reversed(segments) if strand == -1 else segments):
                rng = (seg_el.attrib.get("range") or "").strip()
                if "-" not in rng:
                    raise _invalid("Malformed SnapGene feature segment range.", {"range": rng})
                s_str, _, e_str = rng.partition("-")
                if not (s_str.isdigit() and e_str.isdigit()):
                    raise _invalid("Non-numeric SnapGene feature segment range.", {"range": rng})
                s_1, e_1 = int(s_str), int(e_str)
                if s_1 < 1 or e_1 < 1 or s_1 > seq_len or e_1 > seq_len:
                    raise _invalid(
                        "SnapGene feature segment is outside sequence bounds.",
                        {"range": rng, "sequence_length": seq_len},
                    )
                if s_1 <= e_1:
                    parts.append(m.Part(start=s_1 - 1, end=e_1, strand=strand))
                else:
                    if file_topology != "circular":
                        raise _invalid(
                            "Cross-origin SnapGene feature segment on a linear sequence.",
                            {"range": rng},
                        )
                    parts.append(m.Part(start=s_1 - 1, end=seq_len, strand=strand))
                    parts.append(m.Part(start=0, end=e_1, strand=strand))

            if not parts:
                continue

            qualifiers: dict[str, list[str]] = {}
            for q_el in f_el.findall("Q"):
                raw_k = (q_el.attrib.get("name") or "").strip().lstrip("/")
                if not raw_k:
                    continue
                qkey = re.sub(r"[^a-zA-Z0-9_]", "_", raw_k)
                if not _SAFE_QKEY_RE.fullmatch(qkey):
                    continue
                vals: list[str] = []
                for v_el in q_el.findall("V"):
                    raw_val = v_el.attrib.get("text")
                    if raw_val is None:
                        raw_val = v_el.attrib.get("int")
                    if raw_val is not None:
                        cleaned = _clean_line(raw_val)
                        vals.append(cleaned)
                qualifiers.setdefault(qkey, []).extend(vals)

            if fname and "label" not in qualifiers:
                qualifiers["label"] = [fname]
            if orig_type:
                qualifiers.setdefault("note", []).append(f"snapgene_type={_clean_line(orig_type)}")

            try:
                feat = m.Feature(
                    type=ftype,
                    segments=parts,
                    operator="join" if len(parts) > 1 else None,
                    qualifiers=qualifiers,
                ).model_dump(exclude_none=True)
                features.append(feat)
            except ValidationError:
                warnings.append("SKIPPED_UNSUPPORTED_SNAPGENE_FEATURE")

    return {
        "name": name_override or notes_name or "snapgene_construct",
        "raw_dna": dna_raw,
        "dna_flags": flags,
        "topology": file_topology,
        "description": description,
        "features": features,
        "warnings": sorted(set(warnings)),
    }


def render_snapgene(row: dict, dna_flags: int = 2) -> bytes:
    """Serialize the selected DNA revision with exact locations in a new SnapGene file."""
    if row["source"].get("molecule_type") == "mRNA":
        raise _invalid("SnapGene DNA export requires a DNA record.")
    notes = ET.Element("Notes")
    ET.SubElement(notes, "CustomMapLabel").text = row["name"]
    description = row["source"].get("description", "")
    ET.SubElement(notes, "Description").text = description
    ET.SubElement(notes, "Comments").text = row["name"]
    if accession := row["source"].get("accession_version"):
        ET.SubElement(notes, "AccessionNumber").text = accession

    features = ET.Element("Features", nextValidID=str(len(row["features"])))
    for idx, feature in enumerate(row["features"]):
        parts = feature["segments"]
        strands = {part.get("strand") for part in parts}
        if (not parts or feature.get("operator") == "order" or strands not in ({1}, {-1})
                or any(part["start"] >= part["end"] or part.get("ref")
                       or part.get("start_bound", "exact") != "exact"
                       or part.get("end_bound", "exact") != "exact" for part in parts)):
            raise _invalid("SnapGene export requires exact local intervals on one strand, joined in biological order.",
                           {"feature_index": idx})
        quals = feature.get("qualifiers", {})
        label = (quals.get("label") or [""])[0]
        reverse = strands == {-1}
        feat = ET.SubElement(features, "Feature", id=str(idx), name=label, type=feature["type"],
                             directionality="2" if reverse else "1")
        for part in (reversed(parts) if reverse else parts):
            ET.SubElement(feat, "Segment", type="standard", color="#6699cc",
                          range=f"{part['start'] + 1}-{part['end']}")
        for key, values in quals.items():
            qualifier = ET.SubElement(feat, "Q", name=key)
            for value in values:
                if _clean_line(value) != value:
                    raise _invalid("SnapGene qualifier would change on import.", {"feature_index": idx, "qualifier": key})
                ET.SubElement(qualifier, "V", text=value)
    flags = (dna_flags & ~1) | int(row["topology"] == "circular")
    packets = [(SNAPGENE_COOKIE_TYPE, struct.pack(">8sHHH", b"SnapGene", 1, 14, 15)),
               (SNAPGENE_DNA_TYPE, bytes([flags]) + row["sequence"].encode("ascii")),
               (SNAPGENE_NOTES_TYPE, ET.tostring(notes, encoding="utf-8")),
               (SNAPGENE_FEATURES_TYPE, ET.tostring(features, encoding="utf-8"))]
    data = b"".join(struct.pack(">BI", tag, len(payload)) + payload for tag, payload in packets)
    if len(data) > MAX_IMPORT_BYTES:
        raise ApiError(413, "SNAPGENE_EXPORT_TOO_LARGE", "Generated SnapGene document exceeds the 4 MB import limit.")
    return data


def _parse_gff3_attributes(raw_attrs: str, line_no: int) -> dict[str, list[str]]:
    if not raw_attrs or raw_attrs == ".":
        return {}
    attrs: dict[str, list[str]] = {}
    for pair in raw_attrs.split(";"):
        token = pair.strip()
        if not token:
            continue
        if "=" not in token:
            raise _invalid("Malformed GFF3 attribute (expected key=value).", {"line": line_no, "attribute": token[:80]})
        raw_k, _, raw_v = token.partition("=")
        key = unquote(raw_k.strip())
        if not key:
            raise _invalid("Empty GFF3 attribute key.", {"line": line_no})
        values = [_clean_line(unquote(v)) for v in raw_v.split(",") if _clean_line(unquote(v))]
        if values:
            attrs.setdefault(key, []).extend(values)
    return attrs


def parse_gff3(
    text: str,
    *,
    seq_length: int | None = None,
    target_seqid: str | None = None,
    require_fasta: bool = False,
    topology: str | None = None,
) -> dict:
    """Parse GFF3 annotations (and optional embedded ``##FASTA`` sequences) with strict validation.

    Preserves circular topology metadata (``Is_circular=true`` landmark annotations) and supports
    GFF3 spec-compliant circular origin-spanning features (``1 <= start <= L < end <= start + L - 1``).
    """
    cleaned = text.lstrip("\ufeff")
    if not cleaned.strip():
        raise _invalid("GFF3 input is empty.")

    lines = cleaned.splitlines()
    fasta_start: int | None = None
    for idx, line in enumerate(lines):
        if line.strip() == "##FASTA":
            fasta_start = idx + 1
            break

    gff_lines = lines if fasta_start is None else lines[:fasta_start - 1]
    fasta_text = "\n".join(lines[fasta_start:]).strip() if fasta_start is not None else ""

    seen_version = False
    region_lengths: dict[str, int] = {}
    circular_seqids: set[str] = set()
    # Keep track of grouped features by (seqid, id_val, type, strand) for lossless multi-segment roundtrips.
    grouped_order: list[tuple[str, str]] = []
    grouped_map: dict[tuple[str, str], dict] = {}
    anonymous_counter = 0

    for line_no, raw_line in enumerate(gff_lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("##"):
            parts = stripped.split()
            directive = parts[0]
            if directive == "##gff-version":
                if len(parts) < 2 or not parts[1].startswith("3"):
                    raise _invalid("Only GFF3 (##gff-version 3) is supported.", {"line": line_no})
                seen_version = True
            elif directive == "##sequence-region":
                if len(parts) < 4 or not (parts[2].isdigit() and parts[3].isdigit()):
                    raise _invalid("Malformed ##sequence-region directive.", {"line": line_no})
                r_start, r_end = int(parts[2]), int(parts[3])
                if r_start < 1 or r_end < r_start:
                    raise _invalid("Invalid ##sequence-region bounds.", {"line": line_no})
                region_lengths[parts[1]] = r_end
            continue
        if stripped.startswith("#"):
            continue

        cols = raw_line.split("\t")
        if len(cols) != 9:
            raise _invalid(
                "Malformed GFF3 feature line: expected exactly 9 tab-separated columns.",
                {"line": line_no, "columns": len(cols)},
            )
        seqid, source, raw_ftype, start_s, end_s, _score, strand_s, phase_s, attrs_s = (c.strip() for c in cols)
        if not seqid:
            raise _invalid("GFF3 seqid column is empty.", {"line": line_no})
        if not (start_s.isdigit() and end_s.isdigit()):
            raise _invalid("GFF3 start and end must be positive 1-based integers.", {"line": line_no})
        start_1, end_1 = int(start_s), int(end_s)
        if start_1 < 1 or end_1 < start_1:
            raise _invalid("GFF3 coordinates must satisfy 1 <= start <= end.", {"line": line_no, "start": start_1, "end": end_1})
        if strand_s not in {"+", "-", ".", "?"}:
            raise _invalid("Invalid GFF3 strand (expected +, -, ., or ?).", {"line": line_no, "strand": strand_s})
        if phase_s not in {"0", "1", "2", "."}:
            raise _invalid("Invalid GFF3 phase (expected 0, 1, 2, or .).", {"line": line_no, "phase": phase_s})

        attrs = _parse_gff3_attributes(attrs_s, line_no)
        is_circ_attr = any(v.strip().lower() == "true" for v in attrs.get("Is_circular") or [])
        if is_circ_attr:
            circular_seqids.add(seqid)
            if raw_ftype.lower() == "region" and start_1 == 1:
                region_lengths.setdefault(seqid, end_1)
                # GFF3 spec circular landmark line without extra biological annotations: record topology only.
                if set(attrs.keys()) <= {"ID", "Name", "Is_circular"}:
                    continue

        ftype, orig_type = _clean_feature_type(raw_ftype)
        strand: m.Strand = -1 if strand_s == "-" else 1

        qualifiers: dict[str, list[str]] = {}
        key_map = {"Name": "label", "ID": "standard_name", "gene": "gene", "product": "product", "Note": "note"}
        for k, vals in attrs.items():
            mapped = key_map.get(k)
            if mapped is None:
                cand_k = re.sub(r"[^a-zA-Z0-9_]", "_", k)
                if not _SAFE_QKEY_RE.fullmatch(cand_k):
                    continue
                mapped = cand_k
            qualifiers.setdefault(mapped, []).extend(vals)
        if source and source != ".":
            qualifiers.setdefault("note", []).append(f"gff3_source={_clean_line(source)}")
        if orig_type:
            qualifiers.setdefault("note", []).append(f"gff3_type={_clean_line(orig_type)}")

        id_list = attrs.get("ID")
        if id_list:
            group_key = (seqid, f"id:{id_list[0]}:{ftype}:{strand}")
        else:
            anonymous_counter += 1
            group_key = (seqid, f"anon:{anonymous_counter}")

        seg = m.Part(start=start_1 - 1, end=end_1, strand=strand)
        if group_key not in grouped_map:
            if len(grouped_map) >= MAX_FEATURES:
                raise _invalid("GFF3 input exceeds 10,000 features.")
            grouped_order.append(group_key)
            grouped_map[group_key] = {
                "seqid": seqid,
                "type": ftype,
                "segments": [seg],
                "qualifiers": qualifiers,
                "phase": phase_s,
            }
        else:
            grouped_map[group_key]["segments"].append(seg)

    if not seen_version and not grouped_order and not circular_seqids:
        raise _invalid("Input is not valid GFF3 (missing ##gff-version 3 header and feature lines).")

    fasta_records: list[dict] = []
    fasta_lengths: dict[str, int] = {}
    if fasta_text:
        if not fasta_text.startswith(">"):
            raise _invalid("Malformed ##FASTA section in GFF3 file.")
        for rec in SeqIO.parse(io.StringIO(fasta_text), "fasta"):
            rid = rec.id or "sequence"
            raw_seq_str = str(rec.seq)
            fasta_lengths[rid] = len(raw_seq_str)
            fasta_records.append({
                "id": rid,
                "name": rec.name or rid,
                "description": rec.description or "",
                "raw_dna": raw_seq_str,
            })

    def _normalize_circular_segments(seqid: str, segs: list[m.Part], seq_len: int | None) -> list[m.Part]:
        if seq_len is None or seq_len <= 0:
            return segs
        is_circ = (seqid in circular_seqids) or (topology == "circular")
        expanded: list[m.Part] = []
        for seg in segs:
            if seg.end > seq_len:
                if is_circ and seg.start < seq_len and (seg.end - seg.start) <= seq_len and seg.end <= 2 * seq_len:
                    tail = m.Part(start=seg.start, end=seq_len, strand=seg.strand)
                    head = m.Part(start=0, end=seg.end - seq_len, strand=seg.strand)
                    # Joined intervals are stored in biological 5' to 3' order.
                    expanded.extend((head, tail) if seg.strand == -1 else (tail, head))
                else:
                    raise _invalid(
                        "GFF3 feature interval exceeds target sequence length.",
                        {"seqid": seqid, "start": seg.start, "end": seg.end, "sequence_length": seq_len},
                    )
            else:
                expanded.append(seg)
        return expanded

    tracks: list[str] = []
    overlay_seqid = None
    if not require_fasta:
        tracks = list(dict.fromkeys(seqid for seqid, _ in grouped_order))
        if target_seqid is not None and target_seqid not in tracks:
            raise _invalid(
                f"No GFF3 features found for seqid '{target_seqid}'.",
                {"available_seqids": tracks},
            )
        if target_seqid is None and len(tracks) > 1:
            raise _invalid(
                "GFF3 file contains multiple seqids; specify seqid to select which track to import.",
                {"available_seqids": tracks},
            )
        overlay_seqid = target_seqid or (tracks[0] if tracks else None)

    features_by_seqid: dict[str, list[dict]] = {}
    single_fasta_len = fasta_lengths[fasta_records[0]["id"]] if len(fasta_records) == 1 else None
    for key in grouped_order:
        item = grouped_map[key]
        sid = item["seqid"]
        if overlay_seqid is not None and sid != overlay_seqid:
            continue
        known_len = (
            seq_length
            if seq_length is not None
            else fasta_lengths.get(sid)
            or (single_fasta_len if len(fasta_records) == 1 else None)
            or region_lengths.get(sid)
        )
        segs = _normalize_circular_segments(sid, item["segments"], known_len)
        # Deduplicate qualifier values while preserving order.
        dedup_q = {k: list(dict.fromkeys(v)) for k, v in item["qualifiers"].items() if v}
        if item["type"] == "CDS" and item["phase"] != ".":
            dedup_q["codon_start"] = [str(int(item["phase"]) + 1)]
        feat = m.Feature(
            type=item["type"],
            segments=segs,
            operator="join" if len(segs) > 1 else None,
            qualifiers=dedup_q,
        ).model_dump(exclude_none=True)
        features_by_seqid.setdefault(sid, []).append(feat)

    if require_fasta:
        if not fasta_records:
            raise _invalid(
                "Standalone GFF3 import requires an embedded ##FASTA sequence section. "
                "To attach GFF3 annotations to an existing sequence, use /sequences/{id}/features/import-gff3."
            )
        all_seqids = list(dict.fromkeys([*features_by_seqid.keys(), *circular_seqids, *region_lengths.keys()]))
        out_records: list[dict] = []
        for rec in fasta_records:
            rid = rec["id"]
            if rid in features_by_seqid:
                feats = features_by_seqid[rid]
                matched_sid = rid
            elif len(fasta_records) == 1 and len(features_by_seqid) == 1:
                matched_sid = next(iter(features_by_seqid))
                feats = features_by_seqid[matched_sid]
            else:
                matched_sid = rid
                feats = []
            rec_circular = (
                rid in circular_seqids
                or matched_sid in circular_seqids
                or (len(fasta_records) == 1 and len(circular_seqids) == 1)
            )
            out_records.append({
                "id": rid,
                "name": rec["name"],
                "description": rec["description"],
                "raw_dna": rec["raw_dna"],
                "topology": "circular" if rec_circular else "linear",
                "features": feats,
            })
        return {
            "records": out_records,
            "seqids": all_seqids,
            "region_lengths": region_lengths,
            "circular_seqids": sorted(circular_seqids),
        }

    selected = features_by_seqid.get(overlay_seqid, []) if overlay_seqid is not None else []

    if seq_length is not None:
        for idx, feat in enumerate(selected):
            for seg in feat["segments"]:
                if seg["end"] > seq_length:
                    raise _invalid(
                        "GFF3 feature interval exceeds target sequence length.",
                        {"feature_index": idx, "end": seg["end"], "sequence_length": seq_length},
                    )

    return {
        "features": selected,
        "seqids": tracks,
        "region_lengths": region_lengths,
        "circular_seqids": sorted(circular_seqids),
    }


def _gff3_escape(value: str) -> str:
    return quote(value, safe=_GFF3_UNRESERVED).replace(" ", "%20")


def render_gff3(row: dict, *, include_fasta: bool = True) -> bytes:
    """Serialize a sequence revision and its 0-based half-open features as GFF3 (+ optional ##FASTA)."""
    origin = row.get("source") or {}
    seqid = (origin.get("accession_version") or origin.get("record_id") or row["id"]).split()[0]
    seqid = re.sub(r"\s+", "_", seqid)
    length = int(row["length"])
    is_circular = str(row.get("topology") or "linear") == "circular"
    lines = [
        "##gff-version 3",
        f"##sequence-region {seqid} 1 {length}",
    ]
    if is_circular:
        lines.append(f"{seqid}\tOpenMolLab\tregion\t1\t{length}\t.\t+\t.\tID={_gff3_escape(seqid)};Is_circular=true")

    for idx, feat in enumerate(row.get("features") or [], start=1):
        segs = feat.get("segments") or []
        if not segs or any(seg.get("ref") for seg in segs):
            continue
        ftype = feat.get("type", "misc_feature")
        quals = feat.get("qualifiers") or {}
        label = (quals.get("label") or quals.get("gene") or quals.get("product") or [f"{ftype}_{idx}"])[0]
        feat_id = (quals.get("standard_name") or [f"oml_feat_{idx}"])[0]

        attr_pairs: list[tuple[str, str]] = [
            ("ID", _gff3_escape(feat_id)),
            ("Name", _gff3_escape(label)),
        ]
        for k, vals in quals.items():
            if not vals or k in {"label", "standard_name"}:
                continue
            g_key = {"note": "Note", "gene": "gene", "product": "product"}.get(k, k)
            encoded = ",".join(_gff3_escape(str(v)) for v in vals if str(v).strip())
            if encoded:
                attr_pairs.append((g_key, encoded))
        attr_str = ";".join(f"{k}={v}" for k, v in attr_pairs)

        codon_start = (quals.get("codon_start") or ["1"])[0]
        phase = int(codon_start) - 1 if codon_start in {"1", "2", "3"} else 0
        for seg in segs:
            s_1 = int(seg["start"]) + 1
            e_1 = int(seg["end"])
            if e_1 < s_1:
                continue
            strand_ch = "-" if seg.get("strand") == -1 else "+"
            phase_field = str(phase) if ftype == "CDS" else "."
            lines.append(f"{seqid}\tOpenMolLab\t{ftype}\t{s_1}\t{e_1}\t.\t{strand_ch}\t{phase_field}\t{attr_str}")
            phase = (phase - (e_1 - s_1 + 1)) % 3

    if include_fasta:
        lines.append("##FASTA")
        lines.append(f">{seqid}")
        seq = row["sequence"]
        for off in range(0, len(seq), 80):
            lines.append(seq[off:off + 80])

    return ("\n".join(lines) + "\n").encode("utf-8")


def build_bio_record(row: dict, *, include_features: bool = True, max_feature_key_len: int = 15) -> SeqRecord:
    """Build a Biopython SeqRecord suitable for FASTA, GenBank, or EMBL serialization."""
    origin = row["source"]
    identity = (origin.get("accession_version") or origin.get("record_id") or row["id"]).split()[0]
    record = SeqRecord(
        Seq(row["sequence"]),
        id=identity,
        name=identity[:16],
        description=origin.get("description", ""),
    )
    record.annotations.update(
        molecule_type=origin.get("molecule_type") or "DNA",
        topology=row["topology"],
    )
    if origin.get("organism"):
        record.annotations["organism"] = origin["organism"]

    def _bio_position(kind: str, coord: int):
        if kind == "before":
            return BeforePosition(coord)
        if kind == "after":
            return AfterPosition(coord)
        return ExactPosition(coord)

    if include_features:
        for feature in row["features"]:
            parts = [
                SimpleLocation(
                    _bio_position(p.get("start_bound", "exact"), p["start"]),
                    _bio_position(p.get("end_bound", "exact"), p["end"]),
                    strand=p.get("strand"),
                    ref=p.get("ref"),
                )
                for p in feature["segments"]
            ]
            if not parts:
                continue
            location = (
                CompoundLocation(parts, operator=feature.get("operator", "join"))
                if len(parts) > 1
                else parts[0]
            )
            ftype = feature["type"]
            quals = {k: list(v) for k, v in feature.get("qualifiers", {}).items()}
            if len(ftype) > max_feature_key_len:
                quals.setdefault("note", []).append(f"original_feature_type={ftype}")
                ftype = "misc_feature"
            record.features.append(SeqFeature(location, type=ftype, qualifiers=quals))
    return record

