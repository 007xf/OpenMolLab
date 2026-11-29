# Product & Architectural Decisions Log (`PD-001`–`PD-004`)

All four items below were approved by the user ("全部按你推荐的来") and executed cleanly on `0.9.1`.

---

## PD-001: Sync `arch/governance` to Main Workspace & Cut `OpenMolLab 0.9.1 Dev.app` — **DECIDED & EXECUTED**
- **Decision**: Sync the governed codebase to the OneDrive OpenMolLab directory (without creating `.git` in OneDrive or touching existing `OpenMolLab 0.8.0 Dev.app`, `OpenMolLab 0.9.0 Dev.app`, or user workspace data), bump version to `0.9.1` (sharing `.local/share/openmollab-dev-0.9` seamlessly), add `OpenMolLab 0.9.1 Dev.app` as top priority in `tools/openmollab-local` (automatically inherited by `tools/openmollab-mcp`), and build + strictly codesign + bilingual smoke-test `OpenMolLab 0.9.1 Dev.app`.

## PD-002: `POST /api/v1/quality/sanger` vs `POST /api/v1/quality/sanger/trace` — **DECIDED & EXECUTED (Option A)**
- **Decision**: Keep both endpoints permanently with explicit module documentation in `services/api/openmollab/quality.py` distinguishing minimal ABIF summary (`PBAS`+`PCON` only) from full analyzed chromatogram traces (`sanger.parse_trace` requiring `PLOC` + `DATA9-12` + `FWO_1`). Zero breaking external API change.

## PD-003: Flat Package Layout (`openmollab/*.py`) vs Nested Subpackages — **DECIDED & EXECUTED**
- **Decision**: Retain the flat, cohesive `openmollab/*.py` module layout with strict machine-enforced unidirectional layer boundaries (`test_architecture.py`), preserving all public import paths cleanly.

## PD-004: Legacy `<domain>.SCHEMA` Compatibility Aliases — **DECIDED & EXECUTED**
- **Decision**: Retain the 1-line `SCHEMA = schema.<NAME>_SCHEMA` aliases on domain modules through `0.9.x` for backward compatibility with `test_next_delivery.py` and external callers while keeping `schema.py` as the sole authoritative DDL owner; revisit deprecation only at `1.0.0`.
