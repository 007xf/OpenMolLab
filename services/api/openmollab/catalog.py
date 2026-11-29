"""Offline lookup and project import for the bundled, versioned transcript records."""

from typing import Annotated

from Bio.Seq import Seq
from Bio.SeqFeature import SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from . import engines, sequences
from .sequence_models import Imported, ImportInput, Source
from .storage import ApiError, store_for

router = APIRouter(tags=["Reviewed transcript catalog"])


class CatalogItem(BaseModel):
    accession: str
    name: str
    description: str
    organism: str
    source: str
    source_url: str
    retrieved_on: str
    record_date: str
    sha256: str
    annotation_sha256: str
    length: int
    exons: list[engines.Segment]
    exon_boundaries: list[int]
    coordinate_system: str = "zero_based_half_open"


class CatalogPage(BaseModel):
    items: list[CatalogItem]
    scope: str = "bundled_reviewed_transcripts"


def describe(entry):
    return CatalogItem(
        accession=entry["accession"], name=entry["name"], description=entry["description"],
        organism=entry["organism"], source=entry["source"], source_url=entry["source_url"],
        retrieved_on=entry["retrieved_on"], record_date=entry["record_date"], sha256=entry["sha256"],
        length=len(entry["sequence"]), exons=entry["exons"],
        exon_boundaries=engines.exon_boundaries(entry), annotation_sha256=engines.annotation_fingerprint(entry),
    )


def require_entry(accession):
    for entry in engines.templates():
        if entry["accession"].casefold() == accession.casefold():
            return entry
    raise ApiError(404, "CATALOG_RECORD_NOT_FOUND", "Select a versioned accession listed in the bundled catalog")


@router.get("/references/catalog", response_model=CatalogPage)
def catalog(q: Annotated[str, Query(max_length=100)] = "",
            organism: Annotated[str, Query(max_length=100)] = ""):
    tokens = q.casefold().split()
    result = []
    for entry in sorted(engines.templates(), key=lambda item: item["accession"]):
        haystack = " ".join(entry[k] for k in ("accession", "name", "description", "organism")).casefold()
        if all(token in haystack for token in tokens) and organism.strip().casefold() in entry["organism"].casefold():
            result.append(describe(entry))
    return {"items": result}


@router.get("/references/catalog/{accession}", response_model=CatalogItem)
def catalog_item(accession: str):
    return describe(require_entry(accession))


def entry_genbank(entry):
    record = SeqRecord(
        Seq(entry["sequence"]), id=entry["accession"], name=entry["accession"].split(".")[0],
        description=entry["description"],
        annotations={
            "molecule_type": "DNA", "topology": "linear", "organism": entry["organism"],
            "date": entry["record_date"],
            "comment": (
                "Offline OpenMolLab DNA representation of the bundled RefSeq transcript. "
                "Source " + entry["source_url"] + ". Downloaded " + entry["retrieved_on"] + ". "
                "Only the reviewed exon layout is represented here."
            ),
        },
    )
    record.features = [
        SeqFeature(SimpleLocation(part["start"], part["end"], strand=1), type="exon",
                   qualifiers={"number": [str(index)]})
        for index, part in enumerate(entry["exons"], start=1)
    ]
    return record.format("genbank")


class CatalogImport(BaseModel):
    expected_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@router.post("/projects/{project_id}/sequences/from-catalog/{accession}", status_code=201, response_model=Imported)
def import_record(project_id: str, accession: str, body: CatalogImport, request: Request):
    entry = require_entry(accession)
    engines.exon_boundaries(entry)
    if body.expected_sha256 is not None and body.expected_sha256 != entry["sha256"]:
        raise ApiError(409, "CATALOG_RECORD_CHANGED", "The requested sequence digest does not match the catalog")
    genbank = entry_genbank(entry)
    payload = ImportInput(format="genbank", text=genbank, name=entry["name"],
                          source=Source(accession_version=entry["accession"], organism=entry["organism"],
                                        dataset="OpenMolLab reviewed RefSeq transcript catalog"))
    return sequences.commit_import(store_for(request), project_id, payload, genbank.encode("utf-8"))
