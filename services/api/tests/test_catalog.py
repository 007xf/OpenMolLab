import pytest

from test_backend import BASE, client, ok, project, wait


@pytest.mark.contract
def test_reviewed_catalog_lookup_and_import(tmp_path):
    with client(tmp_path, False) as c:
        pid = project(c)
        items = ok(c.get(f"{BASE}/references/catalog", params={"q": "actb", "organism": "homo sapiens"}))["items"]
        assert len(items) == 1
        actb = items[0]
        assert actb["accession"] == "NM_001101.5"
        assert actb["exon_boundaries"] == [78, 207, 447, 886, 1068]
        assert "sequence" not in actb
        assert ok(c.get(f"{BASE}/references/catalog/nm_001101.5")) == actb
        assert c.get(f"{BASE}/references/catalog/NM_001101").status_code == 404
        path = f"{BASE}/projects/{pid}/sequences/from-catalog/{actb['accession']}"
        assert c.post(path, json={"expected_sha256": "0" * 64}).status_code == 409
        saved = ok(c.post(path, json={"expected_sha256": actb["sha256"]}), 201)["records"][0]
        assert saved["sha256"] == actb["sha256"]
        assert saved["source"]["accession_version"] == actb["accession"]
        assert [item["segments"][0]["end"] for item in saved["features"][:-1]] == actb["exon_boundaries"]
        source = c.get(f"{BASE}/sequences/{saved['id']}/export?format=original")
        assert source.status_code == 200 and b"DNA representation" in source.content


@pytest.mark.contract
def test_junction_not_available_without_reviewed_exons(tmp_path):
    with client(tmp_path, False) as c:
        pid = project(c)
        seq = ok(c.post(f"{BASE}/projects/{pid}/sequences/from-catalog/NM_001179927.1", json={}), 201)["records"][0]
        design = {"project_id": pid, "template": {"sequence_id": seq["id"], "revision": 1},
                  "parameters": {"profile": "short-qpcr-v1", "require_exon_junction": True}}
        reply = c.post(f"{BASE}/primers/design", json=design)
        assert reply.status_code == 422
        assert reply.json()["error"]["code"] == "INVALID_DESIGN_TARGET"
        design["parameters"]["profile"] = "standard-pcr-v1"
        assert c.post(f"{BASE}/primers/design", json=design).status_code == 422


@pytest.mark.real_engine
def test_actual_primer3_junction_evidence(tmp_path):
    with client(tmp_path) as c:
        pid = project(c)
        accession = "NM_001101.5"
        seq = ok(c.post(f"{BASE}/projects/{pid}/sequences/from-catalog/{accession}", json={}),
                 201)["records"][0]
        design = {"project_id": pid, "template": {"sequence_id": seq["id"], "revision": 1},
                  "parameters": {"profile": "short-qpcr-v1", "require_exon_junction": True}}
        job = wait(c, ok(c.post(f"{BASE}/primers/design", json=design), 202))
        run = ok(c.get(f"{BASE}/runs/{job['run_id']}"))
        report = run["result"]
        assert report["transcript_annotation"]["sha256"] == run["input"]["expected_annotation_sha256"]
        assert "GENOMIC_DNA_BACKGROUND_NOT_CHECKED" in report["evidence"]["warnings"]
        candidates = ok(c.get(f"{BASE}/runs/{job['run_id']}/candidates"))["items"]
        assert candidates
        for candidate in candidates:
            evidence = candidate["exon_junction_evidence"]
            assert evidence
            for item in evidence:
                primer = candidate[item["primer"]]
                assert primer["start"] < item["boundary"] < primer["end"]
                assert item["five_prime_bases"] + item["three_prime_bases"] == primer["length_bp"]
