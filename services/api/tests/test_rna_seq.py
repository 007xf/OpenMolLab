import gzip
import random
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pysam
import pytest

from openmollab import rna_seq
from openmollab.storage import ApiError


def make_fixture(root: Path):
    rng = random.Random(319)

    def seq(n):
        return "".join(rng.choices("ACGT", k=n))

    def rev(nt):
        return nt.translate(str.maketrans("ACGT", "TGCA"))[::-1]

    def reads(rows):
        return "".join(f"@{name}\n{nt}\n+\n{'I'*len(nt)}\n" for name, nt in rows).encode()

    a = seq(240) + seq(200) + "GT" + seq(496) + "AG" + seq(200) + seq(500)
    b = seq(1800) + a[1320:1620]
    root.mkdir(exist_ok=True)
    ref, gtf, read, left, right = (root / p for p in ("reference.fa", "annotation.gtf", "single.fq", "R1.fq", "R2.fq.gz"))
    ref.write_text(f">chrA\n{a}\n>chrB\n{b}\n", "ascii")
    gtf.write_text(
        '# Synthetic host-style two-contig annotation\n'
        'chrA\tfixture\texon\t241\t440\t.\t+\t.\tgene_id "A"; gene_name "Gene A"; transcript_id "A1";\n'
        'chrA\tfixture\texon\t941\t1140\t.\t+\t.\tgene_id "A"; gene_name "Gene A"; transcript_id "A1";\n'
        'chrA\tfixture\texon\t451\t925\t.\t+\t.\tgene_id "Intron";\n'
        'chrA\tfixture\texon\t301\t340\t.\t-\t.\tgene_id "Opposite";\n'
        'chrB\tfixture\texon\t101\t350\t.\t+\t.\tgene_id "B"; gene_name "Gene B";\n', "ascii")
    junction = a[380:440] + a[940:1000]
    read.write_bytes(reads([
        ("junction", junction), ("gene_b", b[190:310]), ("overlap", a[280:400]), ("unassigned", b[700:820]),
        ("repeat", a[1450:1570]), ("no_hit", "N"*120), ("intron_only", a[660:780]),
    ]))
    left.write_bytes(reads([("proper/1", junction), ("discordant/1", a[280:400]), ("partial/1", a[660:780])]))
    right.write_bytes(gzip.compress(reads([("proper/2", rev(a[1010:1130])), ("discordant/2", rev(b[190:310])),
                                                  ("partial/2", "N"*120)]), mtime=0))
    return ref, gtf, read, left, right



def _bam(tmp_path: Path, data: bytes):
    path = tmp_path / "output.bam"
    path.write_bytes(data)
    # The samtools subcommand exercises the BGZF/BAM format emitted by the workflow.
    assert pysam.quickcheck(str(path)) == ""
    with pysam.AlignmentFile(str(path), "rb") as source:
        assert source.header["HD"]["SO"] == "coordinate"
        assert list(source.references) == ["chrA", "chrB"]
        return list(source.fetch(until_eof=True))


def test_true_short_read_splice_counts_and_coordinate_sorted_bam(tmp_path):
    ref, annotation, reads, _, _ = make_fixture(tmp_path)
    report, binary = rna_seq.analyze(reads, ref, annotation)
    assert report["status"] == "rna_seq_complete"
    assert report["engine"]["preset"] == "splice:sr"
    assert report["summary"]["spliced_reads"] == 1
    assert report["summary"]["fragment_statuses"] == {"accepted": 5, "ambiguous": 1, "unmapped": 1}
    assert report["summary"]["gene_statuses"] == {"assigned": 3, "ambiguous_overlap": 1, "no_exonic_overlap": 1}
    assert {r["gene_id"]: r["fragment_count"] for r in report["gene_counts"]} == {"A": 1, "B": 1, "Intron": 1, "Opposite": 0}
    assert report["bam"] == {"format": "bam", "sorting": "coordinate", "records": 7,
                             "bytes": len(binary), "sha256": sha256(binary).hexdigest()}
    assert [s["role"] for s in report["sources"]] == ["read", "reference", "annotation"]
    assert [s["sha256"] for s in report["sources"]] == [
        sha256(source.read_bytes()).hexdigest() for source in (reads, ref, annotation)
    ]
    alignments = _bam(tmp_path, binary)
    positions = [(r.reference_id, r.reference_start) for r in alignments if not r.is_unmapped]
    assert positions == sorted(positions)
    assert len(alignments) == 7
    by_name = {r.query_name: r for r in alignments}
    spliced = by_name["junction"]
    assert spliced.get_blocks() == [(380, 440), (940, 1000)]
    assert spliced.cigarstring == "60M500N60M" and spliced.get_tag("NM") == 0
    assert spliced.get_tag("ts") == "+" and spliced.reference_name == "chrA"
    assert spliced.get_forward_sequence() == reads.read_text().splitlines()[1]
    assert by_name["no_hit"].is_unmapped and by_name["repeat"].mapping_quality == 0
    assert rna_seq.analyze(reads, ref, annotation) == (report, binary)


def test_read_pair_count_once_and_bam_mate_flags(tmp_path):
    ref, annotation, _, left, right = make_fixture(tmp_path)
    report, binary = rna_seq.analyze(left, ref, annotation, right)
    assert report["layout"] == "paired_end"
    assert report["summary"]["fragment_statuses"] == {"accepted": 1, "discordant_pair": 1, "partially_mapped": 1}
    assert report["summary"]["assigned_fragments"] == 1 and report["summary"]["read_count"] == 6
    assert {r["gene_id"]: r["fragment_count"] for r in report["gene_counts"]} == {"A": 1, "B": 0, "Intron": 0, "Opposite": 0}
    by_names = {(r.query_name, r.is_read1): r for r in _bam(tmp_path, binary)}
    proper1, proper2 = by_names["proper", True], by_names["proper", False]
    assert [proper1.flag, proper2.flag] == [99, 147]
    assert [proper1.template_length, proper2.template_length] == [750, -750]
    assert proper2.get_forward_sequence() == gzip.decompress(right.read_bytes()).decode().splitlines()[1]
    assert proper1.next_reference_start == proper2.reference_start == 1010
    assert proper2.next_reference_start == proper1.reference_start == 380
    assert by_names["partial", True].mate_is_unmapped and by_names["partial", False].is_unmapped
    assert not by_names["discordant", True].is_proper_pair and not by_names["discordant", False].is_proper_pair


@pytest.mark.parametrize(("strand", "expected"), [
    ("forward", {"A": 2, "B": 1, "Intron": 1, "Opposite": 0}),
    ("reverse", {"A": 0, "B": 0, "Intron": 0, "Opposite": 1}),
])
def test_strand_filter_is_relative_to_read_one_or_single(tmp_path, strand, expected):
    ref, annotation, reads, _, _ = make_fixture(tmp_path)
    report, _ = rna_seq.analyze(reads, ref, annotation, library_strand=strand)
    assert {row["gene_id"]: row["fragment_count"] for row in report["gene_counts"]} == expected


@pytest.mark.parametrize(("replacement", "message"), [
    (("chrA", "elsewhere"), "Invalid exon contig"),
    (("241\t440", "0\t440"), "outside"),
    (("241\t440", "241\t4000"), "outside"),
    (('gene_id "A";', 'gene "A";'), "missing gene_id"),
    (('gene_id "A";', 'gene_id "A"; gene_id "duplicate";'), "duplicated GTF"),
    (('941\t1140\t.\t+', '941\t1140\t.\t-'), "Inconsistent contig, strand or name"),
])
def test_annotation_rejects_mismatched_or_invalid_reference(tmp_path, replacement, message):
    ref, annotation, reads, _, _ = make_fixture(tmp_path)
    text = annotation.read_text().replace(*replacement)
    annotation.write_text(text)
    with pytest.raises(ApiError, match=message):
        rna_seq.analyze(reads, ref, annotation)


def test_deletions_and_introns_do_not_supply_exonic_evidence():
    annotated = rna_seq.Annotation(
        b'c\ttest\texon\t111\t112\t.\t+\t.\tgene_id "deletion";\n'
        b'c\ttest\texon\t114\t214\t.\t+\t.\tgene_id "intron";\n'
        b'c\ttest\texon\t216\t230\t.\t+\t.\tgene_id "exon";\n',
        {"c": 1000},
    )
    hit = SimpleNamespace(ctg="c", r_st=100, cigar=[(10, 0), (3, 2), (102, 3), (15, 0)])
    assert annotated.overlaps(hit, None) == {"exon"}


def test_mate_identity_and_explicit_size_boundary(tmp_path, monkeypatch):
    ref, annotation, reads, left, right = make_fixture(tmp_path)
    right.write_bytes(gzip.compress(gzip.decompress(right.read_bytes()).replace(b"discordant/2", b"other/2"), mtime=0))
    with pytest.raises(ApiError, match="Mate IDs"):
        rna_seq.analyze(left, ref, annotation, right)
    monkeypatch.setattr(rna_seq, "MAX_BAM_BYTES", 20)
    with pytest.raises(ApiError, match="BAM exceeds"):
        rna_seq.analyze(reads, ref, annotation)


def test_reference_gzip_snapshot_validates_and_hashes_original_bytes(tmp_path):
    src = tmp_path / "ref.fasta.gz"
    seq = b">ref1 comment\naac\n\nCg\n>ref2\nnN\n"
    encoded = gzip.compress(seq, mtime=0)
    src.write_bytes(encoded)
    snap = tmp_path / "ref.fasta"
    lengths, artifact = rna_seq._snapshot_reference(src, snap)
    assert lengths == {"ref1": 5, "ref2": 2}
    assert snap.read_bytes() == b">ref1\nAAC\nCG\n>ref2\nNN\n"
    assert artifact == {"role": "reference", "filename": src.name, "format": "fasta.gz",
                        "sha256": sha256(encoded).hexdigest(), "bytes": len(encoded), "expanded_bytes": len(seq)}


def test_reference_expansion_and_index_completeness_guards(tmp_path, monkeypatch):
    src = tmp_path / "wide.fasta.gz"
    src.write_bytes(gzip.compress(b">long\n" + b"ACGT\n" * 400, mtime=0))
    monkeypatch.setattr(rna_seq, "REFERENCE_LIMIT", 1_000)
    assert src.stat().st_size < rna_seq.REFERENCE_LIMIT
    with pytest.raises(ApiError, match="expanded RNA reference"):
        rna_seq._snapshot_reference(src, tmp_path / "wide.fasta")
    index = SimpleNamespace(seq_names=["local"], seq=lambda n, lo, hi: "A")
    with pytest.raises(ApiError, match="complete FASTA"):
        rna_seq._require_complete_index(index, {"local": 1, "missing": 1})
    index.seq = lambda n, lo, hi: "AG"
    with pytest.raises(ApiError, match="complete FASTA"):
        rna_seq._require_complete_index(index, {"local": 1})


def test_streamed_gzip_annotation_keeps_source_digest_and_rejects_overflow(tmp_path, monkeypatch):
    ref, annotation, reads, _, _ = make_fixture(tmp_path)
    expected, _ = rna_seq.analyze(reads, ref, annotation)
    original = annotation.read_bytes()
    gtf = tmp_path / "annotation.gtf.gz"
    compressed = gzip.compress(original, mtime=0)
    gtf.write_bytes(compressed)
    actual, _ = rna_seq.analyze(reads, ref, gtf)
    assert actual["gene_counts"] == expected["gene_counts"]
    assert actual["sources"][2] == {"role": "annotation", "filename": "annotation.gtf.gz", "format": "gtf.gz",
                                    "sha256": sha256(compressed).hexdigest(), "bytes": len(compressed),
                                    "expanded_bytes": len(original)}
    monkeypatch.setattr(rna_seq, "GTF_LIMIT", len(compressed) + 1)
    with pytest.raises(ApiError, match="expanded RNA annotation"):
        rna_seq.analyze(reads, ref, gtf)


def test_native_merged_calls_keep_reverse_clip_orientation_and_low_mapq():
    header = pysam.AlignmentHeader.from_references(["chr"], [3000])
    primary = pysam.AlignedSegment.fromstring(
        "q1\t16\tchr\t301\t0\t3S55M500N58M4S\t*\t0\t0\t" + "A"*120 + "\t" + "I"*120 + "\tNM:i:2\tts:A:-", header,
    )
    secondary = pysam.AlignedSegment.fromstring(
        "q1\t256\tchr\t1001\t0\t120M\t*\t0\t0\t*\t*\tNM:i:2", header,
    )
    status, hit = rna_seq._native_call(iter([primary, secondary]), 120, 20)
    assert status == "ambiguous" and hit is not None
    assert (hit.ctg, hit.r_st, hit.strand, hit.q_st, hit.q_en) == ("chr", 300, -1, 4, 117)
    assert (hit.cigar, hit.NM, hit.trans_strand) == ([(55, 0), (500, 3), (58, 0)], 2, -1)


def test_rna_reference_cache_is_content_addressed_and_repairs_damage(tmp_path, monkeypatch):
    ref, gtf, reads, _, _ = make_fixture(tmp_path)
    cache = tmp_path / "indices"
    first, build = rna_seq.analyze_to_files(reads, ref, gtf, output_bam=tmp_path / "first.bam", index_cache=cache)
    assert build["reference_index"]["status"] == "built"
    cached = next(cache.glob("*.mmi"))
    expected_digest = sha256(cached.read_bytes()).hexdigest()
    assert build["reference_index"]["sha256"] == expected_digest
    before_write = cached.stat().st_mtime_ns
    with monkeypatch.context() as m:
        def unexpected_snapshot(*args):
            pytest.fail("A verified cache hit rebuilt the reference snapshot")
        m.setattr(rna_seq, "_snapshot_reference", unexpected_snapshot)
        second, hit = rna_seq.analyze_to_files(reads, ref, gtf, output_bam=tmp_path / "second.bam", index_cache=cache)
    assert hit["reference_index"]["status"] == "hit"
    assert first == second and cached.stat().st_mtime_ns == before_write
    assert (tmp_path / "first.bam").read_bytes() == (tmp_path / "second.bam").read_bytes()
    cached.write_bytes(b"damaged index")
    repaired, rebuilt = rna_seq.analyze_to_files(reads, ref, gtf, output_bam=tmp_path / "repaired.bam", index_cache=cache)
    assert rebuilt["reference_index"]["status"] == "built"
    assert repaired == first
    assert sha256(cached.read_bytes()).hexdigest() == expected_digest
    with ref.open("ab") as file:
        file.write(b"\n")
    changed, different = rna_seq.analyze_to_files(reads, ref, gtf, output_bam=tmp_path / "changed.bam", index_cache=cache)
    assert different["reference_index"]["status"] == "built"
    assert different["reference_index"]["key"] != build["reference_index"]["key"]
    assert changed["sources"][1]["sha256"] != first["sources"][1]["sha256"]


def test_rna_outputs_are_atomic_and_concurrent_cache_builds_once(tmp_path, monkeypatch):
    ref, gtf, reads, _, _ = make_fixture(tmp_path)
    cache = tmp_path / "indices"
    monkeypatch.setattr(rna_seq, "MAX_BAM_BYTES", 20)

    def run(n):
        return rna_seq.analyze_to_files(reads, ref, gtf, output_bam=tmp_path / f"bam{n}.bam", index_cache=cache)

    with ThreadPoolExecutor(2) as jobs:
        first, second = jobs.map(run, range(2))
    assert first[0] == second[0]
    assert {first[1]["reference_index"]["status"], second[1]["reference_index"]["status"]} == {"built", "hit"}
    assert len(list(cache.glob("*.mmi"))) == 1
    with pytest.raises(ApiError, match="new output BAM"):
        run(0)
    invalid = tmp_path / "invalid.fq"
    invalid.write_bytes(reads.read_bytes() + b"@bad\nACGT\n+\n")
    abandoned = tmp_path / "abandoned.bam"
    with pytest.raises(ApiError, match="Truncated"):
        rna_seq.analyze_to_files(invalid, ref, gtf, output_bam=abandoned, index_cache=cache)
    assert not abandoned.exists()
    assert not list(tmp_path.glob(".openmollab-rna-output-*"))


def test_rna_native_cached_multipart_aligns_across_global_parts(tmp_path, monkeypatch):
    from openmollab import __version__

    repo_root = Path(__file__).resolve().parents[3]
    candidates = (
        repo_root / "OpenMolLab.app/Contents/Resources/Tools/minimap2",
        repo_root / f"OpenMolLab {__version__} Dev.app/Contents/Resources/Tools/minimap2",
        repo_root / "OpenMolLab 0.13.1 Dev.app/Contents/Resources/Tools/minimap2",
    )
    native = next((p for p in candidates if p.is_file()), None)
    if native is None:
        pytest.skip("Minimap2 native executable not present in this source checkout")
    monkeypatch.setenv("OPENMOLLAB_MINIMAP2", str(native))
    monkeypatch.setattr(rna_seq, "INDEX_BATCH", "1k")
    monkeypatch.setattr(rna_seq, "SMALL_REFERENCE_LIMIT", 1_000)
    ref, gtf, reads, _, _ = make_fixture(tmp_path)
    bare, _ = rna_seq.analyze_to_files(reads, ref, gtf, output_bam=tmp_path / "none.bam")
    first, build = rna_seq.analyze_to_files(reads, ref, gtf, output_bam=tmp_path / "first.bam", index_cache=tmp_path / "indices")
    again, hit = rna_seq.analyze_to_files(reads, ref, gtf, output_bam=tmp_path / "again.bam", index_cache=tmp_path / "indices")
    assert bare == first == again
    assert build["reference_index"]["status"] == "built" and hit["reference_index"]["status"] == "hit"
    assert hit["reference_index"]["mode"] == "multipart"
    with pysam.AlignmentFile(str(tmp_path / "again.bam"), "rb") as parsed:
        rows = {row.query_name: row for row in parsed.fetch(until_eof=True)}
        assert rows["junction"].cigarstring == "60M500N60M"
        assert rows["repeat"].mapping_quality == 0
