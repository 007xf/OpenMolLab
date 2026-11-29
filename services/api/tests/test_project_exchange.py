import json

import pytest

from openmollab.storage import canonical, sha256
from test_backend import BASE, add, client, ok, project

pytestmark = pytest.mark.contract
HEADERS = {"Content-Type":"application/octet-stream"}


def pack(c, pid):
    r = c.get(f"{BASE}/projects/{pid}/sequence-package")
    assert r.status_code == 200, r.text
    assert sha256(r.content) == r.headers["x-content-sha256"]
    return r.content


def send(c, action, raw, checksum=None):
    h = HEADERS if checksum is None else {**HEADERS, "X-OpenMolLab-Package-SHA256":checksum}
    return c.post(f"{BASE}/sequence-packages/{action}",content=raw,headers=h)


def package_json(d):
    return (canonical(d) + "\n").encode()


def retag(d):
    d["sha256"] = sha256(canonical(d["payload"]))
    return package_json(d)


def test_exact_roundtrip_preserves_originals_history_and_project_scope(tmp_path):
    with client(tmp_path, False) as c:
        a, b = project(c), project(c)
        _ = ok(add(c, b, format="raw", text="TTTT"), 201)
        input_text = ">one\nAACGTAN\n>two\nGGGACCCC\n"
        first, second = ok(add(c, a, format="fasta", text=input_text), 201)["records"]
        third = ok(add(c, a, format="raw", text="AAAACCCC",topology="circular"), 201)["records"][0]
        patch = {"expected_revision":1, "name":"Changed annotation",
                 "features":[{"type":"misc_feature","segments":[{"start":0,"end":4,"strand":None}]}]}
        edited = ok(c.patch(f"{BASE}/sequences/{third['id']}",json=patch))
        assert edited["revision"] == 2
        raw = pack(c, a)
        assert b"TTTT" not in raw
        info = ok(send(c, "preview", raw))
        assert (info["sequence_count"],info["revision_count"],info["original_count"]) == (3,4,2)
        assert ok(c.get(f"{BASE}/projects"))["total"] == 2
        created = ok(send(c,"import",raw,info["package_sha256"]),201)["project"]["id"]
        assert created not in {a,b}
        assert pack(c,created) == raw
        rows = ok(c.get(f"{BASE}/projects/{created}/sequences"))["items"]
        assert sorted(r["revision"] for r in rows)==[1,1,2]
        assert {first["id"],second["id"],third["id"]}.isdisjoint({r["id"] for r in rows})
        fa = next(r for r in rows if r["name"]=="one")
        original=c.get(f"{BASE}/sequences/{fa['id']}/export?format=original")
        assert original.content == input_text.encode()
        changed=next(r for r in rows if r["revision"]==2)
        latest=ok(c.get(f"{BASE}/sequences/{changed['id']}"))
        assert latest["features"] == edited["features"]
        assert latest["topology"] == "circular"
        assert ok(c.get(f"{BASE}/projects/{created}/reports"))["items"] == []


def test_preview_cannot_write_and_corruption_is_rejected(tmp_path):
    with client(tmp_path, False) as c:
        p = project(c)
        ok(add(c, p,format="raw",text="ACGT"),201)
        raw = pack(c,p)
        info = ok(send(c,"preview",raw))
        assert send(c,"import",raw).status_code == 409
        assert send(c,"import",raw,"0"*64).status_code == 409
        obj = json.loads(raw)
        obj["payload"]["sequences"][0]["history"][0]["sequence"] = "ACGC"
        assert send(c,"preview",package_json(obj)).status_code == 422
        assert send(c,"preview",retag(obj)).status_code == 422
        manifest = json.loads(raw)
        manifest["payload"]["sequences"][0]["original"] = 1
        assert send(c,"preview",retag(manifest)).status_code == 422
        manifest = json.loads(raw)
        manifest["payload"]["originals"][0]["bytes_base64"] = "AAAA"
        assert send(c,"preview",retag(manifest)).status_code == 422
        assert send(c,"preview",b'{"sha256":"one","sha256":"two"}').status_code == 422
        assert send(c,"preview",b"x"*(6*1024*1024+1)).status_code == 413
        assert send(c,"import",retag(manifest),info["package_sha256"]).status_code == 422
        assert ok(c.get(f"{BASE}/projects"))["total"] == 1
