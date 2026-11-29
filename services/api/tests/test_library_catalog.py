"""Reference library contracts: archival versions contain no runnable sequence IDs."""
import sqlite3

import pytest
from Bio.Seq import Seq
from Bio.SeqFeature import SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord

from openmollab import library_catalog as library
from openmollab.backup import transfer
from openmollab.storage import Store, sha256
from test_backend import BASE, client, ok, project


def path(pid):
    return f"{BASE}/projects/{pid}/reference-library"


def payload(expected_version=0, text=">SAMPLE.1 A harmless test sequence\nAGTCAGTC\n", **overrides):
    return {"key": "test-catalog", "title": "Synthetic reference", "expected_version": expected_version,
            "format": "fasta", "text": text, **overrides}


@pytest.mark.contract
def test_versions_search_isolation_and_original(tmp_path):
    store = Store(tmp_path)
    with client(tmp_path, False) as c:
        pid, other = project(c), project(c)
        url = path(pid)
        source = payload()
        response = c.post(url, json=source)
        first = ok(response, 201)
        assert first["version"] == 1 and first["original_sha256"] == sha256(source["text"])
        assert store.get_blob(first["original_sha256"]) == source["text"].encode("utf-8")
        record_list = response.headers["location"]
        preview = ok(c.get(record_list))["items"][0]
        assert preview["accession"] == "SAMPLE.1" and preview["length"] == 8 and "sequence" not in preview
        assert c.post(url, json=source).status_code == 409
        second = ok(c.post(url, json=payload(1, ">NEXT.2 Other test\nACCT\n")), 201)
        assert second["version"] == 2 and second["original_sha256"] != first["original_sha256"]
        assert ok(c.get(url + "/test-catalog/versions"))["items"] == [second, first]
        assert ok(c.get(url, params={"q": "nExT.2"}))["items"][0]["latest_version"] == 2
        assert ok(c.get(url, params={"q": "SAMPLE.1"}))["total"] == 0
        assert ok(c.get(record_list, params={"q": "sAmPlE.1"}))["total"] == 1
        assert ok(c.get(record_list, params={"q": "%"}))["total"] == 0
        assert ok(c.get(path(other)))["total"] == 0
        for suffix in ("/test-catalog/versions", "/test-catalog/versions/1/records", "/test-catalog/versions/1/records/1"):
            assert c.get(path(other) + suffix).status_code == 404
        assert c.get(f"{url}/test-catalog/versions/1/records/9999999999999999999999").status_code == 422
        assert c.get(f"{BASE}/projects/{pid}/sequences").json()["total"] == 0
        with pytest.raises(sqlite3.IntegrityError), store.tx(write=True) as db:
            db.execute("UPDATE library_versions SET title='rewrite' WHERE project_id=?", (pid,))
        with pytest.raises(sqlite3.IntegrityError), store.tx(write=True) as db:
            db.execute("DELETE FROM library_records WHERE project_id=?", (pid,))

    backup, restored = tmp_path.parent / "backup", tmp_path.parent / "restored"
    transfer(tmp_path, backup)
    transfer(backup, restored, restoring=True)
    with client(restored, False) as c:
        assert ok(c.get(path(pid) + "/test-catalog/versions"))["items"] == [second, first]
        assert Store(restored).get_blob(first["original_sha256"]) == source["text"].encode("utf-8")


def test_genbank_plain_annotations_and_limits(tmp_path):
    seq = SeqRecord(Seq("ACGTTTAAAA"), id="TEST.1", description="Synthetic fixture")
    seq.annotations.update(molecule_type="DNA", topology="linear", organism="Synthetic")
    seq.features = [
        SeqFeature(SimpleLocation(1, 5, strand=1), type="misc_feature",
                   qualifiers={"label": ["Test site"], "translation": ["NNQQ"]})
    ]
    with client(tmp_path, False) as c:
        pid = project(c)
        url = path(pid)
        text = seq.format("genbank")
        res = c.post(url, json=payload(format="genbank", text=text))
        body = ok(res, 201)
        assert body["record_count"] == 1
        record_url = res.headers["location"] + "/1"
        detail = ok(c.get(record_url))
        assert detail["annotations"][0]["label"] == "Test site"
        assert detail["annotations"][0]["segments"][0]["start"] == 1
        assert detail["annotations"][0]["segments"][0]["end"] == 5
        assert detail["coordinates"] == "zero_based_half_open"
        assert detail["organism"] == "Synthetic" and detail["molecule_type"] == "DNA"
        assert "translation" not in detail["annotations"][0] and "qualifiers" not in detail["annotations"][0]
        assert "sequence" not in detail and "NNQQ" not in c.get(record_url).text
        assert ok(c.get(res.headers["location"], params={"q": "tEsT sItE"}))["total"] == 1
        assert c.post(url, json=payload(1, format="genbank", text=text.replace("//", ""))).status_code == 422
        too_many = "".join(f">rec{i}\nAGTC\n" for i in range(library.MAX_RECORDS + 1))
        assert c.post(url, json=payload(1, text=too_many)).status_code == 413
        too_wide = ">test " + "测" * (library.MAX_BYTES // 3) + "\nAC\n"
        assert c.post(url, json=payload(1, text=too_wide)).status_code == 413
        assert ok(c.get(url + "/test-catalog/versions"))["total"] == 1
        assert c.post(url, json=payload(key="foo/bar")).status_code == 422
        assert ok(c.patch(f"{BASE}/projects/{pid}", json={"expected_revision": 1, "archived": True}))["archived"]
        assert c.post(url, json=payload(1)).status_code == 409
        assert ok(c.get(record_url)) == detail
