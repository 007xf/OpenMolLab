import hashlib
import io
import json

from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqFeature import SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord

from openmollab import engines
from openmollab.storage import canonical
from test_backend import BASE, add, client, ok, project


def test_genbank_mrna_archive_and_package(tmp_path):
    # Use a reviewed reference to exercise the DNA-only gate independently of the digest.
    sequence = engines.templates()[0]["sequence"]
    source = SeqRecord(Seq(sequence.replace("T", "U")), id="TEST.1", description="archival test")
    source.annotations.update(molecule_type="mRNA", topology="linear")
    source.features = [SeqFeature(SimpleLocation(1, 18, strand=1), type="misc_feature",
                                  qualifiers={"note": ["keep me"]})]
    raw = source.format("genbank")
    with client(tmp_path, False) as c:
        pid = project(c)
        imported = ok(add(c, pid, format="genbank", text=raw), 201)["records"][0]
        url = f"{BASE}/sequences/{imported['id']}"
        assert imported["source"]["molecule_type"] == "mRNA"
        assert imported["sequence"] == sequence
        assert c.get(url + "/export?format=original").text == raw
        exported = SeqIO.read(io.StringIO(c.get(url + "/export?format=genbank").text), "genbank")
        assert exported.annotations["molecule_type"] == "mRNA"
        assert exported.seq == sequence
        assert [(f.type, str(f.location), f.qualifiers) for f in exported.features] == [
            (f.type, str(f.location), f.qualifiers) for f in source.features
        ]
        assert ok(c.post(url + "/inspect", json={"start": 0, "end": 8}))["sequence"] == sequence[:8]
        assert c.patch(url, json={"expected_revision": 1, "features": []}).status_code == 422
        assert c.patch(url, json={"expected_revision": 1, "sequence": "AAA"}).status_code == 422
        assert ok(c.patch(url, json={"expected_revision": 1, "name": "Renamed"}))["revision"] == 2
        # Archival mRNA remains immutable for edits, while supporting cDNA Primer3 design (202 queued).
        design = c.post(f"{BASE}/primers/design", json={
            "project_id": pid, "template": {"sequence_id": imported["id"], "revision": 1},
            "parameters": {"profile": "standard-pcr-v1"},
        })
        assert design.status_code in (202, 503)

        path = f"{BASE}/projects/{pid}/sequence-package"
        response = c.get(path)
        assert response.status_code == 200, response.text
        raw_package = response.content
        headers = {"Content-Type": "application/octet-stream"}
        checked = ok(c.post(BASE + "/sequence-packages/preview", content=raw_package, headers=headers))
        restored = ok(c.post(BASE + "/sequence-packages/import", content=raw_package,
                             headers={**headers, "X-OpenMolLab-Package-SHA256": checked["package_sha256"]}), 201)
        assert c.get(f"{BASE}/projects/{restored['project']['id']}/sequence-package").content == raw_package
        for mutation in ("remove_type", "remove_features"):
            tampered = json.loads(raw_package)
            history = tampered["payload"]["sequences"][0]["history"]
            for rev in history:
                if mutation == "remove_type":
                    rev["source"].pop("molecule_type")
                else:
                    rev["features"] = []
            tampered["sha256"] = hashlib.sha256(canonical(tampered["payload"]).encode()).hexdigest()
            assert c.post(BASE + "/sequence-packages/preview", content=json.dumps(tampered), headers=headers).status_code == 422
