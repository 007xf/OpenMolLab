# One local workflow, two interfaces

OpenMolLab is a Mac application first. The local API and CLI use the same project store and evidence, so a person can open and review the result without rerunning the work. Both **free deterministic sequence design** (Primer3, thermodynamics, in-silico PCR, ORFs, restriction digest, Gibson, Golden Gate, mutagenesis, codon optimization, custom BLAST+ indexing) and **existing measurement QC** run completely locally and offline, and never claim experimental validation.

## Free sequence design from Claude Code, Codex, AGY or another local agent

Inspect the free sequence design contract and run any deterministic tool locally without Computer Use:

```sh
tools/openmollab-local design-contract
tools/openmollab-local design-primers --fasta ./my_plasmid.fa --topology circular \
  --profile short-qpcr-v1 --probe --project-name "AI Plasmid Primers" --out-dir ./primer-out
tools/openmollab-local gibson --part Vec=vector.fa --part Insert=gene.fa \
  --project-name "Gibson Build" --construct-name "pBuild" --out-dir ./gibson-out
tools/openmollab-local codon-optimize --protein MASKGEELFT --host ecoli --avoid-enzyme BsaI \
  --project-name "Opt Build" --construct-name "GFP_opt"
tools/openmollab-local index-reference --dataset-id my-ref --name "My FASTA DB" --fasta ./ref.fa
tools/openmollab-local specificity --release-id <RELEASE_ID> --forward <F> --reverse <R> --max-mismatches 1
```

Other free sequence design commands: `thermo`, `pcr`, `orfs`, `restriction`, `golden-gate`, `mutagenesis`, `compose`. Passing `--save-project <PROJECT_ID>` or `--project-name <NAME>` saves designed sequences, constructs, and primer pairs directly into the shared local OpenMolLab workspace so the researcher can immediately inspect, visualize, and verify them in the native macOS app.

## Measurement QC workflow from Claude Code, Codex or another local agent

Ask the agent: “Use OpenMolLab CLI in this project to run a complete QC and archive workflow for this local file, then give me the result to review. Do not use Computer Use or send the source anywhere.”

With the current `OpenMolLab 0.13.1 Dev.app` in the project folder:

```sh
tools/openmollab-local workflow-contract
tools/openmollab-local workflow /path/to/samples.zip --project-name "QC review" --out-dir ./qc-output
```

The output directory must not exist. The CLI can start and shut down its own loopback service when the Mac app is closed, or use the one already open in the same workspace. Reuse a project with `--project <id>` only when requested. Known inputs: measured qPCR JSON, AB1, flat laboratory ZIP, Excel with an explicit column mapping, RDML with explicit run and control selection. See `surface` for callable local API routes and `call` to use them, with JSON, multipart or byte input. Native dialogs are not remote-controlled. Project and workspace are local; no remote API origin is accepted by `call`.

A completed workflow writes `REPORT.md`, `result.json`, and, where within budget, a `.omlp` package. Open the results from **数据 → 打开 AI 流程验收结果** to find the matching project and evidence on the Mac. A result is a QC analysis, not a verdict.

## If conversion is needed

Exit 3 and `needs_conversion` mean no archive was created. Read the generated `conversion-prompt.md` locally. If the supplied file is an acquired qPCR export with unambiguous fields, stage a qPCR JSON without changing or guessing values, and resume:

```sh
tools/openmollab-local workflow /path/to/unknown.vendor --project-name "QC review" \
  --converted ./converted.json --allow-ai-converted --expect-source-sha256 <initial-hash> \
  --out-dir ./qc-output-complete
```

Use automatic continuation only if the owner's task authorizes it, and report the machine-generated conversion as unverified against the source. If format cannot be decoded or source values or controls cannot be mapped, do not fill them in. Keep legacy originals; converted archive carries the normalized version and the source digest, not the original spreadsheet or vendor binary. Do not use external conversion sites or send the source elsewhere. The interactive Mac import instead previews a conversion before committing.

## Formats and connectors

- Open XML Excel: values-only .xlsx with sheet/header settings, columns for well/sample/assay/Cq and optional role. Selected formulas are rejected, even if a cached value exists. No macros/links or legacy .xls.
- RDML 1.2–1.4: measured qPCR Cq, explicitly selected by experiment and run; can list selections with `rdml-runs`. No proprietary binaries or digital-PCR partitions.
- LIMS: `lims-fetch --port PORT --batch BATCH --out lims-preview.json` uses a compatible read-only localhost bridge. `lims-package lims-preview.json --confirm HASH --out lab.zip` creates a local archive, then use the same `workflow` command. This bridge has not been connected to the user's production LIMS.
- The separate `openmollab.elab_read` tool implements single-experiment read-only eLabFTW metadata for explicitly configured HTTPS and reviewed connection settings; no real instance has been contacted. It is not a generic lab data converter and does not retrieve attachments or edit experiments.
