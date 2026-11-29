"""Six-frame ORF discovery, ProtParam protein biophysics, and REBASE restriction scanning / virtual digestion."""
from __future__ import annotations

import math
import re
from typing import Annotated, Any, Literal

from Bio import Restriction
from Bio.Data import CodonTable
from Bio.Restriction.Restriction import AllEnzymes, CommOnly, RestrictionBatch
from Bio.Seq import Seq
from Bio.SeqUtils.ProtParam import ProteinAnalysis
from pydantic import Field, StringConstraints, model_validator

from .bio import StrictModel, reverse_complement
from .constructs import SequenceSource, resolve_record
from .sequences import normalized
from .storage import ApiError

MAX_DIGEST_SEQ_RETURN = 25_000
STANDARD_AA = "ACDEFGHIKLMNPQRSTVWY"
SDS_PAGE_LADDER_KDA = (250.0, 150.0, 100.0, 75.0, 50.0, 37.0, 25.0, 20.0, 15.0, 10.0)


def estimate_sds_page_rf(mw_kda: float) -> float:
    """Estimate relative migration (Rf in [0.05, 0.96]) on a standard 12% Tris-Glycine SDS-PAGE gel."""
    clamped = max(8.0, min(300.0, float(mw_kda)))
    lo = math.log10(10.0)
    hi = math.log10(250.0)
    frac = (hi - math.log10(clamped)) / (hi - lo)
    return round(max(0.04, min(0.96, 0.08 + 0.84 * frac)), 4)


def compute_protein_biophysics(
    protein_sequence: str,
    *,
    ph: float = 7.4,
    include_composition: bool = True,
) -> dict | None:
    """Compute ProtParam biophysical properties for an unambiguous standard 20-AA protein sequence."""
    clean = re.sub(r"[ \t\r\n\f\v]+", "", protein_sequence).upper().removesuffix("*")
    if not clean or not re.fullmatch(r"[ACDEFGHIKLMNPQRSTVWY]+", clean):
        return None
    pa = ProteinAnalysis(clean)
    mw_da = float(pa.molecular_weight())
    mw_kda = round(mw_da / 1000.0, 3)
    pi = round(float(pa.isoelectric_point()), 3)
    eps_red, eps_ox = pa.molar_extinction_coefficient()
    a280_red = round(float(eps_red) / mw_da, 4) if mw_da > 0 else 0.0
    a280_ox = round(float(eps_ox) / mw_da, 4) if mw_da > 0 else 0.0
    gravy = round(float(pa.gravy()), 4)
    instability = round(float(pa.instability_index()), 2)
    aromaticity = round(float(pa.aromaticity()), 4)
    charge = round(float(pa.charge_at_pH(ph)), 2)
    helix, turn, sheet = pa.secondary_structure_fraction()

    result: dict = {
        "length_aa": len(clean),
        "molecular_weight_da": round(mw_da, 2),
        "molecular_weight_kda": mw_kda,
        "sds_page_rf": estimate_sds_page_rf(mw_kda),
        "isoelectric_point": pi,
        "ph_evaluated": ph,
        "net_charge_at_ph": charge,
        "extinction_coeff_reduced_m_cm": int(eps_red),
        "extinction_coeff_oxidized_m_cm": int(eps_ox),
        "abs_0_1_percent_reduced": a280_red,
        "abs_0_1_percent_oxidized": a280_ox,
        "gravy": gravy,
        "instability_index": instability,
        "stability_class": "stable" if instability < 40.0 else "unstable",
        "aromaticity": aromaticity,
        "secondary_structure_fraction": {
            "helix": round(float(helix), 4),
            "turn": round(float(turn), 4),
            "sheet": round(float(sheet), 4),
        },
        "cysteine_count": clean.count("C"),
        "tryptophan_count": clean.count("W"),
        "tyrosine_count": clean.count("Y"),
    }
    if include_composition:
        n = len(clean)
        counts = {aa: clean.count(aa) for aa in STANDARD_AA}
        percents = {aa: round(100.0 * cnt / n, 2) for aa, cnt in counts.items()}
        acidic = counts["D"] + counts["E"]
        basic = counts["K"] + counts["R"]
        hydrophobic = sum(counts[aa] for aa in "AILMFWV")
        polar = sum(counts[aa] for aa in "STNQYC")
        result["amino_acid_counts"] = counts
        result["amino_acid_percent"] = percents
        result["residue_groups"] = {
            "negatively_charged_de": acidic,
            "positively_charged_kr": basic,
            "hydrophobic_ailmfwv": hydrophobic,
            "polar_stnqyc": polar,
        }
    return result


class ProteinPropertiesInput(StrictModel):
    protein_sequence: str | None = Field(default=None, min_length=1, max_length=100_000)
    project_id: str | None = None
    sequence_id: str | None = None
    revision: int | None = Field(default=None, ge=1)
    sequence: str | None = Field(default=None, min_length=3, max_length=500_000)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=1)
    strand: Literal[1, -1] = 1
    genetic_code: int = Field(default=1, ge=1, le=33)
    ph: float = Field(default=7.4, ge=1.0, le=14.0)
    name: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def check_source(self):
        has_prot = self.protein_sequence is not None
        has_dna = self.sequence is not None or self.sequence_id is not None
        if has_prot == has_dna:
            raise ValueError("Provide either protein_sequence or a DNA sequence/sequence_id source.")
        if (self.start is None) != (self.end is None):
            raise ValueError("Provide start and end together, or omit both.")
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("end must exceed start.")
        return self


def analyze_protein_from_input(body: ProteinPropertiesInput, store=None) -> dict:
    """Analyze physicochemical properties of a direct amino acid sequence or a translated DNA CDS."""
    source_kind = "protein"
    name = body.name or "protein"
    if body.protein_sequence is not None:
        raw_prot = re.sub(r"[ \t\r\n\f\v]+", "", body.protein_sequence).upper().removesuffix("*")
        if "*" in raw_prot:
            raise ApiError(422, "INTERNAL_STOP_CODON", "Protein sequence contains an internal stop codon (*).")
        bad = re.search(r"[^ACDEFGHIKLMNPQRSTVWY]", raw_prot)
        if bad:
            raise ApiError(
                422,
                "INVALID_PROTEIN_SEQUENCE",
                f"Protein sequence contains unsupported amino acid symbol '{bad.group()}' at offset {bad.start()}.",
                {"offset": bad.start(), "symbol": bad.group()},
            )
        prot = raw_prot
    else:
        if body.genetic_code not in CodonTable.unambiguous_dna_by_id:
            raise ApiError(422, "INVALID_GENETIC_CODE", f"Unknown NCBI genetic code table {body.genetic_code}")
        rec = resolve_record(
            store,
            SequenceSource(
                project_id=body.project_id,
                sequence_id=body.sequence_id,
                revision=body.revision,
                sequence=body.sequence,
                name=body.name,
            ),
        )
        source_kind = "translated_dna"
        name = body.name or rec.get("name") or "translated_cds"
        dna = normalized(rec["sequence"])
        if body.start is not None and body.end is not None:
            if body.end > len(dna):
                raise ApiError(422, "INVALID_INTERVAL", f"Interval [{body.start}, {body.end}) exceeds DNA length {len(dna)}.")
            dna = dna[body.start:body.end]
        if body.strand == -1:
            dna = reverse_complement(dna)
        if not re.fullmatch(r"[ACGT]+", dna):
            raise ApiError(422, "AMBIGUOUS_CDS", "DNA sequence contains ambiguous IUPAC bases; cannot compute exact ProtParam properties.")
        usable = len(dna) - (len(dna) % 3)
        if usable < 3:
            raise ApiError(422, "CDS_TOO_SHORT", "At least 3 DNA bases (1 codon) are required for translation.")
        translated = str(Seq(dna[:usable]).translate(table=body.genetic_code))
        if "*" in translated:
            translated = translated.split("*", 1)[0]
        if not translated:
            raise ApiError(422, "EMPTY_TRANSLATION", "Translated sequence begins with a stop codon.")
        prot = translated

    props = compute_protein_biophysics(prot, ph=body.ph, include_composition=True)
    if props is None:
        raise ApiError(422, "INVALID_PROTEIN_SEQUENCE", "Unable to compute protein properties for supplied sequence.")

    return {
        "method": "biopython_protparam_v1",
        "name": name,
        "source_kind": source_kind,
        "protein_sequence": prot,
        **props,
        "sds_page_ladder_kda": list(SDS_PAGE_LADDER_KDA),
        "validation": "untested",
    }


class ORFInput(SequenceSource):
    min_aa: int = Field(default=30, ge=5, le=10000)
    genetic_code: int = Field(default=1, ge=1, le=33)
    start_codons: list[Annotated[str, StringConstraints(min_length=3, max_length=3, pattern=r"^[ACGTacgt]{3}$")]] = Field(
        default_factory=lambda: ["ATG"], min_length=1, max_length=8
    )
    include_nested: bool = False
    max_orfs: int = Field(default=200, ge=1, le=1000)

class RestrictionInput(SequenceSource):
    enzymes: list[str] | None = Field(default=None, max_length=500)
    supplier_set: Literal["common", "all"] = "common"
    unique_only: bool = False
    max_cuts: int | None = Field(default=None, ge=1, le=500)
    min_recognition_length: int = Field(default=4, ge=4, le=12)
    overhang: Literal["any", "5'", "3'", "blunt"] = "any"
    type_iis_only: bool = False
    digest_enzymes: list[str] = Field(default_factory=list, max_length=12)

def find_orfs_in_sequence(
    sequence: str,
    *,
    topology: str = "linear",
    min_aa: int = 30,
    genetic_code: int = 1,
    start_codons: list[str] | None = None,
    include_nested: bool = False,
    max_orfs: int = 200,
) -> dict:
    if genetic_code not in CodonTable.unambiguous_dna_by_id:
        raise ApiError(422, "INVALID_GENETIC_CODE", f"Unknown NCBI genetic code table {genetic_code}")
    table = CodonTable.unambiguous_dna_by_id[genetic_code]
    starts = {c.upper() for c in (start_codons or ["ATG"])}
    stops = set(table.stop_codons)
    seq = normalized(sequence)
    n = len(seq)
    circular = topology == "circular"

    def scan_strand(strand_seq: str, strand: int) -> list[dict]:
        work = strand_seq + strand_seq if circular else strand_seq
        limit = n
        found = []
        best_by_stop: dict[int, dict] = {}
        for frame_idx in range(3):
            pos = frame_idx
            while pos < limit and pos + 3 <= len(work):
                codon = work[pos:pos + 3]
                if codon in starts:
                    # Scan in-frame to the first stop codon within at most one full molecule length.
                    scan = pos + 3
                    max_end = (pos + n) if circular else len(work)
                    while scan + 3 <= max_end:
                        stop_codon = work[scan:scan + 3]
                        if stop_codon in stops:
                            orf_bp = (scan + 3) - pos
                            aa_len = (orf_bp // 3) - 1
                            if aa_len >= min_aa:
                                dna = work[pos:scan + 3]
                                prot = str(Seq(dna[:-3]).translate(table=genetic_code))
                                biophys = (
                                    compute_protein_biophysics(prot, ph=7.4, include_composition=False)
                                    if re.fullmatch(r"[ACGT]+", dna)
                                    else None
                                )
                                mw_kda = biophys["molecular_weight_kda"] if biophys is not None else None
                                if strand == 1:
                                    f_start = pos % n
                                    raw_end = pos + orf_bp
                                    wraps = circular and raw_end > n
                                    f_end = raw_end % n if wraps else raw_end
                                else:
                                    raw_end = pos + orf_bp
                                    wraps = circular and raw_end > n
                                    f_start = (n - (raw_end % n)) % n if wraps else n - raw_end
                                    f_end = n - pos
                                item = {
                                    "start": f_start,
                                    "end": f_end,
                                    "strand": strand,
                                    "frame": (frame_idx + 1) * strand,
                                    "length_bp": orf_bp,
                                    "length_aa": aa_len,
                                    "wraps_origin": wraps,
                                    "start_codon": codon,
                                    "stop_codon": stop_codon,
                                    "molecular_weight_kda": mw_kda,
                                    "isoelectric_point": biophys["isoelectric_point"] if biophys else None,
                                    "biophysics": biophys,
                                    "protein_sequence": prot,
                                }
                                if include_nested:
                                    found.append(item)
                                else:
                                    # Physical stop-codon coordinate uniquely identifies the reading frame on both linear and circular DNA.
                                    stop_key = scan % n if circular else scan
                                    prev = best_by_stop.get(stop_key)
                                    if prev is None or item["length_bp"] > prev["length_bp"]:
                                        best_by_stop[stop_key] = item
                            break
                        scan += 3
                pos += 3
        return found if include_nested else list(best_by_stop.values())

    orfs = scan_strand(seq, 1) + scan_strand(reverse_complement(seq), -1)
    orfs.sort(key=lambda item: (-item["length_aa"], item["start"], -item["strand"]))
    truncated = len(orfs) > max_orfs
    return {
        "topology": topology,
        "sequence_length": n,
        "genetic_code": genetic_code,
        "min_aa": min_aa,
        "total_orfs": len(orfs),
        "truncated": truncated,
        "sds_page_ladder_kda": list(SDS_PAGE_LADDER_KDA),
        "orfs": orfs[:max_orfs],
    }

def analyze_restriction(
    sequence: str,
    *,
    topology: str = "linear",
    enzymes: list[str] | None = None,
    supplier_set: str = "common",
    unique_only: bool = False,
    max_cuts: int | None = None,
    min_recognition_length: int = 4,
    overhang: str = "any",
    type_iis_only: bool = False,
    digest_enzymes: list[str] | None = None,
) -> dict:
    seq = normalized(sequence)
    n = len(seq)
    linear = topology == "linear"
    bio_seq = Seq(seq)

    def resolve_enzyme(name: str):
        enz = getattr(Restriction, name, None)
        if enz is None or not hasattr(enz, "site"):
            raise ApiError(422, "UNKNOWN_ENZYME", f"Restriction enzyme '{name}' was not found in REBASE")
        return enz

    if enzymes:
        batch = RestrictionBatch([resolve_enzyme(name) for name in enzymes])
    else:
        pool = CommOnly if supplier_set == "common" else AllEnzymes
        batch = pool

    analysis = batch.search(bio_seq, linear=linear)
    site_items = []
    for enz, positions in analysis.items():
        if not positions:
            continue
        site_len = len(enz.site)
        if site_len < min_recognition_length:
            continue
        if unique_only and len(positions) != 1:
            continue
        if max_cuts is not None and len(positions) > max_cuts:
            continue
        ovh_map = {"5' overhang": "5'", "3' overhang": "3'", "blunt": "blunt"}
        ovh = ovh_map.get(enz.ovhgseq if False else enz.overhang(), enz.overhang())
        if overhang != "any" and ovh != overhang:
            continue
        is_iis = bool(enz.fst5 < 0 or enz.fst5 > site_len or enz.fst3 < 0 or enz.fst3 > site_len)
        if type_iis_only and not is_iis:
            continue
        # Biopython returns 1-based position of the first base to the right of the cut; convert to 0-based cut offset.
        cuts_zero = sorted((pos - 1) % n for pos in positions)
        site_items.append({
            "enzyme": enz.__name__,
            "recognition_site": enz.site,
            "recognition_length": site_len,
            "cut_count": len(cuts_zero),
            "cut_positions": cuts_zero,
            "overhang": ovh,
            "overhang_sequence": enz.ovhgseq,
            "type_iis": is_iis,
            "elucidate": enz.elucidate(),
        })

    site_items.sort(key=lambda item: (item["cut_count"], -item["recognition_length"], item["enzyme"]))

    digest_result = None
    if digest_enzymes:
        chosen = [resolve_enzyme(name) for name in digest_enzymes]
        d_batch = RestrictionBatch(chosen)
        d_search = d_batch.search(bio_seq, linear=linear)
        cut_labels: dict[int, list[str]] = {}
        for enz, positions in d_search.items():
            for pos in positions:
                cut_idx = (pos - 1) % n
                cut_labels.setdefault(cut_idx, []).append(enz.__name__)
        cuts = sorted(cut_labels)
        fragments: list[dict[str, Any]] = []
        if not cuts:
            fragments.append({
                "index": 1,
                "start": 0,
                "end": n,
                "length_bp": n,
                "left_enzymes": [] if linear else ["uncut_circular"],
                "right_enzymes": [] if linear else ["uncut_circular"],
                "wraps_origin": False,
                **({"sequence": seq} if n <= MAX_DIGEST_SEQ_RETURN else {"sequence_truncated": True}),
            })
        elif linear:
            bounds = [0, *cuts, n]
            for i in range(len(bounds) - 1):
                a, b = bounds[i], bounds[i + 1]
                if b <= a:
                    continue
                frag_seq = seq[a:b]
                fragments.append({
                    "index": len(fragments) + 1,
                    "start": a,
                    "end": b,
                    "length_bp": b - a,
                    "left_enzymes": cut_labels.get(a, ["5'_end"]),
                    "right_enzymes": cut_labels.get(b, ["3'_end"]),
                    "wraps_origin": False,
                    **({"sequence": frag_seq} if len(frag_seq) <= MAX_DIGEST_SEQ_RETURN else {"sequence_truncated": True}),
                })
        else:
            for i, a in enumerate(cuts):
                b = cuts[(i + 1) % len(cuts)]
                wraps = b <= a
                length = (n - a + b) if wraps else (b - a)
                frag_seq = (seq[a:] + seq[:b]) if wraps else seq[a:b]
                fragments.append({
                    "index": i + 1,
                    "start": a,
                    "end": b,
                    "length_bp": length,
                    "left_enzymes": cut_labels[a],
                    "right_enzymes": cut_labels[b],
                    "wraps_origin": wraps,
                    **({"sequence": frag_seq} if length <= MAX_DIGEST_SEQ_RETURN else {"sequence_truncated": True}),
                })
        digest_result = {
            "enzymes": [e.__name__ for e in chosen],
            "total_cuts": sum(len(v) for v in cut_labels.values()),
            "fragment_count": len(fragments),
            "fragment_sizes_bp": sorted((int(f["length_bp"]) for f in fragments), reverse=True),
            "fragments": fragments,
        }

    return {
        "topology": topology,
        "sequence_length": n,
        "coordinate_system": "zero_based_half_open",
        "enzyme_count": len(site_items),
        "sites": site_items,
        **({"digest": digest_result} if digest_result is not None else {}),
    }
