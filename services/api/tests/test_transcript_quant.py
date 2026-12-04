"""Numerical and failure-boundary checks using only generated transcript sequences."""
import gzip
import hashlib
import random

import pytest

from openmollab import transcript_quant
from openmollab.storage import ApiError

pytestmark = pytest.mark.real_engine


@pytest.fixture
def transcript_fixture(tmp_path):
    rng = random.Random(20261204)

    def bases(size):
        return "".join(rng.choices("ACGT", k=size))

    shared = bases(240)
    a, b, c = shared + bases(240), shared + bases(240), bases(480)
    reference = tmp_path / "transcripts.fa"
    reference.write_text(f">txA\n{a}\n>txB\n{b}\n>txC\n{c}\n>txD\n{c}\n")
    annotation = tmp_path / "transcript-to-gene.tsv"
    annotation.write_text("transcript_id\tgene_id\tgene_name\n"
                          "txA\tG1\tGene A\ntxB\tG2\tGene B\ntxC\tG3\tGene C\ntxD\tG3\tGene C\n")
    return reference, annotation, a, b, c, shared


def write_reads(path, reads, mate=None):
    suffix = f"/{mate}" if mate else ""
    data = "".join(f'@r{i}{suffix}\n{read}\n+\n{"I" * len(read)}\n' for i, read in enumerate(reads)).encode("ascii")
    path.write_bytes(gzip.compress(data, mtime=0) if path.suffix == ".gz" else data)
    return path


def revcomp(sequence):
    return sequence.translate(str.maketrans("ACGT", "TGCA"))[::-1]


def test_shared_fragments_conserve_abundance_and_flag_nonidentified_transcripts(tmp_path, transcript_fixture):
    reference, annotation, a, b, c, shared = transcript_fixture
    reads = write_reads(tmp_path / "reads.fastq.gz", [a[260:332], a[360:432], b[285:357], shared[50:122],
                                                    shared[100:172], shared[140:212], c[105:177], c[205:277], "N" * 72])
    result = transcript_quant.analyze(reads, reference, annotation)
    assert result == transcript_quant.analyze(reads, reference, annotation)
    assert result["status"] == "transcript_quant_complete"
    assert result["layout"] == "single"
    assert result["summary"]["fragment_statuses"] == {"unique": 3, "multiple": 5, "unmapped": 1}
    assert result["summary"]["equivalence_classes"] == 4
    assert result["summary"]["em_converged"]
    assert result["summary"]["fragment_length_source"] == "aligned_read_length_proxy"
    assert result["summary"]["mean_fragment_length"] == 72
    assert result["summary"]["transcripts_without_unique_evidence"] == 2
    assert "EXPRESSED_TRANSCRIPTS_WITHOUT_UNIQUE_EVIDENCE" in result["warnings"]
    assert result["sources"][0]["sha256"] == hashlib.sha256(reads.read_bytes()).hexdigest()
    rows = result["transcripts"]
    assert [row["transcript_id"] for row in rows] == ["txA", "txB", "txC", "txD"]
    assert [row["identifiable"] for row in rows] == [True, True, False, False]
    assert [row["effective_length"] for row in rows] == [409] * 4
    # Equal effective lengths preserve the 2:1 unique-read ratio when allocating the three shared reads.
    # The two identical transcripts share their two reads under the symmetric initialization.
    assert [row["estimated_fragments"] for row in rows] == pytest.approx([4, 2, 1, 1], abs=2e-5)
    assert [row["tpm"] for row in rows] == pytest.approx([500_000, 250_000, 125_000, 125_000], abs=2)
    assert sum(row["estimated_fragments"] for row in rows) == pytest.approx(8)
    assert sum(row["tpm"] for row in rows) == pytest.approx(1_000_000)
    assert result["genes"][2] == {"gene_id": "G3", "gene_name": "Gene C", "estimated_fragments": 2, "tpm": 250_000}


def test_paired_reads_resolve_shared_mate_and_mean_uses_observed_span(tmp_path, transcript_fixture):
    reference, annotation, a, _, _, shared = transcript_fixture
    first = write_reads(tmp_path / "read1.fastq", [shared[30:102]] * 2, mate=1)
    second = write_reads(tmp_path / "read2.fastq", [revcomp(a[350:422]), a[350:422]], mate=2)
    result = transcript_quant.analyze(first, reference, annotation, second)
    assert result["layout"] == "paired"
    assert result["summary"]["fragment_statuses"] == {"unique": 1, "discordant": 1}
    assert result["summary"]["mean_fragment_length"] == 392
    assert result["summary"]["observed_pair_spans"] == 1
    assert result["summary"]["fragment_length_source"] == "concordant_pair_span"
    assert result["transcripts"][0]["effective_length"] == 89
    assert result["transcripts"][0]["estimated_fragments"] == 1
    short = transcript_quant.analyze(first, reference, annotation, second, max_fragment_bases=391)
    assert short["status"] == "partial_analysis"
    assert short["summary"]["fragment_statuses"] == {"discordant": 2}


def test_effective_length_adjusts_tpm_and_strand_is_enforced(tmp_path, transcript_fixture):
    reference, annotation, a, b, c, _ = transcript_fixture
    reference.write_text(f">txA\n{a}\n>txB\n{b}{'N' * 120}\n>txC\n{c}\n>txD\n{c}\n")
    reads = write_reads(tmp_path / "reads.fastq", [a[260:332], b[285:357], revcomp(a[360:432])])
    result = transcript_quant.analyze(reads, reference, annotation, strand="forward", mean_fragment_length=100)
    assert result["summary"]["fragment_statuses"] == {"unique": 2, "wrong_strand": 1}
    assert result["summary"]["fragment_length_source"] == "provided"
    a_result, b_result = result["transcripts"][:2]
    assert a_result["effective_length"] == 381
    assert b_result["effective_length"] == 501
    assert a_result["estimated_fragments"] == b_result["estimated_fragments"] == 1
    assert a_result["tpm"] == pytest.approx(1_000_000 * 501 / (381 + 501))
    assert b_result["tpm"] == pytest.approx(1_000_000 * 381 / (381 + 501))


def test_cap_excludes_fragments_instead_of_arbitrarily_allocating_to_reported_hits(tmp_path, transcript_fixture):
    reference, annotation, a, *_ = transcript_fixture
    reference.write_text("".join(f">tx{i}\n{a}\n" for i in range(80)))
    annotation.write_text("".join(f"tx{i}\tG\n" for i in range(80)))
    reads = write_reads(tmp_path / "reads.fastq", [a[50:122]])
    result = transcript_quant.analyze(reads, reference, annotation)
    assert result["status"] == "partial_analysis"
    assert result["summary"]["fragment_statuses"] == {"alignment_cap": 1}
    assert "FRAGMENTS_EXCLUDED_AT_ALIGNMENT_REPORTING_CAP" in result["warnings"]
    assert all(row["estimated_fragments"] == row["tpm"] == 0 for row in result["transcripts"])


def test_malformed_mates_and_incomplete_annotations_fail(tmp_path, transcript_fixture):
    reference, annotation, a, *_ = transcript_fixture
    reads = write_reads(tmp_path / "first.fastq", [a[260:332]], mate=1)
    wrong = write_reads(tmp_path / "second.fastq", [a[260:332]], mate=1)
    with pytest.raises(ApiError, match="mate roles"):
        transcript_quant.analyze(reads, reference, annotation, wrong)
    with pytest.raises(ApiError, match="separate FASTQ"):
        transcript_quant.analyze(reads, reference, annotation, reads)
    annotation.write_text("txA\tG1\n")
    with pytest.raises(ApiError, match="Every transcript") as error:
        transcript_quant.analyze(reads, reference, annotation)
    assert error.value.code == "INVALID_TRANSCRIPT_QUANT"
