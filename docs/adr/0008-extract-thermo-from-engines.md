# ADR-0008: Extract Pure Layer-1 `thermo.py` from `engines.py` and Encapsulate `primer3.bindings`

- **Date**: 2026-11-28
- **Status**: Accepted (Round 3)

## Context
`engines.py` (1,443 LOC) mixed two separate concerns:
1. Pure in-process `primer3-py` thermodynamics (`Conditions`, `ThermoParams`, `>60 bp`-safe `safe_calc_*`, `score_primer_binding_risk`, `predict_amplicon_thermo`).
2. External `primer3_core` subprocess binary discovery, boulder I/O design, and in-silico PCR.

Meanwhile, 5 domain modules (`crispr.py`, `wetlab.py`, `design_studio.py`, `multiplex.py`, `engines.py`) imported `from primer3 import bindings` directly—bypassing safe `>60 bp` wrappers in some call sites and duplicating salt-condition dictionary construction (`mv_conc`, `dv_conc`, `dntp_conc`, `dna_conc`) across files.

## Options Considered
1. **Extract pure Layer-1 `thermo.py` (depends only on `bio.py` + `primer3`), keep `analyze_oligos` & subprocess `design`/`simulate_pcr` in `engines.py` (Chosen)**:
   - `thermo.py` owns `Conditions`, `ThermoParams`, `conditions_kwargs`, `thermo_struct`, `safe_calc_tm`, `safe_calc_hairpin`, `safe_calc_homodimer`, `safe_calc_heterodimer`, `safe_calc_end_stability`, `score_primer_binding_risk`, `predict_amplicon_thermo`.
   - Every caller (`crispr`, `wetlab`, `multiplex`, `references`, `constructs`, `cloning`, `codon_opt`, `engines`) calls `thermo.safe_calc_*` instead of raw `primer3.bindings.calc_*`.
   - `engines.py` imports and uses `thermo` symbols directly (preserving existing external/test imports `engines.score_primer_binding_risk`, `engines.analyze_oligos`, `engines.Conditions`, `engines.ThermoParams`).
2. **Move `analyze_oligos` and `capabilities()` into `thermo.py`**: *Rejected*: couples pure thermodynamic math to subprocess `primer3_core --about` probing and `worker` capability discovery.

## Complexity & Deletion Test
- **Eliminated complexity**: Centralizes all `primer3.bindings.calc_*` calls into ONE `>60 bp`-safe Layer-1 module, deletes 6 duplicated salt-condition dict literals, and decouples `wetlab`, `crispr`, `constructs`, `cloning`, `codon_opt`, and `references` thermo calls from Primer3 boulder orchestration.
- **Deletion Test**: Deleting `thermo.py` scatters raw `primer3.bindings` calls back across 7 modules and re-exposes the `>60 bp` `primer3-py` crash vector.

## Consequences & Enforcement
- Enforced by `test_architecture.py`: `thermo` depends only on `bio`; NO module outside `thermo.py` may call `primer3.bindings.calc_*` directly!
