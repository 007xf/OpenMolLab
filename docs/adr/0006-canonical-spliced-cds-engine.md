# ADR-0006: Single Canonical Spliced-CDS Variant Consequence Engine (`cds.py`)

- **Date**: 2026-11-28
- **Status**: Accepted (Round 2)

## Context
Spliced single- and multi-segment CDS coordinate resolution, start/stop/splice boundary disruption detection, reverse-strand splicing, translation, and variant consequence classification (`silent`, `missense`, `nonsense`, `stop_loss`, `start_loss`, `splice_boundary_disruption`, `cds_boundary_disruption`, `frameshift`, `in_frame_insertion`, `in_frame_deletion`) were duplicated verbatim (~120 LOC each) in `sanger.py:_annotate_variant_on_cds` and `design_studio.py:design_mutagenesis`. Any bug fix to boundary logic had to be applied in two places.

## Options Considered
1. **Extract Layer-1 `cds.py` (`evaluate_cds_segments`, `annotate_variant_on_cds`, `evaluate_mutagenesis_cds`) (Chosen)**: Encapsulate the shared coordinate/splicing/translation engine once in `cds.py` (depends only on `bio.py` and `Bio`), with thin domain formatters preserving both Sanger's multi-CDS list shape and Mutagenesis's single-`protein_effect` dict shape identically.
2. **Have `design_studio.py` import `sanger._annotate_variant_on_cds`**: *Rejected*: couples mutagenesis design to the Sanger ABIF chromatogram/alignment router module and leaks Sanger-specific `codon_context_seq` formatting.

## Complexity & Deletion Test
- **Eliminated complexity**: Deletes ~220 LOC of duplicated spliced-CDS consequence code across `sanger.py` and `design_studio.py` into one ~130 LOC authoritative module (net ~90 LOC reduction + single source of biological truth).
- **Deletion Test**: Deleting `cds.py` immediately restores dual maintenance of spliced-CDS translation rules across two unrelated modules.

## Consequences & Enforcement
- Exact Sanger and Mutagenesis output shapes preserved (locked by `test_workflow_regressions.py` + `test_r2_baseline.py`).
- Enforced by `test_architecture.py`: `cds` depends only on `bio`.
