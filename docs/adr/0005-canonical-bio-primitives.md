# ADR-0005: Canonical Layer-0 DNA & Oligo Primitives in `bio.py`

- **Date**: 2026-11-28
- **Status**: Accepted (Round 2)

## Context
Fundamental DNA primitives were duplicated or leaked across 8 modules:
- `reverse_complement` existed in 5 parallel forms: `engines._reverse_complement` (called cross-module 26 times as a private `_` helper), inline `str.maketrans` in `references.py:463`, `Bio.Seq.reverse_complement` in `sanger.py`, and `str(Seq(...).reverse_complement())` in `sequence_io.py` and `design_studio.py`.
- `engines._is_gt_wobble` and `engines._oligo_biophysics` were imported as private helpers by `design_studio.py` and `wetlab.py`.
- Strict Pydantic base models (`Params`, `WetlabModel`, `ToolModel`, `MSAModel`, etc.) and oligo constraints (`Oligo`, `LongOligo`, `MultiplexOligo`, `WetlabOligo`, `CustomPairInput`) were redefined independently in 6+ files.

## Options Considered
1. **Create Layer-0 `bio.py` with zero internal package imports (Chosen)**: Single canonical `reverse_complement` (full IUPAC DNA + preserves `-` alignment gaps), `oligo_biophysics`, `is_gt_wobble`, `StrictModel`, `Oligo`, `LongOligo`, `OligoTail`. Migrate all callers and delete the old private copies in `engines.py` and duplicate oligo definitions.
2. **Make `_reverse_complement`, `_is_gt_wobble`, `_oligo_biophysics` public inside `engines.py`**: *Rejected*: forces pure sequence utilities (`sanger.py`, `sequence_io.py`, `cds.py`) to depend on the 1,486-LOC Primer3/PCR engine module.

## Complexity & Deletion Test
- **Eliminated complexity**: Removes 5 duplicate reverse-complement implementations, 30+ cross-module private `_` accesses, and duplicated oligo type constraints.
- **Introduced complexity**: One small (~60 LOC) pure Layer-0 module with zero internal dependencies.
- **Deletion Test**: Deleting `bio.py` forces every sequence module to either re-implement complement tables or couple to `engines.py`.

## Consequences & Enforcement
- Enforced by `test_architecture.py`: `bio` has 0 internal imports; only `bio.py` implements `reverse_complement` / `maketrans` DNA complement; 0 cross-module private `_` accesses across `openmollab/`.
