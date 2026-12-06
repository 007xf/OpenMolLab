/*
 * OpenMolLab native C99 compute kernels (zero external dependencies beyond libc/libm).
 *
 * Exports:
 *   - oml_kernels_abi_version()
 *   - oml_msa_align_profiles()  : Affine-gap Needleman-Wunsch profile DP (O(len_b) working RAM)
 *   - oml_zuker_mfe_dp()        : SantaLucia (2004) Zuker DNA MFE DP table fill
 *   - oml_fastq_scan_chunk()    : Streaming 4-line FASTQ validator & per-base/cycle accumulator
 */

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#if defined(__GNUC__) || defined(__clang__)
#define OML_EXPORT __attribute__((visibility("default")))
#else
#define OML_EXPORT
#endif

#define OML_ABI_VERSION 1
#define OML_MSA_NEG_INF (-1e15)
#define OML_ZUKER_INF (1e9)
#define OML_ZUKER_HALF_INF (5e8)
#define OML_ZUKER_MAX_N 40000
#define OML_FQ_MAX_READ_LEN ((size_t)1000000)

OML_EXPORT int oml_kernels_abi_version(void) {
    return OML_ABI_VERSION;
}

/* ============================================================================
 * 1. Affine-gap profile-profile Needleman-Wunsch DP (rolling 1D row buffers)
 * ============================================================================
 */
OML_EXPORT int oml_msa_align_profiles(
    int32_t len_a,
    int32_t len_b,
    const double *scores_flat,
    double gap_open,
    double gap_ext,
    uint8_t *out_trace,
    int32_t *out_best_state
) {
    if (len_a <= 0 || len_b <= 0 || scores_flat == NULL || out_trace == NULL || out_best_state == NULL) {
        return -1;
    }

    size_t n_a = (size_t)len_a;
    size_t n_b = (size_t)len_b;
    size_t cols = n_b + 1u;

    if (cols > (SIZE_MAX / (6u * sizeof(double)))) {
        return -1;
    }
    if ((n_a + 1u) > (SIZE_MAX / cols)) {
        return -1;
    }

    double *buf = (double *)malloc(6u * cols * sizeof(double));
    if (buf == NULL) {
        return -2;
    }

    double *prev_m = buf;
    double *prev_ix = buf + cols;
    double *prev_iy = buf + 2u * cols;
    double *cur_m = buf + 3u * cols;
    double *cur_ix = buf + 4u * cols;
    double *cur_iy = buf + 5u * cols;

    /* Row i = 0 initialization */
    prev_m[0] = 0.0;
    prev_ix[0] = OML_MSA_NEG_INF;
    prev_iy[0] = OML_MSA_NEG_INF;
    out_trace[0] = 0u;

    for (size_t j = 1u; j < cols; j++) {
        prev_m[j] = OML_MSA_NEG_INF;
        prev_ix[j] = OML_MSA_NEG_INF;
        prev_iy[j] = gap_open + (double)(j - 1u) * gap_ext;
        out_trace[j] = (uint8_t)(2u << 4);
    }

    /* Row-by-row DP with exact tie-breaking matching openmollab.msa._align_profiles */
    for (size_t i = 1u; i <= n_a; i++) {
        const double *sc_row = scores_flat + (i - 1u) * n_b;
        uint8_t *tr_row = out_trace + i * cols;

        cur_m[0] = OML_MSA_NEG_INF;
        cur_ix[0] = gap_open + (double)(i - 1u) * gap_ext;
        cur_iy[0] = OML_MSA_NEG_INF;
        tr_row[0] = (uint8_t)(1u << 2);

        double dm = prev_m[0];
        double dix = prev_ix[0];
        double diy = prev_iy[0];

        double lm = cur_m[0];
        double lix = cur_ix[0];
        double liy = cur_iy[0];

        for (size_t j = 1u; j < cols; j++) {
            double um = prev_m[j];
            double uix = prev_ix[j];
            double uiy = prev_iy[j];

            /* State M from diagonal (i-1, j-1): tie priority M > Ix > Iy */
            double best_m = dm;
            uint8_t tm = 0u;
            if (dix > best_m) {
                best_m = dix;
                tm = 1u;
            }
            if (diy > best_m) {
                best_m = diy;
                tm = 2u;
            }
            double mv = best_m + sc_row[j - 1u];

            /* State Ix from up (i-1, j): tie priority Ix > M > Iy */
            double open_x = um + gap_open;
            double ext_x = uix + gap_ext;
            double sw_x = uiy + gap_open;
            double best_ix = ext_x;
            uint8_t tix = 1u;
            if (open_x > best_ix) {
                best_ix = open_x;
                tix = 0u;
            }
            if (sw_x > best_ix) {
                best_ix = sw_x;
                tix = 2u;
            }

            /* State Iy from left (i, j-1): tie priority Iy > M > Ix */
            double open_y = lm + gap_open;
            double ext_y = liy + gap_ext;
            double sw_y = lix + gap_open;
            double best_iy = ext_y;
            uint8_t tiy = 2u;
            if (open_y > best_iy) {
                best_iy = open_y;
                tiy = 0u;
            }
            if (sw_y > best_iy) {
                best_iy = sw_y;
                tiy = 1u;
            }

            cur_m[j] = mv;
            cur_ix[j] = best_ix;
            cur_iy[j] = best_iy;
            tr_row[j] = (uint8_t)(tm | (uint8_t)(tix << 2) | (uint8_t)(tiy << 4));

            dm = um;
            dix = uix;
            diy = uiy;
            lm = mv;
            lix = best_ix;
            liy = best_iy;
        }

        double *tmp_m = prev_m;
        prev_m = cur_m;
        cur_m = tmp_m;

        double *tmp_ix = prev_ix;
        prev_ix = cur_ix;
        cur_ix = tmp_ix;

        double *tmp_iy = prev_iy;
        prev_iy = cur_iy;
        cur_iy = tmp_iy;
    }

    int32_t state = 0;
    double best_end = prev_m[n_b];
    if (prev_ix[n_b] > best_end) {
        best_end = prev_ix[n_b];
        state = 1;
    }
    if (prev_iy[n_b] > best_end) {
        state = 2;
    }
    *out_best_state = state;

    free(buf);
    return 0;
}

/* ============================================================================
 * 2. SantaLucia (2004) Zuker DNA MFE DP table fill
 * ============================================================================
 */
OML_EXPORT int oml_zuker_mfe_dp(
    int32_t n,
    const uint8_t *codes,
    int32_t max_il,
    const double *hp_dg,
    const double *bl_dg,
    const double *in_dg,
    const double *stack_dg_256,
    const double *closing_bonus_nxn,
    const double *at_pen_16,
    const uint8_t *pair_ok_16,
    const double *tetraloop_bonus_nxn,
    const double *triloop_bonus_nxn,
    double multi_a,
    double multi_c,
    double ninio_k,
    int32_t *out_v_trace,
    int32_t *out_wm_trace,
    int32_t *out_w_trace,
    double *out_mfe
) {
    if (n <= 0 || n > OML_ZUKER_MAX_N || max_il < 0) {
        return -1;
    }
    if (codes == NULL || hp_dg == NULL || bl_dg == NULL || in_dg == NULL ||
        stack_dg_256 == NULL || closing_bonus_nxn == NULL || at_pen_16 == NULL ||
        pair_ok_16 == NULL || out_v_trace == NULL || out_wm_trace == NULL ||
        out_w_trace == NULL || out_mfe == NULL) {
        return -1;
    }

    for (int32_t idx = 0; idx < n; idx++) {
        if (codes[idx] >= 4u) {
            return -1;
        }
    }

    size_t un = (size_t)n;
    size_t nn = un * un;
    memset(out_v_trace, 0, nn * sizeof(int32_t));
    memset(out_wm_trace, 0, nn * sizeof(int32_t));
    memset(out_w_trace, 0, nn * sizeof(int32_t));

    if (n < 5) {
        *out_mfe = 0.0;
        return 0;
    }

    int32_t eff_max_il = (max_il < n) ? max_il : n;
    size_t ic_stride = (size_t)eff_max_il + 1u;

    if (nn > (SIZE_MAX / (6u * sizeof(double)))) {
        return -1;
    }

    double *dp = (double *)malloc(6u * nn * sizeof(double));
    if (dp == NULL) {
        return -2;
    }
    double *int_cost = (double *)malloc(ic_stride * ic_stride * sizeof(double));
    if (int_cost == NULL) {
        free(dp);
        return -2;
    }

    double *V = dp;
    double *V_cb = dp + nn;
    double *WM = dp + 2u * nn;
    double *WM_T = dp + 3u * nn;
    double *W = dp + 4u * nn;
    double *W_T = dp + 5u * nn;

    for (size_t idx = 0u; idx < 4u * nn; idx++) {
        dp[idx] = OML_ZUKER_INF;
    }
    memset(W, 0, 2u * nn * sizeof(double));

    for (size_t idx = 0u; idx < ic_stride * ic_stride; idx++) {
        int_cost[idx] = OML_ZUKER_INF;
    }
    for (int32_t l1 = 1; l1 < eff_max_il; l1++) {
        for (int32_t l2 = 1; l2 <= eff_max_il - l1; l2++) {
            int32_t diff = (l1 > l2) ? (l1 - l2) : (l2 - l1);
            double asym = (double)diff * ninio_k;
            if (asym > 3.0) {
                asym = 3.0;
            }
            int_cost[(size_t)l1 * ic_stride + (size_t)l2] = in_dg[l1 + l2] + asym;
        }
    }

    const int32_t v_int_base = n + 3;

    for (int32_t d = 4; d < n; d++) {
        int32_t i_limit = n - d;
        for (int32_t i = 0; i < i_limit; i++) {
            int32_t j = i + d;
            size_t ui = (size_t)i;
            size_t uj = (size_t)j;
            size_t ij = ui * un + uj;
            size_t ji = uj * un + ui;

            uint8_t ci = codes[i];
            uint8_t cj = codes[j];
            int32_t pcode_ij = (int32_t)(((uint32_t)ci << 2) | (uint32_t)cj);
            double v_ij = OML_ZUKER_INF;

            if (pair_ok_16[pcode_ij]) {
                double cb_ij = closing_bonus_nxn[ij];

                /* 1. Hairpin loop closing (i, j) */
                int32_t loop_len = d - 1;
                double best_v = hp_dg[loop_len] + cb_ij;
                if (loop_len == 4 && tetraloop_bonus_nxn != NULL) {
                    best_v += tetraloop_bonus_nxn[ij];
                } else if (loop_len == 3 && triloop_bonus_nxn != NULL) {
                    best_v += triloop_bonus_nxn[ij];
                }
                int32_t best_vt = 1;

                /* 2. Stacked pair (i, j) enclosing (i+1, j-1) */
                double v_inner = V[(ui + 1u) * un + (uj - 1u)];
                if (v_inner < OML_ZUKER_HALF_INF) {
                    int32_t qcode = (pcode_ij << 4) | ((int32_t)codes[i + 1] << 2) | (int32_t)codes[j - 1];
                    double cand = stack_dg_256[qcode] + v_inner;
                    if (cand < best_v) {
                        best_v = cand;
                        best_vt = 2;
                    }
                }

                /* 3a. Bulge loops with l1 == 0 (p == i + 1, q in [min_q0 .. j - 2]) */
                double at_ij = at_pen_16[pcode_ij];
                int32_t p0 = i + 1;
                int32_t min_q0 = p0 + 4;
                if (j - 1 - eff_max_il > min_q0) {
                    min_q0 = j - 1 - eff_max_il;
                }
                if (min_q0 <= j - 2) {
                    int32_t cp0_sh = (int32_t)codes[p0] << 2;
                    const double *v_row_p0 = V + (size_t)p0 * un;
                    for (int32_t q = min_q0; q < j - 1; q++) {
                        double v_pq = v_row_p0[q];
                        if (v_pq >= OML_ZUKER_HALF_INF) {
                            continue;
                        }
                        int32_t ltot = j - q - 1;
                        int32_t pcode_pq = cp0_sh | (int32_t)codes[q];
                        double e_loop = bl_dg[ltot] + (
                            (ltot == 1)
                            ? stack_dg_256[(pcode_ij << 4) | pcode_pq]
                            : (at_ij + at_pen_16[pcode_pq])
                        );
                        double cand = e_loop + v_pq;
                        if (cand < best_v) {
                            best_v = cand;
                            best_vt = v_int_base + p0 * n + q;
                        }
                    }
                }

                /* 3b. Internal loops (l1 >= 1, l2 >= 1, l1 + l2 <= eff_max_il) */
                int32_t max_p_int = j - 6;
                if (i + eff_max_il < max_p_int) {
                    max_p_int = i + eff_max_il;
                }
                int32_t min_q_int = i + 6;
                if (j - eff_max_il > min_q_int) {
                    min_q_int = j - eff_max_il;
                }
                if (max_p_int >= i + 2 && min_q_int <= j - 2) {
                    double best_cand = OML_ZUKER_INF * 2.0;
                    int32_t best_p = -1;
                    int32_t best_q = -1;
                    for (int32_t p = i + 2; p <= max_p_int; p++) {
                        int32_t l1 = p - i - 1;
                        int32_t q_lo = min_q_int;
                        if (p + 4 > q_lo) {
                            q_lo = p + 4;
                        }
                        int32_t q_il = j - 1 - (eff_max_il - l1);
                        if (q_il > q_lo) {
                            q_lo = q_il;
                        }
                        const double *vcb_row = V_cb + (size_t)p * un;
                        const double *ic_row = int_cost + (size_t)l1 * ic_stride;
                        for (int32_t q = q_lo; q <= j - 2; q++) {
                            double vcb_pq = vcb_row[q];
                            if (vcb_pq >= OML_ZUKER_HALF_INF) {
                                continue;
                            }
                            int32_t l2 = j - q - 1;
                            double c = vcb_pq + ic_row[l2];
                            if (c < best_cand) {
                                best_cand = c;
                                best_p = p;
                                best_q = q;
                            }
                        }
                    }
                    if (best_p >= 0) {
                        double best_int = best_cand + cb_ij * 0.5;
                        if (best_int < best_v) {
                            best_v = best_int;
                            best_vt = v_int_base + best_p * n + best_q;
                        }
                    }
                }

                /* 3c. Bulge loops with l2 == 0 (q == j - 1, p in [i + 2 .. max_p_b]) */
                int32_t q0 = j - 1;
                int32_t max_p_b = q0 - 4;
                if (i + 1 + eff_max_il < max_p_b) {
                    max_p_b = i + 1 + eff_max_il;
                }
                if (max_p_b >= i + 2) {
                    int32_t cq0 = (int32_t)codes[q0];
                    for (int32_t p = i + 2; p <= max_p_b; p++) {
                        double v_pq = V[(size_t)p * un + (size_t)q0];
                        if (v_pq >= OML_ZUKER_HALF_INF) {
                            continue;
                        }
                        int32_t ltot = p - i - 1;
                        int32_t pcode_pq = ((int32_t)codes[p] << 2) | cq0;
                        double e_loop = bl_dg[ltot] + (
                            (ltot == 1)
                            ? stack_dg_256[(pcode_ij << 4) | pcode_pq]
                            : (at_ij + at_pen_16[pcode_pq])
                        );
                        double cand = e_loop + v_pq;
                        if (cand < best_v) {
                            best_v = cand;
                            best_vt = v_int_base + p * n + q0;
                        }
                    }
                }

                /* 4. Multiloop closing (i, j) */
                if (d >= 10) {
                    double close_ml = multi_a + multi_c + at_ij;
                    const double *wm_row = WM + (ui + 1u) * un;
                    const double *wmt_row = WM_T + (uj - 1u) * un;
                    int32_t k_start = i + 5;
                    int32_t k_end = j - 4;
                    double best_ml_sum = wm_row[k_start] + wmt_row[k_start + 1];
                    int32_t best_k = k_start;
                    for (int32_t k = k_start + 1; k < k_end; k++) {
                        double s_val = wm_row[k] + wmt_row[k + 1];
                        if (s_val < best_ml_sum) {
                            best_ml_sum = s_val;
                            best_k = k;
                        }
                    }
                    double cand = close_ml + best_ml_sum;
                    if (cand < best_v) {
                        best_v = cand;
                        best_vt = 3 + best_k;
                    }
                }

                V[ij] = best_v;
                V_cb[ij] = best_v + cb_ij * 0.5;
                out_v_trace[ij] = best_vt;
                v_ij = best_v;
            }

            /* Update WM[i, j] (multiloop interior) */
            double best_wm = (v_ij < OML_ZUKER_HALF_INF) ? (v_ij + multi_c) : OML_ZUKER_INF;
            int32_t best_wmt = (best_wm < OML_ZUKER_HALF_INF) ? 3 : 0;
            double wm_l = WM[(ui + 1u) * un + uj];
            if (wm_l < best_wm) {
                best_wm = wm_l;
                best_wmt = 1;
            }
            double wm_r = WM[ui * un + (uj - 1u)];
            if (wm_r < best_wm) {
                best_wm = wm_r;
                best_wmt = 2;
            }
            if (d >= 9) {
                const double *wm_row = WM + ui * un;
                const double *wmt_row = WM_T + uj * un;
                int32_t k_start = i + 4;
                int32_t k_end = j - 4;
                double best_s = wm_row[k_start] + wmt_row[k_start + 1];
                int32_t best_k = k_start;
                for (int32_t k = k_start + 1; k < k_end; k++) {
                    double s_val = wm_row[k] + wmt_row[k + 1];
                    if (s_val < best_s) {
                        best_s = s_val;
                        best_k = k;
                    }
                }
                if (best_s < best_wm) {
                    best_wm = best_s;
                    best_wmt = 4 + best_k;
                }
            }
            WM[ij] = best_wm;
            WM_T[ji] = best_wm;
            out_wm_trace[ij] = best_wmt;

            /* Update W[i, j] (unrestricted subsequence MFE) */
            double best_w = W[(ui + 1u) * un + uj];
            int32_t best_wt = 1;
            double w_r = W[ui * un + (uj - 1u)];
            if (w_r < best_w) {
                best_w = w_r;
                best_wt = 2;
            }
            if (v_ij < OML_ZUKER_HALF_INF) {
                double v_ext = v_ij + at_pen_16[pcode_ij];
                if (v_ext < best_w) {
                    best_w = v_ext;
                    best_wt = 3;
                }
            }
            if (d >= 8) {
                const double *w_row = W + ui * un;
                const double *wt_row = W_T + uj * un;
                int32_t k_start = i + 4;
                int32_t k_end = j - 3;
                double best_s = w_row[k_start] + wt_row[k_start + 1];
                int32_t best_k = k_start;
                for (int32_t k = k_start + 1; k < k_end; k++) {
                    double s_val = w_row[k] + wt_row[k + 1];
                    if (s_val < best_s) {
                        best_s = s_val;
                        best_k = k;
                    }
                }
                if (best_s < best_w) {
                    best_w = best_s;
                    best_wt = 4 + best_k;
                }
            }
            W[ij] = best_w;
            W_T[ji] = best_w;
            out_w_trace[ij] = best_wt;
        }
    }

    *out_mfe = W[un - 1u];

    free(int_cost);
    free(dp);
    return 0;
}

/* ============================================================================
 * 3. Streaming 4-line FASTQ validator & accumulator
 * ============================================================================
 */

/* Uppercase IUPAC base lookup table (ACGTRYSWKMBDHVN case-insensitive -> uppercase ASCII, else 0). */
static const uint8_t OML_IUPAC_UPPER[256] = {
    ['A'] = 'A', ['a'] = 'A',
    ['C'] = 'C', ['c'] = 'C',
    ['G'] = 'G', ['g'] = 'G',
    ['T'] = 'T', ['t'] = 'T',
    ['R'] = 'R', ['r'] = 'R',
    ['Y'] = 'Y', ['y'] = 'Y',
    ['S'] = 'S', ['s'] = 'S',
    ['W'] = 'W', ['w'] = 'W',
    ['K'] = 'K', ['k'] = 'K',
    ['M'] = 'M', ['m'] = 'M',
    ['B'] = 'B', ['b'] = 'B',
    ['D'] = 'D', ['d'] = 'D',
    ['H'] = 'H', ['h'] = 'H',
    ['V'] = 'V', ['v'] = 'V',
    ['N'] = 'N', ['n'] = 'N',
};

static int oml_is_ascii_ws(uint8_t c) {
    return (c == 32u) || (c >= 9u && c <= 13u);
}

/* Matches Python openmollab.fastq_qc.read_name(header[1:]) exact semantics. */
static int oml_parse_id_and_mate(
    const uint8_t *p,
    size_t len,
    const uint8_t **out_name,
    size_t *out_name_len,
    int32_t *out_mate
) {
    size_t i = 0u;
    while (i < len && oml_is_ascii_ws(p[i])) {
        i++;
    }
    if (i >= len) {
        return 0;
    }

    size_t tok0_start = i;
    while (i < len && !oml_is_ascii_ws(p[i])) {
        uint8_t b = p[i];
        if (b < 33u || b > 126u) {
            return 0;
        }
        i++;
    }
    size_t tok0_len = i - tok0_start;
    if (tok0_len == 0u) {
        return 0;
    }

    int32_t suffix_mate = 0;
    if (tok0_len >= 2u && p[tok0_start + tok0_len - 2u] == '/' &&
        (p[tok0_start + tok0_len - 1u] == '1' || p[tok0_start + tok0_len - 1u] == '2')) {
        suffix_mate = (int32_t)(p[tok0_start + tok0_len - 1u] - '0');
    }

    while (i < len && oml_is_ascii_ws(p[i])) {
        i++;
    }
    int32_t desc_mate = 0;
    if (i + 2u <= len && p[i + 1u] == ':' && (p[i] == '1' || p[i] == '2')) {
        desc_mate = (int32_t)(p[i] - '0');
    }

    if (suffix_mate != 0 && desc_mate != 0 && suffix_mate != desc_mate) {
        return 0;
    }

    size_t name_len = (suffix_mate != 0) ? (tok0_len - 2u) : tok0_len;
    if (name_len == 0u) {
        return 0;
    }

    *out_name = p + tok0_start;
    *out_name_len = name_len;
    *out_mate = (suffix_mate != 0) ? suffix_mate : desc_mate;
    return 1;
}

enum {
    OML_LINE_EOF = 0,
    OML_LINE_OK = 1,
    OML_LINE_INCOMPLETE = 2,
    OML_LINE_TOO_LONG = -2
};

static int oml_next_line(
    const uint8_t *buf,
    size_t buf_len,
    size_t pos,
    int32_t is_eof,
    const uint8_t **out_ptr,
    size_t *out_len,
    size_t *out_next_pos
) {
    if (pos >= buf_len) {
        return is_eof ? OML_LINE_EOF : OML_LINE_INCOMPLETE;
    }
    size_t rem = buf_len - pos;
    const uint8_t *nl = (const uint8_t *)memchr(buf + pos, '\n', rem);
    if (nl != NULL) {
        size_t nl_idx = (size_t)(nl - buf);
        size_t line_end = (nl_idx > pos && buf[nl_idx - 1u] == '\r') ? (nl_idx - 1u) : nl_idx;
        size_t line_len = line_end - pos;
        if (line_len > OML_FQ_MAX_READ_LEN) {
            return OML_LINE_TOO_LONG;
        }
        *out_ptr = buf + pos;
        *out_len = line_len;
        *out_next_pos = nl_idx + 1u;
        return OML_LINE_OK;
    }
    if (!is_eof) {
        if (rem > (OML_FQ_MAX_READ_LEN + 1u)) {
            return OML_LINE_TOO_LONG;
        }
        return OML_LINE_INCOMPLETE;
    }
    size_t line_end = (rem > 0u && buf[buf_len - 1u] == '\r') ? (buf_len - 1u) : buf_len;
    size_t line_len = line_end - pos;
    if (line_len > OML_FQ_MAX_READ_LEN) {
        return OML_LINE_TOO_LONG;
    }
    *out_ptr = buf + pos;
    *out_len = line_len;
    *out_next_pos = buf_len;
    return OML_LINE_OK;
}

/*
 * Return codes:
 *   0  = OK (all complete 4-line records up to *out_consumed processed)
 *   1  = FALLBACK (multi-line sequence or quality encountered at *out_consumed)
 *  -1  = Invalid API arguments
 *  -2  = Line exceeds 1,000,000 bytes
 *  -3  = Missing or invalid FASTQ header identifier
 *  -4  = Missing, blank, or invalid IUPAC nucleotide sequence
 *  -5  = Mismatched or invalid repeated '+' identifier
 *  -6  = Truncated or blank quality line
 *  -7  = Quality byte outside [phred_offset, 126]
 *  -8  = Quality length exceeds sequence length
 */
OML_EXPORT int oml_fastq_scan_chunk(
    const uint8_t *buf,
    size_t buf_len,
    int32_t is_eof,
    int32_t phred_offset,
    int32_t max_cycles,
    size_t *out_consumed,
    int64_t *io_stats,
    int64_t *io_composition,
    int64_t *io_histogram,
    int64_t *io_cycle_n,
    int64_t *io_cycle_q,
    int64_t *io_cycle_q30
) {
    if (out_consumed == NULL || io_stats == NULL || io_composition == NULL ||
        io_histogram == NULL || io_cycle_n == NULL || io_cycle_q == NULL ||
        io_cycle_q30 == NULL) {
        return -1;
    }
    if (buf == NULL && buf_len > 0u) {
        return -1;
    }
    if (phred_offset < 33 || phred_offset > 126 || max_cycles < 1) {
        return -1;
    }
    if (buf_len == 0u) {
        *out_consumed = 0u;
        return 0;
    }

    const uint8_t q_min = (uint8_t)phred_offset;
    const size_t max_cyc = (size_t)max_cycles;

    size_t pos = 0u;
    int64_t reads = io_stats[0];
    int64_t bases = io_stats[1];
    int64_t lmin = io_stats[2];
    int64_t lmax = io_stats[3];
    int rc = 0;

    while (pos < buf_len) {
        const uint8_t *hdr_ptr = NULL;
        const uint8_t *seq_ptr = NULL;
        const uint8_t *plus_ptr = NULL;
        const uint8_t *qual_ptr = NULL;
        size_t hdr_len = 0u, seq_len = 0u, plus_len = 0u, qual_len = 0u;
        size_t p1 = 0u, p2 = 0u, p3 = 0u, p4 = 0u;

        /* Line 1: @header */
        int s1 = oml_next_line(buf, buf_len, pos, is_eof, &hdr_ptr, &hdr_len, &p1);
        if (s1 == OML_LINE_INCOMPLETE || s1 == OML_LINE_EOF) {
            rc = 0;
            break;
        }
        if (s1 == OML_LINE_TOO_LONG) {
            rc = -2;
            break;
        }
        if (hdr_len == 0u || hdr_ptr[0] != '@') {
            rc = -3;
            break;
        }
        const uint8_t *id_ptr = NULL;
        size_t id_len = 0u;
        int32_t mate = 0;
        if (!oml_parse_id_and_mate(hdr_ptr + 1, hdr_len - 1u, &id_ptr, &id_len, &mate)) {
            rc = -3;
            break;
        }

        /* Line 2: sequence */
        int s2 = oml_next_line(buf, buf_len, p1, is_eof, &seq_ptr, &seq_len, &p2);
        if (s2 == OML_LINE_INCOMPLETE) {
            rc = 0;
            break;
        }
        if (s2 == OML_LINE_TOO_LONG) {
            rc = -2;
            break;
        }
        if (s2 == OML_LINE_EOF || seq_len == 0u || seq_ptr[0] == '+') {
            rc = -4;
            break;
        }

        /* Line 3: '+' separator (or multi-line sequence fallback) */
        int s3 = oml_next_line(buf, buf_len, p2, is_eof, &plus_ptr, &plus_len, &p3);
        if (s3 == OML_LINE_INCOMPLETE) {
            rc = 0;
            break;
        }
        if (s3 == OML_LINE_TOO_LONG) {
            rc = -2;
            break;
        }
        if (s3 == OML_LINE_EOF || plus_len == 0u) {
            rc = -4;
            break;
        }
        if (plus_ptr[0] != '+') {
            rc = (is_eof && p3 >= buf_len) ? -4 : 1;
            break;
        }

        /* Validate sequence IUPAC bases before checking repeated header / quality */
        for (size_t k = 0u; k < seq_len; k++) {
            if (OML_IUPAC_UPPER[seq_ptr[k]] == 0u) {
                rc = -4;
                break;
            }
        }
        if (rc != 0) {
            break;
        }

        /* Validate optional repeated '+' identifier */
        if (plus_len > 1u) {
            int has_non_ws = 0;
            for (size_t k = 1u; k < plus_len; k++) {
                if (!oml_is_ascii_ws(plus_ptr[k])) {
                    has_non_ws = 1;
                    break;
                }
            }
            if (has_non_ws) {
                const uint8_t *rep_id = NULL;
                size_t rep_id_len = 0u;
                int32_t rep_mate = 0;
                if (!oml_parse_id_and_mate(plus_ptr + 1, plus_len - 1u, &rep_id, &rep_id_len, &rep_mate)) {
                    rc = -5;
                    break;
                }
                if (rep_id_len != id_len || memcmp(rep_id, id_ptr, id_len) != 0 ||
                    (rep_mate != 0 && rep_mate != mate)) {
                    rc = -5;
                    break;
                }
            }
        }

        /* Line 4: quality */
        int s4 = oml_next_line(buf, buf_len, p3, is_eof, &qual_ptr, &qual_len, &p4);
        if (s4 == OML_LINE_INCOMPLETE) {
            rc = 0;
            break;
        }
        if (s4 == OML_LINE_TOO_LONG) {
            rc = -2;
            break;
        }
        if (s4 == OML_LINE_EOF || qual_len == 0u) {
            rc = -6;
            break;
        }

        for (size_t k = 0u; k < qual_len; k++) {
            uint8_t qb = qual_ptr[k];
            if (qb < q_min || qb > 126u) {
                rc = -7;
                break;
            }
        }
        if (rc != 0) {
            break;
        }

        if (qual_len > seq_len) {
            rc = -8;
            break;
        }
        if (qual_len < seq_len) {
            rc = (is_eof && p4 >= buf_len) ? -6 : 1;
            break;
        }

        /* Valid 4-line FASTQ record: commit atomically into accumulators */
        size_t cyc = (seq_len < max_cyc) ? seq_len : max_cyc;
        for (size_t k = 0u; k < cyc; k++) {
            int64_t qv = (int64_t)(qual_ptr[k] - q_min);
            io_composition[OML_IUPAC_UPPER[seq_ptr[k]]] += 1;
            io_histogram[qv] += 1;
            io_cycle_n[k] += 1;
            io_cycle_q[k] += qv;
            io_cycle_q30[k] += (qv >= 30);
        }
        for (size_t k = cyc; k < seq_len; k++) {
            io_composition[OML_IUPAC_UPPER[seq_ptr[k]]] += 1;
            io_histogram[(uint32_t)(qual_ptr[k] - q_min)] += 1;
        }

        reads += 1;
        bases += (int64_t)seq_len;
        if (lmin < 0 || (int64_t)seq_len < lmin) {
            lmin = (int64_t)seq_len;
        }
        if ((int64_t)seq_len > lmax) {
            lmax = (int64_t)seq_len;
        }
        pos = p4;
    }

    io_stats[0] = reads;
    io_stats[1] = bases;
    io_stats[2] = lmin;
    io_stats[3] = lmax;
    *out_consumed = pos;
    return rc;
}
