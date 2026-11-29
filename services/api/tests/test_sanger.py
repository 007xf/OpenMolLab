"""Generated ABIF 1.01 fixture: known peak amplitudes, positions, calls and quality values."""
import io
import struct

import pytest
from Bio import SeqIO
from Bio.Seq import reverse_complement

from openmollab.sanger import parse_trace
from openmollab.storage import ApiError, sha256
from test_backend import BASE, add, client, ok, project

pytestmark = pytest.mark.contract
TRACE = BASE + "/quality/sanger/trace"
ALIGN = BASE + "/quality/sanger/align"
REFERENCE = "AAAGGTCAGTACCGATGGCACTTCTGGA"
WINDOW = REFERENCE[3:25]


def abi_bytes(*, quality=True, order=b"GATC", positions=(1, 3, 5, 7, 9), missing=None, group=2, spare_slots=0):
    """Eight directory records mix inline and external data, matching ABIF v1 byte layout."""
    calls = b"ACGTA"
    entries = [
        (b"FWO_", 1, 2, 1, order),
        (b"PBAS", group, 2, 1, calls),
        (b"PLOC", group, 4, 2, struct.pack(">5h", *positions)),
    ]
    if quality:
        entries.append((b"PCON", group, 2, 1, bytes([0, 10, 20, 30, 40])))
    for number, base in enumerate("GATC", 9):
        samples = [5] * 11
        for i, call in enumerate(calls.decode()):
            if call == base:
                samples[2*i + 1] = 100 + i
        entries.append((b"DATA", number, 4, 2, struct.pack(">11h", *samples)))
    if missing:
        entries = [item for item in entries if item[:2] != missing]
    header_size, entry_size = 128, 28
    size = entry_size * (len(entries) + spare_slots)
    root = struct.pack(">4sIHHIIII", b"tdir", 1, 1023, entry_size, len(entries), size, header_size, 0)
    header = (b"ABIF" + struct.pack(">H", 101) + root).ljust(header_size, b"\0")
    directory = bytearray()
    payload = bytearray()
    for name, n, kind, width, data in entries:
        if len(data) > 4:
            address = struct.pack(">I", header_size + size + len(payload))
            payload.extend(data)
        else:
            address = data.ljust(4, b"\0")
        directory.extend(struct.pack(">4sIHHII", name, n, kind, width, len(data) // width, len(data)))
        directory.extend(address + bytes(4))
    return header + directory + bytes(spare_slots * entry_size) + payload


def test_abif_channels_peaks_verified_with_seqio(tmp_path):
    raw = abi_bytes()
    other = SeqIO.read(io.BytesIO(raw), "abi")
    tags = other.annotations["abif_raw"]
    with client(tmp_path, False) as api:
        result = ok(api.post(TRACE, files={"file": ("known.ab1", raw)}))
    assert result["read_length"] == len(other) == 5
    assert result["base_calls"] == str(other.seq) == "ACGTA"
    assert result["phred"] == other.letter_annotations["phred_quality"] == [0, 10, 20, 30, 40]
    assert result["q20_fraction"] == 0.6
    assert result["peak_locations"] == list(tags["PLOC2"]) == [1, 3, 5, 7, 9]
    assert result["source_sha256"] == sha256(raw)
    assert result["sample_count"] == 11
    for n, base in enumerate("GATC", 9):
        assert result["channels"][base] == list(tags[f"DATA{n}"])
    assert [result["channels"][call][position] for call, position in zip(
        result["base_calls"], result["peak_locations"])] == [100, 101, 102, 103, 104]


def test_abif_used_entries_can_be_less_than_directory_capacity():
    # Both 3100.ab1 and 3730.ab1 in Biopython 1.88 Tests/Abi have spare slots.
    assert parse_trace(abi_bytes(spare_slots=9))["peak_locations"] == [1, 3, 5, 7, 9]


def test_missing_quality_and_fallback_tags():
    sample = parse_trace(abi_bytes(quality=False, group=1))
    assert sample["q20_fraction"] is None and sample["phred"] is None
    assert sample["call_set"] == "edited" and "EDITED_CALL_SET_USED" in sample["warnings"]
    assert sample["base_call_tag"] == "PBAS1" and sample["peak_tag"] == "PLOC1"
    assert "BASE_QUALITIES_UNAVAILABLE" in sample["warnings"]


@pytest.mark.parametrize(("sample", "code"), [
    (b"ABIF", "INVALID_AB1"),
    (abi_bytes(missing=(b"DATA", 11)), "TRACE_SIGNALS_MISSING"),
    (abi_bytes(order=b"AGGG"), "INVALID_AB1"),
    (abi_bytes(positions=(1, 3, 5, 4, 9)), "INVALID_AB1"),
    (abi_bytes(positions=(1, 3, 5, 7, 11)), "INVALID_AB1"),
    (abi_bytes()[:-1], "INVALID_AB1"),
    (bytes(4_000_001), "TRACE_TOO_LARGE"),
], ids=["header", "missing_channel", "order", "reversed_peaks", "peak_outside", "truncated", "oversize"])
def test_trace_errors(sample, code):
    with pytest.raises(ApiError) as caught:
        parse_trace(sample)
    assert caught.value.code == code


def imported(api):
    pid = project(api)
    rec = ok(add(api, pid, format="raw", text=REFERENCE), 201)["records"][0]
    return {"project_id": pid, "sequence_id": rec["id"], "revision": 1, "start": 3, "end": 25}


@pytest.mark.parametrize(("read", "direction", "kind", "ref_span", "read_span", "base"), [
    (WINDOW[:10] + "T" + WINDOW[10:], "forward", "insertion", [13, 13], [10, 11], "T"),
    (WINDOW[:12] + WINDOW[13:], "forward", "deletion", [15, 16], [12, 12], None),
    (reverse_complement(WINDOW[:10] + "T" + WINDOW[10:]), "reverse", "insertion", [13, 13], [12, 13], "T"),
    (reverse_complement(WINDOW[:12] + WINDOW[13:]), "reverse", "deletion", [15, 16], [9, 9], None),
    (reverse_complement(WINDOW[:11] + "N" + WINDOW[12:]), "reverse", "ambiguous", [14, 15], [10, 11], "N"),
    (reverse_complement(WINDOW[:11] + "T" + WINDOW[12:]), "reverse", "mismatch", [14, 15], [10, 11], "T"),
])
def test_align_indels_in_original_read_coordinates(tmp_path, read, direction, kind, ref_span, read_span, base):
    with client(tmp_path, False) as api:
        target = imported(api)
        report = ok(api.post(ALIGN, json={**target, "read": read, "phred": list(range(len(read)))}))
    assert report["orientation"] == direction
    assert not report["multiple_optimal_alignments"]
    assert report["reference"]["searched_interval"] == [3, 25]
    aligned = report["alignment"]
    assert aligned["read_span"] == [0, len(read)] and aligned["reference_span"] == [3, 25]
    assert aligned["counts"][kind] == 1 and len(aligned["differences"]) == 1
    difference, = aligned["differences"]
    assert difference["kind"] == kind
    assert difference["reference_span"] == ref_span and difference["read_span"] == read_span
    assert difference["read_base_in_reference_direction"] == base
    assert difference["phred"] == (read_span[0] if kind != "deletion" else None)


def test_no_alignment_ties_and_local_coverage(tmp_path):
    with client(tmp_path, False) as api:
        target = imported(api)
        none = ok(api.post(ALIGN, json={**target, "read": "NNNN"}))
        assert none["status"] == "no_alignment" and none["alignment"] is None
        repeated = ok(api.post(ALIGN, json={**target, "read": "G", "orientation": "forward"}))
        assert repeated["multiple_optimal_alignments"]
        both = ok(api.post(ALIGN, json={**target, "read": "AT"}))
        assert both["tied_orientations"] == ["forward", "reverse"] and both["multiple_optimal_alignments"]
        clipped = ok(api.post(ALIGN, json={**target, "read": "NNN" + WINDOW + "NN", "orientation": "forward"}))
        assert clipped["alignment"]["read_span"] == [3, 25]
        assert clipped["alignment"]["read_coverage_fraction"] == pytest.approx(len(WINDOW)/(len(WINDOW)+5))


def test_alignment_validates_project_revision_bounds_and_budget(tmp_path):
    with client(tmp_path, False) as api:
        target = imported(api)
        def error(overrides, expected_status, code):
            response = api.post(ALIGN, json={**target, "read": WINDOW, **overrides})
            assert response.status_code == expected_status
            assert response.json()["error"]["code"] == code
        error({"project_id": project(api)}, 404, "SEQUENCE_NOT_FOUND")
        error({"revision": 2}, 404, "SEQUENCE_NOT_FOUND")
        error({"end": 100}, 422, "INVALID_REFERENCE_REGION")
        error({"phred": [99]}, 422, "READ_QUALITY_LENGTH")
        error({"read": "A"*10001}, 413, "TRACE_TOO_LONG")
        other = ok(add(api, target["project_id"], format="raw", text="ACGT"*2000), 201)["records"][0]
        error({"sequence_id": other["id"], "start": 0, "end": 8000, "read": "A"*1000}, 413, "ALIGNMENT_TOO_LARGE")
