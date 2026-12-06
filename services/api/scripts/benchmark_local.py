"""Measure local API transfer/inspection & vectorized large-sequence hotspots."""
from __future__ import annotations

import argparse
import json
import platform
import random
import resource
import statistics
import subprocess
import sys
import tempfile
import tracemalloc
from pathlib import Path
from time import perf_counter

from fastapi.testclient import TestClient

from openmollab import (
    codon_opt,
    engines,
    fastq_qc,
    msa,
    orfs_restriction,
    references,
    thermo,
)
from openmollab.app import create_app
from openmollab.storage import Store


def measured(call, expected, *args, **kwargs):
    start = perf_counter()
    response = call(*args, **kwargs)
    elapsed = round((perf_counter() - start) * 1000, 2)
    if response.status_code != expected:
        raise RuntimeError(f"Expected {expected}, got {response.status_code}")
    return elapsed, response.json()


def _benchmark_hotspots(tmp_dir: Path) -> dict:
    rng = random.Random(42)
    seq_100k = "".join(rng.choices("ACGT", k=100_000))
    # Inject deterministic direct + inverted repeat and 2-mismatch primer site
    direct = "GCTAGCTAGGCTAGCTAGCTAA"
    seq_100k = seq_100k[:5000] + direct + seq_100k[5000 + len(direct):50000] + direct + seq_100k[50000 + len(direct):]
    primer = "ATGGCTAGCAAAGGAGAAGA"
    mut_site = "ATGGCTAGCAAGGGAGACGA"
    seq_100k = seq_100k[:75000] + mut_site + seq_100k[75000 + len(mut_site):]

    t0 = perf_counter()
    rep_hits = codon_opt.find_repeats(seq_100k)
    rep_ms = round((perf_counter() - t0) * 1000, 2)

    t1 = perf_counter()
    mm_hits = engines.find_mismatched_positions(seq_100k, primer, len(seq_100k) - len(primer) + 1, 2)
    mm_ms = round((perf_counter() - t1) * 1000, 2)

    fasta_path = tmp_dir / "bench_panel.fa"
    fasta_path.write_text("".join(f">chr_{i}\n{seq_100k[:25000]}\n" for i in range(40)), encoding="utf-8")
    t2 = perf_counter()
    filtered = references.load_panel_sequences(fasta_path, needed_subjects={"chr_3", "chr_27"})
    ref_ms = round((perf_counter() - t2) * 1000, 2)

    return {
        "sequence_bp": len(seq_100k),
        "find_repeats_ms": rep_ms,
        "find_repeats_hits": len(rep_hits),
        "pigeonhole_2mm_ms": mm_ms,
        "pigeonhole_2mm_hits": len(mm_hits),
        "streaming_ref_1mb_filtered_ms": ref_ms,
        "streaming_ref_loaded_records": len(filtered),
    }


def _time_and_mem(fn, *, repeats: int = 1) -> dict:
    """Measure clean wall-clock latency first (without tracemalloc), then peak Python allocation."""
    times: list[float] = []
    for _ in range(repeats):
        t0 = perf_counter()
        fn()
        times.append((perf_counter() - t0) * 1000.0)
    tracemalloc.start()
    fn()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "wall_ms": round(statistics.median(times), 2),
        "peak_mib": round(peak / (1024.0 * 1024.0), 3),
    }


def _benchmark_full_suite(tmp_dir: Path) -> dict:
    # 1. CLI cold startup (3 runs)
    cli_times: list[float] = []
    for _ in range(3):
        t0 = perf_counter()
        subprocess.run(
            [sys.executable, "-m", "openmollab.cli", "--help"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        cli_times.append((perf_counter() - t0) * 1000.0)

    # 2. Deterministic biological fixtures
    rng = random.Random(2026)
    oligo_90 = "".join(rng.choices("ACGT", k=90))
    oligo_130 = "".join(rng.choices("ACGT", k=130))
    egfp = (
        "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTLTYGVQCFSRYPDHMKQHDFFKSAMPEGYV"
        "QERTIFFKDDGNYKTRAEVKFEGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTP"
        "IGDGPVLLPDNHYLSTQSALSKDPNEKRDHMVLLEFVTAAGITLGMDELYK*"
    )
    base_720 = "".join(rng.choices("ACGT", k=720))
    msa_entries: list[msa.MSASequenceEntry] = []
    for k in range(6):
        chars = list(base_720)
        for pos in rng.sample(range(720), 18):
            chars[pos] = rng.choice([b for b in "ACGT" if b != chars[pos]])
        if k % 2 == 1:
            del chars[100 + k * 20 : 103 + k * 20]
        msa_entries.append(msa.MSASequenceEntry(name=f"seq_{k}", sequence="".join(chars)))

    seq_10k = "".join(rng.choices("ACGT", k=10_000))
    fq_path = tmp_dir / "bench_50k.fastq"
    fq_seq = "".join(rng.choices("ACGT", k=150))
    fq_qual = "I" * 150
    fq_path.write_text("".join(f"@read_{i}\n{fq_seq}\n+\n{fq_qual}\n" for i in range(50_000)), encoding="utf-8")

    # 3. SQLite throughput
    db_root = tmp_dir / "sqlite_bench"
    store = Store(db_root)
    store.initialize()
    t_w = perf_counter()
    for i in range(50):
        with store.tx(write=True) as db:
            db.execute(
                "INSERT INTO projects(id,name,description,created_at) VALUES (?,?,?,?)",
                (f"p{i}", f"Proj {i}", "", "2026-01-01T00:00:00Z"),
            )
    sqlite_50w_ms = round((perf_counter() - t_w) * 1000.0, 2)

    t_r = perf_counter()
    for _ in range(200):
        with store.tx() as db:
            db.execute("SELECT count(*) FROM projects").fetchone()
    sqlite_200r_ms = round((perf_counter() - t_r) * 1000.0, 2)

    return {
        "cli_help_cold_ms": round(statistics.median(cli_times), 2),
        "sqlite_50_writes_ms": sqlite_50w_ms,
        "sqlite_200_reads_ms": sqlite_200r_ms,
        "thermo_mfe_90bp": _time_and_mem(lambda: thermo.fold_dna_mfe(oligo_90), repeats=1),
        "thermo_mfe_130bp": _time_and_mem(lambda: thermo.fold_dna_mfe(oligo_130), repeats=1),
        "codon_opt_egfp_239aa": _time_and_mem(
            lambda: codon_opt.optimize_codons(
                codon_opt.CodonOptimizeInput(
                    protein_sequence=egfp,
                    host="ecoli",
                    avoid_enzymes=["EcoRI", "BamHI", "BsaI"],
                )
            ),
            repeats=1,
        ),
        "msa_progressive_6x720": _time_and_mem(
            lambda: msa.align_multiple_sequences(
                msa.MSAInput(sequences=msa_entries, engine="progressive")
            ),
            repeats=1,
        ),
        "fastq_qc_50k_150bp": _time_and_mem(lambda: fastq_qc.analyze(fq_path), repeats=1),
        "orf_10kb_circular": _time_and_mem(
            lambda: orfs_restriction.find_orfs_in_sequence(seq_10k, topology="circular", min_aa=50),
            repeats=3,
        ),
        "restriction_10kb": _time_and_mem(
            lambda: orfs_restriction.analyze_restriction(seq_10k, topology="circular"),
            repeats=3,
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="Include full CLI/bio-compute/FASTQ/SQLite benchmark suite.")
    args = parser.parse_args()

    with (
        tempfile.TemporaryDirectory(prefix="openmollab-bench-") as tmp,
        TestClient(
            create_app(Path(tmp), "synthetic-benchmark-only", start_worker=False),
            base_url="http://localhost",
            headers={"Authorization": "Bearer synthetic-benchmark-only"},
        ) as client,
    ):
        _, project = measured(client.post, 201, "/api/v1/projects", json={"name": "Capacity fixture"})
        rows = []
        for n in (4000, 200000, 1500000):
            sequence = ("ACGT" * ((n + 3) // 4))[:n]
            target = f"/api/v1/projects/{project['id']}/sequences/import"
            imported, batch = measured(client.post, 201, target, json={"format": "raw", "text": sequence})
            record = batch["records"][0]
            path = f"/api/v1/sequences/{record['id']}/inspect"
            inspected, result = measured(client.post, 200, path, json={"start": 0, "end": n, "search": "ACGT"})
            assert result["length"] == n and result["search"]["truncated"]
            rows.append(
                {
                    "length_bp": n,
                    "import_ms": imported,
                    "inspect_ms": inspected,
                    "process_peak_rss_raw": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                }
            )
        hotspots = _benchmark_hotspots(Path(tmp))
        payload: dict = {
            "platform": platform.platform(),
            "rss_unit": "bytes" if platform.system() == "Darwin" else "KiB",
            "scope": "in-process synthetic import/inspection + vectorized hotspot benchmarks",
            "samples": rows,
            "hotspots": hotspots,
        }
        if args.full:
            payload["full_suite"] = _benchmark_full_suite(Path(tmp))
        print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
