import io
import stat
from hashlib import sha256
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from openmollab.lab_instruments import convert_rdml, list_rdml
from openmollab.qpcr_experiment import QpcrExperiment, analyze_experiment

RDML = b'''<?xml version="1.0" encoding="UTF-8"?>
<rdml xmlns="http://www.rdml.org" version="1.4">
 <sample id="cal"><type>unkn</type></sample>
 <sample id="test"><type>unkn</type></sample>
 <sample id="water"><type>ntc</type></sample>
 <sample id="control"><type>pos</type></sample>
 <target id="ref"><type>ref</type></target>
 <target id="target"><type>toi</type></target>
 <experiment id="E"><run id="R">
  <react id="1"><sample id="cal"/><data><tar id="ref"/><cq>20.5</cq></data><data><tar id="target"/><cq>24</cq></data></react>
  <react id="2"><sample id="test"/><data><tar id="ref"/><cq>21</cq></data><data><tar id="target"/><cq>22</cq><meltTemp>78</meltTemp></data></react>
  <react id="3"><sample id="water"/><data><tar id="target"/><cq>-1.0</cq></data></react>
  <react id="4"><sample id="control"/><data><tar id="target"/><cq>12</cq></data></react>
  <react id="5"><sample id="test"/><data><tar id="target"/><cq>42</cq><excl>instrument marked</excl></data></react>
 </run><run id="empty"/></experiment>
</rdml>
'''

def convert(raw):
    return convert_rdml(raw, experiment="E", run="R", reference_assay="ref", calibrator_sample_id="cal")

def pack(*members, comment=b""):
    result = io.BytesIO()
    with ZipFile(result, "w", ZIP_DEFLATED) as z:
        for name, content in members:
            z.writestr(name, content)
        z.comment = comment
    return result.getvalue()

@pytest.mark.parametrize("version", [b"1.2", b"1.3", b"1.4"])
def test_rdml_calls_and_round_trip(version):
    xml = RDML.replace(b'version="1.4"', b'version="' + version + b'"')
    if version == b"1.2":
        xml = xml.replace(b"<meltTemp>78</meltTemp>", b"")
    archive = pack(("rdml_data.xml", xml), comment=b"acquired run")
    assert list_rdml(archive)["experiments"] == [{"id":"E", "runs":[{"id":"R","reactions":5},{"id":"empty","reactions":0}]}]
    result = convert(archive)
    assert result["measurement"] == convert(xml)["measurement"]
    assert result["provenance"]["sha256"] == sha256(archive).hexdigest()
    assert result["provenance"]["excluded_observations"] == 2
    assert result["provenance"]["missing_cq_observations"] == 1
    model = QpcrExperiment.model_validate(result["measurement"])
    assert model.wells[3].melt_peaks_c == ([78.0] if version != b"1.2" else None)
    assert model.wells[4].kind == "ntc" and model.wells[4].cq is None
    assert not model.assume_equal_doubling and not model.reference_stability_confirmed
    assert analyze_experiment(model)["groups"]

@pytest.mark.parametrize("raw", [
    b'<!doctype rdml [<!ENTITY boom "entity">]>' + RDML,
    RDML.decode().encode("utf-16"),
    RDML.replace(b"<cq>20.5</cq>", b"<cq>NaN</cq>"),
    RDML.replace(b"<cq>20.5</cq>", b"<cq>20</cq><cq>21</cq>"),
    RDML.replace(b'<sample id="cal"/>', b'<sample id="undefined"/>'),
    RDML.replace(b'<react id="2">', b'<react id="1">'),
    RDML.replace(b'rdml.org', b'example.org'),
    pack(("../rdml_data.xml", RDML)),
    pack(("rdml_data.xml", RDML), ("other.xml", RDML)),
    pack(("rdml_data.xml", b"x" * (8 * 1024 * 1024 + 1))),
])
def test_malformed_or_unsupported_rdml_fails(raw):
    with pytest.raises(ValueError):
        convert(raw)

def test_symlink_and_wrong_selection_fail():
    member = ZipInfo("rdml_data.xml")
    member.create_system = 3
    member.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ValueError):
        convert(pack((member, RDML)))
    with pytest.raises(ValueError, match="existing calibrator"):
        convert_rdml(RDML, experiment="E", run="R", reference_assay="x", calibrator_sample_id="cal")


def test_default_sample_role_and_partition_refusal():
    xml = RDML.replace(b'<sample id="cal"><type>unkn</type></sample>', b'<sample id="cal"/>')
    assert convert(xml)["measurement"]["wells"][0]["kind"] == "sample"
    with pytest.raises(ValueError, match="digital-PCR"):
        convert(xml.replace(b'<react id="4">', b'<react id="4"><partitions/>'))
