"""Wire models for sequence IO. Feature parts always use 0-based half-open coordinates."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256, pattern=r"^[^\x00-\x1f\x7f]+$")]
Line = Annotated[str, StringConstraints(max_length=4096, pattern=r"^[^\x00-\x1f\x7f]*$")]
Topology = Literal["linear", "circular"]
Revision = Annotated[int, Field(ge=1)]
Strand = Literal[-1, 1]
Coordinates = Literal["zero_based_half_open", "one_based_inclusive"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectInput(Model):
    name: Name
    description: str = Field(default="", max_length=10000)


class ProjectUpdate(Model):
    expected_revision: Revision
    name: Name | None = None
    description: str | None = Field(default=None, max_length=10000)
    archived: bool | None = None


class Project(ProjectInput):
    revision: int
    id: str
    created_at: str
    archived: bool


class Source(Model):
    accession_version: Name | None = None
    organism: Line | None = None
    assembly: Line | None = None
    dataset: Line | None = None


ImportFormat = Literal["raw", "fasta", "genbank", "embl", "snapgene", "gff3"]


class ImportInput(Model):
    format: ImportFormat
    text: str = Field(default="", max_length=4_000_000)
    base64_data: str | None = Field(default=None, max_length=6_000_000)
    name: Name | None = None
    topology: Topology | None = None
    source: Source = Field(default_factory=Source)

    @model_validator(mode="after")
    def payload_matches_format(self):
        if self.format == "snapgene":
            if not self.base64_data:
                raise ValueError("SnapGene .dna import requires base64_data or multipart file upload.")
            return self
        if not self.text:
            raise ValueError("Supply non-empty sequence text.")
        if self.base64_data is not None:
            raise ValueError("base64_data is only supported for snapgene format.")
        return self


class Part(Model):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    strand: Strand | None = 1
    start_bound: Literal["exact", "before", "after"] = "exact"
    end_bound: Literal["exact", "before", "after"] = "exact"
    ref: Name | None = None


class Feature(Model):
    type: Annotated[str, StringConstraints(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_'-]+$")]
    segments: list[Part] = Field(default_factory=list, max_length=4096)
    original_index: int | None = Field(default=None, ge=0, description="An opaque imported GenBank feature retained in the original file.")
    operator: Literal["join", "order"] | None = None
    qualifiers: dict[Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_]+$")], list[Line]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def operator_matches_parts(self):
        if self.original_index is not None:
            if self.segments or self.operator:
                raise ValueError("An opaque feature must refer only to its original index.")
            return self
        if not self.segments:
            raise ValueError("Supply at least one interval.")
        if (len(self.segments) > 1) != (self.operator is not None):
            raise ValueError("Compound features require join or order; a single part has no operator.")
        return self


class GFF3ImportInput(Model):
    expected_revision: Revision
    text: str = Field(min_length=1, max_length=4_000_000)
    mode: Literal["append", "replace"] = "append"
    seqid: Name | None = None


class SequenceSummary(Model):
    id: str
    project_id: str
    revision: int
    name: str
    length: int
    sha256: str
    topology: Topology
    created_at: str
    archived: bool


class Origin(Source):
    molecule_type: Literal["mRNA"] | None = Field(default=None, description="Imported mRNA; bases use GenBank DNA notation (T).")
    format: ImportFormat
    record_id: str | None = None
    description: str = ""
    imported_sha256: str


class SequenceRecord(SequenceSummary):
    batch_id: str
    original_sha256: str
    original_record: int
    normalization_version: Literal["iupac-dna-v1"] = "iupac-dna-v1"
    warnings: list[str]
    sequence: str
    features: list[Feature]
    source: Origin
    coordinate_system: Literal["zero_based_half_open"] = "zero_based_half_open"


class Imported(Model):
    batch_id: str
    original_sha256: str
    warnings: list[str]
    records: list[SequenceRecord]


class EditInput(Model):
    source: Source | None = None
    expected_revision: Revision
    name: Name | None = None
    topology: Topology | None = None
    sequence: str | None = Field(default=None, min_length=1, max_length=4_000_000)
    features: list[Feature] | None = Field(default=None, max_length=10_000)
    archived: bool | None = None


class RestoreInput(Model):
    expected_revision: Revision
    revision: Revision


class Inspection(Model):
    revision: Revision | None = None
    coordinates: Coordinates = "zero_based_half_open"
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    strand: Strand = 1
    translate: bool = False
    frame: Literal[0, 1, 2] = 0
    genetic_code: int = Field(default=1, ge=1, le=33)
    search: str | None = Field(default=None, min_length=1, max_length=4096)
    max_hits: int = Field(default=200, ge=1, le=2000)

    @model_validator(mode="after")
    def both_endpoints(self):
        if (self.start is None) != (self.end is None):
            raise ValueError("Supply start and end together, or omit both for the whole record.")
        return self


class Interval(Model):
    start: int
    end: int
    wraps_origin: bool


class Hit(Interval):
    strand: Strand


class SearchResult(Model):
    matching: Literal["literal_iupac_symbols"]
    hits: list[Hit]
    truncated: bool


class Translation(Model):
    amino_acids: str
    genetic_code: int
    frame: int
    trailing_bases: int


class InspectionResult(Model):
    sequence_id: str
    revision: int
    sha256: str
    coordinate_system: Literal["zero_based_half_open"]
    interval: Interval
    strand: Strand
    segments: list[dict[str, int]]
    sequence: str
    length: int
    gc_numerator: int
    gc_denominator: int
    gc_percent_known_acgt: float | None
    ambiguous_bases: int
    translation: Translation | None
    search: SearchResult | None

class ProjectPage(Model):
    items: list[Project]
    total: int
    offset: int
    limit: int


class SequencePage(Model):
    items: list[SequenceSummary]
    total: int
    offset: int
    limit: int
