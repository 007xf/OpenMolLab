from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import Field, model_validator

from . import engines, jobs, references
from . import thermo as thermo_mod
from .bio import LongOligo
from .sequence_models import Imported, ImportInput, Source
from .sequences import commit_import, ensure_active_project, get_revision
from .storage import ApiError, store_for, uid

router = APIRouter()
Key = Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)]


class TemplateRef(engines.Params):
    sequence_id: str = Field(min_length=1, max_length=128)
    revision: int = Field(ge=1)


class DesignInput(engines.Params):
    project_id: str
    template: TemplateRef
    target: engines.Target | None = None
    parameters: engines.DesignParams = Field(default_factory=engines.DesignParams)

    @model_validator(mode="after")
    def one_target(self):
        if self.target is not None and self.parameters.target is not None:
            raise ValueError("Supply target in only one place")
        return self


class ReviewInput(engines.Params):
    project_id: str
    design_run_id: str | None = None
    candidate_id: str | None = None
    forward: LongOligo | None = None
    reverse: LongOligo | None = None
    probe: LongOligo | None = None
    conditions: thermo_mod.Conditions = Field(default_factory=thermo_mod.Conditions)
    temperature_c: float = Field(default=37, ge=0, le=100)

    @model_validator(mode="after")
    def check_source(self):
        has_run = bool(self.design_run_id or self.candidate_id)
        has_direct = self.forward is not None
        if has_run and has_direct:
            raise ValueError("Supply either design_run_id+candidate_id or direct forward/reverse oligos")
        if has_run and not (self.design_run_id and self.candidate_id):
            raise ValueError("Both design_run_id and candidate_id are required together")
        if not has_run and not has_direct:
            raise ValueError("Supply design_run_id+candidate_id or a direct forward oligo")
        return self


class SimulationInput(engines.Params):
    project_id: str
    design_run_id: str | None = None
    candidate_id: str | None = None
    template: TemplateRef | None = None
    forward: engines.Oligo | None = None
    reverse: engines.Oligo | None = None
    product_min: int = Field(default=1, ge=1, le=20000)
    product_max: int = Field(default=2000, ge=1, le=20000)
    max_mismatches: int = Field(default=0, ge=0, le=3)
    three_prime_exact: int = Field(default=5, ge=0, le=20)

    @model_validator(mode="after")
    def range_order(self):
        if self.product_max < self.product_min:
            raise ValueError("Invalid product size range")
        has_run = bool(self.design_run_id or self.candidate_id)
        has_direct = bool(self.template or self.forward or self.reverse)
        if has_run and has_direct:
            raise ValueError("Supply either design_run_id+candidate_id or template+forward+reverse")
        if has_run and not (self.design_run_id and self.candidate_id):
            raise ValueError("Both design_run_id and candidate_id are required together")
        if not has_run and not (self.template and self.forward and self.reverse):
            raise ValueError("Direct PCR simulation requires template, forward, and reverse")
        return self


class SpecificityInput(engines.Params):
    project_id: str
    reference_release_id: str
    design_run_id: str | None = None
    candidate_id: str | None = None
    forward: engines.Oligo | None = None
    reverse: engines.Oligo | None = None
    product_min: int = Field(default=1, ge=1, le=20000)
    product_max: int = Field(default=2000, ge=1, le=20000)
    max_mismatches: int = Field(default=0, ge=0, le=3)
    max_gaps: int = Field(default=0, ge=0, le=1)

    @model_validator(mode="after")
    def check_spec(self):
        if self.product_max < self.product_min:
            raise ValueError("Invalid product size range")
        has_run = bool(self.design_run_id or self.candidate_id)
        has_direct = bool(self.forward or self.reverse)
        if has_run and has_direct:
            raise ValueError("Supply either design_run_id+candidate_id or forward+reverse")
        if has_run and not (self.design_run_id and self.candidate_id):
            raise ValueError("Both design_run_id and candidate_id are required together")
        if not has_run and not (self.forward and self.reverse):
            raise ValueError("Direct specificity screening requires both forward and reverse primers")
        return self


def accept(response, job):
    response.headers["Location"] = job["status_url"]
    return job


def prepare(record):
    try:
        return engines.prepare_template(record)
    except ValueError as exc:
        raise ApiError(422, "UNSUPPORTED_ANALYSIS_TEMPLATE", str(exc)) from None


def submit_design(body, request, response, key):
    store = store_for(request)
    identity = body.model_dump(mode="json")
    if not body.parameters.require_exon_junction:
        identity["parameters"].pop("require_exon_junction", None)
    prior = jobs.existing(store, "primer_design", body.project_id, key, identity)
    if prior:
        return accept(response, prior)
    with store.tx() as db:
        ensure_active_project(db, body.project_id)
        template = get_revision(db, body.template.sequence_id, body.template.revision, body.project_id)
    params = body.parameters.model_copy(update={"target": body.target}) if body.target else body.parameters
    prepared = prepare(template)
    try:
        engines.validate_design(template, params)
    except ValueError as exc:
        raise ApiError(422, "INVALID_DESIGN_TARGET", str(exc)) from None
    capability = engines.capabilities()["primer3"]
    if not capability["available"]:
        raise ApiError(503, "PRIMER3_UNAVAILABLE", "Local Primer3 is unavailable", {"missing": capability["missing"]})
    payload = {"template": template, "parameters": params.model_dump(),
               "expected_engine_version": capability["version"]}
    if params.require_exon_junction:
        boundaries = engines.resolve_exon_boundaries(prepared, params)
        payload["expected_annotation_sha256"] = engines.annotation_fingerprint(prepared, boundaries)
    return accept(response, jobs.submit(store, "primer_design", body.project_id, payload,
                                         key, request_identity=identity))


@router.post("/primers/design", status_code=202)
def design(body: DesignInput, request: Request, response: Response, key: Key = None):
    return submit_design(body, request, response, key)


def review(body, request, response, key, kind):
    store = store_for(request)
    identity = body.model_dump(mode="json")
    prior = jobs.existing(store, kind, body.project_id, key, identity)
    if prior:
        return accept(response, prior)
    with store.tx() as db:
        ensure_active_project(db, body.project_id)
        if body.design_run_id:
            original = jobs.require_run(db, body.design_run_id, body.project_id)
            if original["kind"] != "primer_design":
                raise ApiError(422, "INVALID_DESIGN_RUN", "Select a primer design run")
            candidate = next((c for c in original["result"].get("candidates", []) if c["id"] == body.candidate_id), None)
            if not candidate:
                raise ApiError(404, "CANDIDATE_NOT_FOUND", "Candidate does not belong to this design run")
            template = original["input"].get("template")
            if kind == "pcr":
                if not template:
                    raise ApiError(422, "TEMPLATE_REQUIRED", "Template snapshot is required for PCR simulation")
                prepare(template)
            pair = {side: candidate[side]["sequence"] for side in ("forward", "reverse")}
            if kind == "thermo" and "probe" in candidate:
                pair["probe"] = candidate["probe"]["sequence"]
            payload = {"template": template, "pair": pair, "parameters": identity,
                       "design_run_id": body.design_run_id, "candidate_id": body.candidate_id}
        else:
            template = None
            if kind == "pcr":
                template = get_revision(db, body.template.sequence_id, body.template.revision, body.project_id)
                prepare(template)
            pair = {"forward": body.forward}
            if body.reverse:
                pair["reverse"] = body.reverse
            if getattr(body, "probe", None):
                pair["probe"] = body.probe
            payload = {"template": template, "pair": pair, "parameters": identity}
        if kind == "specificity":
            payload["reference"] = references.release_for(db, body.reference_release_id)
    if kind == "thermo":
        cap = engines.capabilities()["thermodynamics"]
        if not cap["available"]:
            raise ApiError(503, "THERMODYNAMICS_UNAVAILABLE", "Local thermodynamics engine is unavailable")
        payload["expected_engine_version"] = cap["version"]
    if kind == "specificity":
        cap = references.capability(store=store)
        if not cap["available"]:
            raise ApiError(503, "BLAST_UNAVAILABLE", "Local BLAST+ is unavailable")
        payload["expected_engine_version"] = cap["version"]
    return accept(response, jobs.submit(store, kind, body.project_id, payload, key, request_identity=identity))


@router.post("/primers/analyze", status_code=202)
def thermo(body: ReviewInput, request: Request, response: Response, key: Key = None):
    return review(body, request, response, key, "thermo")


@router.post("/pcr/simulate", status_code=202)
def simulate(body: SimulationInput, request: Request, response: Response, key: Key = None):
    return review(body, request, response, key, "pcr")


@router.post("/primers/specificity", status_code=202)
def specificity(body: SpecificityInput, request: Request, response: Response, key: Key = None):
    return review(body, request, response, key, "specificity")


@router.get("/jobs/{job_id}")
def job(job_id: str, request: Request):
    with store_for(request).tx() as db:
        return jobs.envelope(jobs.require_job(db, job_id))


@router.post("/jobs/{job_id}/cancel", status_code=202)
def cancel(job_id: str, request: Request):
    return jobs.cancel(store_for(request), job_id)


@router.post("/jobs/{job_id}/retry", status_code=202)
def retry(job_id: str, request: Request, response: Response, key: Key = None):
    import json
    store = store_for(request)
    with store.tx() as db:
        original = jobs.require_job(db, job_id)
        if original["state"] not in jobs.TERMINAL - {"succeeded"}:
            raise ApiError(409, "JOB_NOT_RETRYABLE", "Only unsuccessful terminal jobs can be retried")
        payload = json.loads(original["payload_json"])
        if original["kind"] == "reference_index":
            payload["release_id"] = uid()
    return accept(response, jobs.submit(store, original["kind"], original["project_id"], payload,
                                         key, request_identity={"retry_of": job_id}, retry_of=job_id))


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request):
    with store_for(request).tx() as db:
        run = jobs.require_run(db, run_id)
    return {**run, "result": {k: v for k, v in run["result"].items() if k not in {"candidates", "hits", "products"}}}


def page(request, run_id, field, offset, limit):
    with store_for(request).tx() as db:
        run = jobs.require_run(db, run_id)
    values = run["result"].get(field, [])
    return {"items": values[offset:offset + limit], "total": len(values), "offset": offset, "limit": limit}


@router.get("/runs/{run_id}/candidates")
def candidates(run_id: str, request: Request, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=250)):
    return page(request, run_id, "candidates", offset, limit)


@router.get("/runs/{run_id}/hits")
def hits(run_id: str, request: Request, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=250)):
    return page(request, run_id, "hits", offset, limit)


@router.get("/runs/{run_id}/products")
def products(run_id: str, request: Request, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=250)):
    return page(request, run_id, "products", offset, limit)


@router.get("/runs/{run_id}/artifacts/{artifact_name}", response_class=Response)
def engine_artifact(run_id: str, artifact_name: Literal["raw_input", "raw_output"], request: Request):
    store = store_for(request)
    with store.tx() as db:
        run = jobs.require_run(db, run_id)
        name = run["result"].get("artifacts", {}).get(artifact_name)
    if not name:
        raise ApiError(404, "ARTIFACT_NOT_FOUND", "No archived engine artifact of this type")
    digest = name["sha256"]
    return Response(store.get_blob(digest), media_type="text/plain",
                    headers={"Content-Disposition": f'attachment; filename="{artifact_name}.txt"',
                             "X-Content-SHA256": digest})


@router.get("/reviewed-templates")
def reviewed_templates():
    return {"items": [{k: v for k, v in row.items() if k != "sequence"} for row in engines.templates()]}


class ReviewedImport(engines.Params):
    accession: str = Field(min_length=1, max_length=50)


@router.post("/projects/{project_id}/sequences/import-reviewed", response_model=Imported, status_code=201)
def import_reviewed(project_id: str, body: ReviewedImport, request: Request):
    row = next((entry for entry in engines.templates() if entry["accession"] == body.accession), None)
    if not row:
        raise ApiError(404, "REVIEWED_TEMPLATE_NOT_FOUND", "Reference is not in the local reviewed panel")
    text = f">{row['accession']}\n{row['sequence']}\n"
    model = ImportInput(format="fasta", text=text, name=row["name"],
                        source=Source(accession_version=row["accession"], organism=row["organism"]))
    return commit_import(store_for(request), project_id, model, text.encode("ascii"))
