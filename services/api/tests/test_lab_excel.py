import io
import zipfile
from xml.sax.saxutils import escape

import pytest

from openmollab import lab_excel
from openmollab.qpcr_experiment import QpcrExperiment
from openmollab.storage import ApiError, canonical, sha256

SS = lab_excel.SS.strip("{}")
R = lab_excel.R.strip("{}")
PR = lab_excel.PR.strip("{}")
CT = lab_excel.CT.strip("{}")
MAPPING = {"sheet": "实测 Results", "header_row": 2,
           "columns": {"well_id": "Well", "sample_id": "Sample", "assay": "Target", "cq": "Cq", "kind": "Role"},
           "settings": {"reference_assay": "REF", "calibrator_sample_id": "Control"}}


def c(ref, text, kind="inlineStr"):
    return (f'<c r="{ref}" t="inlineStr"><is><t>{escape(text)}</t></is></c>' if kind == "inlineStr"
            else f'<c r="{ref}" t="{kind}"><v>{escape(text)}</v></c>')


def fixture(cq=None, *, header=None, extra_parts=None, rel_extra="", sheet_extra="", selected_state="", type_extra=""):
    header = header or [c(f"{col}2", text) for col, text in zip("ABCDE", ("Well", "Sample", "Target", "Cq", "Role"))]
    first = [c("A3", "A1"), c("B3", "Control"), c("C3", "REF"), cq if cq is not None else c("D3", "21.3", "n"),
             c("E3", "sample")]
    second = [c("A4", "A2"), c("B4", "Control"), c("C4", "test"), c("D4", "Undetermined"), c("E4", "sample")]
    parts = {
        "[Content_Types].xml": f'<Types xmlns="{CT}"><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>{type_extra}</Types>',
        "xl/workbook.xml": f'<workbook xmlns="{SS}" xmlns:r="{R}"><sheets><sheet name="实测 Results" sheetId="1" r:id="x" {selected_state}/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{PR}"><Relationship Id="x" Type="{R}/worksheet" Target="/xl/worksheets/sheet1.xml"/>{rel_extra}</Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{SS}"><sheetData><row r="2">{"".join(header)}</row><row r="3">{"".join(first)}</row><row r="4">{"".join(second)}</row></sheetData>{sheet_extra}</worksheet>',
        **(extra_parts or {}),
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return output.getvalue()


def test_explicit_mapping_reports_measured_cq_and_provenance():
    binary = fixture()
    result = lab_excel.convert_qpcr_xlsx(binary, MAPPING)
    data = result["measurement"]
    assert QpcrExperiment.model_validate(data).wells[0].cq == 21.3
    assert data["wells"][1]["cq"] is None
    assert result["provenance"]["source_sha256"] == sha256(binary)
    assert result["provenance"]["measurement_sha256"] == sha256(canonical(data))
    assert result == lab_excel.convert_qpcr_xlsx(binary, MAPPING)


def test_shared_strings_and_blank_need_an_explicit_policy():
    binary = fixture('<c r="D3"/>',
                     extra_parts={"xl/sharedStrings.xml": f'<sst xmlns="{SS}"><si><r><t>Sam</t></r><r><t>ple</t></r></si></sst>'},
                     header=[c("A2", "Well"), c("B2", "0", "s"), c("C2", "Target"), c("D2", "Cq"), c("E2", "Role")])
    with pytest.raises(ApiError, match="Blank Cq"):
        lab_excel.convert_qpcr_xlsx(binary, MAPPING)
    result = lab_excel.convert_qpcr_xlsx(binary, {**MAPPING, "blank_cq_is_undetermined": True})
    assert result["measurement"]["wells"][0]["cq"] is None


@pytest.mark.parametrize("options", [
    {"cq": '<c r="D3"><f>1+1</f><v>2</v></c>'},
    {"cq": c("D3", "1e9999", "n")},
    {"cq": c("D3", "21", "b")},
    {"cq": c("D3", "21", "n") + c("D3", "24", "n")},
    {"header": [c(f"{col}2", text) for col, text in zip("ABCDEF", ("Well","Sample","Target","Cq","Role","Cq"))]},
    {"extra_parts": {"xl/vbaProject.bin": b"no"}},
    {"extra_parts": {"xl/../foo.xml": b"no"}},
    {"extra_parts": {"_rels/.rels": b'<!DOCTYPE a [<!ENTITY one "bad">]><a>&one;</a>'}},
    {"rel_extra": '<Relationship Id="e" Type="http://x/externalLink" Target="https://local.invalid" TargetMode="External"/>'},
    {"sheet_extra": "<mergeCells/>"},
    {"selected_state": 'state="hidden"'},
])
def test_reject_unsupported_source_instead_of_guessing(options):
    with pytest.raises(ApiError, match=".+") as err:
        lab_excel.convert_qpcr_xlsx(fixture(**options), MAPPING)
    assert err.value.status == 422


def test_input_and_expansion_limits(monkeypatch):
    with pytest.raises(ApiError) as err:
        lab_excel.convert_qpcr_xlsx(b"x" * (lab_excel.MAX_WORKBOOK_BYTES + 1), MAPPING)
    assert err.value.status == 413
    monkeypatch.setattr(lab_excel, "MAX_MEMBER_BYTES", 100)
    with pytest.raises(ApiError) as err:
        lab_excel.convert_qpcr_xlsx(fixture(), MAPPING)
    assert err.value.status == 413


def test_false_eocd_count_is_rejected_before_zipfile_load(monkeypatch):
    source = bytearray(fixture())
    end = source.rfind(b"PK\x05\x06")
    source[end+8:end+12] = b"\x01\x00\x01\x00"

    def no_zipfile(*args, **kwargs):
        pytest.fail("zipfile eagerly loaded an inconsistent directory")

    monkeypatch.setattr(lab_excel.zipfile, "ZipFile", no_zipfile)
    with pytest.raises(ApiError, match="directory member count"):
        lab_excel.convert_qpcr_xlsx(bytes(source), MAPPING)


def test_deep_xml_is_bounded():
    with pytest.raises(ApiError) as err:
        lab_excel.convert_qpcr_xlsx(
            fixture(sheet_extra="<nest>" * 80 + "</nest>" * 80), MAPPING
        )
    assert err.value.status == 413


def test_xlsx_preview_bounds_reused_text_by_decoded_bytes(monkeypatch):
    text = "载" * 400
    source = fixture(
        header=[c(f"{col}2", "0", "s") for col in "ABCDEF"],
        extra_parts={"xl/sharedStrings.xml": f'<sst xmlns="{SS}"><si><t>{text}</t></si></sst>'},
    )
    with zipfile.ZipFile(io.BytesIO(source)) as archive:
        assert sum(member.file_size for member in archive.infolist()) < 6000
    monkeypatch.setattr(lab_excel, "MAX_TOTAL_EXPANSION", 6000)
    with pytest.raises(ApiError) as caught:
        lab_excel.preview_qpcr_xlsx(source)
    assert caught.value.status == 413


def test_xlsx_preview_bounds_sparse_rectangular_output(monkeypatch):
    source = fixture(header=[c("F2", "Date"), c("G2", "Notes")])
    # Twelve actual cells span a 3-by-7 preview.
    monkeypatch.setattr(lab_excel, "MAX_CELLS", 20)
    with pytest.raises(ApiError) as caught:
        lab_excel.preview_qpcr_xlsx(source)
    assert caught.value.status == 413
    monkeypatch.setattr(lab_excel, "MAX_CELLS", 21)
    assert len(lab_excel.preview_qpcr_xlsx(source)["columns"]) == 7


@pytest.mark.parametrize("cell", [
    '<c r="A2"><v>1</v><v>2</v></c>',
    '<c r="A2" t="inlineStr"><is><t>A</t></is><is><t>B</t></is></c>',
    '<c r="A2" t="inlineStr"><is><t>A</t></is><v>1</v></c>',
])
def test_xlsx_preview_rejects_ambiguous_cell_contents(cell):
    with pytest.raises(ApiError) as caught:
        lab_excel.preview_qpcr_xlsx(fixture(header=[cell]))
    assert caught.value.status == 422


@pytest.mark.parametrize("window", [1, 2])
def test_xlsx_preview_small_window_includes_explicit_row(window):
    preview = lab_excel.preview_qpcr_xlsx(fixture(), header_row=4, max_rows=window)
    assert 4 in [row["row_number"] for row in preview["rows"]]
