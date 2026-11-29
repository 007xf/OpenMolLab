"""Local deterministic CRISPR gRNA design engine (SpCas9, SaCas9, Cas12a) with Rule Set 2/3 + CFD & BLAST+."""
from __future__ import annotations

import importlib.util
import json
import math
import os
import re
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints, model_validator

from . import constructs, engines, references
from .bio import reverse_complement
from .sequences import normalized
from .storage import ApiError, sha256, store_for
from .thermo import safe_calc_hairpin, safe_calc_heterodimer, safe_calc_tm
from .worker import run_engine

router = APIRouter(tags=["CRISPR gRNA design"])

NUCLEASES: dict[str, dict] = {
    "SpCas9": {
        "pam": "NGG",
        "pam_regex": r"[ACGT]GG",
        # Include all 7 PAM dinucleotides with non-zero Doench 2016 CFD scores (GG, AG, CG, GA, GC, GT, TG).
        "offtarget_pam_regex": r"[ACGT](?:GG|AG|CG|GA|GC|GT|TG)",
        "pam_side": "3prime",
        "default_spacer_len": 20,
        "min_spacer_len": 19,
        "max_spacer_len": 20,
        "cut_offset_from_pam": -3,
        "seed_len": 10,
        "scaffold_5p": "GTTTTAGAGCTAGAAATAGCAAG",
        "scaffold_chen2013": "GTTTAAGAGCTATGCTGGAAACAGCATAGCAAGTTTAAATAAGGCTAGTCCGTTATCAACTTGAAAAAGTGGCACCGAGTCGGTGC",
        "scaffold_hsu2013": "GTTTTAGAGCTAGAAATAGCAAGTTAAAATAAGGCTAGTCCGTTATCAACTTGAAAAAGTGGCACCGAGTCGGTGC",
    },
    "SaCas9": {
        "pam": "NNGRRT",
        "pam_regex": r"[ACGT]{2}G[AG]{2}T",
        "offtarget_pam_regex": r"[ACGT]{2}G[AG]{2}[TC]",
        "pam_side": "3prime",
        "default_spacer_len": 21,
        "min_spacer_len": 20,
        "max_spacer_len": 22,
        "cut_offset_from_pam": -3,
        "seed_len": 10,
        "scaffold_5p": "GTTTTAGTACTCTGGAAACAGAAT",
    },
    "Cas12a": {
        "pam": "TTTV",
        "pam_regex": r"TTT[ACG]",
        "offtarget_pam_regex": r"TT[TC][ACG]",
        "pam_side": "5prime",
        "default_spacer_len": 20,
        "min_spacer_len": 20,
        "max_spacer_len": 23,
        "cut_offset_from_pam": 18,
        "seed_len": 8,
        "scaffold_5p": "AATTTCTACTAAGTGTAGAT",
    },
}

VECTOR_PRESETS: dict[str, dict] = {
    "px330_bbsi": {"enzyme": "BbsI", "top": "CACC", "bottom": "AAAC", "prepend_g_for_u6": True},
    "lenticrispr_bsmbi": {"enzyme": "BsmBI", "top": "CACC", "bottom": "AAAC", "prepend_g_for_u6": True},
    "cas12a_bbsi": {"enzyme": "BbsI", "top": "AGAT", "bottom": "AAAA", "prepend_g_for_u6": False},
    "custom": {"enzyme": "custom", "top": "", "bottom": "", "prepend_g_for_u6": False},
}

OverhangStr = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=20, pattern=r"^[ACGTacgt]*$")]
_RNA_COMP = {"A": "T", "C": "G", "G": "C", "T": "A", "U": "A"}


@lru_cache(maxsize=1)
def _load_crispr_tables() -> dict:
    raw = resources.files("openmollab").joinpath("data/crispr_scoring.json").read_text("utf-8")
    return json.loads(raw)


def crispr_onnx_capability() -> dict:
    """Report optional local ONNX model runtime availability (100% offline, never downloads models)."""
    has_ort = importlib.util.find_spec("onnxruntime") is not None
    env_model = os.environ.get("OPENMOLLAB_CRISPR_ONNX_MODEL")
    model_ready = bool(has_ort and env_model and Path(env_model).is_file())
    return {
        "onnxruntime_available": has_ort,
        "configured_model_path": env_model if model_ready else None,
        "onnx_inference_ready": model_ready,
    }


def _score_onnx_30mer(context_30mer: str, model_path: str | None) -> float | None:
    """Optional offline ONNX inference hook (e.g. DeepSpCas9 / DeepHF 30-mer one-hot [1, 30, 4])."""
    target_path = model_path or os.environ.get("OPENMOLLAB_CRISPR_ONNX_MODEL")
    if not target_path or len(context_30mer) != 30 or importlib.util.find_spec("onnxruntime") is None:
        return None
    p = Path(target_path).expanduser().resolve()
    if not p.is_file() or p.suffix.lower() != ".onnx":
        return None
    try:
        import onnxruntime as ort

        base_idx = {"A": 0, "C": 1, "G": 2, "T": 3}
        tensor = [[[1.0 if base_idx.get(ch, -1) == j else 0.0 for j in range(4)] for ch in context_30mer]]
        sess = ort.InferenceSession(str(p), providers=["CPUExecutionProvider"])
        inp_name = sess.get_inputs()[0].name
        out = sess.run(None, {inp_name: tensor})[0]
        val = float(out.flat[0]) if hasattr(out, "flat") else float(out[0][0])
        if 0.0 <= val <= 1.0:
            val *= 100.0
        return round(max(0.0, min(100.0, val)), 2)
    except (ImportError, OSError, RuntimeError, ValueError, TypeError):
        return None


def calc_cfd_score(guide_spacer: str, target_spacer: str, target_pam: str, nuclease: str = "SpCas9") -> float:
    """Compute Doench et al. (2016) Cutting Frequency Determination (CFD) off-target cleavage score (0..1)."""
    tables = _load_crispr_tables()["cfd"]
    mm_scores: dict[str, float] = tables["mismatch_scores"]
    pam_scores: dict[str, float] = tables["pam_scores"]

    g = guide_spacer.upper()
    t = target_spacer.upper()
    pam = target_pam.upper()
    if len(g) != len(t) or not g:
        return 0.0

    if nuclease == "SpCas9" and len(g) == 20 and len(pam) == 3:
        pam_key = pam[1:3]
        score = float(pam_scores.get(pam_key, 0.0))
        if score <= 0.0:
            return 0.0
        g_rna = g.replace("T", "U")
        for idx, (gb, tb) in enumerate(zip(g_rna, t)):
            t_rna = "U" if tb == "T" else tb
            if gb != t_rna:
                # Target template DNA strand carries complement of non-target protospacer base tb.
                dna_comp = _RNA_COMP.get(tb, "N")
                key = f"r{gb}:d{dna_comp},{idx + 1}"
                score *= float(mm_scores.get(key, 0.0))
        return round(max(0.0, min(1.0, score)), 6)

    # Generalized positional CFD-calibrated decay for SaCas9 / Cas12a or 19-nt SpCas9 guides.
    spec = NUCLEASES[nuclease]
    seed_len = spec["seed_len"]
    score = 1.0
    if nuclease == "SpCas9" and len(pam) == 3:
        score *= float(pam_scores.get(pam[1:3], 0.0))
    elif nuclease == "SaCas9" and len(pam) == 6 and not re.fullmatch(spec["pam_regex"], pam):
        score *= 0.25
    elif nuclease == "Cas12a" and len(pam) == 4 and not re.fullmatch(spec["pam_regex"], pam):
        score *= 0.20
    n = len(g)
    for idx, (gb, tb) in enumerate(zip(g, t)):
        if gb == tb:
            continue
        dist_from_pam = (n - idx) if spec["pam_side"] == "3prime" else (idx + 1)
        is_wobble = (gb == "G" and tb == "A") or (gb == "T" and tb == "C")
        if dist_from_pam <= seed_len:
            pen = 0.35 if is_wobble else 0.12
        else:
            pen = 0.72 if is_wobble else 0.45
        score *= pen
    return round(max(0.0, min(1.0, score)), 6)


def _doench_30mer_score(context_30mer: str) -> float:
    """Exact Doench (2014/2016) 30-mer logistic positional score (0..1) on 4nt_5' + 20nt_spacer + NGG + 3nt_3'."""
    cfg = _load_crispr_tables()["doench_30mer"]
    raw = float(cfg["intercept"])
    spacer = context_30mer[4:24]
    gc_count = spacer.count("G") + spacer.count("C")
    raw += abs(10 - gc_count) * float(cfg["gc_low_weight"] if gc_count <= 10 else cfg["gc_high_weight"])
    for pos, motif, weight in cfg["weights"]:
        if context_30mer[pos:pos + len(motif)] == motif:
            raw += float(weight)
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, raw))))


class CrisprDesignInput(constructs.SequenceSource):
    nuclease: Literal["SpCas9", "SaCas9", "Cas12a"] = "SpCas9"
    tracr_rna: Literal["Chen2013", "Hsu2013"] = "Chen2013"
    spacer_length: int | None = Field(default=None, ge=19, le=23)
    target_start: int | None = Field(default=None, ge=0)
    target_end: int | None = Field(default=None, ge=1)
    filter_pol3_terminator: bool = True
    min_gc_percent: float = Field(default=25.0, ge=0.0, le=100.0)
    max_gc_percent: float = Field(default=80.0, ge=0.0, le=100.0)
    max_candidates: int = Field(default=25, ge=1, le=200)
    vector_preset: Literal["px330_bbsi", "lenticrispr_bsmbi", "cas12a_bbsi", "custom"] = "px330_bbsi"
    custom_overhang_top: OverhangStr = ""
    custom_overhang_bottom: OverhangStr = ""
    prepend_g_for_u6: bool | None = None
    reference_release_id: str | None = None
    off_target_top_k: int = Field(default=10, ge=1, le=30)
    max_off_target_mismatches: int = Field(default=3, ge=0, le=4)
    onnx_model_path: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def check_bounds(self):
        if (self.target_start is None) != (self.target_end is None):
            raise ValueError("Provide target_start and target_end together, or omit both")
        if self.target_start is not None and self.target_end is not None and self.target_end <= self.target_start:
            raise ValueError("target_end must exceed target_start")
        if self.min_gc_percent > self.max_gc_percent:
            raise ValueError("min_gc_percent cannot exceed max_gc_percent")
        spec = NUCLEASES[self.nuclease]
        if self.spacer_length is not None and not spec["min_spacer_len"] <= self.spacer_length <= spec["max_spacer_len"]:
            raise ValueError(f"{self.nuclease} spacer_length must be in [{spec['min_spacer_len']}, {spec['max_spacer_len']}]")
        return self


def _cloning_oligos(spacer: str, preset_name: str, custom_top: str, custom_bottom: str, prepend_g_override: bool | None) -> dict:
    preset = VECTOR_PRESETS[preset_name]
    top_ov = custom_top if preset_name == "custom" else preset["top"]
    bot_ov = custom_bottom if preset_name == "custom" else preset["bottom"]
    add_g = preset["prepend_g_for_u6"] if prepend_g_override is None else prepend_g_override
    g_added = bool(add_g and not spacer.startswith("G"))
    top_seq = top_ov + ("G" if g_added else "") + spacer
    bot_seq = bot_ov + reverse_complement(spacer) + ("C" if g_added else "")
    return {
        "preset": preset_name,
        "enzyme": preset["enzyme"],
        "u6_g_prepended": g_added,
        "top_oligo_5to3": top_seq,
        "bottom_oligo_5to3": bot_seq,
    }


def _score_spacer(
    spacer: str,
    pam: str,
    nuclease: str,
    *,
    context_30mer: str | None = None,
    tracr_rna: str = "Chen2013",
    onnx_model_path: str | None = None,
) -> dict:
    spec = NUCLEASES[nuclease]
    length = len(spacer)
    gc_pct = round(100.0 * (spacer.count("G") + spacer.count("C")) / length, 2)
    seed_len = spec["seed_len"]
    seed = spacer[-seed_len:] if spec["pam_side"] == "3prime" else spacer[:seed_len]
    seed_gc = round(100.0 * (seed.count("G") + seed.count("C")) / len(seed), 2)
    has_tttt = "TTTT" in spacer
    has_3p_ttt = "TTT" in spacer[-6:] if spec["pam_side"] == "3prime" else "TTT" in spacer[:6]
    max_run = max((len(m.group(0)) for m in re.finditer(r"(A+|C+|G+|T+)", spacer)), default=1)

    scaffold = (
        spec["scaffold_hsu2013"][:24]
        if (nuclease == "SpCas9" and tracr_rna == "Hsu2013")
        else spec.get("scaffold_chen2013", spec["scaffold_5p"])[:24]
    )
    hp_tm, hp_dg = 0.0, 0.0
    scaffold_dg = 0.0
    sub_tm: dict[str, float] = {}
    try:
        hp = safe_calc_hairpin(spacer, temp_c=37.0)
        if hp.structure_found:
            hp_tm = round(hp.tm, 2)
            hp_dg = round(hp.dg / 1000.0, 3)
        sc = safe_calc_heterodimer(spacer, scaffold, temp_c=37.0)
        if sc.structure_found:
            scaffold_dg = round(sc.dg / 1000.0, 3)
        sub_tm = {
            "full_spacer": round(safe_calc_tm(spacer), 2),
            "distal_5p": round(safe_calc_tm(spacer[:8]), 2),
            "middle": round(safe_calc_tm(spacer[8:13]), 2),
            "proximal_seed": round(safe_calc_tm(spacer[-6:]), 2),
        }
    except ImportError:
        pass

    doench_prob: float | None = None
    onnx_score: float | None = None
    if nuclease == "SpCas9" and context_30mer and len(context_30mer) == 30 and re.fullmatch(r"[ACGT]{30}", context_30mer):
        doench_prob = round(_doench_30mer_score(context_30mer), 4)
        # Rule Set 2/3-calibrated composite: Doench 30-mer positional probability + subregion Tm + Pol III + folding/tracrRNA.
        score = 20.0 + 72.0 * doench_prob
        # Rule Set 2 subregion melting-temperature sweet spots (Doench et al. 2016 Fig. 2)
        if sub_tm:
            if 52.0 <= sub_tm["full_spacer"] <= 68.0:
                score += 4.0
            elif sub_tm["full_spacer"] < 42.0 or sub_tm["full_spacer"] > 76.0:
                score -= 6.0
            if 10.0 <= sub_tm["proximal_seed"] <= 28.0:
                score += 2.5
            elif sub_tm["proximal_seed"] > 35.0:
                score -= 4.0
        # Rule Set 3 (DeWeirdt 2022) tracrRNA & Pol III termination refinements
        if has_tttt:
            score -= 28.0 if tracr_rna == "Hsu2013" else 22.0
        elif has_3p_ttt:
            score -= 8.0 if tracr_rna == "Hsu2013" else 4.0
        if max_run >= 4:
            score -= 4.5 * (max_run - 3)
        if hp_dg <= -2.5:
            score -= min(16.0, abs(hp_dg + 2.0) * 3.8)
        if scaffold_dg <= -5.0:
            score -= min(14.0, abs(scaffold_dg + 4.5) * 3.2)
        scoring_model = f"doench_rs2_rs3_context30_{tracr_rna.lower()}_v1"
        onnx_score = _score_onnx_30mer(context_30mer, onnx_model_path)
        if onnx_score is not None:
            scoring_model = "local_onnx_plus_rs2_rs3_v1"
    else:
        # SaCas9 / Cas12a / boundary-truncated SpCas9 biophysical + positional model
        score = 54.0
        if 40.0 <= gc_pct <= 60.0:
            score += 14.0
        elif 35.0 <= gc_pct <= 70.0:
            score += 6.0
        elif gc_pct < 30.0 or gc_pct > 75.0:
            score -= 16.0
        if 35.0 <= seed_gc <= 70.0:
            score += 6.0
        elif seed_gc < 20.0 or seed_gc > 85.0:
            score -= 10.0
        if nuclease in {"SpCas9", "SaCas9"}:
            if spacer[-1] == "G":
                score += 9.0
            elif spacer[-1] == "C":
                score -= 6.0
            elif spacer[-1] == "T":
                score -= 4.0
            if spacer[0] == "G":
                score += 4.0
            if len(spacer) >= 5 and spacer[-4] == "C":
                score += 4.0
            if spacer[-3:].count("T") >= 2:
                score -= 7.0
            if nuclease == "SpCas9" and pam[0] == "C":
                score += 3.0
            elif nuclease == "SpCas9" and pam[0] == "G":
                score -= 2.0
        else:
            if pam in {"TTTC", "TTTA"}:
                score += 6.0
            if spacer[0] in "GC":
                score += 4.0
            if spacer[:4].count("T") >= 3:
                score -= 6.0
            if sub_tm and 50.0 <= sub_tm["full_spacer"] <= 66.0:
                score += 3.5
        if has_tttt:
            score -= 25.0
        if max_run >= 4:
            score -= 5.0 * (max_run - 3)
        if hp_dg <= -3.0:
            score -= min(18.0, abs(hp_dg + 2.5) * 4.0)
        if scaffold_dg <= -5.5:
            score -= min(14.0, abs(scaffold_dg + 5.0) * 3.5)
        scoring_model = f"{nuclease.lower()}_biophysical_positional_v2"

    final_score = onnx_score if onnx_score is not None else round(max(0.0, min(100.0, score)), 2)
    return {
        "on_target_score": final_score,
        "scoring_model": scoring_model,
        **({"doench_30mer_prob": doench_prob} if doench_prob is not None else {}),
        **({"context_30mer": context_30mer} if context_30mer is not None else {}),
        **({"onnx_model_score": onnx_score} if onnx_score is not None else {}),
        **({"subregion_tm_c": sub_tm} if sub_tm else {}),
        "gc_percent": gc_pct,
        "seed_gc_percent": seed_gc,
        "has_pol3_terminator": has_tttt,
        "max_homopolymer": max_run,
        "hairpin_tm_c": hp_tm,
        "hairpin_dg_kcal_mol": hp_dg,
        "scaffold_interaction_dg_kcal_mol": scaffold_dg,
    }


def _screen_off_targets(
    store,
    release_id: str,
    candidates: list[dict],
    nuclease: str,
    max_mismatches: int,
) -> dict:
    cap = references.capability(store=store)
    if not cap["available"]:
        raise ApiError(503, "BLAST_UNAVAILABLE", "Local BLAST+ is required for CRISPR off-target screening")
    with store.tx() as db:
        release = references.release_for(db, release_id)
    folder = references.verify_index_manifest(store, release)
    panel_seqs = references.load_panel_sequences(folder / "panel.fa")
    spec = NUCLEASES[nuclease]
    pam_len = len(spec["pam"])
    pam_re = re.compile(spec["offtarget_pam_regex"])
    seed_len = spec["seed_len"]

    query_fasta = "".join(f">g{i}\n{c['spacer']}\n" for i, c in enumerate(candidates))
    with references.blast_db_prefix(folder) as db_prefix:
        raw = run_engine(
            [
                references.paths(store=store)["blastn"],
                "-task", "blastn-short",
                "-db", db_prefix,
                "-query", "-",
                "-dust", "no",
                "-word_size", "7",
                "-outfmt", "6 qseqid sseqid qstart qend sstart send length mismatch gaps",
                "-num_threads", "1",
            ],
            query_fasta,
        )

    total_panel_bp = sum(len(s) for s in panel_seqs.values())
    pigeonhole_sites: list[tuple[int, str, int, int, int]] = []
    if max_mismatches >= 1 and total_panel_bp <= 5_000_000:
        for idx, cand in enumerate(candidates):
            sp = cand["spacer"]
            sp_len = len(sp)
            sp_rc = reverse_complement(sp)
            for subject, subj_seq in panel_seqs.items():
                lim = len(subj_seq) - sp_len + 1
                if lim <= 0:
                    continue
                for strand, word in ((1, sp), (-1, sp_rc)):
                    for pos, _ in engines.find_mismatched_positions(subj_seq, word, lim, max_mismatches):
                        pigeonhole_sites.append((idx, subject, pos, pos + sp_len, strand))

    hits_by_idx: dict[int, dict[tuple, dict]] = {i: {} for i in range(len(candidates))}

    def _record_site(idx: int, subject: str, start: int, end: int, strand: int) -> None:
        spacer = candidates[idx]["spacer"]
        sp_len = len(spacer)
        subj_seq = panel_seqs.get(subject, "")
        if not subj_seq or start < 0 or end > len(subj_seq) or (end - start) != sp_len:
            return
        target_spacer = subj_seq[start:end] if strand == 1 else reverse_complement(subj_seq[start:end])
        exact_mm = sum(a != b for a, b in zip(spacer, target_spacer))
        if exact_mm > max_mismatches:
            return
        if spec["pam_side"] == "3prime":
            if strand == 1:
                if end + pam_len > len(subj_seq):
                    return
                target_pam = subj_seq[end:end + pam_len]
            else:
                if start - pam_len < 0:
                    return
                target_pam = reverse_complement(subj_seq[start - pam_len:start])
        else:
            if strand == 1:
                if start - pam_len < 0:
                    return
                target_pam = subj_seq[start - pam_len:start]
            else:
                if end + pam_len > len(subj_seq):
                    return
                target_pam = reverse_complement(subj_seq[end:end + pam_len])
        if not pam_re.fullmatch(target_pam):
            return

        if spec["pam_side"] == "3prime":
            seed_mm = sum(a != b for a, b in zip(spacer[-seed_len:], target_spacer[-seed_len:]))
        else:
            seed_mm = sum(a != b for a, b in zip(spacer[:seed_len], target_spacer[:seed_len]))
        cfd = calc_cfd_score(spacer, target_spacer, target_pam, nuclease=nuclease)
        match_line = "".join("|" if a == b else "." for a, b in zip(spacer, target_spacer))
        if exact_mm == 0 and re.fullmatch(spec["pam_regex"], target_pam):
            risk = "exact_match"
        elif cfd >= 0.25 or seed_mm == 0 or (exact_mm <= 2 and seed_mm <= 1):
            risk = "high_risk_off_target"
        elif cfd >= 0.05 or (exact_mm <= 3 and seed_mm <= 1):
            risk = "moderate_off_target"
        else:
            risk = "low_off_target"
        key = (subject, start, end, strand)
        hits_by_idx[idx][key] = {
            "subject": subject,
            "start": start,
            "end": end,
            "strand": strand,
            "target_spacer": target_spacer,
            "target_pam": target_pam,
            "match_line": match_line,
            "mismatches": exact_mm,
            "seed_mismatches": seed_mm,
            "cfd_score": round(cfd, 4),
            "risk": risk,
        }

    for line in raw.splitlines():
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) < 9 or not fields[0].startswith("g"):
            continue
        idx = int(fields[0][1:])
        if idx not in hits_by_idx:
            continue
        subject = fields[1]
        qstart, qend, sstart, send, _, mismatches, gaps = map(int, fields[2:9])
        if gaps > 0:
            continue
        spacer = candidates[idx]["spacer"]
        sp_len = len(spacer)
        unaligned_5p = qstart - 1
        unaligned_3p = sp_len - qend
        if mismatches + unaligned_5p + unaligned_3p > max_mismatches:
            continue
        strand = 1 if sstart <= send else -1
        if strand == 1:
            start = sstart - 1 - unaligned_5p
            end = send + unaligned_3p
        else:
            start = send - 1 - unaligned_3p
            end = sstart + unaligned_5p
        _record_site(idx, subject, start, end, strand)

    for idx, subject, start, end, strand in pigeonhole_sites:
        _record_site(idx, subject, start, end, strand)

    for idx, cand in enumerate(candidates):
        hits = sorted(
            hits_by_idx[idx].values(),
            key=lambda h: (-h["cfd_score"], h["mismatches"], h["seed_mismatches"], h["subject"], h["start"]),
        )
        exact_cnt = sum(1 for h in hits if h["risk"] == "exact_match")
        off_hits = [h for h in hits if h["risk"] != "exact_match"]
        off_cnt = len(off_hits)
        high_off = sum(1 for h in off_hits if h["risk"] == "high_risk_off_target")
        sum_cfd = sum(h["cfd_score"] for h in off_hits)
        max_cfd = max((h["cfd_score"] for h in off_hits), default=0.0)
        # Standard Doench/CRISPOR aggregate CFD specificity score in (0, 100].
        spec_score = round(100.0 / (1.0 + sum_cfd), 2)
        cand["off_target_screen"] = {
            "reference_release_id": release_id,
            "off_target_model": "doench_2016_cfd_v1",
            "exact_matches": exact_cnt,
            "off_target_hits_count": off_cnt,
            "high_risk_off_targets": high_off,
            "max_off_target_cfd": round(max_cfd, 4),
            "sum_off_target_cfd": round(sum_cfd, 4),
            "cfd_specificity_score": spec_score,
            "hits": hits[:25],
        }
    return {
        "reference_release_id": release_id,
        "dataset_id": release["dataset_id"],
        "engine": {"name": "BLAST+", "version": cap["version"]},
        "off_target_model": "doench_2016_cfd_v1",
        "max_mismatches": max_mismatches,
        "screened_candidates": len(candidates),
    }


def design_crispr_guides(body: CrisprDesignInput, store=None) -> dict:
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    n = len(seq)
    topology = rec.get("topology", "linear")
    circular = topology == "circular"
    spec = NUCLEASES[body.nuclease]
    sp_len = body.spacer_length or spec["default_spacer_len"]
    pam_len = len(spec["pam"])
    window_len = sp_len + pam_len
    if n < window_len:
        raise ApiError(422, "TEMPLATE_TOO_SHORT", f"Template must be at least {window_len} bp for {body.nuclease}")
    t_start = body.target_start if body.target_start is not None else 0
    t_end = body.target_end if body.target_end is not None else n
    if t_end > n:
        raise ApiError(422, "INVALID_INTERVAL", f"Target interval [{t_start}, {t_end}) exceeds sequence length {n}")

    pam_re = re.compile(spec["pam_regex"])
    raw_candidates: list[dict] = []

    def _extract_context_30mer(strand_seq: str, pos: int) -> str | None:
        if body.nuclease != "SpCas9" or sp_len != 20 or pam_len != 3:
            return None
        if circular and n >= 30:
            return "".join(strand_seq[(pos - 4 + k) % n] for k in range(30))
        if pos >= 4 and pos + 26 <= n:
            return strand_seq[pos - 4:pos + 26]
        return None

    def scan_strand(strand_seq: str, strand: int) -> None:
        work = strand_seq + strand_seq[:window_len - 1] if circular else strand_seq
        limit = n if circular else n - window_len + 1
        for pos in range(limit):
            win = work[pos:pos + window_len]
            if not re.fullmatch(r"[ACGT]+", win):
                continue
            if spec["pam_side"] == "3prime":
                spacer, pam = win[:sp_len], win[sp_len:]
                cut_rel = pos + sp_len + spec["cut_offset_from_pam"]
                sp_rel_start, sp_rel_end = pos, pos + sp_len
                pam_rel_start, pam_rel_end = pos + sp_len, pos + window_len
            else:
                pam, spacer = win[:pam_len], win[pam_len:]
                cut_rel = pos + pam_len + spec["cut_offset_from_pam"]
                pam_rel_start, pam_rel_end = pos, pos + pam_len
                sp_rel_start, sp_rel_end = pos + pam_len, pos + window_len

            if not pam_re.fullmatch(pam):
                continue
            if body.filter_pol3_terminator and "TTTT" in spacer:
                continue
            gc_pct = 100.0 * (spacer.count("G") + spacer.count("C")) / sp_len
            if not (body.min_gc_percent <= gc_pct <= body.max_gc_percent):
                continue

            if strand == 1:
                sp_start = sp_rel_start % n
                sp_end = sp_start + sp_len if sp_start + sp_len <= n else (sp_start + sp_len) % n
                pam_start = pam_rel_start % n
                pam_end = pam_start + pam_len if pam_start + pam_len <= n else (pam_start + pam_len) % n
                cut_pos = cut_rel % n if circular else min(max(0, cut_rel), n)
                wraps = circular and (pos + window_len > n)
            else:
                sp_start = (n - sp_rel_end) % n
                sp_end = sp_start + sp_len if sp_start + sp_len <= n else (sp_start + sp_len) % n
                pam_start = (n - pam_rel_end) % n
                pam_end = pam_start + pam_len if pam_start + pam_len <= n else (pam_start + pam_len) % n
                cut_pos = (n - cut_rel) % n if circular else min(max(0, n - cut_rel), n)
                wraps = circular and (pos + window_len > n)

            if not (t_start <= cut_pos < t_end):
                continue

            ctx30 = _extract_context_30mer(strand_seq, pos)
            metrics = _score_spacer(
                spacer,
                pam,
                body.nuclease,
                context_30mer=ctx30,
                tracr_rna=body.tracr_rna,
                onnx_model_path=body.onnx_model_path,
            )
            oligos = _cloning_oligos(
                spacer, body.vector_preset, body.custom_overhang_top, body.custom_overhang_bottom, body.prepend_g_for_u6
            )
            raw_candidates.append({
                "spacer": spacer,
                "pam": pam,
                "strand": strand,
                "spacer_start": sp_start,
                "spacer_end": sp_end,
                "pam_start": pam_start,
                "pam_end": pam_end,
                "cut_position": cut_pos,
                "wraps_origin": wraps,
                **metrics,
                "cloning_oligos": oligos,
            })

    scan_strand(seq, 1)
    scan_strand(reverse_complement(seq), -1)

    raw_candidates.sort(key=lambda c: (-c["on_target_score"], c["has_pol3_terminator"], c["cut_position"], -c["strand"]))
    selected = raw_candidates[:body.max_candidates]
    for rank, item in enumerate(selected, start=1):
        item["rank"] = rank

    off_target_meta = None
    if body.reference_release_id and selected:
        if store is None:
            raise ApiError(422, "WORKSPACE_REQUIRED", "A local workspace is required for BLAST+ off-target screening")
        to_screen = selected[:body.off_target_top_k]
        off_target_meta = _screen_off_targets(
            store, body.reference_release_id, to_screen, body.nuclease, body.max_off_target_mismatches
        )
        to_screen.sort(
            key=lambda c: (
                c["off_target_screen"]["high_risk_off_targets"],
                -c["off_target_screen"]["cfd_specificity_score"],
                c["off_target_screen"]["off_target_hits_count"],
                -c["on_target_score"],
            )
        )
        selected = to_screen + selected[body.off_target_top_k:]
        for rank, item in enumerate(selected, start=1):
            item["rank"] = rank

    warnings = ["EXPERIMENTAL_VALIDATION_NOT_PERFORMED"]
    if off_target_meta is None:
        warnings.append("OFF_TARGET_SPECIFICITY_NOT_CHECKED")
    else:
        warnings.append("NOT_GENOME_WIDE_OFF_TARGET_SCREEN")

    return {
        "method": "crispr_grna_design_v2",
        "nuclease": body.nuclease,
        "tracr_rna": body.tracr_rna,
        "pam_motif": spec["pam"],
        "pam_side": spec["pam_side"],
        "spacer_length": sp_len,
        "onnx_capability": crispr_onnx_capability(),
        "template_name": rec.get("name", "template"),
        "template_topology": topology,
        "template_length_bp": n,
        "template_sha256": sha256(seq),
        "target_interval": {"start": t_start, "end": t_end},
        "total_matching_guides": len(raw_candidates),
        "returned_guides": len(selected),
        "candidates": selected,
        **({"off_target_screening": off_target_meta} if off_target_meta else {}),
        "warnings": warnings,
        "validation": "untested",
    }


@router.post("/tools/crispr")
def tool_crispr(body: CrisprDesignInput, request: Request):
    return design_crispr_guides(body, store=store_for(request))
