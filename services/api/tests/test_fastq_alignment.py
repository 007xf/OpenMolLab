import gzip
import io
import random
from hashlib import sha256
from pathlib import Path

import pytest

from openmollab import fastq_alignment
from openmollab.storage import ApiError


def _put(folder: Path, filename: str, data: bytes) -> Path:
    result = folder / filename
    result.write_bytes(data)
    return result


def _fastq(rows: list[tuple[str, str]]) -> bytes:
    return "".join(f"@{name}\n{sequence}\n+\n{'I' * len(sequence)}\n" for name, sequence in rows).encode()


def _rev(sequence):
    return sequence.translate(str.maketrans("ACGT", "TGCA"))[::-1]


@pytest.fixture
def inputs(tmp_path):
    rng = random.Random(149)
    candidate = "".join(rng.choices("ACGT", k=4400))
    alternate = "".join(rng.choices("ACGT", k=3100))
    repeated = candidate[3000:3320]
    reference = _put(tmp_path, "reference.fa", f">chrA benign synthetic\n{candidate}\n>chrB\n{alternate}{repeated}\n".encode())
    return reference, candidate, alternate


def test_short_mapper_counts_and_classifications(tmp_path, inputs):
    reference, a, b = inputs
    bed = _put(tmp_path, "features.bed", b"chrA\t25\t240\tMarker_A\nchrA\t300\t440\tMarker_A\nchrA\t545\t785\tMarker_B\nchrA\t650\t775\tMarker_C\n")
    records = [
        ("forward", a[105:225]),
        ("reverse", _rev(a[305:425])),
        ("overlap", a[650:770]),
        ("different_ref", b[800:920]),
        ("repeat", a[3050:3170]),
        ("no_hit", "N" * 120),
    ]
    reads = _put(tmp_path, "reads.fq", _fastq(records))
    report = fastq_alignment.analyze(reads, reference, features_path=bed)
    assert report["engine"] == {"name": "minimap2", "version": "2.30", "preset": "sr"}
    assert report["summary"]["fragment_statuses"] == {"counted": 4, "ambiguous": 1, "unmapped": 1}
    assert report["summary"]["feature_statuses"] == {"assigned": 2, "ambiguous_overlap": 1, "no_overlap": 1}
    assert {row["feature_id"]: row["fragment_count"] for row in report["feature_counts"]} == {"Marker_A": 2, "Marker_B": 0, "Marker_C": 0}
    assert {row["contig"]: row["fragment_count"] for row in report["contig_counts"]} == {"chrA": 3, "chrB": 1}
    assert (report["alignments"][0]["start"], report["alignments"][0]["end"], report["alignments"][0]["cigar"]) == (105, 225, "120M")
    assert report["alignments"][1]["strand"] == "-"
    assert report["alignments"][-1]["contig"] is None and report["alignments"][-1]["strand"] is None
    assert report["sources"][0]["sha256"] == sha256(reads.read_bytes()).hexdigest()
    assert report["sources"][1]["sha256"] == sha256(reference.read_bytes()).hexdigest()
    assert report["sources"][2]["sha256"] == sha256(bed.read_bytes()).hexdigest()


def test_pair_counts_once_and_keeps_source_provenance(tmp_path, inputs):
    reference, a, b = inputs
    f = _put(tmp_path, "reads1.fq", _fastq([("one/1", a[105:225]), ("two/1", a[400:520]), ("three/1", a[800:920])]))
    gdata = gzip.compress(_fastq([("one/2", _rev(a[270:390])), ("two/2", _rev(b[650:770])), ("three/2", "N" * 120)]), mtime=0)
    g = _put(tmp_path, "reads2.fq.gz", gdata)
    report = fastq_alignment.analyze(f, reference, g, max_alignment_rows=2)
    summary = report["summary"]
    assert summary["fragment_count"] == 3 and summary["read_count"] == 6 and summary["counted_fragments"] == 1
    assert summary["fragment_statuses"] == {"counted": 1, "discordant_pair": 1, "partially_mapped": 1}
    assert report["warnings"] == ["ALIGNMENT_ROWS_TRUNCATED"] and len(report["alignments"]) == 2
    assert [row["mate"] for row in report["alignments"]] == [1, 2]
    assert report["sources"][1]["format"] == "fastq.gz" and report["sources"][1]["sha256"] == sha256(gdata).hexdigest()
    assert sum(row["fragment_count"] for row in report["contig_counts"]) == 1


def test_pair_mismatch_and_bad_reference_feature_coordinate(tmp_path, inputs):
    reference, a, _ = inputs
    left = _put(tmp_path, "left.fq", _fastq([("same/1", a[100:220])]))
    right = _put(tmp_path, "right.fq", _fastq([("different/2", _rev(a[300:420]))]))
    with pytest.raises(ApiError, match="Mate IDs"):
        fastq_alignment.analyze(left, reference, right)
    wrong = _put(tmp_path, "duplicate.fa", b">duplicate\nACGT\n>duplicate\nACGT\n")
    with pytest.raises(ApiError, match="duplicate reference"):
        fastq_alignment.analyze(left, wrong)
    invalid = _put(tmp_path, "invalid.bed", b"chrA\t0\t999999\tmarker\n")
    with pytest.raises(ApiError, match="outside"):
        fastq_alignment.analyze(left, reference, features_path=invalid)


def test_cigar_feature_assignment_excludes_deletions():
    from types import SimpleNamespace

    data = io.BytesIO(b"chrA\t109\t111\texcluded\nchrA\t120\t130\tcounted\n")
    features = fastq_alignment.FeatureIndex(data.getvalue(), {"chrA": 1000})
    hit = SimpleNamespace(ctg="chrA", r_st=100, cigar=[(9,0),(11,2),(10,0)])
    assert features.overlaps(hit) == {"counted"}
