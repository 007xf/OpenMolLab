# ADR-0009: Decompose `design_studio.py` (2,505 LOC) into Four Cohesive Domain Modules + Thin Router

- **Date**: 2026-11-28
- **Status**: Accepted (Round 3)

## Context
`design_studio.py` grew to 2,505 LOC combining 6 distinct molecular biology domains in one file: construct/part I/O & composition, 6-frame ORF & REBASE restriction analysis, Gibson/Golden Gate/mutagenesis cloning, host codon optimization & synthesis complexity screening, and 11 FastAPI `/tools/*` routes. Any edit to Golden Gate domestication or codon optimization touched the same 2,500-line monolith, blocking parallel agent/human development and forcing `crispr.py` to import the entire monolith solely for `SequenceSource` and `resolve_record`.

## Options Considered
1. **Decompose into 4 flat sibling domain modules + concise `design_studio.py` HTTP router (Chosen)**:
   - `constructs.py` (~280 LOC): `SequenceSource`, `AssemblyPart`, `ComposeSegment`, `ComposeInput`, `resolve_record`, `resolve_part`, `save_construct`, `pick_core_primer`, `primer_metrics`, `clean_acgt_part`, `compose_construct`.
   - `orfs_restriction.py` (~250 LOC): `ORFInput`, `RestrictionInput`, `find_orfs_in_sequence`, `analyze_restriction`.
   - `cloning.py` (~820 LOC): `TYPE_IIS_ENZYMES`, `GibsonInput`, `GoldenGateInput`, `MutagenesisInput`, `design_gibson`, `evaluate_gg_fidelity`, `design_golden_gate`, `design_mutagenesis`.
   - `codon_opt.py` (~720 LOC): `AMINO_ACIDS`, `HOST_CODONS`, `CodonOptimizeInput`, `SynthesisCheckInput`, `find_repeats`, `check_synthesis_complexity`, `optimize_codons`.
   - `design_studio.py` (~180 LOC): FastAPI `router` (`/tools/*`), `DirectDesignInput`, `DirectPCRInput`, and route handlers (keeping only the 2 frozen-test compatibility aliases `_evaluate_gg_fidelity`, `_find_repeats` for `test_workflow_regressions.py`).
   - Migrate internal callers (`crispr.py`, `design_cli.py`, `mcp_server.py`) directly to the owning domain module rather than routing through a barrel facade.
2. **Create a nested `openmollab/studio/` subpackage**: *Rejected for now* (recorded in `pending-decisions.md` PD-003): requires modifying `pyproject.toml` package list and breaks flat-package symmetry.

## Complexity & Deletion Test
- **Eliminated complexity**: Replaces one 2,505-LOC god module with 4 single-responsibility domain modules (250–820 LOC each) and a 180-LOC router; removes `crispr -> design_studio` coupling; enables conflict-free parallel work across cloning, codon optimization, ORFs/restriction, and construct I/O.
- **Deletion Test**: Each extracted module encapsulates a complete biological workflow with a small public surface (2–4 entry functions) and zero cross-sibling circularity (`cloning`/`codon_opt` -> `constructs` -> `sequences`/`thermo`/`bio`).

## Consequences & Enforcement
- Exact HTTP paths and OpenAPI 3.1 schema remain byte-for-byte identical.
- Enforced by `test_architecture.py`: `crispr` must not import `design_studio`; `constructs` must not import `cloning`, `codon_opt`, `orfs_restriction`, or `design_studio`; `orfs_restriction`, `cloning`, `codon_opt` must not import `design_studio`.
