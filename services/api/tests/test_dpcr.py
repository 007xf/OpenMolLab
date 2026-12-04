import io
import math
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZipFile, ZipInfo

import pytest

from openmollab import dpcr
from openmollab.storage import ApiError, sha256


def document(*, version="1.4", runs=("Plate",)):
    root = Element("rdml", xmlns="http://www.rdml.org", version=version)
    for name, role in [("Sample", "unkn"), ("Water", "ntc"), ("Positive", "pos")]:
        sample = SubElement(root, "sample", id=name)
        SubElement(sample, "type").text = role
    for name in ("REF-A", "REF-B"):
        target = SubElement(root, "target", id=name)
        SubElement(target, "type").text = "toi"
    experiment = SubElement(root, "experiment", id="Study")
    for run in runs:
        SubElement(experiment, "run", id=run)
    return root


def well(run, number=1, sample="Sample", volume="0.7", target="REF-A", table=None, **fields):
    react = SubElement(run, "react", id=str(number))
    SubElement(react, "sample", id=sample)
    parts = SubElement(react, "partitions")
    if volume is not None:
        SubElement(parts, "volume").text = volume
    if table is not None:
        SubElement(parts, "endPtTable").text = table
    row = SubElement(parts, "data")
    SubElement(row, "tar", id=target)
    for key, value in {"pos": "73", "neg": "1127", **fields}.items():
        if value is not None:
            SubElement(row, key).text = str(value)
    return row


def package(root, entries):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as zf:
        zf.writestr("rdml_data.xml", tostring(root))
        for name, content in entries:
            zf.writestr(name, content)
    return buffer.getvalue()


def test_t11_poisson_and_exact_interval():
    root = document()
    well(root.find(".//run"), undef=5, excl=2, conc="89")
    data = tostring(root)
    result = dpcr.analyze(data)
    row, = result["wells"]
    assert result["source_sha256"] == sha256(data)
    assert result["input_media_type"] == "application/xml"
    assert result["experiment"] == "Study" and result["run"] == "Plate" and result["assay"] == "REF-A"
    assert result["status"] == "quantified_with_warnings"
    assert row["reported_partitions"] == 1207 and row["counted_partitions"] == 1200
    assert row["effective_measured_volume_ul"] == pytest.approx(.84)
    assert row["lambda_copies_per_partition"] == pytest.approx(-math.log(1127 / 1200), abs=1e-13)
    assert row["instrument_reported_copies_per_ul_reaction"] == 89.0
    assert row["copies_per_ul_reaction"] == pytest.approx(89.6604596233)
    lo, hi = row["lambda_95ci"]

    # Independent direct binomial CDF summation. At the two exact confidence
    # bounds, the opposite tail evaluated at the observed count is 2.5%.
    def cdf(limit, p):
        return sum(
            math.comb(1200, x) * p ** x * (1 - p) ** (1200 - x)
            for x in range(limit + 1)
        )

    assert 1 - cdf(72, 1 - math.exp(-lo)) == pytest.approx(.025, abs=1e-10)
    assert cdf(73, 1 - math.exp(-hi)) == pytest.approx(.025, abs=1e-10)
    assert row["copies_per_ul_reaction_95ci"] == pytest.approx([70.2466630837, 112.7398361905])


def test_extremes_exclusions_and_control_roles():
    root = document()
    run = root.find(".//run")
    well(run, 1, pos=0, neg=100)
    well(run, 2, pos=100, neg=0)
    well(run, 3, pos=0, neg=0, undef=12)
    well(run, 4, excluded="Declared unsuitable")
    well(run, 5, sample="Water", pos=1, neg=80)
    well(run, 6, sample="Positive", pos=0, neg=80)
    zero, saturated, unavailable, excluded, water, positive = dpcr.analyze(tostring(root))["wells"]
    assert zero["copies_per_ul_reaction"] == 0 and zero["lambda_95ci"][0] == 0
    assert zero["lambda_95ci"][1] == pytest.approx(-math.log(.025 ** (1 / 100)))
    assert saturated["status"] == "saturated" and saturated["copies_per_ul_reaction"] is None
    assert saturated["lambda_95ci"][0] == pytest.approx(-math.log1p(-.025 ** (1 / 100)))
    assert saturated["lambda_95ci"][1] is None
    assert unavailable["status"] == "not_quantifiable" and unavailable["positive_fraction"] is None
    assert excluded["status"] == "excluded_by_source" and excluded["copies_per_ul_reaction"] is None
    assert water["role"] == "no_template_control" and "NEGATIVE_CONTROL_HAS_POSITIVE_PARTITIONS" in water["warnings"]
    assert "POSITIVE_CONTROL_HAS_NO_POSITIVE_PARTITIONS" in positive["warnings"]


def test_assay_and_run_selection_resolves_only_explicit_or_single():
    root = document(runs=("P1", "P2"))
    well(root.find(".//run[@id='P1']"))
    second = root.find(".//run[@id='P2']")
    well(second)
    well(second, 2, sample="Sample", target="REF-B", pos=12, neg=84)
    SubElement(root.find("sample[@id='Sample']"), "type", targetId="REF-B").text = "ntp"
    raw = tostring(root)
    with pytest.raises(ApiError, match="Available:.*P1.*P2"):
        dpcr.analyze(raw)
    with pytest.raises(ApiError, match="Available:.*REF-A.*REF-B"):
        dpcr.analyze(raw, experiment="Study", run="P2")
    one = dpcr.analyze(raw, experiment="Study", run="P1")
    assert one["assay"] == "REF-A" and one["wells"][0]["role"] == "sample"
    selected = dpcr.analyze(raw, experiment="Study", run="P2", assay="REF-B")
    row, = selected["wells"]
    assert row["positive_partitions"] == 12 and row["role"] == "no_target_control"


@pytest.mark.parametrize(
    ("extra", "expected"),
    [({"volume": None}, "one volume"), ({"volume": "0"}, "must be positive"), ({"volume": "nan"}, "finite number"),
     ({"pos": None}, "one pos"), ({"pos": "-1"}, "non-negative"), ({"pos": "3.5"}, "integer"),
     ({"pos": str(1 << 31)}, "non-negative"), ({"sample": "Missing"}, "undeclared sample")],
)
def test_malformed_wells_fail_closed(extra, expected):
    root = document()
    well(root.find(".//run"), **extra)
    with pytest.raises(ApiError, match=expected):
        dpcr.analyze(tostring(root))


def test_official_scored_endpoint_table_requires_xml_agreement():
    root = document(version="1.3")
    well(root.find(".//run"), table="one.tsv", pos=1, neg=2, undef=1, excl=1)
    table = b"REF-A\tREF-A\tREF-B\tREF-B\n15.1\tp\t5.0\tn\n2.0\tn\t9.5\tp\n1.2\tn\t0.2\tn\n8\tu\t7\tu\n20\te\t20\te\n"
    data = package(root, [("partitions/one.tsv", table)])
    result = dpcr.analyze(data)
    row, = result["wells"]
    assert result["input_media_type"] == "application/zip" and result["source_sha256"] == sha256(data)
    assert row["endpoint_table_sha256"] == sha256(table)
    assert row["classification_source"] == "verified_endpoint_scores"
    assert row["counted_partitions"] == 3 and row["reported_partitions"] == 5
    with pytest.raises(ApiError, match="do not match"):
        dpcr.analyze(package(root, [("partitions/one.tsv", table.replace(b"\tp\t5.0", b"\tn\t5.0"))]))
    with pytest.raises(ApiError, match="p/n/u/e score"):
        dpcr.analyze(package(root, [("partitions/one.tsv", table.replace(b"15.1\tp", b"15.1\t"))]))
    with pytest.raises(ApiError, match="referenced RDML endpoint table is missing"):
        dpcr.analyze(tostring(root))


def test_zip_members_and_incorrect_modality_refused():
    root = document()
    well(root.find(".//run"))
    with pytest.raises(ApiError, match="plain basenames"):
        dpcr.analyze(package(root, [("partitions/../../outside", b"junk")]))
    sym = ZipInfo("partitions/sym.tsv")
    sym.create_system = 3
    sym.external_attr = 0o120777 << 16
    with pytest.raises(ApiError, match="regular files"):
        dpcr.analyze(package(root, [(sym, b"link")]))
    with pytest.raises(ApiError, match="assay"):
        dpcr.analyze(tostring(document()))
    with pytest.raises(ApiError, match="DTD or entity"):
        dpcr.analyze(b'<!DOCTYPE rdml SYSTEM "file:///test">\n' + tostring(root))
    with pytest.raises(ApiError, match="1.3 or 1.4"):
        dpcr.analyze(tostring(document(version="1.2")))
