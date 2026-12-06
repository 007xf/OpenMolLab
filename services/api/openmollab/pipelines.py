"""End-to-end automated molecular biology pipelines facade & router (Layer 3).

Exposes the 3 deterministic offline workflows uniformly across HTTP API, local CLI, MCP,
and macOS SwiftUI while delegating each pipeline implementation to its dedicated module:
- ``pipeline_gene_to_plasmid``
- ``pipeline_mutagenesis``
- ``pipeline_qpcr``
"""
from __future__ import annotations

from contextlib import nullcontext
from typing import Any, Literal

from fastapi import APIRouter, Request

from . import pipeline_common
from .pipeline_common import PIPELINE_SCHEMA
from .pipeline_gene_to_plasmid import GeneToPlasmidInput, run_gene_to_plasmid
from .pipeline_mutagenesis import MutagenesisToVerifyInput, run_mutagenesis_to_verify
from .pipeline_qpcr import QpcrAssayToQcInput, run_qpcr_assay_to_qc
from .storage import ApiError, Store, store_for

__all__ = [
    "AFFINITY_TAGS_AA",
    "PIPELINE_CATALOG",
    "PIPELINE_SCHEMA",
    "GeneToPlasmidInput",
    "MutagenesisToVerifyInput",
    "QpcrAssayToQcInput",
    "api_gene_to_plasmid",
    "api_mutagenesis_to_verify",
    "api_qpcr_assay_to_qc",
    "list_pipelines",
    "router",
    "run_gene_to_plasmid",
    "run_mutagenesis_to_verify",
    "run_pipeline_by_name",
    "run_qpcr_assay_to_qc",
]

AFFINITY_TAGS_AA = pipeline_common.AFFINITY_TAGS_AA
router = APIRouter(tags=["Automated pipelines"])

PIPELINE_CATALOG = [
    {
        "id": "gene-to-plasmid",
        "title": "Gene/Protein -> Expression Plasmid",
        "description": (
            "One-click codon optimization & domestication, Gibson/Golden Gate/restriction cloning assembly, "
            "oligo order CSV + wet-lab PCR/assembly mixes, and universal + walking full-length sequencing plan."
        ),
        "endpoint": "/api/v1/pipelines/gene-to-plasmid",
        "cli": "tools/openmollab-local pipeline gene-to-plasmid --spec SPEC.json",
        "mcp_tool": "run_pipeline",
    },
    {
        "id": "mutagenesis-to-verify",
        "title": "Site-Directed Mutagenesis -> Sequencing Verification",
        "description": (
            "Two-stage or full-chain mutagenesis primer design, spliced CDS protein consequence, PCR prep, "
            "mutation-covering sequencing primers, and Sanger (.ab1)/whole-plasmid (.fastq/.fasta) verification + archive."
        ),
        "endpoint": "/api/v1/pipelines/mutagenesis-to-verify",
        "cli": "tools/openmollab-local pipeline mutagenesis-to-verify --spec SPEC.json",
        "mcp_tool": "run_pipeline",
    },
    {
        "id": "qpcr-assay-to-qc",
        "title": "qPCR Assay Design -> Plate QC & Frozen Report",
        "description": (
            "Two-stage or full-chain qPCR/isoform RT-PCR design, local BLAST+ specificity screening, "
            "theoretical amplicon Tm, measured .xlsx/.rdml/JSON plate analysis, melt Tm verification, "
            "MIQE standard curve check, evidence archiving, and frozen RUO report generation."
        ),
        "endpoint": "/api/v1/pipelines/qpcr-assay-to-qc",
        "cli": "tools/openmollab-local pipeline qpcr-assay-to-qc --spec SPEC.json",
        "mcp_tool": "run_pipeline",
    },
]


def run_pipeline_by_name(
    pipeline: Literal["gene-to-plasmid", "mutagenesis-to-verify", "qpcr-assay-to-qc"],
    params: dict[str, Any],
    store: Store | None = None,
) -> dict[str, Any]:
    """Dispatch any of the 3 standardized pipelines by canonical identifier."""
    if pipeline == "gene-to-plasmid":
        return run_gene_to_plasmid(GeneToPlasmidInput.model_validate(params), store=store)
    if pipeline == "mutagenesis-to-verify":
        return run_mutagenesis_to_verify(MutagenesisToVerifyInput.model_validate(params), store=store)
    if pipeline == "qpcr-assay-to-qc":
        return run_qpcr_assay_to_qc(QpcrAssayToQcInput.model_validate(params), store=store)
    raise ApiError(422, "UNKNOWN_PIPELINE", f"Unsupported pipeline '{pipeline}'.")


# ===========================================================================
# FastAPI Routes
# ===========================================================================

@router.get("/pipelines")
def list_pipelines() -> dict[str, Any]:
    """List available deterministic offline end-to-end molecular biology pipelines."""
    return {"schema": PIPELINE_SCHEMA, "count": len(PIPELINE_CATALOG), "items": PIPELINE_CATALOG}


@router.post("/pipelines/gene-to-plasmid")
def api_gene_to_plasmid(body: GeneToPlasmidInput, request: Request) -> dict[str, Any]:
    """Run Pipeline 1: Gene/protein -> expression plasmid design, wet-lab prep, and sequencing plan."""
    store = store_for(request)
    with store.atomic_write() if body.save_to_project_id else nullcontext():
        return run_gene_to_plasmid(body, store=store)


@router.post("/pipelines/mutagenesis-to-verify")
def api_mutagenesis_to_verify(body: MutagenesisToVerifyInput, request: Request) -> dict[str, Any]:
    """Run Pipeline 2: Site-directed mutagenesis design -> Sanger/whole-plasmid verification."""
    store = store_for(request)
    writes = body.save_to_project_id or (
        body.stage in {"verify", "full"} and body.archive_evidence and (body.expected_project_id or body.project_id)
    )
    with store.atomic_write() if writes else nullcontext():
        return run_mutagenesis_to_verify(body, store=store)


@router.post("/pipelines/qpcr-assay-to-qc")
def api_qpcr_assay_to_qc(body: QpcrAssayToQcInput, request: Request) -> dict[str, Any]:
    """Run Pipeline 3: qPCR/isoform assay design -> measured plate QC, melt Tm match, and frozen report."""
    store = store_for(request)
    writes = body.save_to_project_id or (body.stage in {"qc", "full"} and body.archive_evidence and body.project_id)
    with store.atomic_write() if writes else nullcontext():
        return run_qpcr_assay_to_qc(body, store=store)
