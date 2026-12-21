import glob
import os
import re
import shutil
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
ORIG_HLSL = os.path.join(BASE, "hdr_shaders", "7c649c422f6208e4.pixel.hlsl")
ORIG_7C64_DXIL = sys.argv[sys.argv.index("--orig-dxil") + 1] if "--orig-dxil" in sys.argv else os.path.join(BASE, "..", "bin", "shader-replace", "7c649c422f6208e4.pixel.dxil")
ORIG_6C94_DXIL = sys.argv[sys.argv.index("--orig-6c94") + 1] if "--orig-6c94" in sys.argv else os.path.join(BASE, "hdr_shaders", "6c948c6e56430fb7_t0.cso")
ORIG_886E_DXIL = sys.argv[sys.argv.index("--orig-886e") + 1] if "--orig-886e" in sys.argv else os.path.join(BASE, "hdr_shaders", "886e627be0526323_t0.cso")
OUT_HDR = os.path.join(BASE, "renodx_ps_dxil.h")


def find_dxc() -> str:
    env_dxc = os.environ.get("DXC")
    if env_dxc and os.path.isfile(env_dxc):
        return env_dxc
    path_dxc = shutil.which("dxc.exe") or shutil.which("dxc")
    if path_dxc:
        return path_dxc
    kits = sorted(glob.glob(r"C:\Program Files (x86)\Windows Kits\10\bin\*\x64\dxc.exe"), reverse=True)
    if kits:
        return kits[0]
    raise FileNotFoundError("Could not locate dxc.exe. Install the Windows 10/11 SDK or set the DXC environment variable.")


DXC = find_dxc()


def fnv1a64(data: bytes) -> int:
    h = 0xCBF29CE484222325
    for b in data:
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def load_shader_metadata(path: str, size_name: str, hash_name: str):
    if os.path.isfile(path):
        data = open(path, "rb").read()
        return len(data), fnv1a64(data)

    if not os.path.isfile(OUT_HDR):
        raise FileNotFoundError(f"Missing original shader binary: {path}")

    with open(OUT_HDR, "r", encoding="utf-8") as f:
        header = f.read()
    size_match = re.search(rf"static constexpr size_t\s+{size_name}\s*=\s*(\d+)u;", header)
    hash_match = re.search(rf"static constexpr uint64_t\s+{hash_name}\s*=\s*0x([0-9A-Fa-f]+)ULL;", header)
    if not size_match or not hash_match:
        raise FileNotFoundError(f"Missing original shader binary and metadata in {OUT_HDR}: {path}")

    print(f"Using existing embedded metadata for missing original shader: {os.path.basename(path)}")
    return int(size_match.group(1)), int(hash_match.group(1), 16)


with open(ORIG_HLSL, "r", encoding="utf-8") as f:
    base_src = f.read()

RENODX_CBUFFER_AND_FUNCS = r"""
// ============================================================================
// RenoDX v1.1.0 Pre-UI Linear AP1 HDR Tonemapper & OKLab Grading (b13, space50)
// ============================================================================
#include "test35.hlsl"
cbuffer RenoDXConfig : register(b13, space50)
{
    float rdx_tone_map_type;        // [0] 0=Vanilla+, 1=RenoDRT, 2=ACES, 3=DICE, 4=Reinhard, 5=Neutwo, 6=ExpRolloff, 7=PsychoV35
    float rdx_peak_nits;            // [1] Target display peak brightness (nits)
    float rdx_game_nits;            // [2] Game paper white brightness (nits, ref 203)
    uint  rdx_heap_view_slot;       // [3] Host larp heap_view_slot (e.g. 606783; auto-detected from DXIL)
    float rdx_exposure;             // [4] Linear exposure multiplier (1.0 = neutral)
    float rdx_highlights;           // [5] Highlight power above 0.18 (1.0 = neutral)
    float rdx_shadows;              // [6] Shadow lift/depth below 0.18 (1.0 = neutral)
    float rdx_contrast;             // [7] Contrast around 18% mid-gray (1.0 = neutral)
    float rdx_saturation;           // [8] Perceptual OKLab saturation (1.0 = neutral)
    float rdx_highlight_saturation; // [9] Perceptual OKLab highlight chroma (1.0 = neutral)
    float rdx_blowout;              // [10] OKLab highlight desaturation / blowout (0.0..1.0)
    float rdx_flare;                // [11] Smooth black-floor / flare fix (0.0..1.0)
    float rdx_hue_correction;       // [12] OKLCh hue preservation (0.0=per-channel, 1.0=hue-locked)
    float rdx_color_grade_strength; // [13] Anchored LUT1+LUT2 strength (0.0..1.0)
    float rdx_vignette_strength;    // [14] HDR vignette strength (0.0=removed, 1.0=vanilla)
    float rdx_flags;                // [15] > 0.5 = active
    float rdx_ui_nits;              // [16] Independent UI brightness (nits; <= 0 = game default)
    float rdx_white_clip;           // [17] White clip in paper-white multiples (<= 0 = auto)
    float rdx_shoulder_start;       // [18] Shoulder start fraction of peak (<= 0 = curve default)
    float rdx_ui_flags;             // [19] 6c94/886e: >0.5=cb1 sync; PS_Composite: bit0=NoGrad, bit1=NoOverlay, bit2=NoVig
    float rdx_psychov_cone_response_exponent; // [20]
    float rdx_psychov_adaptive_anchor;        // [21]
    float rdx_psychov_background_anchor;      // [22]
    float rdx_psychov_gamut_compression;      // [23]
    float rdx_psychov_target_gamut;           // [24] 0=BT.709, 1=BT.2020
    float rdx_psychov_compression;            // [25] 0=automatic
    float rdx_psychov_human_gamut_conditioning; // [26]
    float rdx_psychov_gamut_fill;             // [27]
    float rdx_psychov_fit_mode;               // [28] 0..4
    float rdx_psychov_fit_power;              // [29] 0=exact
};

static const float3 RDX_AP1_LUMA = float3(0.272228718f, 0.674081683f, 0.0536895208f);

// Safe raw-buffer byte offset matching larp-shader's unsigned wrap guard + 2^31-64 clamp
uint rdx_safe_raw_off(uint base_off, uint field_off)
{
    uint sum = base_off + field_off;
    return min((sum < base_off) ? field_off : sum, 2147483584u);
}

// Legacy multiply (0 * Inf = 0, matching console v_mul_legacy_f32 for reverse-Z sky depth = +Inf)
float rdx_mul_legacy(float a, float b)
{
    return (a == 0.0f || b == 0.0f) ? 0.0f : (a * b);
}

float rdx_luma(float3 c)
{
    return dot(c, RDX_AP1_LUMA);
}

// Sanitize NaN -> 0 and +Inf -> 65504 so +Inf / +Inf never produces NaN black pixels
float3 rdx_sanitize(float3 c)
{
    c.x = isnan(c.x) ? 0.0f : clamp(c.x, 0.0f, 65504.0f);
    c.y = isnan(c.y) ? 0.0f : clamp(c.y, 0.0f, 65504.0f);
    c.z = isnan(c.z) ? 0.0f : clamp(c.z, 0.0f, 65504.0f);
    return c;
}

float rdx_signed_cbrt(float x)
{
    float ax = abs(x);
    float r = (ax > 0.0f) ? pow(ax, 0.333333343f) : 0.0f;
    return (x < 0.0f) ? -r : r;
}

// Exact ACEScg AP1 (D60) <-> OKLab (via Bradford D60->D65 + Ottosson OKLMS, row-normalized white=(1,1,1))
float3 rdx_ap1_to_oklab(float3 c)
{
    float l = 0.631763151f * c.r + 0.348899492f * c.g + 0.019337357f * c.b;
    float m = 0.270062909f * c.r + 0.630934422f * c.g + 0.099002669f * c.b;
    float s = 0.098742879f * c.r + 0.185232579f * c.g + 0.716024542f * c.b;

    float l_ = rdx_signed_cbrt(l);
    float m_ = rdx_signed_cbrt(m);
    float s_ = rdx_signed_cbrt(s);

    return float3(
        0.2104542553f * l_ + 0.7936177850f * m_ - 0.0040720468f * s_,
        1.9779984951f * l_ - 2.4285922050f * m_ + 0.4505937099f * s_,
        0.0259040371f * l_ + 0.7827717662f * m_ - 0.8086757660f * s_
    );
}

float3 rdx_oklab_to_ap1(float3 lab)
{
    float l_ = lab.x + 0.396337792f * lab.y + 0.215803758f * lab.z;
    float m_ = lab.x - 0.105561342f * lab.y - 0.063854175f * lab.z;
    float s_ = lab.x - 0.089484182f * lab.y - 1.291485538f * lab.z;

    float l = l_ * l_ * l_;
    float m = m_ * m_ * m_;
    float s = s_ * s_ * s_;

    return float3(
         2.068575889f * l - 1.175202699f * m + 0.106626810f * s,
        -0.876232537f * l + 2.149817663f * m - 0.273585126f * s,
        -0.058587834f * l - 0.394083380f * m + 1.452671214f * s
    );
}

// Constant-luminance AP1 gamut & peak clamp: eliminates negative channels and >peak overshoot cleanly
float3 rdx_clamp_ap1_gamut(float3 c, float peak)
{
    c = float3(isnan(c.x) ? 0.0f : c.x, isnan(c.y) ? 0.0f : c.y, isnan(c.z) ? 0.0f : c.z);
    float y = clamp(rdx_luma(c), 0.0f, peak);
    float min_c = min(c.r, min(c.g, c.b));
    if (min_c < 0.0f)
    {
        float t = (y > 1e-6f) ? saturate(y / (y - min_c)) : 0.0f;
        c = lerp(float3(y, y, y), c, t);
    }
    float max_c = max(c.r, max(c.g, c.b));
    if (max_c > peak && max_c > y + 1e-6f)
    {
        float t = saturate((peak - y) / (max_c - y));
        c = lerp(float3(y, y, y), c, t);
    }
    return clamp(c, 0.0f, peak);
}

float3 rdx_tonemap_psychov35(float3 scene_bt709, float peak)
{
    float3 mapped_bt709 = renodx::tonemap::psychov::psychotm_test35(
        scene_bt709, peak,
        rdx_exposure, rdx_highlights, rdx_shadows, rdx_contrast, rdx_saturation, 1.0f, 100.0f,
        1.0f, 1.0f, 0, rdx_psychov_cone_response_exponent,
        float3(rdx_psychov_adaptive_anchor, rdx_psychov_adaptive_anchor, rdx_psychov_adaptive_anchor),
        float3(rdx_psychov_background_anchor, rdx_psychov_background_anchor, rdx_psychov_background_anchor),
        rdx_psychov_gamut_compression, (int)round(rdx_psychov_target_gamut), 1.0f,
        rdx_psychov_compression, renodx::tonemap::psychov::PSYCHO35_SOURCE_BOUNDARY_BT709,
        rdx_psychov_human_gamut_conditioning > 0.5f,
        rdx_psychov_gamut_fill > 0.5f,
        (int)round(rdx_psychov_fit_mode), rdx_psychov_fit_power);

    if (rdx_flare > 0.001f)
    {
        float y = dot(mapped_bt709, float3(0.2126f, 0.7152f, 0.0722f));
        if (y > 1e-6f)
        {
            float k = rdx_flare * 0.005f;
            mapped_bt709 *= y / (y + k);
        }
    }

    float3 mapped_ap1 = mul(renodx::color::BT709_TO_AP1_MAT, mapped_bt709);
    // PsychoV35 fits to BT.2020; preserve signed AP1 for the output encoder.
    return mapped_ap1;
}

// Perceptual OKLab saturation scaling (constant perceptual hue, smooth gamut safety)
float3 rdx_apply_oklab_saturation(float3 c, float sat)
{
    if (abs(sat - 1.0f) <= 0.001f) return c;
    float y = max(rdx_luma(c), 0.0f);
    if (y <= 1e-6f) return float3(0.0f, 0.0f, 0.0f);
    float3 lab = rdx_ap1_to_oklab(c);
    lab.yz *= max(sat, 0.0f);
    float3 out_c = rdx_oklab_to_ap1(lab);
    // Keep non-negative inside AP1 without twisting hue
    float min_c = min(out_c.r, min(out_c.g, out_c.b));
    if (min_c < 0.0f)
    {
        float yo = max(rdx_luma(out_c), 0.0f);
        float t = (yo > min_c + 1e-6f) ? saturate(yo / (yo - min_c)) : 0.0f;
        out_c = lerp(float3(yo, yo, yo), out_c, t);
    }
    return max(out_c, 0.0f);
}

// Perceptual OKLab / OKLCh tone-map finisher:
// Preserves true scene OKLCh hue (stopping +23..34 deg sunset orange->yellow and cyan->purple shifts),
// smoothly blends per-channel natural highlight rolloff with luminance-preserving chrominance,
// applies constant-hue OKLab blowout, and enforces strict [0, peak] safety on every channel.
float3 rdx_finish_tonemap(float3 by_chan, float3 by_luma, float y_tm, float peak, float blowout, float hue_corr)
{
    float3 by_luma_safe = rdx_clamp_ap1_gamut(by_luma, peak);
    by_chan = clamp(by_chan, 0.0f, peak);

    float3 lab_ch = rdx_ap1_to_oklab(by_chan);
    float3 lab_lu = rdx_ap1_to_oklab(by_luma_safe);
    // Take exact unshifted scene hue direction from unclamped non-negative by_luma
    float3 lab_ref = rdx_ap1_to_oklab(max(by_luma, 0.0f));

    float c_ch = length(lab_ch.yz);
    float c_lu = length(lab_lu.yz);
    float c_ref = length(lab_ref.yz);

    float hc = saturate(hue_corr);
    float L_out = lerp(lab_ch.x, lab_lu.x, hc);

    float2 h_dir = float2(0.0f, 0.0f);
    if (c_ref > 1e-5f && c_ch > 1e-5f)
    {
        float2 d_ch = lab_ch.yz / c_ch;
        float2 d_ref = lab_ref.yz / c_ref;
        float2 d_mix = lerp(d_ch, d_ref, hc);
        float dn = length(d_mix);
        h_dir = (dn > 1e-5f) ? (d_mix / dn) : d_ref;
    }
    else if (c_ref > 1e-5f)
    {
        h_dir = lab_ref.yz / c_ref;
    }
    else if (c_ch > 1e-5f)
    {
        h_dir = lab_ch.yz / c_ch;
    }

    // Blend chrominance between natural per-channel desaturation and luminance-preserving chroma
    float C_out = lerp(c_ch, c_lu, hc * 0.75f);

    // Optional constant-hue OKLab highlight blowout
    if (blowout > 0.001f && y_tm > 0.18f)
    {
        float t = saturate((y_tm - 0.18f) / max(peak - 0.18f, 0.1f));
        C_out *= max(0.0f, 1.0f - saturate(blowout * t * t));
    }

    float3 res = rdx_oklab_to_ap1(float3(L_out, h_dir * C_out));
    return rdx_clamp_ap1_gamut(res, peak);
}

// Effective curve parameters (0 = curve default)
float rdx_eff_white_clip(float peak, float def_wc)
{
    float wc = (rdx_white_clip > 0.5f) ? rdx_white_clip : def_wc;
    return max(wc, peak * 1.5f);
}

float rdx_eff_shoulder(float peak, float def_frac)
{
    float f = (rdx_shoulder_start > 0.05f) ? clamp(rdx_shoulder_start, 0.15f, 0.80f) : def_frac;
    return min(peak * f, peak * 0.85f);
}

// 1. RenoDRT rational shoulder (v1.1: lowered default shoulder 0.65 -> 0.45*peak to eliminate dead-zone)
float rdx_renodrt_scalar(float x, float peak)
{
    x = max(x, 0.0f);
    float shoulder = rdx_eff_shoulder(peak, 0.45f);
    if (x <= shoulder) return x;
    float d = max(peak - shoulder, 1e-4f);
    float wc = rdx_eff_white_clip(peak, max(10.0f, peak * 2.5f));
    float u = (x - shoulder) / d;
    float w = max((wc - shoulder) / d, 1.5f);
    float y = (u * (1.0f + u / (w * w))) / (1.0f + u);
    return shoulder + d * min(y, 1.0f);
}

float3 rdx_tonemap_renodrt(float3 c, float peak, float blowout, float hue_corr)
{
    float y = max(rdx_luma(c), 0.0f);
    float y_tm = rdx_renodrt_scalar(y, peak);
    float3 by_luma = (y > 1e-6f) ? (c * (y_tm / y)) : float3(0.0f, 0.0f, 0.0f);
    float3 by_chan = float3(
        rdx_renodrt_scalar(c.r, peak),
        rdx_renodrt_scalar(c.g, peak),
        rdx_renodrt_scalar(c.b, peak)
    );
    return rdx_finish_tonemap(by_chan, by_luma, y_tm, peak, blowout, hue_corr);
}

// 2. ACES Filmic: rich 1.10 shadow toe around 0.18, smooth 0.40*peak rational shoulder
float rdx_aces_scalar(float x, float peak)
{
    x = max(x, 0.0f);
    const float toe = 1.10f;
    if (x <= 0.18f)
    {
        return 0.18f * pow(max(x / 0.18f, 0.0f), toe);
    }
    float xs = 0.18f + (x - 0.18f) * toe;
    float sh = max(rdx_eff_shoulder(peak, 0.40f), min(0.18f, peak * 0.85f));
    if (xs <= sh) return xs;
    float d = max(peak - sh, 1e-4f);
    float wc = rdx_eff_white_clip(peak, max(12.0f, peak * 3.0f));
    float u = (xs - sh) / d;
    float w = max((wc - sh) / d, 1.5f);
    float y = (u * (1.0f + u / (w * w))) / (1.0f + u);
    return sh + d * min(y, 1.0f);
}

float3 rdx_tonemap_aces(float3 c, float peak, float blowout, float hue_corr)
{
    float y = max(rdx_luma(c), 0.0f);
    float y_tm = rdx_aces_scalar(y, peak);
    float3 by_luma = (y > 1e-6f) ? (c * (y_tm / y)) : float3(0.0f, 0.0f, 0.0f);
    float3 by_chan = float3(
        rdx_aces_scalar(c.r, peak),
        rdx_aces_scalar(c.g, peak),
        rdx_aces_scalar(c.b, peak)
    );
    return rdx_finish_tonemap(by_chan, by_luma, y_tm, peak, blowout, hue_corr);
}

// 3. DICE / Frostbite: 1:1 linear up to 50% of peak, C1 exponential rolloff to peak
float rdx_dice_scalar(float x, float peak)
{
    x = max(x, 0.0f);
    float start = rdx_eff_shoulder(peak, 0.50f);
    if (x <= start) return x;
    float d = max(peak - start, 1e-4f);
    return start + d * (1.0f - exp(-(x - start) / d));
}

float3 rdx_tonemap_dice(float3 c, float peak, float blowout, float hue_corr)
{
    float y = max(rdx_luma(c), 0.0f);
    float y_tm = rdx_dice_scalar(y, peak);
    float3 by_luma = (y > 1e-6f) ? (c * (y_tm / y)) : float3(0.0f, 0.0f, 0.0f);
    float3 by_chan = float3(
        rdx_dice_scalar(c.r, peak),
        rdx_dice_scalar(c.g, peak),
        rdx_dice_scalar(c.b, peak)
    );
    return rdx_finish_tonemap(by_chan, by_luma, y_tm, peak, blowout, hue_corr);
}

// 4. Extended Reinhard (v1.1: fixed 1.0 cap bug so shoulder scales cleanly across 200-4000 nits)
float rdx_reinhard_scalar(float x, float peak)
{
    x = max(x, 0.0f);
    float sh = rdx_eff_shoulder(peak, 0.35f);
    if (x <= sh) return x;
    float d = max(peak - sh, 1e-4f);
    float wc = rdx_eff_white_clip(peak, max(10.0f, peak * 2.5f));
    float u = (x - sh) / d;
    float w = max((wc - sh) / d, 1.5f);
    float y = (u * (1.0f + u / (w * w))) / (1.0f + u);
    return sh + d * min(y, 1.0f);
}

float3 rdx_tonemap_reinhard(float3 c, float peak, float blowout, float hue_corr)
{
    float y = max(rdx_luma(c), 0.0f);
    float y_tm = rdx_reinhard_scalar(y, peak);
    float3 by_luma = (y > 1e-6f) ? (c * (y_tm / y)) : float3(0.0f, 0.0f, 0.0f);
    float3 by_chan = float3(
        rdx_reinhard_scalar(c.r, peak),
        rdx_reinhard_scalar(c.g, peak),
        rdx_reinhard_scalar(c.b, peak)
    );
    return rdx_finish_tonemap(by_chan, by_luma, y_tm, peak, blowout, hue_corr);
}

// 5. Neutwo (RenoDX smooth C-infinity perceptual curve, unit slope f'(0)=1.0, exact f(wc)=peak)
float rdx_neutwo_scalar(float x, float peak)
{
    x = max(x, 0.0f);
    float p = max(peak, 1e-4f);
    float wc = rdx_eff_white_clip(p, max(16.0f, p * 4.0f));
    float r = p / wc;
    float k = max(1.0f - r * r, 1e-4f);
    float xp = x / p;
    return min(x * rsqrt(1.0f + xp * xp * k), p);
}

float3 rdx_tonemap_neutwo(float3 c, float peak, float blowout, float hue_corr)
{
    float y = max(rdx_luma(c), 0.0f);
    float y_tm = rdx_neutwo_scalar(y, peak);
    float3 by_luma = (y > 1e-6f) ? (c * (y_tm / y)) : float3(0.0f, 0.0f, 0.0f);
    float3 by_chan = float3(
        rdx_neutwo_scalar(c.r, peak),
        rdx_neutwo_scalar(c.g, peak),
        rdx_neutwo_scalar(c.b, peak)
    );
    return rdx_finish_tonemap(by_chan, by_luma, y_tm, peak, blowout, hue_corr);
}

// 6. Exponential Rolloff (RenoDX classic: exact 1:1 through paper white 1.0, C1 exp rolloff to peak)
float rdx_exprolloff_scalar(float x, float peak)
{
    x = max(x, 0.0f);
    float start = (rdx_shoulder_start > 0.05f) ? rdx_eff_shoulder(peak, 0.25f) : min(1.0f, peak * 0.50f);
    if (x <= start) return x;
    float d = max(peak - start, 1e-4f);
    return start + d * (1.0f - exp(-(x - start) / d));
}

float3 rdx_tonemap_exprolloff(float3 c, float peak, float blowout, float hue_corr)
{
    float y = max(rdx_luma(c), 0.0f);
    float y_tm = rdx_exprolloff_scalar(y, peak);
    float3 by_luma = (y > 1e-6f) ? (c * (y_tm / y)) : float3(0.0f, 0.0f, 0.0f);
    float3 by_chan = float3(
        rdx_exprolloff_scalar(c.r, peak),
        rdx_exprolloff_scalar(c.g, peak),
        rdx_exprolloff_scalar(c.b, peak)
    );
    return rdx_finish_tonemap(by_chan, by_luma, y_tm, peak, blowout, hue_corr);
}

float3 rdx_apply_user_grading(float3 c, float peak)
{
    c = rdx_sanitize(c);
    // 1. Exposure
    c *= max(rdx_exposure, 0.0f);

    float y = rdx_luma(c);
    if (y > 1e-6f)
    {
        float y_new = y;
        // 2. Contrast around 0.18 mid-gray
        if (abs(rdx_contrast - 1.0f) > 0.001f)
        {
            y_new = pow(max(y_new / 0.18f, 1e-6f), max(rdx_contrast, 0.05f)) * 0.18f;
        }
        // 3. Highlights (strictly monotonic above 0.18)
        if (abs(rdx_highlights - 1.0f) > 0.001f && y_new > 0.18f)
        {
            y_new = pow(y_new / 0.18f, max(rdx_highlights, 0.05f)) * 0.18f;
        }
        // 4. Shadows (log-symmetric power below 0.18)
        if (abs(rdx_shadows - 1.0f) > 0.001f && y_new < 0.18f)
        {
            float s = saturate(y_new / 0.18f);
            float exp_s = exp2(1.0f - clamp(rdx_shadows, 0.0f, 2.0f));
            y_new = pow(s, exp_s) * 0.18f;
        }
        // 5. Flare / Black-floor fix (smooth toe to true 0.0000 OLED black)
        if (rdx_flare > 0.001f)
        {
            float k = rdx_flare * 0.005f;
            y_new = y_new * (y_new / (y_new + k));
        }
        c *= (y_new / y);
    }

    // 6. Perceptual OKLab Saturation & Highlight Saturation (constant hue, zero AP1 twist)
    float y2 = rdx_luma(c);
    if (abs(rdx_saturation - 1.0f) > 0.001f)
    {
        c = rdx_apply_oklab_saturation(c, rdx_saturation);
    }
    if (abs(rdx_highlight_saturation - 1.0f) > 0.001f && y2 > 0.18f)
    {
        float hw = smoothstep(0.18f, max(peak, 1.0f), y2);
        float hs = lerp(1.0f, rdx_highlight_saturation, hw);
        c = rdx_apply_oklab_saturation(c, hs);
    }
    return rdx_sanitize(c);
}
"""


def build_composite_variant(has_dm: bool, has_nmb: bool, has_mlut: bool, has_noise: bool) -> str:
    src = base_src

    # 1. Insert cbuffer + functions right after UserData cbuffer
    anchor1 = "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };   // ud[2].x table A (dword 8), .y table B (dword 9)"
    assert anchor1 in src, "anchor1 not found"
    src = src.replace(anchor1, anchor1 + "\n" + RENODX_CBUFFER_AND_FUNCS, 1)

    # 2. Hoist dynamic heap_view_slot (default 606783u) right at top of frag_main()
    anchor_hv = "    uint4 _498 = ud[2];"
    assert anchor_hv in src, "anchor_hv not found"
    src = src.replace(
        anchor_hv,
        anchor_hv + "\n    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;",
        1,
    )
    for old_slot, new_slot in [
        ("uint cb_slot = min((cb_hi ? 606783u : cb_word), 999999u);",
         "uint cb_slot = cb_hi ? rdx_hv_slot : min(cb_word, 999999u);"),
        ("uint _4018 = min((_4014 ? 606783u : _4012), 999999u);",
         "uint _4018 = _4014 ? rdx_hv_slot : min(_4012, 999999u);"),
        ("uint _2659 = min((_2655 ? 606783u : _2653), 999999u);",
         "uint _2659 = _2655 ? rdx_hv_slot : min(_2653, 999999u);"),
    ]:
        assert old_slot in src, f"slot anchor not found: {old_slot}"
        src = src.replace(old_slot, new_slot, 1)

    # 2b. Hoist rdx_is_hdr once right after _4018 is computed and optionally compute DM distorted UV (B+960)
    anchor_hdr = "    uint _4018 = _4014 ? rdx_hv_slot : min(_4012, 999999u);"
    assert anchor_hdr in src, "anchor_hdr not found"
    hoist_code = anchor_hdr + "\n    bool rdx_is_hdr = (asuint(asfloat(heap_bab(_4018).Load4(min(_4016, 2147483584u))).w) != 0u);"
    if has_dm:
        hoist_code += "\n    float2 rdx_dm_uv = heap_tex2d(min(_9.Load(((_499 + 960u) >> 5u) << 2u), 999999u)).Sample(_12, float2(TEXCOORD.x, TEXCOORD.y)).xy;"
    src = src.replace(anchor_hdr, hoist_code, 1)

    # 3. For DM variants (+960): use rdx_dm_uv for the distorted scene/depth/bloom/lens samples
    if has_dm:
        dm_replacements = [
            ("precise float _29 = TEXCOORD.y - _685.w;",
             "precise float _29 = rdx_dm_uv.y - _685.w;"),
            ("SampleLevel(_12, float2(TEXCOORD.x, TEXCOORD.y), 0.0f).x;",
             "SampleLevel(_12, rdx_dm_uv, 0.0f).x;"),
            ("float4 _760 = heap_tex2d(min(_9.Load(((_499 + 1216u) >> 5u) << 2u), 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));",
             "float4 _760 = heap_tex2d(min(_9.Load(((_499 + 1216u) >> 5u) << 2u), 999999u)).Sample(_13, rdx_dm_uv);"),
            ("precise float _35 = _727 * TEXCOORD.y;",
             "precise float _35 = _727 * rdx_dm_uv.y;"),
            ("precise float _36 = _665.w + saturate(((_727 == 0.0f) || (TEXCOORD.y == 0.0f)) ? 0.0f : _35);",
             "precise float _36 = _665.w + saturate(((_727 == 0.0f) || (rdx_dm_uv.y == 0.0f)) ? 0.0f : _35);"),
            ("precise float _50 = TEXCOORD.x - _878.x;",
             "precise float _50 = rdx_dm_uv.x - _878.x;"),
            ("float _964 = mad(_49, TEXCOORD.y, _959);",
             "float _964 = mad(_49, rdx_dm_uv.y, _959);"),
            ("float _970 = mad(_51, TEXCOORD.y, _957);",
             "float _970 = mad(_51, rdx_dm_uv.y, _957);"),
            ("float _971 = mad(_52, TEXCOORD.y, _958);",
             "float _971 = mad(_52, rdx_dm_uv.y, _958);"),
            ("precise float _55 = _901 * TEXCOORD.x;",
             "precise float _55 = _901 * rdx_dm_uv.x;"),
            ("precise float _56 = _858.x + saturate(((_901 == 0.0f) || (TEXCOORD.x == 0.0f)) ? 0.0f : _55);",
             "precise float _56 = _858.x + saturate(((_901 == 0.0f) || (rdx_dm_uv.x == 0.0f)) ? 0.0f : _55);"),
            ("float _1142 = mad(_69, TEXCOORD.x, _1136);",
             "float _1142 = mad(_69, rdx_dm_uv.x, _1136);"),
            ("float _1143 = mad(_70, TEXCOORD.x, _1138);",
             "float _1143 = mad(_70, rdx_dm_uv.x, _1138);"),
            ("float _1144 = mad(_71, TEXCOORD.x, _1132);",
             "float _1144 = mad(_71, rdx_dm_uv.x, _1132);"),
            ("precise float _78 = TEXCOORD.x - _1228.x;",
             "precise float _78 = rdx_dm_uv.x - _1228.x;"),
            ("precise float _79 = TEXCOORD.y - _1228.y;",
             "precise float _79 = rdx_dm_uv.y - _1228.y;"),
            ("float4 _1359 = heap_tex2d(min(_9.Load(((_499 + 1152u) >> 5u) << 2u), 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));",
             "float4 _1359 = heap_tex2d(min(_9.Load(((_499 + 1152u) >> 5u) << 2u), 999999u)).Sample(_13, rdx_dm_uv);"),
            ("float4 _1532 = heap_tex2d(min(_9.Load(((_499 + 256u) >> 5u) << 2u), 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));",
             "float4 _1532 = heap_tex2d(min(_9.Load(((_499 + 256u) >> 5u) << 2u), 999999u)).Sample(_13, rdx_dm_uv);"),
            ("float4 _3316 = heap_tex2d(min(_9.Load(((_499 + 1120u) >> 5u) << 2u), 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));",
             "float4 _3316 = heap_tex2d(min(_9.Load(((_499 + 1120u) >> 5u) << 2u), 999999u)).Sample(_13, rdx_dm_uv);"),
        ]
        for old, new in dm_replacements:
            assert old in src, f"DM anchor not found: {old}"
            src = src.replace(old, new, 1)

    # 4. For NMB variants (+320): composite the non-motion-blurred foreground layer right after _760
    if has_nmb:
        nmb_uv = "rdx_dm_uv" if has_dm else "float2(TEXCOORD.x, TEXCOORD.y)"
        nmb_samp = "_13" if has_dm else "_14"
        nmb_anchor = f"float4 _760 = heap_tex2d(min(_9.Load(((_499 + 1216u) >> 5u) << 2u), 999999u)).Sample(_13, {nmb_uv});"
        assert nmb_anchor in src, "NMB anchor not found"
        nmb_code = (
            nmb_anchor
            + f"\n    float4 rdx_nmb = heap_tex2d(min(_9.Load(((_499 + 320u) >> 5u) << 2u), 999999u)).SampleLevel({nmb_samp}, {nmb_uv}, 0.0f);"
            + "\n    _760.xyz = mad(1.0f - rdx_nmb.w, _760.xyz, rdx_nmb.xyz);"
        )
        src = src.replace(nmb_anchor, nmb_code, 1)

    # 4b. Fix BYTES_IN_HEAP (bit 31 -> heap_view_slot, byte offset word << 4) on all 3 raw buffer views
    anchor_a128 = """    uint _1377 = _9.Load(((_515 + 128u) >> 5u) << 2u);
    uint _1378 = min(_1377, 999999u);
    float _1392 = asfloat(heap_bab(_1378).Load(_10.Load(min(_1377, 2097151u) << 2u)));   // byte 0 + the view's shift (0x50c)"""
    assert anchor_a128 in src, "anchor_a128 not found"
    src = src.replace(
        anchor_a128,
        """    uint _1377 = _9.Load(((_515 + 128u) >> 5u) << 2u);
    bool rdx_a128_hi = (_1377 >> 31u) != 0u;
    uint _1378 = rdx_a128_hi ? rdx_hv_slot : min(_1377, 999999u);
    uint rdx_a128_off = min(rdx_a128_hi ? (_1377 << 4u) : _10.Load(min(_1377, 2097151u) << 2u), 2147483584u);
    float _1392 = asfloat(heap_bab(_1378).Load(rdx_a128_off));""",
        1,
    )

    anchor_a192 = "    uint _2673 = heap_bab(min(_2561, 999999u)).Load(1520u + _10.Load(min(_2561, 2097151u) << 2u)) & 31u;"
    assert anchor_a192 in src, "anchor_a192 not found"
    src = src.replace(
        anchor_a192,
        """    bool rdx_a192_hi = (_2561 >> 31u) != 0u;
    uint rdx_a192_slot = rdx_a192_hi ? rdx_hv_slot : min(_2561, 999999u);
    uint rdx_a192_base = rdx_a192_hi ? (_2561 << 4u) : _10.Load(min(_2561, 2097151u) << 2u);
    uint _2673 = heap_bab(rdx_a192_slot).Load(rdx_safe_raw_off(rdx_a192_base, 1520u)) & 31u;""",
        1,
    )

    anchor_b96_slot = "        uint _3101 = min(_3100, 999999u);"
    assert anchor_b96_slot in src, "anchor_b96_slot not found"
    src = src.replace(
        anchor_b96_slot,
        """        bool rdx_b96_hi = (_3100 >> 31u) != 0u;
        uint _3101 = rdx_b96_hi ? rdx_hv_slot : min(_3100, 999999u);""",
        1,
    )

    # 4c. For Noise / MaskedLUTs variants (v4..v11): restore the title's pre-LUT luminance-scaled film grain (B+608, CB4(96))
    # Verified bit-for-bit against v4_noise.ll (L1344-1418) and v8_mlut.ll (L1344-1418)
    if has_noise:
        anchor_noise = "    uint _2334;\n    uint _2335;\n    uint _2336;"
        assert anchor_noise in src, "anchor_noise not found"
        noise_code = """    {
        float4 rdx_ncfg = CB4(96);
        float2 rdx_nuv = frac(mad(rdx_ncfg.w, float2(1.6f * TEXCOORD.x, 0.9f * TEXCOORD.y), rdx_ncfg.xy));
        rdx_nuv = min(rdx_nuv, asfloat(0x3F7FFFFFu));
        float rdx_ns = heap_tex2d(min(_9.Load(((_499 + 608u) >> 5u) << 2u), 999999u)).Sample(_13, rdx_nuv).w;
        float rdx_nd = rdx_mul_legacy(rdx_ns - 0.5f, _1412);
        _1402 = max(0.5f * _1402, mad(rdx_ncfg.z, rdx_nd, _1402));
        _1397 = max(0.5f * _1397, mad(rdx_ncfg.z, rdx_nd, _1397));
        _1407 = max(0.5f * _1407, mad(rdx_ncfg.z, rdx_nd, _1407));
    }
""" + anchor_noise
        src = src.replace(anchor_noise, noise_code, 1)

    # 4d. Honor host LARP_NO_SCREEN_GRADIENT=1 ("Dark Edges" postfx_grad_*) via bit 0 of rdx_ui_flags
    anchor_grad = "    float _1170 = ((_1166 == 0.0f) || (_1142 == 0.0f)) ? 0.0f : _77;"
    assert anchor_grad in src, "anchor_grad not found"
    src = src.replace(
        anchor_grad,
        anchor_grad + "\n    uint rdx_strip_mask = uint(rdx_ui_flags + 0.5f);\n    if ((rdx_strip_mask & 1u) != 0u) { _1156 = _761; _1161 = _762; _1170 = _763; }",
        1,
    )

    # 5. Control pre-tonemap vignette (CB4(608)) with rdx_vignette_strength (and host LARP_NO_VIGNETTE=1 bit 2)
    anchor_vig1 = "        float _2324 = asfloat(_1336);"
    assert anchor_vig1 in src, "anchor_vig1 not found"
    src = src.replace(
        anchor_vig1,
        "        float _2324 = asfloat(_1336);\n        if ((rdx_strip_mask & 4u) != 0u) { _2324 = 0.0f; }\n        else if (rdx_flags > 0.5f) { _2324 *= saturate(rdx_vignette_strength); }",
        1,
    )

    # 5a. Bilateral-grid-safe Screen Gradient ("Dark Edges", 0x290..0x2d0) slider via rdx_ui_nits (unused in PS_Composite).
    # Keeps _1412 matched to CS_ComputeLuminanceBilateralGrid (avoiding sky/tree block halos) while undoing the
    # per-channel screen gradient on _2335 (R), _2334 (G), _2336 (B) before local exposure, bloom, and tonemapping.
    anchor_grad_undo = "        _2336 = asuint(mad(mad(_2181.z, _1407, _147), _2324, _1407));\n    }"
    assert anchor_grad_undo in src, "anchor_grad_undo not found"
    src = src.replace(
        anchor_grad_undo,
        anchor_grad_undo + """
    if (((rdx_strip_mask & 1u) == 0u) && (rdx_flags > 0.5f) && (rdx_ui_nits < 0.999f))
    {
        float rdx_gs = saturate(rdx_ui_nits);
        float3 rdx_g = clamp(float3(_970 * _1144, _971 * _1143, _964 * _1142), 0.05f, 4.0f);
        float3 rdx_undo = lerp(1.0f / rdx_g, float3(1.0f, 1.0f, 1.0f), rdx_gs);
        _2335 = asuint(asfloat(_2335) * rdx_undo.r);
        _2334 = asuint(asfloat(_2334) * rdx_undo.g);
        _2336 = asuint(asfloat(_2336) * rdx_undo.b);
    }""",
        1,
    )

    # 5b. For MaskedLUTs variants (v8..v11): restore all 6 regional/cutscene/interior masked 3D LUTs
    if has_mlut:
        ml_uv = "rdx_dm_uv" if has_dm else "float2(TEXCOORD.x, TEXCOORD.y)"
        anchor_mlut = """        uint _3207 = _10.Load(min(_3100, 2097151u) << 2u);
        if (int(heap_bab(_3101).Load(_3207)) < int(1u))
        {
            _3358 = asuint(_3132);
            _3359 = asuint(_3134);
            _3360 = asuint(_3136);
        }
        else
        {
            float4 _3189 = heap_tex3d(min(_9.Load(((_499 + 768u) >> 5u) << 2u), 999999u)).SampleLevel(_13, float3(mad(0.96969699859619140625f, _3132, 0.01515151560306549072265625f), mad(0.96969699859619140625f, _3134, 0.01515151560306549072265625f), mad(0.96969699859619140625f, _3136, 0.01515151560306549072265625f)), 0.0f);
            float _3223 = asfloat(heap_bab(_3101).Load(20u + _3207));
            float _3231 = asfloat(heap_bab(_3101).Load(24u + _3207));
            float _3263 = asfloat(heap_bab(_3101).Load(40u + _3207));
            float _3271 = asfloat(heap_bab(_3101).Load(44u + _3207));
            precise float _204 = _748 - asfloat(heap_bab(_3101).Load(16u + _3207));
            precise float _205 = _748 - _3231;
            precise float _206 = _204 * _3223;
            precise float _207 = (-0.0f) - asfloat(heap_bab(_3101).Load(28u + _3207));
            precise float _208 = _207 * _205;
            precise float _209 = (((_207 == 0.0f) || (_205 == 0.0f)) ? 0.0f : _208) + 1.0f;
            precise float _210 = asfloat((_3231 > _748) ? asuint(saturate(((_204 == 0.0f) || (_3223 == 0.0f)) ? 0.0f : _206)) : asuint(saturate(_209))) + asfloat(heap_bab(_3101).Load(32u + _3207));
            float _3304 = saturate(_210);
            precise float _211 = _748 - asfloat(heap_bab(_3101).Load(36u + _3207));
            precise float _212 = _211 * _3263;
            precise float _213 = _3189.y - _3134;
            precise float _214 = _3189.x - _3132;
            precise float _215 = _3189.z - _3136;
            float _3311 = mad(_213, _3304, _3134);
            float _3312 = mad(_214, _3304, _3132);
            float _3313 = mad(_215, _3304, _3136);
            float4 _3316 = heap_tex2d(min(_9.Load(((_499 + 1120u) >> 5u) << 2u), 999999u)).Sample(_13, """ + ml_uv + """);
            float _3318 = _3316.y;
            precise float _216 = _748 - _3271;
            precise float _217 = (-0.0f) - asfloat(heap_bab(_3101).Load(48u + _3207));
            precise float _218 = _217 * _216;
            precise float _219 = (((_217 == 0.0f) || (_216 == 0.0f)) ? 0.0f : _218) + 1.0f;
            float4 _3331 = heap_tex3d(min(_9.Load(((_499 + 192u) >> 5u) << 2u), 999999u)).SampleLevel(_13, float3(mad(0.96969699859619140625f, _3312, 0.01515151560306549072265625f), mad(0.96969699859619140625f, _3311, 0.01515151560306549072265625f), mad(0.96969699859619140625f, _3313, 0.01515151560306549072265625f)), 0.0f);
            precise float _220 = asfloat((_3271 > _748) ? asuint(saturate(((_211 == 0.0f) || (_3263 == 0.0f)) ? 0.0f : _212)) : asuint(saturate(_219))) + asfloat(heap_bab(_3101).Load(52u + _3207));
            float _3337 = saturate(_220);
            precise float _221 = 0.715200006961822509765625f * _3318;
            precise float _222 = _3331.y - _3311;
            precise float _223 = _3331.x - _3312;
            precise float _224 = _3331.z - _3313;
            float _3341 = mad(0.072200000286102294921875f, _3316.z, mad(0.2125999927520751953125f, _3316.x, (_3318 == 0.0f) ? 0.0f : _221));
            precise float _225 = _222 * _3337;
            bool _3343 = _3337 == 0.0f;
            precise float _226 = _223 * _3337;
            precise float _227 = _224 * _3337;
            _3358 = asuint(mad(((_223 == 0.0f) || _3343) ? 0.0f : _226, _3341, _3312));
            _3359 = asuint(mad(((_222 == 0.0f) || _3343) ? 0.0f : _225, _3341, _3311));
            _3360 = asuint(mad(((_224 == 0.0f) || _3343) ? 0.0f : _227, _3341, _3313));
        }"""
        assert anchor_mlut in src, "anchor_mlut not found"
        replacement_mlut = """        uint _3207 = rdx_b96_hi ? (_3100 << 4u) : _10.Load(min(_3100, 2097151u) << 2u);
        ByteAddressBuffer rdx_ml_cb = heap_bab(_3101);
        if (int(rdx_ml_cb.Load(min(_3207, 2147483584u))) < int(1u))
        {
            _3358 = asuint(_3132);
            _3359 = asuint(_3134);
            _3360 = asuint(_3136);
        }
        else
        {
            float3 ml_c = float3(_3132, _3134, _3136);
            float ml_gain = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 4u)));
            float3 ml_luma_rgb = heap_tex2d(min(_9.Load(((_499 + 224u) >> 5u) << 2u), 999999u)).Sample(_13, """ + ml_uv + """).xyz;
            float ml_luma = mad(0.072200000286102294921875f, ml_luma_rgb.z, mad(0.2125999927520751953125f, ml_luma_rgb.x, 0.715200006961822509765625f * ml_luma_rgb.y));
            float4 ml_m03 = saturate(ml_gain * heap_tex2d(min(_9.Load(((_499 + 352u) >> 5u) << 2u), 999999u)).Sample(_12, """ + ml_uv + """));
            float2 ml_m45 = saturate(ml_gain * heap_tex2d(min(_9.Load(((_499 + 416u) >> 5u) << 2u), 999999u)).Sample(_12, """ + ml_uv + """).xy);
            const uint ml_lut_offs[6] = { 640u, 512u, 1088u, 384u, 864u, 480u };
            const float ml_masks[6] = { ml_m03.x, ml_m03.y, ml_m03.z, ml_m03.w, ml_m45.x, ml_m45.y };
            [unroll]
            for (uint ml_i = 0u; ml_i < 6u; ++ml_i)
            {
                float ml_w = rdx_mul_legacy(ml_luma, ml_masks[ml_i]);
                if (ml_w != 0.0f)
                {
                    float3 ml_s = heap_tex3d(min(_9.Load(((_499 + ml_lut_offs[ml_i]) >> 5u) << 2u), 999999u)).SampleLevel(_13, mad(0.96969699859619140625f, ml_c, 0.01515151560306549072265625f), 0.0f).xyz;
                    uint ml_cb_o = 56u + ml_i * 20u;
                    float z0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, ml_cb_o + 0u)));
                    float s0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, ml_cb_o + 4u)));
                    float z1 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, ml_cb_o + 8u)));
                    float s1 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, ml_cb_o + 12u)));
                    float b0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, ml_cb_o + 16u)));
                    float dw = saturate(((z1 > _748) ? saturate(rdx_mul_legacy(_748 - z0, s0)) : saturate(rdx_mul_legacy(-s1, _748 - z1) + 1.0f)) + b0);
                    float3 ml_d = ml_s - ml_c;
                    ml_c = mad(float3(rdx_mul_legacy(ml_d.x, ml_w), rdx_mul_legacy(ml_d.y, ml_w), rdx_mul_legacy(ml_d.z, ml_w)), dw, ml_c);
                }
            }
            float ml_rem = saturate(1.0f - (ml_m03.x + ml_m03.y + ml_m03.z + ml_m03.w + ml_m45.x + ml_m45.y));
            float3 ml_base768 = heap_tex3d(min(_9.Load(((_499 + 768u) >> 5u) << 2u), 999999u)).SampleLevel(_13, mad(0.96969699859619140625f, ml_c, 0.01515151560306549072265625f), 0.0f).xyz;
            float z768_0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 16u)));
            float s768_0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 20u)));
            float z768_1 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 24u)));
            float s768_1 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 28u)));
            float b768   = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 32u)));
            float dw768  = saturate(((z768_1 > _748) ? saturate(rdx_mul_legacy(_748 - z768_0, s768_0)) : saturate(rdx_mul_legacy(-s768_1, _748 - z768_1) + 1.0f)) + b768);
            ml_c = mad(ml_base768 - ml_c, dw768, ml_c);

            float4 _3316 = heap_tex2d(min(_9.Load(((_499 + 1120u) >> 5u) << 2u), 999999u)).Sample(_13, """ + ml_uv + """);
            float ml_1120_luma = mad(0.072200000286102294921875f, _3316.z, mad(0.2125999927520751953125f, _3316.x, rdx_mul_legacy(0.715200006961822509765625f, _3316.y)));
            float3 ml_base192 = heap_tex3d(min(_9.Load(((_499 + 192u) >> 5u) << 2u), 999999u)).SampleLevel(_13, mad(0.96969699859619140625f, ml_c, 0.01515151560306549072265625f), 0.0f).xyz;
            float z192_0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 36u)));
            float s192_0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 40u)));
            float z192_1 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 44u)));
            float s192_1 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 48u)));
            float b192   = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 52u)));
            float dw192  = saturate(((z192_1 > _748) ? saturate(rdx_mul_legacy(_748 - z192_0, s192_0)) : saturate(rdx_mul_legacy(-s192_1, _748 - z192_1) + 1.0f)) + b192);
            float ml_192_w = rdx_mul_legacy(ml_1120_luma, ml_rem);
            float3 ml_192_d = ml_base192 - ml_c;
            ml_c = mad(float3(rdx_mul_legacy(ml_192_d.x, dw192), rdx_mul_legacy(ml_192_d.y, dw192), rdx_mul_legacy(ml_192_d.z, dw192)), ml_192_w, ml_c);

            _3358 = asuint(ml_c.x);
            _3359 = asuint(ml_c.y);
            _3360 = asuint(ml_c.z);
        }"""
        src = src.replace(anchor_mlut, replacement_mlut, 1)
    else:
        b96_replacements = [
            ("        uint _3207 = _10.Load(min(_3100, 2097151u) << 2u);",
             "        uint _3207 = rdx_b96_hi ? (_3100 << 4u) : _10.Load(min(_3100, 2097151u) << 2u);"),
            ("        if (int(heap_bab(_3101).Load(_3207)) < int(1u))",
             "        if (int(heap_bab(_3101).Load(min(_3207, 2147483584u))) < int(1u))"),
            ("heap_bab(_3101).Load(16u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 16u))"),
            ("heap_bab(_3101).Load(20u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 20u))"),
            ("heap_bab(_3101).Load(24u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 24u))"),
            ("heap_bab(_3101).Load(28u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 28u))"),
            ("heap_bab(_3101).Load(32u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 32u))"),
            ("heap_bab(_3101).Load(36u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 36u))"),
            ("heap_bab(_3101).Load(40u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 40u))"),
            ("heap_bab(_3101).Load(44u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 44u))"),
            ("heap_bab(_3101).Load(48u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 48u))"),
            ("heap_bab(_3101).Load(52u + _3207)", "heap_bab(_3101).Load(rdx_safe_raw_off(_3207, 52u))"),
        ]
        for old, new in b96_replacements:
            assert old in src, f"B+96 anchor not found: {old}"
            src = src.replace(old, new, 1)

    # 6. Replace the final CES/ACES LUT with PsychoV35 when selected; retain other mapper paths
    anchor2 = """        float4 _3404 = heap_tex3d(min(_9.Load(((_499 + 992u) >> 5u) << 2u), 999999u)).SampleLevel(_13, float3(mad(_3374, mad(0.071428574621677398681640625f, log2(mad(0.180000007152557373046875f, exp2(_232), 1.0000000116860974230803549289703e-07f)), 0.59508669376373291015625f), _3376), mad(_3374, mad(0.071428574621677398681640625f, log2(mad(0.180000007152557373046875f, exp2(_233), 1.0000000116860974230803549289703e-07f)), 0.59508669376373291015625f), _3376), mad(_3374, mad(0.071428574621677398681640625f, log2(mad(0.180000007152557373046875f, exp2(_234), 1.0000000116860974230803549289703e-07f)), 0.59508669376373291015625f), _3376)), 0.0f);
        _3412 = asuint(_3404.x);
        _3413 = asuint(_3404.y);
        _3414 = asuint(_3404.z);"""
    assert anchor2 in src, "anchor2 not found"

    replacement2 = """        int rdx_tm = (int)round(rdx_tone_map_type);
        float3 rdx_out;
        if (rdx_flags > 0.5f && rdx_is_hdr && rdx_tm == 7)
        {
            // Blend the signal entering LUT1 with the fully graded QuasiLog decode.
            float3 rdx_ungraded_bt709 = float3(asfloat(_3087), asfloat(_3086), asfloat(_3088));
            float3 rdx_scene_bt709 = float3(
                0.18f * exp2(_232),
                0.18f * exp2(_233),
                0.18f * exp2(_234)) - 0.00310505204834044f;
            rdx_scene_bt709 = lerp(rdx_ungraded_bt709, rdx_scene_bt709, saturate(rdx_color_grade_strength));
            float rdx_eff_peak = max(rdx_peak_nits, 100.0f);
            float rdx_eff_game = clamp(rdx_game_nits, 50.0f, rdx_eff_peak);
            float rdx_peak_ratio = max(rdx_eff_peak / rdx_eff_game, 1.0f);
            rdx_out = rdx_tonemap_psychov35(rdx_scene_bt709, rdx_peak_ratio) * rdx_eff_game;
        }
        else
        {
            uint rdx_lut_slot = min(_9.Load(((_499 + 992u) >> 5u) << 2u), 999999u);
            float4 _3404 = heap_tex3d(rdx_lut_slot).SampleLevel(_13, float3(mad(_3374, mad(0.071428574621677398681640625f, log2(mad(0.180000007152557373046875f, exp2(_232), 1.0000000116860974230803549289703e-07f)), 0.59508669376373291015625f), _3376), mad(_3374, mad(0.071428574621677398681640625f, log2(mad(0.180000007152557373046875f, exp2(_233), 1.0000000116860974230803549289703e-07f)), 0.59508669376373291015625f), _3376), mad(_3374, mad(0.071428574621677398681640625f, log2(mad(0.180000007152557373046875f, exp2(_234), 1.0000000116860974230803549289703e-07f)), 0.59508669376373291015625f), _3376)), 0.0f);
            rdx_out = _3404.xyz;
            if (rdx_flags > 0.5f && rdx_is_hdr)
            {
            const float rdx_units_per_nit = 1.0f;

            float rdx_eff_peak = max(rdx_peak_nits, 100.0f);
            float rdx_eff_game = clamp(rdx_game_nits, 50.0f, rdx_eff_peak);
            float rdx_pw_units = rdx_eff_game * rdx_units_per_nit;
            float rdx_peak_ratio = max(rdx_eff_peak / rdx_eff_game, 1.0f);
            float rdx_base_pw = 203.0f * rdx_units_per_nit;
            float3 rdx_vanilla = rdx_sanitize(rdx_out) / max(rdx_base_pw, 1e-4f);

            if (rdx_tm == 0)
            {
                // Vanilla+ mode: preserves native LUT2 curve & colors (0..45% of LUT2 peak bit-exact)
                // while smoothly adapting only the upper highlight shoulder to rdx_peak_ratio so boot
                // LUT2 peak mismatches (e.g. 1000-nit boot LUT2 on a 1300-nit display) reach exact peak
                // without manual slider fiddling or hue/chroma shifts. Idempotent when LUT2 matches peak.
                float3 rdx_v = rdx_vanilla;
                float rdx_lut_peak_v = rdx_luma(rdx_sanitize(heap_tex3d(rdx_lut_slot).SampleLevel(_13, float3(1.0f, 1.0f, 1.0f), 0.0f).xyz)) / max(rdx_base_pw, 1e-4f);
                if (rdx_lut_peak_v > 1.6f)
                {
                    float y_v0 = rdx_luma(rdx_v);
                    if (y_v0 > 1e-5f)
                    {
                        float y_v1 = y_v0;
                        if (rdx_peak_ratio > rdx_lut_peak_v + 0.05f)
                        {
                            float sh = max(rdx_lut_peak_v * 0.45f, 1.0f);
                            if (y_v0 > sh)
                            {
                                float t = saturate((y_v0 - sh) / max(rdx_lut_peak_v - sh, 1e-4f));
                                y_v1 = y_v0 + (rdx_peak_ratio - rdx_lut_peak_v) * (t * t);
                            }
                        }
                        else if (rdx_peak_ratio < rdx_lut_peak_v - 0.05f)
                        {
                            float sh = max(rdx_peak_ratio * 0.50f, 0.50f);
                            if (y_v0 > sh)
                            {
                                float d = max(rdx_peak_ratio - sh, 1e-4f);
                                float u = (y_v0 - sh) / d;
                                float w = max((rdx_lut_peak_v - sh) / d, 1.001f);
                                y_v1 = sh + d * min((u * (1.0f + u / (w * w))) / (1.0f + u), 1.0f);
                            }
                        }
                        rdx_v *= (y_v1 / y_v0);
                    }
                }
                float3 rdx_norm = rdx_apply_user_grading(rdx_v, rdx_peak_ratio);
                if (rdx_blowout > 0.001f)
                {
                    float y_v = max(rdx_luma(rdx_norm), 0.0f);
                    float tv = saturate((y_v - 0.18f) / max(rdx_peak_ratio - 0.18f, 0.1f));
                    float3 lab_v = rdx_ap1_to_oklab(rdx_norm);
                    lab_v.yz *= max(0.0f, 1.0f - saturate(rdx_blowout * tv * tv));
                    rdx_norm = rdx_oklab_to_ap1(lab_v);
                }
                rdx_out = rdx_clamp_ap1_gamut(rdx_norm, rdx_peak_ratio) * rdx_pw_units;
            }
            else
            {
                // v1.1 Full-Range LUT2-Anchored RenoDX HDR Upgrade:
                // Shadows & midtones (<= LUT2 diffuse white) stay 100% faithful to the title's
                // LUT1+LUT2 grading (preserving Focus Mode, Pause Menu, and timecycle intent),
                // while compressed highlights above diffuse white smoothly un-compress using
                // pre-LUT2 linear scene energy so daylight skies/clouds/bloom/speculars scale
                // cleanly up to full rdx_peak_nits instead of stalling in LUT2's ~510-nit rolloff.
                float3 rdx_ungraded = rdx_sanitize(float3(asfloat(_3087), asfloat(_3086), asfloat(_3088)));
                float3 rdx_pre_lut2 = rdx_sanitize(float3(0.18f * exp2(_232), 0.18f * exp2(_233), 0.18f * exp2(_234)) - 0.00310505204834044f);

                float rdx_y_ug = rdx_luma(rdx_ungraded);
                float rdx_y_gr = rdx_luma(rdx_pre_lut2);
                float rdx_y_van = rdx_luma(rdx_vanilla);

                // Beyond LUT1's 14-stop ceiling (~16..48), smoothly restore ungraded specular peak energy
                float rdx_y_lin = rdx_y_gr;
                if (rdx_y_ug > 16.0f && rdx_y_ug > rdx_y_gr)
                {
                    rdx_y_lin = lerp(rdx_y_gr, rdx_y_ug, smoothstep(16.0f, 48.0f, rdx_y_ug));
                }

                // Probe LUT2's actual diffuse-white gain (at scene 1.0) and ceiling peak on this frame
                float rdx_uv_w1 = mad(_3374, 0.59508669376373291015625f, _3376);
                float rdx_lut_w1 = rdx_luma(rdx_sanitize(heap_tex3d(rdx_lut_slot).SampleLevel(_13, float3(rdx_uv_w1, rdx_uv_w1, rdx_uv_w1), 0.0f).xyz)) / max(rdx_base_pw, 1e-4f);
                float rdx_lut_peak = rdx_luma(rdx_sanitize(heap_tex3d(rdx_lut_slot).SampleLevel(_13, float3(1.0f, 1.0f, 1.0f), 0.0f).xyz)) / max(rdx_base_pw, 1e-4f);
                float rdx_w1_scale = clamp(rdx_lut_w1, 0.1f, 1.5f);

                // Exposure-match pre-LUT2 linear luminance & ungraded reference to LUT2's diffuse-white gain
                float rdx_y_lin_matched = rdx_y_lin * rdx_w1_scale;

                // Begin highlight uncompression smoothly just above LUT2's diffuse white (~140-210 nits)
                // reaching full pre-LUT2 linear restoration by 65% of LUT2's ceiling (~500 nits on 800-nit screen).
                // Dimmed Pause Menu & Focus Mode LUTs (lut_peak <= 1.6 or y <= sh_lo) stay 100% untouched.
                float rdx_sh_lo = max(rdx_w1_scale * 1.05f, 0.65f);
                float rdx_sh_hi = max(rdx_lut_peak * 0.65f, rdx_sh_lo + 0.65f);
                float rdx_max_uncomp = clamp(max(rdx_peak_ratio / max(rdx_lut_peak, 1.0f) * 2.0f, 6.0f), 6.0f, 24.0f);
                float3 rdx_graded_hdr = rdx_vanilla;
                if (rdx_lut_peak > 1.6f && rdx_y_van > rdx_sh_lo && rdx_y_lin_matched > rdx_y_van)
                {
                    float rdx_uncomp_w = smoothstep(rdx_sh_lo, rdx_sh_hi, rdx_y_van);
                    float rdx_y_restored = lerp(rdx_y_van, rdx_y_lin_matched, rdx_uncomp_w);
                    float rdx_ratio = min(rdx_y_restored / rdx_y_van, rdx_max_uncomp);
                    float rdx_y_capped = rdx_y_van * rdx_ratio;
                    rdx_graded_hdr = rdx_vanilla * rdx_ratio;

                    // Restore wide-gamut AP1 highlight chroma lost to LUT2's ACES highlight desaturation
                    // using capped luminance + constant-luminance AP1 gamut safety (zero luma blowup/hue twist)
                    if (rdx_y_gr > 1e-5f)
                    {
                        float3 rdx_pre_scaled = rdx_pre_lut2 * (rdx_y_capped / rdx_y_gr);
                        float3 lab_g = rdx_ap1_to_oklab(rdx_graded_hdr);
                        float3 lab_p = rdx_ap1_to_oklab(rdx_pre_scaled);
                        float cp = length(lab_p.yz);
                        float cg = length(lab_g.yz);
                        if (cp > cg && cg > 1e-5f)
                        {
                            float c_blend = lerp(cg, cp, rdx_uncomp_w * 0.50f);
                            lab_g.yz = (lab_g.yz / cg) * c_blend;
                            float3 out_g = rdx_oklab_to_ap1(lab_g);
                            float min_g = min(out_g.r, min(out_g.g, out_g.b));
                            if (min_g < 0.0f)
                            {
                                float yg = max(rdx_luma(out_g), 0.0f);
                                float tg = (yg > min_g + 1e-6f) ? saturate(yg / (yg - min_g)) : 0.0f;
                                out_g = lerp(float3(yg, yg, yg), out_g, tg);
                            }
                            rdx_graded_hdr = max(out_g, 0.0f);
                        }
                    }
                }

                // Anchor ColorGradeStrength to LUT2's diffuse-white scale so lowering it never shifts exposure
                float3 rdx_ungraded_matched = rdx_ungraded * rdx_w1_scale;
                float3 rdx_scene = lerp(rdx_ungraded_matched, rdx_graded_hdr, saturate(rdx_color_grade_strength));

                // Apply RenoDX grading before tone mapping
                rdx_scene = rdx_apply_user_grading(rdx_scene, rdx_peak_ratio);

                float3 rdx_mapped;
                if (rdx_tm == 1)
                    rdx_mapped = rdx_tonemap_renodrt(rdx_scene, rdx_peak_ratio, rdx_blowout, rdx_hue_correction);
                else if (rdx_tm == 2)
                    rdx_mapped = rdx_tonemap_aces(rdx_scene, rdx_peak_ratio, rdx_blowout, rdx_hue_correction);
                else if (rdx_tm == 3)
                    rdx_mapped = rdx_tonemap_dice(rdx_scene, rdx_peak_ratio, rdx_blowout, rdx_hue_correction);
                else if (rdx_tm == 4)
                    rdx_mapped = rdx_tonemap_reinhard(rdx_scene, rdx_peak_ratio, rdx_blowout, rdx_hue_correction);
                else if (rdx_tm == 5)
                    rdx_mapped = rdx_tonemap_neutwo(rdx_scene, rdx_peak_ratio, rdx_blowout, rdx_hue_correction);
                else if (rdx_tm == 6)
                    rdx_mapped = rdx_tonemap_exprolloff(rdx_scene, rdx_peak_ratio, rdx_blowout, rdx_hue_correction);
                else
                    rdx_mapped = rdx_tonemap_exprolloff(rdx_scene, rdx_peak_ratio, rdx_blowout, rdx_hue_correction);

                rdx_out = rdx_mapped * rdx_pw_units;
            }
            }
        }
        _3412 = asuint(rdx_out.x);
        _3413 = asuint(rdx_out.y);
        _3414 = asuint(rdx_out.z);"""
    src = src.replace(anchor2, replacement2, 1)

    # 7. Short-circuit post-tonemap Reinhard HDR vignette when vignette_strength <= 0.001 or host LARP_NO_VIGNETTE=1
    anchor_vig2_if = "    if (asuint(_3449) == 0u)"
    assert anchor_vig2_if in src, "anchor_vig2_if not found"
    src = src.replace(
        anchor_vig2_if,
        "    if ((asuint(_3449) == 0u) || ((rdx_strip_mask & 4u) != 0u) || (rdx_flags > 0.5f && rdx_vignette_strength <= 0.001f))",
        1,
    )

    anchor3 = "        float _3567 = ((_3449 == 0.0f) || (_3561 == 0.0f)) ? 0.0f : _246;"
    assert anchor3 in src, "anchor3 not found"
    replacement3 = "        float _3567 = ((_3449 == 0.0f) || (_3561 == 0.0f)) ? 0.0f : _246;\n        if (rdx_flags > 0.5f) { _3567 *= saturate(rdx_vignette_strength); }"
    src = src.replace(anchor3, replacement3, 1)

    # 8. Honor host LARP_NO_SCREEN_OVERLAY=1 (CB4(1152) whole-screen overlay) via bit 1 of rdx_ui_flags
    anchor_overlay = "    if (asuint(_3856) == 0u)"
    assert anchor_overlay in src, "anchor_overlay not found"
    src = src.replace(
        anchor_overlay,
        "    if ((asuint(_3856) == 0u) || ((rdx_strip_mask & 2u) != 0u))",
        1,
    )

    return src


# Clean, bit-accurate HLSL implementation of the final display output shader (6c948c6e56430fb7)
# v1.1.0 upgrades:
# - Bypass downstream Reinhard highlight shoulder for ALL active RenoDX modes (including Vanilla+)
# - Neutralize cb1 black_pt (0.04 nits) & integer-truncated contrast_s when synced with 886e627b (rdx_ui_flags > 0.5),
#   guaranteeing true 0.0000 OLED blacks and exact peak nits immune to in-game hdrIntensity / hdrBlackLevels.
PQ_6C94_HLSL = r"""
cbuffer UserData : register(b0, space0) { uint4 ud[3]; };
ByteAddressBuffer _t252 : register(t252, space1);
ByteAddressBuffer _t253 : register(t253, space1);
SamplerState _s0 : register(s0, space0);

cbuffer RenoDXConfig : register(b13, space50)
{
    float rdx_tone_map_type;
    float rdx_peak_nits;
    float rdx_game_nits;
    uint  rdx_heap_view_slot;
    float rdx_exposure;
    float rdx_highlights;
    float rdx_shadows;
    float rdx_contrast;
    float rdx_saturation;
    float rdx_highlight_saturation;
    float rdx_blowout;
    float rdx_flare;
    float rdx_hue_correction;
    float rdx_color_grade_strength;
    float rdx_vignette_strength;
    float rdx_flags;
    float rdx_ui_nits;
    float rdx_white_clip;
    float rdx_shoulder_start;
    float rdx_ui_flags;
    float rdx_psychov_cone_response_exponent;
    float rdx_psychov_adaptive_anchor;
    float rdx_psychov_background_anchor;
    float rdx_psychov_gamut_compression;
    float rdx_psychov_target_gamut;
    float rdx_psychov_compression;
    float rdx_psychov_human_gamut_conditioning;
    float rdx_psychov_gamut_fill;
    float rdx_psychov_fit_mode;
    float rdx_psychov_fit_power;
};

struct PSInput
{
    float4 pos : SV_Position;
    float4 col : COLOR0;
    float2 uv  : TEXCOORD0;
};

float safe_pow(float x, float e)
{
    return (x > 0.0f) ? pow(x, e) : 0.0f;
}

uint safe_raw_off(uint base_off, uint field_off)
{
    uint sum = base_off + field_off;
    return min((sum < base_off) ? field_off : sum, 2147483584u);
}

float sdr_srgb_encode(float x, float gamma, float off)
{
    float a = off + 1.0f;
    float thr = safe_pow((off * gamma) / max(a * (gamma - 1.0f), 1e-6f), gamma);
    if (x < thr)
    {
        float k1 = safe_pow((gamma - 1.0f) / max(off, 1e-6f), gamma - 1.0f);
        float k2 = safe_pow(a / max(gamma, 1e-6f), gamma);
        return x * k1 * k2;
    }
    return a * safe_pow(x, 1.0f / max(gamma, 1e-6f)) - off;
}

float4 main(PSInput input) : SV_Target0
{
    uint tblA = ud[2].x;
    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;

    // 1. Sample linear AP1 input buffer (Game + UI) at table A + 64
    uint src_slot = min(_t252.Load(min(((tblA + 64u) >> 5u) << 2u, 2147483584u)), 999999u);
    Texture2D<float4> src_tex = ResourceDescriptorHeap[src_slot];
    float4 src = src_tex.SampleLevel(_s0, input.uv, 0.0f);

    // 2. Load calibration CB at table A + 96
    uint cb1_w = _t252.Load(min(((tblA + 96u) >> 5u) << 2u, 2147483584u));
    bool cb1_hi = (cb1_w >> 31u) != 0u;
    uint cb1_slot = cb1_hi ? rdx_hv_slot : min(cb1_w, 999999u);
    uint cb1_base = cb1_hi ? (cb1_w << 4u) : 0u;
    ByteAddressBuffer cb1 = ResourceDescriptorHeap[cb1_slot];

    float black_pt   = asfloat(cb1.Load4(min(cb1_base + 112u, 2147483584u))).z;
    float gain       = asfloat(cb1.Load4(min(cb1_base + 128u, 2147483584u))).w;
    float contrast_s = asfloat(cb1.Load4(min(cb1_base + 144u, 2147483584u))).y;
    float4 row80     = asfloat(cb1.Load4(min(cb1_base +  80u, 2147483584u)));
    float max_nits_m = row80.y;
    float knee_frac  = row80.w;
    float slope_s    = asfloat(cb1.Load4(min(cb1_base +  96u, 2147483584u))).x;

    // 3. Load display output CB at table A + 0 (raw view with t253 shift when bit 31 == 0)
    uint cb0_w = _t252.Load(min((tblA >> 5u) << 2u, 2147483584u));
    bool cb0_hi = (cb0_w >> 31u) != 0u;
    uint cb0_slot = cb0_hi ? rdx_hv_slot : min(cb0_w, 999999u);
    uint cb0_shift = _t253.Load(min(min(cb0_w, 2097151u) << 2u, 2147483584u));
    uint cb0_base = cb0_hi ? (cb0_w << 4u) : cb0_shift;
    ByteAddressBuffer cb0 = ResourceDescriptorHeap[cb0_slot];

    uint xfer_mode = cb0.Load(safe_raw_off(cb0_base, 88u));
    uint do_d65    = cb0.Load(safe_raw_off(cb0_base, 92u));

    // Linear calibration transform:
    // Sanitize NaN and values outside the representable FP16 range.
    float3 src_rgb = float3(
        isnan(src.r) ? 0.0f : clamp(src.r, -65504.0f, 65504.0f),
        isnan(src.g) ? 0.0f : clamp(src.g, -65504.0f, 65504.0f),
        isnan(src.b) ? 0.0f : clamp(src.b, -65504.0f, 65504.0f)
    );
    bool preserve_signed_ap1 = (xfer_mode >= 2u) && (rdx_flags > 0.5f) &&
                               ((int)round(rdx_tone_map_type) == 7);
    // When both 6c948c6e and 886e627b are hooked in HDR mode (rdx_ui_flags > 0.5),
    // bypass cb1 black_pt (0.04 nits) & integer-truncated contrast_s while preserving gain (fades).
    float3 c;
    if ((xfer_mode >= 2u) && (rdx_flags > 0.5f) && (rdx_ui_flags > 0.5f))
    {
        c = gain * src_rgb;
    }
    else
    {
        c = mad(contrast_s, mad(gain, src_rgb, -black_pt), black_pt);
    }
    if (!preserve_signed_ap1) c = max(c, 0.0f);

    // 4. Bypass downstream Reinhard highlight shoulder in HDR modes whenever RenoDX is active
    //    (including Vanilla+ tm==0, eliminating the 600-nit double shoulder).
    bool bypass_shoulder = (xfer_mode >= 2u) && (rdx_flags > 0.5f);
    if (!bypass_shoulder)
    {
        float knee = max_nits_m * knee_frac;
        float headroom = max(9.999999975e-07f, max_nits_m - knee);
        float y = 0.2722287178f * c.r + 0.6740816832f * c.g + 0.05368952081f * c.b;
        float over = max(0.0f, y - knee);
        float y_out = min(y, knee) + over / mad(over / headroom, slope_s, 1.0f);
        c *= (y_out / max(9.999999975e-07f, y));
    }

    // 5. AP1 (ACEScg, D60) -> CIE XYZ (D60)
    float3 xyz = float3(
        0.6624541283f  * c.r + 0.1340042055f  * c.g + 0.1561876833f  * c.b,
        0.2722287178f  * c.r + 0.6740816832f  * c.g + 0.05368952081f * c.b,
        -0.00557465991f * c.r + 0.004060729872f * c.g + 1.010339022f   * c.b
    );

    // Optional Bradford chromatic adaptation D60 -> D65
    if (do_d65 != 0u)
    {
        xyz = float3(
             0.9872239828f   * xyz.x - 0.006113269832f * xyz.y + 0.01595330052f  * xyz.z,
            -0.007598360069f * xyz.x + 1.001860023f    * xyz.y + 0.005330020096f * xyz.z,
             0.003072570078f * xyz.x - 0.005095949862f * xyz.y + 1.081680059f    * xyz.z
        );
    }

    // 6. Output primaries matrix (cb0[0..32], e.g. XYZ D65 -> BT.2020)
    float m00 = asfloat(cb0.Load(safe_raw_off(cb0_base,  0u)));
    float m01 = asfloat(cb0.Load(safe_raw_off(cb0_base,  4u)));
    float m02 = asfloat(cb0.Load(safe_raw_off(cb0_base,  8u)));
    float m10 = asfloat(cb0.Load(safe_raw_off(cb0_base, 12u)));
    float m11 = asfloat(cb0.Load(safe_raw_off(cb0_base, 16u)));
    float m12 = asfloat(cb0.Load(safe_raw_off(cb0_base, 20u)));
    float m20 = asfloat(cb0.Load(safe_raw_off(cb0_base, 24u)));
    float m21 = asfloat(cb0.Load(safe_raw_off(cb0_base, 28u)));
    float m22 = asfloat(cb0.Load(safe_raw_off(cb0_base, 32u)));

    float3 out_rgb = float3(
        m00 * xyz.x + m01 * xyz.y + m02 * xyz.z,
        m10 * xyz.x + m11 * xyz.y + m12 * xyz.z,
        m20 * xyz.x + m21 * xyz.y + m22 * xyz.z
    );

    // 7. Transfer function encoding
    float3 enc = out_rgb;
    if (xfer_mode == 3u)
    {
        // HDR10 ST.2084 PQ (BT.2020, 10000 nits)
        float3 n = max(out_rgb, 0.0f) * 9.999999747e-05f;
        float3 p = float3(
            safe_pow(n.r, 0.1593017578f),
            safe_pow(n.g, 0.1593017578f),
            safe_pow(n.b, 0.1593017578f)
        );
        float3 num = mad(18.8515625f, p, 0.8359375f);
        float3 den = mad(18.6875f, p, 1.0f);
        float3 ratio = num / den;
        enc = float3(
            safe_pow(ratio.r, 78.84375f),
            safe_pow(ratio.g, 78.84375f),
            safe_pow(ratio.b, 78.84375f)
        );
    }
    else if (xfer_mode == 2u)
    {
        // scRGB linear FP16
        float s00 = asfloat(cb0.Load(safe_raw_off(cb0_base, 36u)));
        float s01 = asfloat(cb0.Load(safe_raw_off(cb0_base, 40u)));
        float s02 = asfloat(cb0.Load(safe_raw_off(cb0_base, 44u)));
        float s10 = asfloat(cb0.Load(safe_raw_off(cb0_base, 48u)));
        float s11 = asfloat(cb0.Load(safe_raw_off(cb0_base, 52u)));
        float s12 = asfloat(cb0.Load(safe_raw_off(cb0_base, 56u)));
        float s20 = asfloat(cb0.Load(safe_raw_off(cb0_base, 60u)));
        float s21 = asfloat(cb0.Load(safe_raw_off(cb0_base, 64u)));
        float s22 = asfloat(cb0.Load(safe_raw_off(cb0_base, 68u)));
        float lo  = asfloat(cb0.Load(safe_raw_off(cb0_base, 72u)));
        float hi  = asfloat(cb0.Load(safe_raw_off(cb0_base, 76u)));

        float3 sc = mad(out_rgb, hi - lo, lo);
        if (!preserve_signed_ap1) sc = max(sc, 0.0f);
        float3 sc_xyz = float3(
            s00 * sc.r + s01 * sc.g + s02 * sc.b,
            s10 * sc.r + s11 * sc.g + s12 * sc.b,
            s20 * sc.r + s21 * sc.g + s22 * sc.b
        );
        float3 rec709 = float3(
             3.240969419f  * sc_xyz.x - 1.53738296f   * sc_xyz.y - 0.4986107647f * sc_xyz.z,
            -0.9692438841f * sc_xyz.x + 1.87596786f   * sc_xyz.y + 0.04155509919f * sc_xyz.z,
             0.0556300208f * sc_xyz.x - 0.2039768398f * sc_xyz.y + 1.056971312f  * sc_xyz.z
        );
        enc = rec709 / min(80.0f, hi);
    }
    else if (xfer_mode == 1u)
    {
        float gamma = asfloat(cb0.Load(safe_raw_off(cb0_base, 80u)));
        float off   = asfloat(cb0.Load(safe_raw_off(cb0_base, 84u)));
        float3 s = saturate(out_rgb);
        enc = float3(
            sdr_srgb_encode(s.r, gamma, off),
            sdr_srgb_encode(s.g, gamma, off),
            sdr_srgb_encode(s.b, gamma, off)
        );
    }
    else if (xfer_mode == 0u)
    {
        float gamma = asfloat(cb0.Load(safe_raw_off(cb0_base, 80u)));
        float3 s = saturate(out_rgb);
        float inv_g = 1.0f / max(gamma, 1e-6f);
        enc = float3(safe_pow(s.r, inv_g), safe_pow(s.g, inv_g), safe_pow(s.b, inv_g));
    }

    // 8. Blue-noise dither (table A + 128 CB & table A + 32 Texture2DArray)
    uint cb2_w = _t252.Load(min(((tblA + 128u) >> 5u) << 2u, 2147483584u));
    bool cb2_hi = (cb2_w >> 31u) != 0u;
    uint cb2_slot = cb2_hi ? rdx_hv_slot : min(cb2_w, 999999u);
    uint cb2_base = cb2_hi ? (cb2_w << 4u) : 0u;
    ByteAddressBuffer cb2 = ResourceDescriptorHeap[cb2_slot];
    uint4 dither_cfg = cb2.Load4(min(cb2_base + 32u, 2147483584u));
    if (dither_cfg.x != 0u)
    {
        uint frame_idx = cb2.Load4(min(cb2_base + 80u, 2147483584u)).w;
        int2 px = int2(uint2(input.pos.xy) & 63u);
        int slice = (dither_cfg.y != 0u) ? int(frame_idx & 31u) : 31;
        uint bn_slot = min(_t252.Load(min(((tblA + 32u) >> 5u) << 2u, 2147483584u)), 999999u);
        Texture2DArray<float4> bn_tex = ResourceDescriptorHeap[bn_slot];
        float n = mad(bn_tex.Load(int4(px, slice, 0)).x, 2.0f, -1.0f);
        if (dither_cfg.z != 0u)
        {
            float sgn = (n > 0.0f) ? 1.0f : ((n < 0.0f) ? -1.0f : 0.0f);
            n = (1.0f - sqrt(max(1.0f - abs(n), 0.0f))) * sgn;
        }
        enc = mad(asfloat(dither_cfg.w), n, enc);
    }

    return float4(enc, src.a);
}
"""

# Clean, bit-accurate HLSL implementation of the HDR UI compositing shader (886e627be0526323)
# Verified against 886e627be0526323_t0.ll (L88-498):
# - Decodes SDR UI (piecewise sRGB or pure 2.2 gamma) -> Rec.709 -> ACEScg AP1 (D60)
# - Supports independent UI Nits slider (rdx_ui_nits > 0.5)
# - Syncs cb1 black_pt / contrast_s neutralization with 6c948c6e via rdx_ui_flags
UI_886E_HLSL = r"""
cbuffer UserData : register(b0, space0) { uint4 ud[3]; };
ByteAddressBuffer _t252 : register(t252, space1);
SamplerState _s0 : register(s0, space0);

cbuffer RenoDXConfig : register(b13, space50)
{
    float rdx_tone_map_type;
    float rdx_peak_nits;
    float rdx_game_nits;
    uint  rdx_heap_view_slot;
    float rdx_exposure;
    float rdx_highlights;
    float rdx_shadows;
    float rdx_contrast;
    float rdx_saturation;
    float rdx_highlight_saturation;
    float rdx_blowout;
    float rdx_flare;
    float rdx_hue_correction;
    float rdx_color_grade_strength;
    float rdx_vignette_strength;
    float rdx_flags;
    float rdx_ui_nits;
    float rdx_white_clip;
    float rdx_shoulder_start;
    float rdx_ui_flags;
    float rdx_psychov_cone_response_exponent;
    float rdx_psychov_adaptive_anchor;
    float rdx_psychov_background_anchor;
    float rdx_psychov_gamut_compression;
    float rdx_psychov_target_gamut;
    float rdx_psychov_compression;
    float rdx_psychov_human_gamut_conditioning;
    float rdx_psychov_gamut_fill;
    float rdx_psychov_fit_mode;
    float rdx_psychov_fit_power;
};

struct PSInput
{
    float4 pos : SV_Position;
    float4 col : COLOR0;
    float2 uv  : TEXCOORD0;
};

float safe_pow(float x, float e)
{
    return (x > 0.0f) ? pow(x, e) : 0.0f;
}

float srgb_to_linear(float x)
{
    if (x > 0.04045f)
    {
        return safe_pow((x + 0.055f) * 0.9478673339f, 2.4f);
    }
    return max(x, 0.0f) * 0.07739938051f;
}

float4 main(PSInput input) : SV_Target0
{
    uint tblA = ud[2].x;
    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;

    // 1. Sample UI texture at table A + 32
    uint src_slot = min(_t252.Load(min(((tblA + 32u) >> 5u) << 2u, 2147483584u)), 999999u);
    Texture2D<float4> src_tex = ResourceDescriptorHeap[src_slot];
    float4 src = src_tex.SampleLevel(_s0, input.uv, 0.0f);

    // 2. Load UI / dither CB at table A + 96
    uint cb2_w = _t252.Load(min(((tblA + 96u) >> 5u) << 2u, 2147483584u));
    bool cb2_hi = (cb2_w >> 31u) != 0u;
    uint cb2_slot = cb2_hi ? rdx_hv_slot : min(cb2_w, 999999u);
    uint cb2_base = cb2_hi ? (cb2_w << 4u) : 0u;
    ByteAddressBuffer cb2 = ResourceDescriptorHeap[cb2_slot];

    uint4 row48 = cb2.Load4(min(cb2_base + 48u, 2147483584u));
    float alpha_gamma = asfloat(row48.x);
    bool is_srgb = (row48.y != 0u);

    // 3. Linearize SDR UI RGB
    float3 lin;
    if (is_srgb)
    {
        lin = float3(srgb_to_linear(src.r), srgb_to_linear(src.g), srgb_to_linear(src.b));
    }
    else
    {
        lin = float3(safe_pow(src.r, 2.2f), safe_pow(src.g, 2.2f), safe_pow(src.b, 2.2f));
    }

    // 4. Rec.709 (D65) -> ACEScg AP1 (D60), verified bit-exact against 886e627be0526323_t0.ll
    float3 ap1 = float3(
        0.613094199f * lin.r + 0.339519919f * lin.g + 0.047377747f * lin.b,
        0.070195645f * lin.r + 0.916357032f * lin.g + 0.013453233f * lin.b,
        0.020615599f * lin.r + 0.109569814f * lin.g + 0.869815656f * lin.b
    );
    float y = 0.2722287178f * ap1.r + 0.6740816832f * ap1.g + 0.05368952081f * ap1.b;

    // 5. Load calibration CB at table A + 64
    uint cb1_w = _t252.Load(min(((tblA + 64u) >> 5u) << 2u, 2147483584u));
    bool cb1_hi = (cb1_w >> 31u) != 0u;
    uint cb1_slot = cb1_hi ? rdx_hv_slot : min(cb1_w, 999999u);
    uint cb1_base = cb1_hi ? (cb1_w << 4u) : 0u;
    ByteAddressBuffer cb1 = ResourceDescriptorHeap[cb1_slot];

    float pw_hi      = asfloat(cb1.Load4(min(cb1_base +  80u, 2147483584u))).x;
    float4 row96     = asfloat(cb1.Load4(min(cb1_base +  96u, 2147483584u)));
    float pw_lo      = row96.z;
    float knee_y     = row96.w;
    float black_pt   = asfloat(cb1.Load4(min(cb1_base + 112u, 2147483584u))).z;
    float gain       = asfloat(cb1.Load4(min(cb1_base + 128u, 2147483584u))).w;
    float contrast_s = asfloat(cb1.Load4(min(cb1_base + 144u, 2147483584u))).y;

    float t = (knee_y >= 0.999999f) ? 0.0f : saturate((y - knee_y) / (1.0f - knee_y));
    float ui_scale = pw_lo + (pw_hi - pw_lo) * (t * t * (3.0f - 2.0f * t));

    // Independent UI Brightness override (when RenoDX is active and user sets UI Nits > 0)
    if ((rdx_flags > 0.5f) && (rdx_ui_nits > 0.5f) && (ui_scale > 0.01f))
    {
        ui_scale = rdx_ui_nits;
    }

    float safe_gain = max(gain, 9.999999975e-07f);
    float3 out_rgb;
    if ((rdx_flags > 0.5f) && (rdx_ui_flags > 0.5f))
    {
        // Synced with 6c948c6e cb1 bypass: 6c948c6e applies gain * src, yielding exact ap1 * ui_scale nits.
        // Guard small gain (fade-to-black) against FP16 RT +Inf overflow (which would flash 10,000 nits).
        out_rgb = (gain <= 1e-5f) ? float3(0.0f, 0.0f, 0.0f) : clamp(ap1 * (ui_scale / safe_gain), 0.0f, 65000.0f);
    }
    else
    {
        // Exact vanilla pre-inversion of 6c948c6e's black_pt + contrast_s + gain
        float safe_cs = max(contrast_s, 9.999999975e-07f);
        float safe_y = max(y, 9.999999975e-07f);
        float y_inv = (mad(ui_scale, y, -black_pt) / safe_cs + black_pt) / (safe_y * safe_gain);
        out_rgb = min(ap1 * y_inv, 65000.0f);
    }

    float out_a = (alpha_gamma == 0.0f) ? 1.0f : safe_pow(src.a, alpha_gamma);

    // 6. Optional blue-noise dither (cb2+32, cb2+80.w, table A + 0 Texture2DArray)
    uint4 dither_cfg = cb2.Load4(min(cb2_base + 32u, 2147483584u));
    if (dither_cfg.x != 0u)
    {
        uint frame_idx = cb2.Load4(min(cb2_base + 80u, 2147483584u)).w;
        int2 px = int2(uint2(input.pos.xy) & 63u);
        int slice = (dither_cfg.y != 0u) ? int(frame_idx & 31u) : 31;
        uint bn_slot = min(_t252.Load(min((tblA >> 5u) << 2u, 2147483584u)), 999999u);
        Texture2DArray<float4> bn_tex = ResourceDescriptorHeap[bn_slot];
        float n = mad(bn_tex.Load(int4(px, slice, 0)).x, 2.0f, -1.0f);
        if (dither_cfg.z != 0u)
        {
            float sgn = (n > 0.0f) ? 1.0f : ((n < 0.0f) ? -1.0f : 0.0f);
            n = (1.0f - sqrt(max(1.0f - abs(n), 0.0f))) * sgn;
        }
        out_rgb = mad(asfloat(dither_cfg.w), n, out_rgb);
    }

    return float4(out_rgb, out_a);
}
"""


def transform_composite_abi(src: str, abi: str) -> str:
    """Transform a Classic PS_Composite HLSL shader to LMB ULDC (space3) or LMB Compact t252 ABI."""
    assert abi in ("uldc", "lmb_t252")
    # Global static sampler bank mapping (TITLE_SAMPLERS in LMB 0.6.3):
    #   classic _12 (s0, point)     -> s2
    #   classic _13 (s1, bilinear)  -> s3
    #   classic _14 (s2, trilinear) -> s0
    for old_s, new_s in [
        ("SamplerState _12 : register(s0, space0);", "SamplerState _12 : register(s2, space0);"),
        ("SamplerState _13 : register(s1, space0);", "SamplerState _13 : register(s3, space0);"),
        ("SamplerState _14 : register(s2, space0);", "SamplerState _14 : register(s0, space0);"),
    ]:
        assert old_s in src, f"sampler anchor missing: {old_s}"
        src = src.replace(old_s, new_s, 1)

    # Remove t253 (_10) and unpack raw buffer shifts directly from bits [30:29] of the table word
    assert "ByteAddressBuffer _10 : register(t253, space1);" in src
    src = src.replace("ByteAddressBuffer _10 : register(t253, space1);   // per slot, the raw view's shift\n", "", 1)
    src = re.sub(r"_10\.Load\(min\((\w+), 2097151u\) << 2u\)", r"((\1 >> 27u) & 12u)", src)
    assert "_10." not in src, "untransformed _10 reference remains"

    if abi == "uldc":
        # Replace UserData + t252 with space3 flat-table Root CBVs (b0=Table A, b1=Table B)
        ud_line = "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };   // ud[2].x table A (dword 8), .y table B (dword 9)"
        assert ud_line in src
        src = src.replace(
            ud_line,
            "cbuffer FlatTableA : register(b0, space3) { uint4 rdx_flatA[4096]; };\n"
            "cbuffer FlatTableB : register(b1, space3) { uint4 rdx_flatB[4096]; };\n"
            "uint rdx_loadA(uint byte_off) { uint e = byte_off >> 5u; return rdx_flatA[e >> 2u][e & 3u]; }\n"
            "uint rdx_loadB(uint byte_off) { uint e = byte_off >> 5u; return rdx_flatB[e >> 2u][e & 3u]; }",
            1,
        )
        assert "ByteAddressBuffer _9 : register(t252, space1);" in src
        src = src.replace("ByteAddressBuffer _9 : register(t252, space1);    // the tables' lists of view slots\n", "", 1)

        # Replace precomputed table offset vars and direct _9.Load calls
        for old_v in [
            "    uint4 _498 = ud[2];\n",
            "    uint _499 = _498.y;\n",
            "    uint _502 = ((_499 >> 5u) << 2u);\n",
            "    uint _515 = _498.x;\n",
            "    uint _523 = (((_499 + 128u) >> 5u) << 2u);\n",
            "    uint _527 = (((_515 + 672u) >> 5u) << 2u);\n",
            "    uint _531 = (((_515 + 192u) >> 5u) << 2u);\n",
            "        uint _1707 = (((_499 + 448u) >> 5u) << 2u);\n",
            "            uint _2875 = (((_499 + 704u) >> 5u) << 2u);\n",
            "        uint _3095 = (((_499 + 96u) >> 5u) << 2u);\n",
        ]:
            assert old_v in src, f"table var missing: {old_v!r}"
            src = src.replace(old_v, "", 1)

        for old_l, new_l in [
            ("_9.Load(_502)", "rdx_loadB(0u)"),
            ("_9.Load(_523)", "rdx_loadB(128u)"),
            ("_9.Load(_527)", "rdx_loadA(672u)"),
            ("_9.Load(_531)", "rdx_loadA(192u)"),
            ("_9.Load(_1707)", "rdx_loadB(448u)"),
            ("_9.Load(_2875)", "rdx_loadB(704u)"),
            ("_9.Load(_3095)", "rdx_loadB(96u)"),
        ]:
            src = src.replace(old_l, new_l)

        src = re.sub(r"_9\.Load\(\(\(_499 \+ ([^)]+)\) >> 5u\) << 2u\)", r"rdx_loadB(\1)", src)
        src = re.sub(r"_9\.Load\(\(\(_515 \+ ([^)]+)\) >> 5u\) << 2u\)", r"rdx_loadA(\1)", src)
        assert "_9." not in src, "untransformed _9 reference remains in uldc"
        assert "ud[" not in src, "untransformed ud[] remains in uldc"
    else:
        # LMB compact t252 (used by Plain 7c649c42 & NMB 6318f669 in LMB 0.6.3):
        # ud[0].x = tblB, ud[0].y = USER_ZERO, ud[0].z = tblA
        ud_line = "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };   // ud[2].x table A (dword 8), .y table B (dword 9)"
        assert ud_line in src
        src = src.replace(
            ud_line,
            "cbuffer UserData : register(b0, space0) { uint4 ud[1]; };   // LMB compact: ud[0].x=tblB, ud[0].z=tblA",
            1,
        )
        old_ud = (
            "    uint4 _498 = ud[2];\n"
            "    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;\n"
            "    uint _499 = _498.y;\n"
            "    uint _502 = ((_499 >> 5u) << 2u);\n"
            "    uint _515 = _498.x;"
        )
        new_ud = (
            "    uint4 _498 = ud[0];\n"
            "    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;\n"
            "    uint _499 = _498.x;\n"
            "    uint _502 = ((_499 >> 5u) << 2u);\n"
            "    uint _515 = _498.z;"
        )
        assert old_ud in src, "compact t252 ud anchor missing"
        src = src.replace(old_ud, new_ud, 1)

    # Mask packed-shift bits [30:29] off every table slot before clamping to 999999u
    src = re.sub(r"min\(([^,;]+?), 999999u\)", r"min((\1) & 0x1FFFFFFFu, 999999u)", src)
    return src


def transform_pq_abi(src: str, abi: str) -> str:
    assert abi in ("uldc", "lmb_t252")
    src = src.replace("SamplerState _s0 : register(s0, space0);", "SamplerState _s0 : register(s2, space0);", 1)
    src = src.replace("ByteAddressBuffer _t253 : register(t253, space1);\n", "", 1)
    src = src.replace(
        "uint cb0_shift = _t253.Load(min(min(cb0_w, 2097151u) << 2u, 2147483584u));",
        "uint cb0_shift = (cb0_w >> 27u) & 12u;",
        1,
    )
    if abi == "uldc":
        src = src.replace(
            "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n"
            "ByteAddressBuffer _t252 : register(t252, space1);\n",
            "cbuffer FlatTableA : register(b0, space3) { uint4 rdx_flatA[4096]; };\n",
            1,
        )
        src = src.replace("    uint tblA = ud[2].x;\n", "", 1)
        src = src.replace("_t252.Load(min(((tblA + 64u) >> 5u) << 2u, 2147483584u))", "rdx_flatA[0].z", 1)
        src = src.replace("_t252.Load(min(((tblA + 96u) >> 5u) << 2u, 2147483584u))", "rdx_flatA[0].w", 1)
        src = src.replace("_t252.Load(min((tblA >> 5u) << 2u, 2147483584u))", "rdx_flatA[0].x", 1)
        src = src.replace("_t252.Load(min(((tblA + 128u) >> 5u) << 2u, 2147483584u))", "rdx_flatA[1].x", 1)
        src = src.replace("_t252.Load(min(((tblA + 32u) >> 5u) << 2u, 2147483584u))", "rdx_flatA[0].y", 1)
        assert "_t252" not in src and "_t253" not in src and "ud[" not in src
    else:
        src = src.replace(
            "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };",
            "cbuffer UserData : register(b0, space0) { uint4 ud[1]; };",
            1,
        )
        src = src.replace("uint tblA = ud[2].x;", "uint tblA = ud[0].x;", 1)
        assert "_t253" not in src
    src = re.sub(r"min\(([^,;]+?), 999999u\)", r"min((\1) & 0x1FFFFFFFu, 999999u)", src)
    return src


def transform_ui_abi(src: str, abi: str) -> str:
    assert abi in ("uldc", "lmb_t252")
    src = src.replace("SamplerState _s0 : register(s0, space0);", "SamplerState _s0 : register(s2, space0);", 1)
    if abi == "uldc":
        src = src.replace(
            "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n"
            "ByteAddressBuffer _t252 : register(t252, space1);\n",
            "cbuffer FlatTableA : register(b0, space3) { uint4 rdx_flatA[4096]; };\n",
            1,
        )
        src = src.replace("    uint tblA = ud[2].x;\n", "", 1)
        src = src.replace("_t252.Load(min(((tblA + 32u) >> 5u) << 2u, 2147483584u))", "rdx_flatA[0].y", 1)
        src = src.replace("_t252.Load(min(((tblA + 96u) >> 5u) << 2u, 2147483584u))", "rdx_flatA[0].w", 1)
        src = src.replace("_t252.Load(min(((tblA + 64u) >> 5u) << 2u, 2147483584u))", "rdx_flatA[0].z", 1)
        src = src.replace("_t252.Load(min((tblA >> 5u) << 2u, 2147483584u))", "rdx_flatA[0].x", 1)
        assert "_t252" not in src and "ud[" not in src
    else:
        src = src.replace(
            "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };",
            "cbuffer UserData : register(b0, space0) { uint4 ud[1]; };",
            1,
        )
        src = src.replace("uint tblA = ud[2].x;", "uint tblA = ud[0].x;", 1)
    src = re.sub(r"min\(([^,;]+?), 999999u\)", r"min((\1) & 0x1FFFFFFFu, 999999u)", src)
    return src


def transform_composite_vodka(src: str, has_dm: bool, has_nmb: bool, has_mlut: bool, has_noise: bool) -> str:
    """Transform a Classic PS_Composite HLSL shader to Vodka 0.8+ Promoted space1/space2 ABI."""
    # Exact Vodka promoted space2 register layout (verified 12/12 against Vodka 0.8.1 DXILs):
    # t0..t5 are fixed; t6..tN are remaining Table B textures in ascending byte-offset order.
    tex_decls = [
        "Texture2DArray<float4> vk_a672 : register(t0, space2);",
        "Texture2D<float4>      vk_b128 : register(t1, space2);",
        "Texture1D<float4>      vk_b704 : register(t2, space2);",
        "Texture1D<float4>      vk_b448 : register(t3, space2);",
        "Buffer<float4>         vk_b0   : register(t4, space2);",
        "Buffer<float4>         vk_b32  : register(t5, space2);",
    ]
    b_entries = [
        (192,  "Texture3D<float4>", True),
        (224,  "Texture2D<float4>", has_mlut),
        (256,  "Texture2D<float4>", True),
        (320,  "Texture2D<float4>", has_nmb),
        (352,  "Texture2D<float4>", has_mlut),
        (384,  "Texture3D<float4>", has_mlut),
        (416,  "Texture2D<float4>", has_mlut),
        (480,  "Texture3D<float4>", has_mlut),
        (512,  "Texture3D<float4>", has_mlut),
        (576,  "Texture3D<float4>", True),
        (608,  "Texture2D<float4>", has_noise or has_mlut),
        (640,  "Texture3D<float4>", has_mlut),
        (768,  "Texture3D<float4>", True),
        (864,  "Texture3D<float4>", has_mlut),
        (928,  "Texture2D<float4>", True),
        (960,  "Texture2D<float4>", has_dm),
        (992,  "Texture3D<float4>", True),
        (1024, "Texture2D<float4>", True),
        (1056, "Texture2D<float4>", True),
        (1088, "Texture3D<float4>", has_mlut),
        (1120, "Texture2D<float4>", True),
        (1152, "Texture2D<float4>", True),
        (1184, "Texture3D<float4>", True),
        (1216, "Texture2D<float4>", True),
        (1248, "Texture2D<float4>", True),
    ]
    reg_idx = 6
    b_syms = {}
    for off, hlsl_ty, active in b_entries:
        if active:
            sym = f"vk_b{off}"
            b_syms[off] = sym
            tex_decls.append(f"{hlsl_ty:22s} {sym:8s}: register(t{reg_idx}, space2);")
            reg_idx += 1

    vk_header = (
        "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n"
        "cbuffer VkCB4    : register(b128, space1) { uint4 vk_cb4[4096]; };\n"
        "cbuffer VkCB4018 : register(b129, space1) { uint4 vk_cb4018[4096]; };\n"
        "cbuffer VkCB2659 : register(b130, space1) { uint4 vk_cb2659[4096]; };\n"
        "ByteAddressBuffer vk_raw_b96  : register(t128, space1);\n"
        "ByteAddressBuffer vk_raw_a192 : register(t129, space1);\n"
        "ByteAddressBuffer vk_raw_a128 : register(t130, space1);\n"
        + "\n".join(tex_decls)
    )
    if has_mlut:
        vk_header += (
            "\nfloat3 vk_sample_mlut(uint idx, SamplerState s, float3 uvw) {\n"
            "    if (idx == 0u) return vk_b640.SampleLevel(s, uvw, 0.0f).xyz;\n"
            "    if (idx == 1u) return vk_b512.SampleLevel(s, uvw, 0.0f).xyz;\n"
            "    if (idx == 2u) return vk_b1088.SampleLevel(s, uvw, 0.0f).xyz;\n"
            "    if (idx == 3u) return vk_b384.SampleLevel(s, uvw, 0.0f).xyz;\n"
            "    if (idx == 4u) return vk_b864.SampleLevel(s, uvw, 0.0f).xyz;\n"
            "    return vk_b480.SampleLevel(s, uvw, 0.0f).xyz;\n"
            "}"
        )

    ud_line = "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };   // ud[2].x table A (dword 8), .y table B (dword 9)"
    assert ud_line in src
    src = src.replace(ud_line, vk_header, 1)
    src = src.replace("ByteAddressBuffer _9 : register(t252, space1);    // the tables' lists of view slots\n", "", 1)
    src = src.replace("ByteAddressBuffer _10 : register(t253, space1);   // per slot, the raw view's shift\n", "", 1)

    # Remove dynamic ResourceDescriptorHeap helper functions & redefine CB4/CB1 macros
    src = re.sub(
        r"ByteAddressBuffer heap_bab\(uint i\).*?Texture2DArray<float4> heap_tex2darr\(uint i\)[^\n]+\n",
        "#define CB4(byte_off) asfloat(vk_cb4[uint(byte_off) >> 4u])\n"
        "#define CB1(byte_off) asfloat(vk_cb4[uint(byte_off) >> 4u][(uint(byte_off) >> 2u) & 3u])\n",
        src,
        count=1,
        flags=re.S,
    )
    src = src.replace("cb.Load(min(cb_base + 1040u, 2147483584u))", "vk_cb4[65].x")

    # Replace top-of-frag_main table setup + CB4/4018/2659 setup with Vodka shift word
    old_top = (
        "    uint4 _498 = ud[2];\n"
        "    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;\n"
        "    uint _499 = _498.y;\n"
        "    uint _502 = ((_499 >> 5u) << 2u);\n"
        "    uint _515 = _498.x;\n"
        "    uint _523 = (((_499 + 128u) >> 5u) << 2u);\n"
        "    uint _527 = (((_515 + 672u) >> 5u) << 2u);\n"
        "    uint _531 = (((_515 + 192u) >> 5u) << 2u);\n"
        "    // Table B +0x540: the constant view the program reads its constants from (console s[52:55], 0x70).\n"
        "    uint cb_word = _9.Load(((_499 + 1344u) >> 5u) << 2u);\n"
        "    bool cb_hi = (cb_word >> 31u) != 0u;\n"
        "    uint cb_base = cb_hi ? (cb_word << 4u) : 0u;\n"
        "    uint cb_slot = cb_hi ? rdx_hv_slot : min(cb_word, 999999u);\n"
        "    ByteAddressBuffer cb = heap_bab(cb_slot);\n"
        "    // The list words read at more than one place, each once here, where every use is dominated:\n"
        "    // table A +0xc0 (console 0xb00, 0x155c), A +0x2a0 (0xb5c, 0x1590), B +0x500 (0x1360, 0x1580).\n"
        "    uint _2561 = _9.Load(_531);\n"
        "    uint _2680 = min(_9.Load(_527), 999999u);\n"
        "    uint _4012 = _9.Load(((_499 + 1280u) >> 5u) << 2u);\n"
        "    bool _4014 = (_4012 >> 31u) != 0u;\n"
        "    uint _4016 = _4014 ? (_4012 << 4u) : 0u;\n"
        "    uint _4018 = _4014 ? rdx_hv_slot : min(_4012, 999999u);\n"
        "    bool rdx_is_hdr = (asuint(asfloat(heap_bab(_4018).Load4(min(_4016, 2147483584u))).w) != 0u);"
    )
    new_top = (
        "    uint vk_sh_w = ud[2u + ud[2].z].w;\n"
        "    bool rdx_is_hdr = (vk_cb4018[0].w != 0u);"
    )
    assert old_top in src, "vodka old_top anchor missing"
    src = src.replace(old_top, new_top, 1)

    # Replace remaining _4018 & _2659 CBV loads
    src = src.replace("asfloat(heap_bab(_4018).Load4(min(_4016 + 32u, 2147483584u)))", "asfloat(vk_cb4018[2])")
    src = src.replace("asfloat(heap_bab(_4018).Load4(min(_4016 + 48u, 2147483584u)).xyz)", "asfloat(vk_cb4018[3].xyz)")
    src = src.replace("asuint(asfloat(heap_bab(_4018).Load4(min(_4016, 2147483584u))).w) == 0u", "(vk_cb4018[0].w == 0u)")
    old_2659 = (
        "        uint _2653 = _9.Load(((_499 + 1312u) >> 5u) << 2u);\n"
        "        bool _2655 = (_2653 >> 31u) != 0u;\n"
        "        uint _2659 = _2655 ? rdx_hv_slot : min(_2653, 999999u);\n"
        "        uint _2663 = min(((_2655 ? (_2653 << 4u) : 0u) + 64u), 2147483584u) >> 2u;\n"
        "        float2 _2670 = asfloat(heap_bab(_2659).Load4(_2663 * 4).xy);"
    )
    assert old_2659 in src, "vodka _2659 anchor missing"
    src = src.replace(old_2659, "        float2 _2670 = asfloat(vk_cb2659[4].xy);", 1)

    # Replace raw buffer loads: A+128 (t130), A+192 (t129), B+96 (t128)
    old_a128 = (
        "    uint _1377 = _9.Load(((_515 + 128u) >> 5u) << 2u);\n"
        "    bool rdx_a128_hi = (_1377 >> 31u) != 0u;\n"
        "    uint _1378 = rdx_a128_hi ? rdx_hv_slot : min(_1377, 999999u);\n"
        "    uint rdx_a128_off = min(rdx_a128_hi ? (_1377 << 4u) : _10.Load(min(_1377, 2097151u) << 2u), 2147483584u);\n"
        "    float _1392 = asfloat(heap_bab(_1378).Load(rdx_a128_off));"
    )
    assert old_a128 in src, "vodka a128 anchor missing"
    src = src.replace(old_a128, "    float _1392 = asfloat(vk_raw_a128.Load((vk_sh_w >> 2u) & 12u));", 1)

    old_a192 = (
        "    bool rdx_a192_hi = (_2561 >> 31u) != 0u;\n"
        "    uint rdx_a192_slot = rdx_a192_hi ? rdx_hv_slot : min(_2561, 999999u);\n"
        "    uint rdx_a192_base = rdx_a192_hi ? (_2561 << 4u) : _10.Load(min(_2561, 2097151u) << 2u);\n"
        "    uint _2673 = heap_bab(rdx_a192_slot).Load(rdx_safe_raw_off(rdx_a192_base, 1520u)) & 31u;"
    )
    assert old_a192 in src, "vodka a192 anchor missing"
    src = src.replace(old_a192, "    uint _2673 = vk_raw_a192.Load(1520u + (vk_sh_w & 12u)) & 31u;", 1)

    old_b96_hdr = (
        "        uint _3095 = (((_499 + 96u) >> 5u) << 2u);\n"
        "        uint _3100 = _9.Load(_3095);\n"
        "        bool rdx_b96_hi = (_3100 >> 31u) != 0u;\n"
        "        uint _3101 = rdx_b96_hi ? rdx_hv_slot : min(_3100, 999999u);"
    )
    assert old_b96_hdr in src, "vodka b96 header missing"
    src = src.replace(old_b96_hdr, "        uint _3207 = (vk_sh_w & 3u) << 2u;", 1)
    src = src.replace("        uint _3207 = rdx_b96_hi ? (_3100 << 4u) : _10.Load(min(_3100, 2097151u) << 2u);\n", "")
    src = src.replace("        ByteAddressBuffer rdx_ml_cb = heap_bab(_3101);\n", "")
    src = src.replace("rdx_ml_cb.", "vk_raw_b96.")
    src = src.replace("heap_bab(_3101).", "vk_raw_b96.")

    # Replace fixed t0..t5 space2 resources
    src = src.replace("    uint _2680 = min(_9.Load(_527), 999999u);\n", "")
    src = src.replace("heap_tex2darr(_2680)", "vk_a672")
    src = src.replace("    uint _776 = min(_9.Load(_523), 999999u);\n", "")
    src = src.replace("heap_tex2d(_776)", "vk_b128")
    src = src.replace("        uint _1707 = (((_499 + 448u) >> 5u) << 2u);\n", "")
    src = src.replace("        uint t1c0 = 0u;\n", "")
    src = src.replace("                t1c0 = min(_9.Load(_1707), 999999u);\n", "")
    src = src.replace("heap_tex1d(t1c0)", "vk_b448")
    src = src.replace("            uint _2875 = (((_499 + 704u) >> 5u) << 2u);\n", "")
    src = src.replace("            uint t2c0 = min(_9.Load(_2875), 999999u);\n", "")
    src = src.replace("heap_tex1d(t2c0)", "vk_b704")
    src = src.replace("heap_buf(min(_9.Load(_502), 999999u))", "vk_b0")
    src = src.replace("        uint _2345 = min(_9.Load(((_499 + 32u) >> 5u) << 2u), 999999u);\n", "")
    src = src.replace("heap_buf(_2345)", "vk_b32")

    # Skip B+160 post-tonemap vignette LUT (stripped in Vodka vignette=off; avoids extra tN mismatch)
    src = src.replace(
        "heap_tex1d(min(_9.Load(((_499 + 160u) >> 5u) << 2u), 999999u)).Sample(_13, saturate(((_3553 == 0.0f) || (_3522 == 0.0f)) ? 0.0f : _245))",
        "float4(0.0f, 0.0f, 0.0f, 0.0f)",
        1,
    )

    # Replace LUT2 slot var and MLUT loop sample
    src = src.replace("            uint rdx_lut_slot = min(_9.Load(((_499 + 992u) >> 5u) << 2u), 999999u);\n", "")
    src = src.replace("heap_tex3d(rdx_lut_slot)", "vk_b992")
    if has_mlut:
        src = src.replace("            const uint ml_lut_offs[6] = { 640u, 512u, 1088u, 384u, 864u, 480u };\n", "")
        src = src.replace(
            "heap_tex3d(min(_9.Load(((_499 + ml_lut_offs[ml_i]) >> 5u) << 2u), 999999u)).SampleLevel(_13, mad(0.96969699859619140625f, ml_c, 0.01515151560306549072265625f), 0.0f).xyz",
            "vk_sample_mlut(ml_i, _13, mad(0.96969699859619140625f, ml_c, 0.01515151560306549072265625f))",
            1,
        )

    # Replace all remaining heap_tex2d/3d(min(_9.Load(((_499 + OFFu) >> 5u) << 2u), 999999u))
    def repl_b_tex(m):
        off = int(m.group(1))
        assert off in b_syms, f"unmapped Vodka B+{off} texture"
        return b_syms[off]

    src = re.sub(
        r"heap_tex[23]d\(min\(_9\.Load\(\(\(_499 \+ (\d+)u\) >> 5u\) << 2u\), 999999u\)\)",
        repl_b_tex,
        src,
    )
    assert "_9." not in src and "_10." not in src and "heap_bab" not in src and "heap_buf" not in src and "heap_tex" not in src, "untransformed Classic ref remains in Vodka Composite"
    return src


def transform_pq_vodka(src: str) -> str:
    """Transform PQ 6c948c6e HLSL to Vodka 0.8+ Promoted space1/space2 ABI."""
    src = src.replace(
        "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n"
        "ByteAddressBuffer _t252 : register(t252, space1);\n"
        "ByteAddressBuffer _t253 : register(t253, space1);\n",
        "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n"
        "cbuffer VkCB1    : register(b128, space1) { uint4 vk_cb1[4096]; };\n"
        "cbuffer VkCB2    : register(b129, space1) { uint4 vk_cb2[4096]; };\n"
        "ByteAddressBuffer      vk_cb0  : register(t128, space1);\n"
        "Texture2DArray<float4> vk_bn   : register(t0, space2);\n"
        "Texture2D<float4>      vk_src  : register(t1, space2);\n",
        1,
    )
    src = src.replace("    uint tblA = ud[2].x;\n    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;\n", "", 1)
    src = src.replace(
        "    // 1. Sample linear AP1 input buffer (Game + UI) at table A + 64\n"
        "    uint src_slot = min(_t252.Load(min(((tblA + 64u) >> 5u) << 2u, 2147483584u)), 999999u);\n"
        "    Texture2D<float4> src_tex = ResourceDescriptorHeap[src_slot];\n"
        "    float4 src = src_tex.SampleLevel(_s0, input.uv, 0.0f);",
        "    float4 src = vk_src.SampleLevel(_s0, input.uv, 0.0f);",
        1,
    )
    src = src.replace(
        "    // 2. Load calibration CB at table A + 96\n"
        "    uint cb1_w = _t252.Load(min(((tblA + 96u) >> 5u) << 2u, 2147483584u));\n"
        "    bool cb1_hi = (cb1_w >> 31u) != 0u;\n"
        "    uint cb1_slot = cb1_hi ? rdx_hv_slot : min(cb1_w, 999999u);\n"
        "    uint cb1_base = cb1_hi ? (cb1_w << 4u) : 0u;\n"
        "    ByteAddressBuffer cb1 = ResourceDescriptorHeap[cb1_slot];\n\n"
        "    float black_pt   = asfloat(cb1.Load4(min(cb1_base + 112u, 2147483584u))).z;\n"
        "    float gain       = asfloat(cb1.Load4(min(cb1_base + 128u, 2147483584u))).w;\n"
        "    float contrast_s = asfloat(cb1.Load4(min(cb1_base + 144u, 2147483584u))).y;\n"
        "    float4 row80     = asfloat(cb1.Load4(min(cb1_base +  80u, 2147483584u)));\n"
        "    float max_nits_m = row80.y;\n"
        "    float knee_frac  = row80.w;\n"
        "    float slope_s    = asfloat(cb1.Load4(min(cb1_base +  96u, 2147483584u))).x;",
        "    float black_pt   = asfloat(vk_cb1[7].z);\n"
        "    float gain       = asfloat(vk_cb1[8].w);\n"
        "    float contrast_s = asfloat(vk_cb1[9].y);\n"
        "    float4 row80     = asfloat(vk_cb1[5]);\n"
        "    float max_nits_m = row80.y;\n"
        "    float knee_frac  = row80.w;\n"
        "    float slope_s    = asfloat(vk_cb1[6].x);",
        1,
    )
    src = src.replace(
        "    // 3. Load display output CB at table A + 0 (raw view with t253 shift when bit 31 == 0)\n"
        "    uint cb0_w = _t252.Load(min((tblA >> 5u) << 2u, 2147483584u));\n"
        "    bool cb0_hi = (cb0_w >> 31u) != 0u;\n"
        "    uint cb0_slot = cb0_hi ? rdx_hv_slot : min(cb0_w, 999999u);\n"
        "    uint cb0_shift = _t253.Load(min(min(cb0_w, 2097151u) << 2u, 2147483584u));\n"
        "    uint cb0_base = cb0_hi ? (cb0_w << 4u) : cb0_shift;\n"
        "    ByteAddressBuffer cb0 = ResourceDescriptorHeap[cb0_slot];",
        "    uint cb0_base = (ud[2u + ud[2].z].y & 3u) << 2u;",
        1,
    )
    src = src.replace("cb0.Load(", "vk_cb0.Load(")
    src = src.replace(
        "    // 8. Blue-noise dither (table A + 128 CB & table A + 32 Texture2DArray)\n"
        "    uint cb2_w = _t252.Load(min(((tblA + 128u) >> 5u) << 2u, 2147483584u));\n"
        "    bool cb2_hi = (cb2_w >> 31u) != 0u;\n"
        "    uint cb2_slot = cb2_hi ? rdx_hv_slot : min(cb2_w, 999999u);\n"
        "    uint cb2_base = cb2_hi ? (cb2_w << 4u) : 0u;\n"
        "    ByteAddressBuffer cb2 = ResourceDescriptorHeap[cb2_slot];\n"
        "    uint4 dither_cfg = cb2.Load4(min(cb2_base + 32u, 2147483584u));\n"
        "    if (dither_cfg.x != 0u)\n"
        "    {\n"
        "        uint frame_idx = cb2.Load4(min(cb2_base + 80u, 2147483584u)).w;\n"
        "        int2 px = int2(uint2(input.pos.xy) & 63u);\n"
        "        int slice = (dither_cfg.y != 0u) ? int(frame_idx & 31u) : 31;\n"
        "        uint bn_slot = min(_t252.Load(min(((tblA + 32u) >> 5u) << 2u, 2147483584u)), 999999u);\n"
        "        Texture2DArray<float4> bn_tex = ResourceDescriptorHeap[bn_slot];\n"
        "        float n = mad(bn_tex.Load(int4(px, slice, 0)).x, 2.0f, -1.0f);",
        "    uint4 dither_cfg = vk_cb2[2];\n"
        "    if (dither_cfg.x != 0u)\n"
        "    {\n"
        "        uint frame_idx = vk_cb2[5].w;\n"
        "        int2 px = int2(uint2(input.pos.xy) & 63u);\n"
        "        int slice = (dither_cfg.y != 0u) ? int(frame_idx & 31u) : 31;\n"
        "        float n = mad(vk_bn.Load(int4(px, slice, 0)).x, 2.0f, -1.0f);",
        1,
    )
    assert "_t252" not in src and "_t253" not in src and "ResourceDescriptorHeap" not in src
    return src


def transform_ui_vodka(src: str) -> str:
    """Transform HDR UI 886e627b HLSL to Vodka 0.8+ Promoted space1/space2 ABI."""
    src = src.replace(
        "cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n"
        "ByteAddressBuffer _t252 : register(t252, space1);\n",
        "cbuffer VkCB1 : register(b128, space1) { uint4 vk_cb1[4096]; };\n"
        "cbuffer VkCB2 : register(b129, space1) { uint4 vk_cb2[4096]; };\n"
        "Texture2DArray<float4> vk_bn  : register(t0, space2);\n"
        "Texture2D<float4>      vk_src : register(t1, space2);\n",
        1,
    )
    src = src.replace("    uint tblA = ud[2].x;\n    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;\n", "", 1)
    src = src.replace(
        "    // 1. Sample UI texture at table A + 32\n"
        "    uint src_slot = min(_t252.Load(min(((tblA + 32u) >> 5u) << 2u, 2147483584u)), 999999u);\n"
        "    Texture2D<float4> src_tex = ResourceDescriptorHeap[src_slot];\n"
        "    float4 src = src_tex.SampleLevel(_s0, input.uv, 0.0f);\n\n"
        "    // 2. Load UI / dither CB at table A + 96\n"
        "    uint cb2_w = _t252.Load(min(((tblA + 96u) >> 5u) << 2u, 2147483584u));\n"
        "    bool cb2_hi = (cb2_w >> 31u) != 0u;\n"
        "    uint cb2_slot = cb2_hi ? rdx_hv_slot : min(cb2_w, 999999u);\n"
        "    uint cb2_base = cb2_hi ? (cb2_w << 4u) : 0u;\n"
        "    ByteAddressBuffer cb2 = ResourceDescriptorHeap[cb2_slot];\n\n"
        "    uint4 row48 = cb2.Load4(min(cb2_base + 48u, 2147483584u));",
        "    float4 src = vk_src.SampleLevel(_s0, input.uv, 0.0f);\n"
        "    uint4 row48 = vk_cb2[3];",
        1,
    )
    src = src.replace(
        "    // 5. Load calibration CB at table A + 64\n"
        "    uint cb1_w = _t252.Load(min(((tblA + 64u) >> 5u) << 2u, 2147483584u));\n"
        "    bool cb1_hi = (cb1_w >> 31u) != 0u;\n"
        "    uint cb1_slot = cb1_hi ? rdx_hv_slot : min(cb1_w, 999999u);\n"
        "    uint cb1_base = cb1_hi ? (cb1_w << 4u) : 0u;\n"
        "    ByteAddressBuffer cb1 = ResourceDescriptorHeap[cb1_slot];\n\n"
        "    float pw_hi      = asfloat(cb1.Load4(min(cb1_base +  80u, 2147483584u))).x;\n"
        "    float4 row96     = asfloat(cb1.Load4(min(cb1_base +  96u, 2147483584u)));\n"
        "    float pw_lo      = row96.z;\n"
        "    float knee_y     = row96.w;\n"
        "    float black_pt   = asfloat(cb1.Load4(min(cb1_base + 112u, 2147483584u))).z;\n"
        "    float gain       = asfloat(cb1.Load4(min(cb1_base + 128u, 2147483584u))).w;\n"
        "    float contrast_s = asfloat(cb1.Load4(min(cb1_base + 144u, 2147483584u))).y;",
        "    float pw_hi      = asfloat(vk_cb1[5].x);\n"
        "    float4 row96     = asfloat(vk_cb1[6]);\n"
        "    float pw_lo      = row96.z;\n"
        "    float knee_y     = row96.w;\n"
        "    float black_pt   = asfloat(vk_cb1[7].z);\n"
        "    float gain       = asfloat(vk_cb1[8].w);\n"
        "    float contrast_s = asfloat(vk_cb1[9].y);",
        1,
    )
    src = src.replace(
        "    // 6. Optional blue-noise dither (cb2+32, cb2+80.w, table A + 0 Texture2DArray)\n"
        "    uint4 dither_cfg = cb2.Load4(min(cb2_base + 32u, 2147483584u));\n"
        "    if (dither_cfg.x != 0u)\n"
        "    {\n"
        "        uint frame_idx = cb2.Load4(min(cb2_base + 80u, 2147483584u)).w;\n"
        "        int2 px = int2(uint2(input.pos.xy) & 63u);\n"
        "        int slice = (dither_cfg.y != 0u) ? int(frame_idx & 31u) : 31;\n"
        "        uint bn_slot = min(_t252.Load(min((tblA >> 5u) << 2u, 2147483584u)), 999999u);\n"
        "        Texture2DArray<float4> bn_tex = ResourceDescriptorHeap[bn_slot];\n"
        "        float n = mad(bn_tex.Load(int4(px, slice, 0)).x, 2.0f, -1.0f);",
        "    uint4 dither_cfg = vk_cb2[2];\n"
        "    if (dither_cfg.x != 0u)\n"
        "    {\n"
        "        uint frame_idx = vk_cb2[5].w;\n"
        "        int2 px = int2(uint2(input.pos.xy) & 63u);\n"
        "        int slice = (dither_cfg.y != 0u) ? int(frame_idx & 31u) : 31;\n"
        "        float n = mad(vk_bn.Load(int4(px, slice, 0)).x, 2.0f, -1.0f);",
        1,
    )
    assert "_t252" not in src and "ud[" not in src and "ResourceDescriptorHeap" not in src
    return src


def compile_hlsl(hlsl_text: str, name: str) -> bytes:
    out_hlsl = os.path.join(BASE, "hdr_shaders", f"{name}.pixel.hlsl")
    out_dxil = os.path.join(BASE, "hdr_shaders", f"{name}.pixel.dxil")
    with open(out_hlsl, "w", encoding="utf-8") as f:
        f.write(hlsl_text)
    cmd = [DXC, "-enable-16bit-types", "-T", "ps_6_6", "-E", "main", "-O3", "-Fo", out_dxil, out_hlsl]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"DXC FAILED for {name}:")
        print("STDOUT:", res.stdout)
        print("STDERR:", res.stderr)
        raise SystemExit(res.returncode)
    data = open(out_dxil, "rb").read()
    print(f"Compiled {name}: {len(data)} bytes {res.stderr.strip()}")
    return data


# All 12 exact PS_Composite* variants (bit0=DM, bit1=NMB, bit2=MLUT, bit3=Noise; MLUT variants also include Noise)
variants = [
    ("kRenoDxCompPlain",      "7c649c422f6208e4_renodx_plain",       False, False, False, False),
    ("kRenoDxCompDM",         "7c649c422f6208e4_renodx_dm",          True,  False, False, False),
    ("kRenoDxCompNMB",        "7c649c422f6208e4_renodx_nmb",         False, True,  False, False),
    ("kRenoDxCompNMBDM",      "7c649c422f6208e4_renodx_nmbdm",       True,  True,  False, False),
    ("kRenoDxCompNoise",      "7c649c422f6208e4_renodx_noise",       False, False, False, True),
    ("kRenoDxCompNoiseDM",    "7c649c422f6208e4_renodx_noise_dm",    True,  False, False, True),
    ("kRenoDxCompNoiseNMB",   "7c649c422f6208e4_renodx_noise_nmb",   False, True,  False, True),
    ("kRenoDxCompNoiseNMBDM", "7c649c422f6208e4_renodx_noise_nmbdm", True,  True,  False, True),
    ("kRenoDxCompMLUT",       "7c649c422f6208e4_renodx_mlut",        False, False, True,  True),
    ("kRenoDxCompMLUTDM",     "7c649c422f6208e4_renodx_mlut_dm",     True,  False, True,  True),
    ("kRenoDxCompMLUTNMB",    "7c649c422f6208e4_renodx_mlut_nmb",    False, True,  True,  True),
    ("kRenoDxCompMLUTNMBDM",  "7c649c422f6208e4_renodx_mlut_nmbdm",  True,  True,  True,  True),
]

compiled = {}
all_syms = []
for sym, fname, has_dm, has_nmb, has_mlut, has_noise in variants:
    hlsl = build_composite_variant(has_dm, has_nmb, has_mlut, has_noise)
    compiled[sym] = compile_hlsl(hlsl, fname)
    all_syms.append(sym)
    compiled[sym + "Uldc"] = compile_hlsl(transform_composite_abi(hlsl, "uldc"), fname + "_uldc")
    all_syms.append(sym + "Uldc")
    compiled[sym + "LmbT252"] = compile_hlsl(transform_composite_abi(hlsl, "lmb_t252"), fname + "_lmbt252")
    all_syms.append(sym + "LmbT252")
    compiled[sym + "Vodka"] = compile_hlsl(transform_composite_vodka(hlsl, has_dm, has_nmb, has_mlut, has_noise), fname + "_vodka")
    all_syms.append(sym + "Vodka")

compiled["kRenoDxPq6c94"] = compile_hlsl(PQ_6C94_HLSL, "6c948c6e56430fb7_renodx")
compiled["kRenoDxPq6c94Uldc"] = compile_hlsl(transform_pq_abi(PQ_6C94_HLSL, "uldc"), "6c948c6e56430fb7_renodx_uldc")
compiled["kRenoDxPq6c94LmbT252"] = compile_hlsl(transform_pq_abi(PQ_6C94_HLSL, "lmb_t252"), "6c948c6e56430fb7_renodx_lmbt252")
compiled["kRenoDxPq6c94Vodka"] = compile_hlsl(transform_pq_vodka(PQ_6C94_HLSL), "6c948c6e56430fb7_renodx_vodka")
compiled["kRenoDxUi886e"] = compile_hlsl(UI_886E_HLSL, "886e627be0526323_renodx")
compiled["kRenoDxUi886eUldc"] = compile_hlsl(transform_ui_abi(UI_886E_HLSL, "uldc"), "886e627be0526323_renodx_uldc")
compiled["kRenoDxUi886eLmbT252"] = compile_hlsl(transform_ui_abi(UI_886E_HLSL, "lmb_t252"), "886e627be0526323_renodx_lmbt252")
compiled["kRenoDxUi886eVodka"] = compile_hlsl(transform_ui_vodka(UI_886E_HLSL), "886e627be0526323_renodx_vodka")
all_syms.extend([
    "kRenoDxPq6c94", "kRenoDxPq6c94Uldc", "kRenoDxPq6c94LmbT252", "kRenoDxPq6c94Vodka",
    "kRenoDxUi886e", "kRenoDxUi886eUldc", "kRenoDxUi886eLmbT252", "kRenoDxUi886eVodka",
])

orig_7c64_size, h_7c64 = load_shader_metadata(ORIG_7C64_DXIL, "kOrig7c64Size", "kOrig7c64Hash")
orig_6c94_size, h_6c94 = load_shader_metadata(ORIG_6C94_DXIL, "kOrig6c94Size", "kOrig6c94Hash")
orig_886e_size, h_886e = load_shader_metadata(ORIG_886E_DXIL, "kOrig886eSize", "kOrig886eHash")
print(f"Original 7c649c422f6208e4.pixel.dxil: {orig_7c64_size} bytes, FNV1a64 = 0x{h_7c64:016X}")
print(f"Original 6c948c6e56430fb7_t0.cso:     {orig_6c94_size} bytes, FNV1a64 = 0x{h_6c94:016X}")
print(f"Original 886e627be0526323_t0.cso:     {orig_886e_size} bytes, FNV1a64 = 0x{h_886e:016X}")

with open(OUT_HDR, "w", encoding="utf-8") as f:
    f.write("#pragma once\n#include <cstddef>\n#include <cstdint>\n\n")
    f.write("// Shader match targets (v1.1.0): all 12 PS_Composite* variants (Plain/Noise/MLUT x DM/NMB),\n")
    f.write("// final PQ output shader 6c948c6e56430fb7, and HDR UI compositing shader 886e627be0526323.\n")
    f.write(f"static constexpr size_t   kOrig7c64Size = {orig_7c64_size}u;\n")
    f.write(f"static constexpr uint64_t kOrig7c64Hash = 0x{h_7c64:016X}ULL;\n")
    f.write(f"static constexpr size_t   kOrig6c94Size = {orig_6c94_size}u;\n")
    f.write(f"static constexpr uint64_t kOrig6c94Hash = 0x{h_6c94:016X}ULL;\n")
    f.write(f"static constexpr size_t   kOrig886eSize = {orig_886e_size}u;\n")
    f.write(f"static constexpr uint64_t kOrig886eHash = 0x{h_886e:016X}ULL;\n\n")
    f.write("// Exact ISG1/OSG1 chunk hashes unique to PS_Composite* (0 false positives across shader caches)\n")
    f.write("static constexpr uint64_t kCompIsg1Hash    = 0x4D236D99DDA01890ULL; // larp-shader translated\n")
    f.write("static constexpr uint64_t kCompOsg1Hash    = 0xF6A2D634682BDFF1ULL; // larp-shader translated\n")
    f.write("static constexpr uint64_t kCompDxcIsg1Hash = 0x78CC02FE2276B079ULL; // dxc shader-replace\n")
    f.write("static constexpr uint64_t kCompDxcOsg1Hash = 0x55E011B9D35F6FBBULL; // dxc shader-replace\n")
    f.write("// Exact ISG1/OSG1 chunk hashes unique to 6c948c6e56430fb7 in [8000..16000] bytes\n")
    f.write("static constexpr uint64_t kPqIsg1Hash      = 0x1C448B4AD7EDC44BULL; // larp-shader translated\n")
    f.write("static constexpr uint64_t kPqOsg1Hash      = 0xF6A2D634682BDFF1ULL; // larp-shader translated\n")
    f.write("static constexpr uint64_t kPqDxcIsg1Hash    = 0x98EE15B3E36C9872ULL; // dxc shader-replace\n")
    f.write("static constexpr uint64_t kPqLmbDxcIsg1Hash = 0x98EA81C982BE90B2ULL; // LMB 0.6.2 dxc shader-replace (6c94/76cf)\n")
    f.write("static constexpr uint64_t kPqDxcOsg1Hash    = 0x55E011B9D35F6FBBULL; // dxc shader-replace\n")
    f.write("// Exact ISG1/OSG1 chunk hashes unique to 886e627be0526323 in [4000..12000] bytes (0 false positives in 26,109 shaders)\n")
    f.write("static constexpr uint64_t kUiIsg1Hash      = 0x1DC6ABE1909A90B1ULL; // larp-shader translated\n")
    f.write("static constexpr uint64_t kUiOsg1Hash      = 0xF6A2D634682BDFF1ULL; // larp-shader translated\n\n")
    f.write("struct KnownPqShader {\n")
    f.write("    uint32_t size;\n")
    f.write("    uint64_t hash;\n")
    f.write("};\n\n")
    f.write("static constexpr KnownPqShader kKnownPqShaders[] = {\n")
    f.write(f"    {{ {orig_6c94_size:5d}u, 0x{h_6c94:016X}ULL }}, // larp-dilih 6c948c6e56430fb7\n")
    f.write("    { 11027u, 0x0017EF1B31D6A59AULL }, // standard larp / cnf 6c948c6e56430fb7\n")
    f.write("};\n\n")
    f.write("static constexpr KnownPqShader kKnownUiShaders[] = {\n")
    f.write(f"    {{ {orig_886e_size:5d}u, 0x{h_886e:016X}ULL }}, // larp-dilih 1.2.2 886e627be0526323\n")
    f.write("    {  7278u, 0x768F2663D03D87A6ULL }, // larp-dilih 1.2.3 886e627be0526323\n")
    f.write("};\n\n")
    f.write("// Variant flags: bit 0 = DM (+960), bit 1 = NMB (+320), bit 2 = MaskedLUTs (6 extra 3D LUTs), bit 3 = Noise (+608)\n")
    f.write("struct KnownCompositeShader {\n")
    f.write("    uint32_t size;\n")
    f.write("    uint64_t hash;\n")
    f.write("    uint8_t  variant_flags;\n")
    f.write("};\n\n")
    f.write("static constexpr KnownCompositeShader kKnownCompositeShaders[] = {\n")
    f.write(f"    {{ {orig_7c64_size:5d}u, 0x{h_7c64:016X}ULL,  0u }}, // shader-replace 7c649c422f6208e4\n")
    f.write("    // larp-dilih translated PS_Composite* (12 variants)\n")
    f.write("    { 25860u, 0x7E1966883138E414ULL,  0u }, // Plain\n")
    f.write("    { 25864u, 0x6260A027514EBE50ULL,  1u }, // DM\n")
    f.write("    { 25972u, 0x25B6AAA72A87FDA1ULL,  2u }, // NMB\n")
    f.write("    { 26368u, 0xF6D99CE629D52F2FULL,  3u }, // NMBDM\n")
    f.write("    { 30944u, 0x33720C50ED30EE7BULL,  8u }, // Noise\n")
    f.write("    { 31056u, 0x9DA9B2F467AEA648ULL, 10u }, // Noise + NMB\n")
    f.write("    { 31296u, 0xE63C6BAE1645FB72ULL,  9u }, // Noise + DM\n")
    f.write("    { 31496u, 0xCE001F4BBC4934EFULL, 11u }, // Noise + NMBDM\n")
    f.write("    { 37080u, 0x112616BB154389AEULL, 12u }, // MaskedLUTs (+Noise)\n")
    f.write("    { 37180u, 0x8C527B3970A08FFAULL, 14u }, // MaskedLUTs + NMB (+Noise)\n")
    f.write("    { 37428u, 0xD683689B553102E0ULL, 13u }, // MaskedLUTs + DM (+Noise)\n")
    f.write("    { 37636u, 0xBB99934D65555842ULL, 15u }, // MaskedLUTs + NMBDM (+Noise)\n")
    f.write("    // standard larp / cnf translated PS_Composite* (12 variants)\n")
    f.write("    { 26728u, 0x29FA5E9E0054A720ULL,  0u }, // Plain\n")
    f.write("    { 26728u, 0x289D405B17C98D28ULL,  1u }, // DM\n")
    f.write("    { 26836u, 0x7802C4F83A3D5C42ULL,  2u }, // NMB\n")
    f.write("    { 27236u, 0xB677D4C47286810EULL,  3u }, // NMBDM\n")
    f.write("    { 31800u, 0xBA44323389EE205AULL,  8u }, // Noise\n")
    f.write("    { 31904u, 0xFFA10554C3FA0B7DULL, 10u }, // Noise + NMB\n")
    f.write("    { 32148u, 0xAD0CE513E672FB8DULL,  9u }, // Noise + DM\n")
    f.write("    { 32348u, 0xE90561160592ACDCULL, 11u }, // Noise + NMBDM\n")
    f.write("    { 37932u, 0x21473DEE06B633F4ULL, 12u }, // MaskedLUTs (+Noise)\n")
    f.write("    { 38024u, 0x8D977899D22427B3ULL, 14u }, // MaskedLUTs + NMB (+Noise)\n")
    f.write("    { 38284u, 0xFAE62A559F8B07E3ULL, 13u }, // MaskedLUTs + DM (+Noise)\n")
    f.write("    { 38488u, 0xD624B8F96A58E312ULL, 15u }, // MaskedLUTs + NMBDM (+Noise)\n")
    f.write("    // larp-dilih 1.2.2+ translated PS_Composite* with LARP_NO_VIGNETTE=1 (12 variants)\n")
    f.write("    { 24204u, 0xDCC3090284705959ULL,  0u }, // Plain\n")
    f.write("    { 24208u, 0xFC29E82821869DA6ULL,  1u }, // DM\n")
    f.write("    { 24320u, 0xD772744429213460ULL,  2u }, // NMB\n")
    f.write("    { 24712u, 0xC2865C9574016AD8ULL,  3u }, // NMBDM\n")
    f.write("    { 29284u, 0xA06A235BC0462225ULL,  8u }, // Noise\n")
    f.write("    { 29408u, 0x4FA53F4A8E8E7556ULL, 10u }, // Noise + NMB\n")
    f.write("    { 29640u, 0xB9C749D9D9F9FD6DULL,  9u }, // Noise + DM\n")
    f.write("    { 29836u, 0x6CCFD78DB5E000B7ULL, 11u }, // Noise + NMBDM\n")
    f.write("    { 35428u, 0xC4B8D048017DB54CULL, 12u }, // MaskedLUTs (+Noise)\n")
    f.write("    { 35532u, 0x76B3E956C91127C1ULL, 14u }, // MaskedLUTs + NMB (+Noise)\n")
    f.write("    { 35780u, 0xC8FE9F9A80DC001DULL, 13u }, // MaskedLUTs + DM (+Noise)\n")
    f.write("    { 35984u, 0x4FD43432D6A6DF75ULL, 15u }, // MaskedLUTs + NMBDM (+Noise)\n")
    f.write("};\n\n")

    for sym in all_syms:
        blob = compiled[sym]
        f.write(f"static constexpr uint8_t {sym}[{len(blob)}] = {{\n")
        for i in range(0, len(blob), 16):
            chunk = ", ".join(f"0x{b:02X}" for b in blob[i:i + 16])
            f.write(f"    {chunk},\n")
        f.write("};\n\n")

print(f"Wrote {OUT_HDR}")
