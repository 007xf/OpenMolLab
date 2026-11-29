"""Measure local API transfer/inspection & vectorized large-sequence hotspots."""
import json
import platform
import random
import resource
import tempfile
from pathlib import Path
from time import perf_counter

from fastapi.testclient import TestClient

from openmollab import codon_opt, engines, references
from openmollab.app import create_app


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
        rows.append({"length_bp": n, "import_ms": imported, "inspect_ms": inspected,
                     "process_peak_rss_raw": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
    hotspots = _benchmark_hotspots(Path(tmp))
    print(json.dumps({"platform": platform.platform(), "rss_unit": "bytes" if platform.system() == "Darwin" else "KiB",
                      "scope": "in-process synthetic import/inspection + vectorized hotspot benchmarks",
                      "samples": rows, "hotspots": hotspots}, indent=2))
