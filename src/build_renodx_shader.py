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
// RenoDX Official Shader Pipeline (clshortfuse/renodx, MIT) — b13, space50
// Proven title primaries: Pre-LUT1 / Pre-LUT2 = Linear BT.709 (D65),
//                         LUT2 output / 6c948c6e input = Linear AP1 (D60) nits
// ============================================================================
#include "color.hlsl"
#include "math.hlsl"
#include "tonemap.hlsl"
#include "draw.hlsl"
#include "test35.hlsl"

cbuffer RenoDXConfig : register(b13, space50)
{
    float rdx_tone_map_type;        // [0] 0=Vanilla+, 1=RenoDRT, 2=ACES, 3=DICE, 4=Reinhard, 5=Neutwo, 6=ExpRolloff, 7=PsychoV35
    float rdx_peak_nits;            // [1] Target display peak brightness (nits)
    float rdx_game_nits;            // [2] Game paper white brightness (nits, ref 203)
    uint  rdx_heap_view_slot;       // [3] Host larp heap_view_slot (e.g. 606783; auto-detected from DXIL)
    float rdx_exposure;             // [4] Linear exposure multiplier (1.0 = neutral)
    float rdx_highlights;           // [5] Highlight power (1.0 = neutral)
    float rdx_shadows;              // [6] Shadow power (1.0 = neutral)
    float rdx_contrast;             // [7] Contrast around 18% mid-gray (1.0 = neutral)
    float rdx_saturation;           // [8] Global saturation (1.0 = neutral)
    float rdx_highlight_saturation; // [9] Highlight saturation (1.0 = neutral; RenoDRT blowout = -(hs-1))
    float rdx_blowout;              // [10] Dechroma / highlight desaturation (0.0..1.0)
    float rdx_flare;                // [11] Smooth shadow flare / black-floor fix (0.0..1.0)
    float rdx_hue_correction;       // [12] Hue correction strength (0.0..1.0)
    float rdx_color_grade_strength; // [13] 3D LUT color grade strength (0.0..1.0)
    float rdx_vignette_strength;    // [14] HDR vignette strength (0.0=removed, 1.0=vanilla)
    float rdx_flags;                // [15] > 0.5 = active
    float rdx_ui_nits;              // [16] Independent UI brightness (nits; <= 0 = game default)
    float rdx_white_clip;           // [17] White clip (<= 0 = RenoDX default 100.0)
    float rdx_shoulder_start;       // [18] Shoulder start fraction of peak (<= 0 = curve default; DICE/ExpRolloff)
    float rdx_ui_flags;             // [19] 6c94/886e: >0.5=cb1 sync; PS_Composite: bit0=NoGrad, bit1=NoOverlay, bit2=NoVig
    // Mode-specific words [20..29]:
    //   tm == 7 (PsychoV35): psychov_* controls (keeps validation suite ABI intact)
    //   tm != 7 (Official RenoDX):
    //     [20] hue_processor (0=OKLab, 1=ICtCp, 2=darktable UCS)
    //     [21] scaling_method (0=Luminance, 1=PerChannel, 2=MaxChannel)
    //     [22] per_channel_blowout_restoration (0..1)
    //     [23] per_channel_hue_correction (0..1)
    //     [24] per_channel_chrominance_correction (0..1)
    //     [25] bypass_lut2 (0=UpgradeToneMap [default], 1=Direct LUT1 bypass)
    //     [26] gamma_correction (0=None/Linear, 1=2.2, 2=2.4)
    //     [27] working_color_space (0=BT.709, 1=BT.2020 [default], 2=AP1)
    float rdx_psychov_cone_response_exponent; // [20]
    float rdx_psychov_adaptive_anchor;        // [21]
    float rdx_psychov_background_anchor;      // [22]
    float rdx_psychov_gamut_compression;      // [23]
    float rdx_psychov_target_gamut;           // [24]
    float rdx_psychov_compression;            // [25]
    float rdx_psychov_human_gamut_conditioning; // [26]
    float rdx_psychov_gamut_fill;             // [27]
    float rdx_psychov_fit_mode;               // [28]
    float rdx_psychov_fit_power;              // [29]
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
    c.x = isfinite(c.x) ? clamp(c.x, 0.0f, 65504.0f) : 0.0f;
    c.y = isfinite(c.y) ? clamp(c.y, 0.0f, 65504.0f) : 0.0f;
    c.z = isfinite(c.z) ? clamp(c.z, 0.0f, 65504.0f) : 0.0f;
    return c;
}

float3 rdx_sanitize_signed(float3 c)
{
    c.x = isfinite(c.x) ? clamp(c.x, -65504.0f, 65504.0f) : 0.0f;
    c.y = isfinite(c.y) ? clamp(c.y, -65504.0f, 65504.0f) : 0.0f;
    c.z = isfinite(c.z) ? clamp(c.z, -65504.0f, 65504.0f) : 0.0f;
    return c;
}

// Clamp BT.709 color cleanly inside BT.2020 [0, peak] so wide-gamut colors pass through losslessly
float3 rdx_clamp_bt2020(float3 c_709, float peak)
{
    float3 bt2020 = renodx::color::bt2020::from::BT709(rdx_sanitize_signed(c_709));
    bt2020 = clamp(bt2020, 0.0f, max(peak, 1e-4f));
    return renodx::color::bt709::from::BT2020(bt2020);
}

// Smooth near-black flare / black-floor correction in BT.709 (for mappers outside RenoDRT)
float3 rdx_apply_flare_709(float3 c_709, float flare)
{
    if (flare <= 0.001f) return c_709;
    float y = renodx::color::y::from::BT709(c_709);
    if (y <= 1e-6f) return float3(0.0f, 0.0f, 0.0f);
    float k = flare * 0.005f;
    return c_709 * (y / (y + k));
}

// Perceptual hue & dechroma/highlight-saturation finisher in BT.709 (for DICE / ExpRolloff)
float3 rdx_apply_perceptual_finish_709(float3 mapped_709, float3 ref_709, float y_orig, float hue_corr, float dechroma, float hl_sat, float hue_proc)
{
    float3 out_c = mapped_709;
    if (hue_corr > 0.001f)
    {
        if (hue_proc > 1.5f)
            out_c = renodx::color::correct::HuedtUCS(out_c, ref_709, saturate(hue_corr));
        else if (hue_proc > 0.5f)
            out_c = renodx::color::correct::HueICtCp(out_c, ref_709, saturate(hue_corr));
        else
            out_c = renodx::color::correct::HueOKLab(out_c, ref_709, saturate(hue_corr));
    }
    if (dechroma > 0.001f || abs(hl_sat - 1.0f) > 0.001f)
    {
        float3 lab = renodx::color::oklab::from::BT709(out_c);
        if (dechroma > 0.001f)
        {
            lab.yz *= lerp(1.0f, 0.0f, saturate(pow(max(y_orig, 0.0f) / 100.0f, 1.0f - saturate(dechroma))));
        }
        if (abs(hl_sat - 1.0f) > 0.001f)
        {
            float blowout_p = -1.0f * (hl_sat - 1.0f);
            float percent_max = saturate(max(y_orig, 0.0f) / 100.0f);
            float change = pow(1.0f - percent_max, 100.0f * abs(blowout_p));
            if (blowout_p < 0.0f) change = 2.0f - change;
            lab.yz *= change;
        }
        out_c = renodx::color::bt709::from::OkLab(lab);
    }
    return out_c;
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

// Official RenoDX RenoDRT (Daniele / Reinhard / Neutwo) via clshortfuse/renodx tonemap.hlsl
float3 rdx_apply_renodrt_official(float3 scene_709, float eff_peak, float eff_game, float tm_method)
{
    float hue_proc   = clamp(round(rdx_psychov_cone_response_exponent), 0.0f, 2.0f);
    float scale_m    = clamp(round(rdx_psychov_adaptive_anchor), 0.0f, 2.0f);
    float gamma_corr = clamp(round(rdx_psychov_human_gamut_conditioning), 0.0f, 2.0f);
    float work_cs    = clamp(round(rdx_psychov_gamut_fill), 0.0f, 2.0f);

    renodx::tonemap::Config tmc = renodx::tonemap::config::Create();
    tmc.type = renodx::tonemap::config::type::RENODRT;
    tmc.peak_nits = eff_peak;
    tmc.game_nits = eff_game;
    tmc.gamma_correction = gamma_corr;
    tmc.mid_gray_value = 0.18f;
    tmc.mid_gray_nits = 18.0f;
    tmc.exposure = max(rdx_exposure, 0.0f);
    tmc.highlights = max(rdx_highlights, 0.05f);
    tmc.shadows = max(rdx_shadows, 0.05f);
    tmc.contrast = max(rdx_contrast, 0.05f);
    tmc.saturation = max(rdx_saturation, 0.0f);
    tmc.reno_drt_highlights = 1.0f;
    tmc.reno_drt_shadows = 1.0f;
    tmc.reno_drt_contrast = 1.0f;
    tmc.reno_drt_saturation = 1.0f;
    tmc.reno_drt_blowout = -1.0f * (rdx_highlight_saturation - 1.0f);
    tmc.reno_drt_dechroma = saturate(rdx_blowout);
    float f = saturate(rdx_flare);
    tmc.reno_drt_flare = 0.05f * f * f * f;
    tmc.hue_correction_type = renodx::tonemap::config::hue_correction_type::INPUT;
    tmc.hue_correction_strength = saturate(rdx_hue_correction);
    tmc.reno_drt_hue_correction_method = hue_proc;
    tmc.reno_drt_tone_map_method = tm_method;
    tmc.reno_drt_scaling_method = scale_m;
    tmc.reno_drt_per_channel = (scale_m > 0.5f && scale_m < 1.5f);
    tmc.reno_drt_working_color_space = work_cs;
    tmc.reno_drt_clamp_color_space = renodx::color::convert::COLOR_SPACE_BT2020;
    tmc.reno_drt_clamp_peak = renodx::color::convert::COLOR_SPACE_BT2020;
    tmc.reno_drt_white_clip = (rdx_white_clip > 0.5f) ? rdx_white_clip : 100.0f;

    float3 out_709 = renodx::tonemap::config::Apply(scene_709, tmc);
    if (gamma_corr > 0.5f)
    {
        out_709 = renodx::color::correct::GammaSafe(out_709, false, (gamma_corr > 1.5f) ? 2.4f : 2.2f);
    }
    return rdx_clamp_bt2020(out_709, max(eff_peak / max(eff_game, 1.0f), 1.0f));
}

// Official RenoDX ACES (RGC + RRT + ODT) via clshortfuse/renodx tonemap/aces.hlsl
float3 rdx_apply_aces_official(float3 scene_709, float eff_peak, float eff_game)
{
    float hue_proc   = clamp(round(rdx_psychov_cone_response_exponent), 0.0f, 2.0f);
    float gamma_corr = clamp(round(rdx_psychov_human_gamut_conditioning), 0.0f, 2.0f);
    float peak_ratio = max(eff_peak / max(eff_game, 1.0f), 1.0f);

    float3 graded = renodx::color::grade::UserColorGrading(
        scene_709,
        max(rdx_exposure, 0.0f),
        max(rdx_highlights, 0.05f),
        max(rdx_shadows, 0.05f),
        max(rdx_contrast, 0.05f),
        max(rdx_saturation, 0.0f));
    graded = rdx_apply_flare_709(graded, rdx_flare);
    float y_orig = renodx::color::y::from::BT709(graded);

    renodx::tonemap::Config tmc = renodx::tonemap::config::Create();
    tmc.type = renodx::tonemap::config::type::ACES;
    tmc.peak_nits = eff_peak;
    tmc.game_nits = eff_game;
    tmc.gamma_correction = gamma_corr;
    tmc.mid_gray_value = 0.18f;

    float3 out_709 = renodx::tonemap::config::ApplyACES(graded, tmc);
    if (gamma_corr > 0.5f)
    {
        out_709 = renodx::color::correct::GammaSafe(out_709, false, (gamma_corr > 1.5f) ? 2.4f : 2.2f);
    }
    out_709 = rdx_apply_perceptual_finish_709(out_709, graded, y_orig, rdx_hue_correction, rdx_blowout, rdx_highlight_saturation, hue_proc);
    return rdx_clamp_bt2020(out_709, peak_ratio);
}

// Official RenoDX DICE (tonemap/DICE.hlsl)
float3 rdx_apply_dice_official(float3 scene_709, float eff_peak, float eff_game)
{
    float hue_proc   = clamp(round(rdx_psychov_cone_response_exponent), 0.0f, 2.0f);
    float gamma_corr = clamp(round(rdx_psychov_human_gamut_conditioning), 0.0f, 2.0f);
    float peak_ratio = max(eff_peak / max(eff_game, 1.0f), 1.0f);
    float tm_peak = peak_ratio;
    if (gamma_corr > 0.5f)
    {
        tm_peak = renodx::color::correct::Gamma(tm_peak, true, (gamma_corr > 1.5f) ? 2.4f : 2.2f);
    }

    float3 graded = renodx::color::grade::UserColorGrading(
        scene_709,
        max(rdx_exposure, 0.0f),
        max(rdx_highlights, 0.05f),
        max(rdx_shadows, 0.05f),
        max(rdx_contrast, 0.05f),
        max(rdx_saturation, 0.0f));
    graded = rdx_apply_flare_709(graded, rdx_flare);
    float y_orig = renodx::color::y::from::BT709(graded);

    float sh_frac = (rdx_shoulder_start > 0.05f) ? clamp(rdx_shoulder_start, 0.15f, 0.85f) : 0.50f;
    float sh_start = tm_peak * sh_frac;
    float3 out_709 = renodx::tonemap::dice::BT709(graded, tm_peak, sh_start);
    if (gamma_corr > 0.5f)
    {
        out_709 = renodx::color::correct::GammaSafe(out_709, false, (gamma_corr > 1.5f) ? 2.4f : 2.2f);
    }
    out_709 = rdx_apply_perceptual_finish_709(out_709, graded, y_orig, 0.0f, rdx_blowout, rdx_highlight_saturation, hue_proc);
    return rdx_clamp_bt2020(out_709, peak_ratio);
}

// Official RenoDX Exponential Rolloff (tonemap.hlsl::ExponentialRollOff)
float3 rdx_apply_exprolloff_official(float3 scene_709, float eff_peak, float eff_game)
{
    float hue_proc   = clamp(round(rdx_psychov_cone_response_exponent), 0.0f, 2.0f);
    float scale_m    = clamp(round(rdx_psychov_adaptive_anchor), 0.0f, 2.0f);
    float gamma_corr = clamp(round(rdx_psychov_human_gamut_conditioning), 0.0f, 2.0f);
    float peak_ratio = max(eff_peak / max(eff_game, 1.0f), 1.0f);
    float tm_peak = peak_ratio;
    if (gamma_corr > 0.5f)
    {
        tm_peak = renodx::color::correct::Gamma(tm_peak, true, (gamma_corr > 1.5f) ? 2.4f : 2.2f);
    }

    float3 graded = renodx::color::grade::UserColorGrading(
        scene_709,
        max(rdx_exposure, 0.0f),
        max(rdx_highlights, 0.05f),
        max(rdx_shadows, 0.05f),
        max(rdx_contrast, 0.05f),
        max(rdx_saturation, 0.0f));
    graded = rdx_apply_flare_709(graded, rdx_flare);
    float y_orig = renodx::color::y::from::BT709(graded);

    float sh_start = (rdx_shoulder_start > 0.05f)
        ? (tm_peak * clamp(rdx_shoulder_start, 0.15f, 0.85f))
        : min(1.0f, tm_peak * 0.50f);
    bool use_clip = (rdx_white_clip > tm_peak + 0.5f);

    float3 out_709;
    if (scale_m > 0.5f && scale_m < 1.5f)
    {
        // Per-channel in BT.2020 so wide-gamut colors stay non-negative
        float3 bt2020 = max(renodx::color::bt2020::from::BT709(graded), 0.0f);
        float3 mapped_2020 = use_clip
            ? renodx::tonemap::ExponentialRollOff(bt2020, sh_start, tm_peak, rdx_white_clip)
            : renodx::tonemap::ExponentialRollOff(bt2020, sh_start, tm_peak);
        out_709 = renodx::color::bt709::from::BT2020(mapped_2020);
    }
    else
    {
        float y_tm = use_clip
            ? renodx::tonemap::ExponentialRollOff(max(y_orig, 0.0f), sh_start, tm_peak, rdx_white_clip)
            : renodx::tonemap::ExponentialRollOff(max(y_orig, 0.0f), sh_start, tm_peak);
        out_709 = (y_orig > 1e-6f) ? (graded * (y_tm / y_orig)) : float3(0.0f, 0.0f, 0.0f);
    }
    if (gamma_corr > 0.5f)
    {
        out_709 = renodx::color::correct::GammaSafe(out_709, false, (gamma_corr > 1.5f) ? 2.4f : 2.2f);
    }
    float hc = (scale_m > 0.5f && scale_m < 1.5f) ? rdx_hue_correction : 0.0f;
    out_709 = rdx_apply_perceptual_finish_709(out_709, graded, y_orig, hc, rdx_blowout, rdx_highlight_saturation, hue_proc);
    return rdx_clamp_bt2020(out_709, peak_ratio);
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
                // LUT2 peak mismatches (e.g. 600/1000-nit boot LUT2 on a 1300-nit display) reach exact
                // peak without manual slider fiddling or hue/chroma shifts.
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
                bool rdx_v_dirty =
                    (abs(rdx_exposure - 1.0f) > 0.001f) ||
                    (abs(rdx_highlights - 1.0f) > 0.001f) ||
                    (abs(rdx_shadows - 1.0f) > 0.001f) ||
                    (abs(rdx_contrast - 1.0f) > 0.001f) ||
                    (abs(rdx_saturation - 1.0f) > 0.001f) ||
                    (abs(rdx_highlight_saturation - 1.0f) > 0.001f) ||
                    (rdx_blowout > 0.001f) ||
                    (rdx_flare > 0.001f);
                if (rdx_v_dirty)
                {
                    float3 rdx_v709 = renodx::color::bt709::from::AP1(rdx_v);
                    rdx_v709 = renodx::color::grade::UserColorGrading(
                        rdx_v709,
                        max(rdx_exposure, 0.0f),
                        max(rdx_highlights, 0.05f),
                        max(rdx_shadows, 0.05f),
                        max(rdx_contrast, 0.05f),
                        max(rdx_saturation, 0.0f));
                    rdx_v709 = rdx_apply_flare_709(rdx_v709, rdx_flare);
                    float y_v709 = renodx::color::y::from::BT709(rdx_v709);
                    rdx_v709 = rdx_apply_perceptual_finish_709(rdx_v709, rdx_v709, y_v709, 0.0f, rdx_blowout, rdx_highlight_saturation, 0.0f);
                    rdx_v709 = rdx_clamp_bt2020(rdx_v709, rdx_peak_ratio);
                    rdx_v = renodx::color::ap1::from::BT709(rdx_v709);
                }
                rdx_out = max(rdx_v, 0.0f) * rdx_pw_units;
            }
            else
            {
                // Official RenoDX HDR Pipeline (clshortfuse/renodx, MIT):
                // Pre-LUT1 and Pre-LUT2 are proven linear BT.709 (D65); LUT2 output is linear AP1 (D60) nits.
                float3 rdx_ungraded_709 = rdx_sanitize(float3(asfloat(_3087), asfloat(_3086), asfloat(_3088)));
                float3 rdx_pre_lut2_709 = rdx_sanitize(float3(0.18f * exp2(_232), 0.18f * exp2(_233), 0.18f * exp2(_234)) - 0.00310505204834044f);

                // Beyond LUT1's 14-stop ceiling (~16..48), smoothly preserve ungraded BT.709 specular energy
                float rdx_y_ug = renodx::color::y::from::BT709(rdx_ungraded_709);
                float rdx_y_gr = renodx::color::y::from::BT709(rdx_pre_lut2_709);
                float3 rdx_lut1_709 = rdx_pre_lut2_709;
                if (rdx_y_ug > 16.0f && rdx_y_ug > rdx_y_gr && rdx_y_gr > 1e-5f)
                {
                    float rdx_y_ext = lerp(rdx_y_gr, rdx_y_ug, smoothstep(16.0f, 48.0f, rdx_y_ug));
                    rdx_lut1_709 *= (rdx_y_ext / rdx_y_gr);
                }

                // Probe LUT2 ceiling peak and 18% mid-gray once (constant UVs -> L1 texture cache hit)
                float rdx_lut_peak = rdx_luma(rdx_sanitize(heap_tex3d(rdx_lut_slot).SampleLevel(_13, float3(1.0f, 1.0f, 1.0f), 0.0f).xyz)) / max(rdx_base_pw, 1e-4f);
                float rdx_uv_mid = mad(_3374, 0.4183773100376129150390625f, _3376);
                float rdx_lut_mid = rdx_luma(rdx_sanitize(heap_tex3d(rdx_lut_slot).SampleLevel(_13, float3(rdx_uv_mid, rdx_uv_mid, rdx_uv_mid), 0.0f).xyz)) / max(rdx_base_pw, 1e-4f);

                float rdx_grade_str = saturate(rdx_color_grade_strength);
                float3 rdx_untm_709 = lerp(rdx_ungraded_709, rdx_lut1_709, rdx_grade_str);
                // If LUT2 itself is dimmed (e.g. menu/fade LUT with peak <= 1.2), preserve its dim ratio
                if (rdx_lut_peak <= 1.2f)
                {
                    rdx_untm_709 *= clamp(rdx_lut_mid / 0.18f, 0.0f, 1.0f);
                }

                float rdx_bypass_lut2 = rdx_psychov_compression;
                float3 rdx_scene_709;
                if (rdx_bypass_lut2 > 0.5f || rdx_grade_str <= 0.001f)
                {
                    // Direct LUT1 -> Official RenoDX tone mapper (bypassing LUT2 ACES curve completely)
                    rdx_scene_709 = rdx_untm_709;
                }
                else
                {
                    // Official RenoDX UpgradeToneMap: preserve LUT2's shadows, midtones, and ACES grade
                    // while recovering full uncompressed HDR highlight energy from pre-LUT2 BT.709.
                    float3 rdx_graded_709 = renodx::color::bt709::from::AP1(rdx_vanilla);

                    renodx::tonemap::renodrt::Config rdx_nc = renodx::tonemap::renodrt::config::Create();
                    rdx_nc.nits_peak = max(rdx_lut_peak, 1.0f) * 100.0f;
                    rdx_nc.mid_gray_value = 0.18f;
                    rdx_nc.mid_gray_nits = 18.0f;
                    rdx_nc.exposure = 1.0f;
                    rdx_nc.highlights = 1.0f;
                    rdx_nc.shadows = 1.0f;
                    rdx_nc.contrast = 1.0f;
                    rdx_nc.saturation = 1.0f;
                    rdx_nc.dechroma = 0.0f;
                    rdx_nc.flare = 0.0f;
                    rdx_nc.per_channel = false;
                    rdx_nc.hue_correction_strength = 0.0f;
                    rdx_nc.working_color_space = 0.0f;
                    rdx_nc.clamp_color_space = -1.0f;
                    rdx_nc.clamp_peak = -1.0f;
                    float3 rdx_neutral_709 = renodx::tonemap::renodrt::BT709(rdx_untm_709, rdx_nc);

                    float rdx_blowout_rest = saturate(rdx_psychov_background_anchor);
                    float rdx_grade_hue    = saturate(rdx_psychov_gamut_compression);
                    float rdx_grade_chroma = saturate(rdx_psychov_target_gamut);
                    if (rdx_blowout_rest > 0.001f || rdx_grade_hue > 0.001f || rdx_grade_chroma > 0.001f)
                    {
                        rdx_graded_709 = renodx::draw::ApplyPerChannelCorrection(
                            rdx_untm_709, rdx_graded_709,
                            rdx_blowout_rest, rdx_grade_hue, rdx_grade_chroma);
                    }

                    rdx_scene_709 = renodx::tonemap::UpgradeToneMap(
                        rdx_untm_709, rdx_neutral_709, rdx_graded_709, rdx_grade_str);
                }

                float3 rdx_mapped_709;
                if (rdx_tm == 1)
                    rdx_mapped_709 = rdx_apply_renodrt_official(rdx_scene_709, rdx_eff_peak, rdx_eff_game, renodx::tonemap::renodrt::config::tone_map_method::DANIELE);
                else if (rdx_tm == 2)
                    rdx_mapped_709 = rdx_apply_aces_official(rdx_scene_709, rdx_eff_peak, rdx_eff_game);
                else if (rdx_tm == 3)
                    rdx_mapped_709 = rdx_apply_dice_official(rdx_scene_709, rdx_eff_peak, rdx_eff_game);
                else if (rdx_tm == 4)
                    rdx_mapped_709 = rdx_apply_renodrt_official(rdx_scene_709, rdx_eff_peak, rdx_eff_game, renodx::tonemap::renodrt::config::tone_map_method::REINHARD);
                else if (rdx_tm == 5)
                    rdx_mapped_709 = rdx_apply_renodrt_official(rdx_scene_709, rdx_eff_peak, rdx_eff_game, renodx::tonemap::renodrt::config::tone_map_method::NEUTWO);
                else
                    rdx_mapped_709 = rdx_apply_exprolloff_official(rdx_scene_709, rdx_eff_peak, rdx_eff_game);

                // Convert BT.709 (wide-gamut BT.2020-clamped) -> signed AP1; 6c948c6e preserves signed AP1 for lossless BT.2020
                rdx_out = renodx::color::ap1::from::BT709(rdx_mapped_709) * rdx_pw_units;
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
                               ((int)round(rdx_tone_map_type) >= 1);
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


def transform_composite_vodka(src: str, has_dm: bool, has_nmb: bool, has_mlut: bool, has_noise: bool, has_vignette_lut: bool = False) -> str:
    """Transform a Classic PS_Composite HLSL shader to Vodka 0.8+ Promoted space1/space2 ABI.

    has_vignette_lut: Tequila keeps the B+160 vignette LUT that Vodka strips. It takes t6, so every later register is one
    higher (verified 12/12 against the binding data in Tequila 0.8.1's render.pack).
    """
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
        (160,  "Texture1D<float4>", has_vignette_lut),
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

    # B+160 post-tonemap vignette LUT: bound by Tequila, stripped in Vodka vignette=off (skipped there to avoid a tN mismatch)
    vig_handle = "heap_tex1d(min(_9.Load(((_499 + 160u) >> 5u) << 2u), 999999u))"
    vig_sample = vig_handle + ".Sample(_13, saturate(((_3553 == 0.0f) || (_3522 == 0.0f)) ? 0.0f : _245))"
    assert vig_sample in src, "vodka b160 vignette anchor missing"
    if has_vignette_lut:
        src = src.replace(vig_handle, b_syms[160], 1)
    else:
        src = src.replace(vig_sample, "float4(0.0f, 0.0f, 0.0f, 0.0f)", 1)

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


# LMB 0.9+ "PC bindless" ABI (universal root signature). Pixel constants are plain root CBVs: b3 = table B+1344,
# b1 = B+1280, b0 = B+1312. Views come from the descriptor heap by IDs in b4 (8 inline) and b5 (pass block):
#   - raw buffers first, in table order, three b5 dwords each: ID, byte length, byte offset;
#   - then every other view in table order: the first 8 in b4, the rest in b5 after dword 8 (b4's eighth ID ends there).
# The paired vertex shader's B+896 view takes its place in that order. Verified against the binding data of all 12
# composites and the PQ output in LMB 0.9.1's shader cache.
LMB_PC_KINDS = {"Texture1D": 1, "Texture2D": 2, "Texture3D": 4, "Texture2DArray": 7, "Buffer": 10, "ByteAddressBuffer": 11}
LMB_PC_RAW = {"a128": 0, "a192": 3, "b96": 6}
# 6318f669e4f17d65 (NMB) reads its textures through a static table instead: t0..t20 space4, in this order.
LMB_PC_STATIC_NMB = ["b1024", "b1216", "b320", "b128", "b1152", "b0", "b256", "b448", "b1184", "b928", "a672", "b1248",
                     "b704", "b576", "b768", "b1120", "b192", "b992", "b32", "b160", "b1056"]
LMB_PC_HELPERS = "".join(
    f"{ty}{'' if ty == 'ByteAddressBuffer' else '<float4>'} pc_{ty}(uint id) {{ return ResourceDescriptorHeap[min(id, 999999u)]; }}\n"
    for ty in LMB_PC_KINDS)


def lmb_pc_fingerprint(views) -> int:
    """FNV-1a64 over the sorted (bank, dword or register, view kind) words; larp_hdr_addon.cpp computes the same from DXIL."""
    return fnv1a64(b"".join(w.to_bytes(4, "little") for w in sorted({(b << 24) | (i << 8) | k for b, i, k in views})))


def transform_composite_lmb_pc(src: str, has_dm: bool, has_nmb: bool, has_mlut: bool, has_noise: bool):
    """Classic PS_Composite HLSL -> LMB 0.9+ PC bindless ABI. Returns (hlsl, layout fingerprint)."""
    src = transform_composite_vodka(src, has_dm, has_nmb, has_mlut, has_noise, has_vignette_lut=True)
    for old_s, new_s in [("_12 : register(s0", "_12 : register(s2"), ("_13 : register(s1", "_13 : register(s3"), ("_14 : register(s2", "_14 : register(s0")]:
        assert src.count("SamplerState " + old_s) == 1
        src = src.replace("SamplerState " + old_s, "SamplerState " + new_s, 1)
    for old, new in [
        ("cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n",
         "cbuffer PcInline  : register(b4, space0) { uint4 pc_b4[3]; };\ncbuffer PcPassIds : register(b5, space0) { uint4 pc_b5[16]; };\n" + LMB_PC_HELPERS),
        ("register(b128, space1)", "register(b3, space0)"),
        ("register(b129, space1)", "register(b1, space0)"),
        ("register(b130, space1)", "register(b0, space0)"),
        ("    uint vk_sh_w = ud[2u + ud[2].z].w;\n", ""),
        ("vk_raw_a128.Load((vk_sh_w >> 2u) & 12u)", "vk_raw_a128.Load(min(pc_b5[0].z, 2147418112u))"),
        ("vk_raw_a192.Load(1520u + (vk_sh_w & 12u))", "vk_raw_a192.Load(1520u + min(pc_b5[1].y, 2147418112u))"),
        ("uint _3207 = (vk_sh_w & 3u) << 2u;", "uint _3207 = min(pc_b5[2].x, 2147418112u);"),
    ]:
        assert src.count(old) == 1, f"lmb pc anchor: {old!r}"
        src = src.replace(old, new, 1)

    def at(bank, dword):
        return f"pc_b{bank}[{dword >> 2}].{'xyzw'[dword & 3]}"

    views = []
    for name, dword in LMB_PC_RAW.items():
        src, n = re.subn(rf"ByteAddressBuffer vk_raw_{name}\s*: register\(t\d+, space1\);", f"#define vk_raw_{name} pc_ByteAddressBuffer({at(5, dword)})", src)
        assert n == 1
        views.append((5, dword, LMB_PC_KINDS["ByteAddressBuffer"]))
    decl = re.compile(r"(\w+)<float4>\s+vk_([ab]\d+)\s*: register\(t\d+, space2\);")
    types = {name: ty for ty, name in decl.findall(src)}
    static = has_nmb and not (has_dm or has_mlut or has_noise)
    order = LMB_PC_STATIC_NMB if static else sorted([*types, "b896"], key=lambda n: (n[0], int(n[1:])))
    place = {}
    for i, name in enumerate(order):
        place[name] = (0x54, i) if static else (4, i) if i < 8 else (5, i + 1)
    assert set(place) - {"b896"} == set(types)

    def bind(m):
        ty, name = m.groups()
        bank, i = place[name]
        views.append((bank, i, LMB_PC_KINDS[ty]))
        return f"{ty}<float4> vk_{name} : register(t{i}, space4);" if static else f"#define vk_{name} pc_{ty}({at(bank, i)})"

    src = decl.sub(bind, src)
    code = re.sub(r"//[^\n]*", "", src)
    assert not re.search(r"ud\[|vk_sh_w|space[12]\b", code)
    return src, lmb_pc_fingerprint(views)


def transform_pq_lmb_pc(src: str):
    """PQ 6c948c6e/76cf2130 HLSL -> LMB 0.9+ PC bindless ABI. Returns (hlsl, layout fingerprint)."""
    src = transform_pq_vodka(src)
    for old, new in [
        ("SamplerState _s0 : register(s0, space0);", "SamplerState _s0 : register(s2, space0);"),
        ("cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n",
         "cbuffer PcInline  : register(b4, space0) { uint4 pc_b4[3]; };\ncbuffer PcPassIds : register(b5, space0) { uint4 pc_b5[1]; };\n" + LMB_PC_HELPERS),
        ("register(b128, space1)", "register(b0, space0)"),
        ("register(b129, space1)", "register(b1, space0)"),
        ("ByteAddressBuffer      vk_cb0  : register(t128, space1);", "#define vk_cb0 pc_ByteAddressBuffer(pc_b5[0].x)"),
        ("Texture2DArray<float4> vk_bn   : register(t0, space2);", "#define vk_bn pc_Texture2DArray(pc_b4[0].x)"),
        ("Texture2D<float4>      vk_src  : register(t1, space2);", "#define vk_src pc_Texture2D(pc_b4[0].y)"),
        ("    // Words 9 and 10 are the raw-view shifts and a zero added to rows: in that order in vodka and tequila, swapped in\n"
         "    // Darner and Suspect Native. One of the two is always 0, so this reads either.\n"
         "    uint4 vk_sh = ud[2u + min(ud[2].y, ud[2].z)];\n"
         "    uint cb0_base = ((vk_sh.y | vk_sh.z) & 3u) << 2u;", "    uint cb0_base = min(pc_b5[0].z, 2147418112u);"),
    ]:
        assert src.count(old) == 1, f"lmb pc pq anchor: {old!r}"
        src = src.replace(old, new, 1)
    code = re.sub(r"//[^\n]*", "", src)
    assert not re.search(r"ud\[|space[12]\b", code)
    return src, lmb_pc_fingerprint([(5, 0, 11), (4, 0, 7), (4, 1, 2)])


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
        "    // Words 9 and 10 are the raw-view shifts and a zero added to rows: in that order in vodka and tequila, swapped in\n"
        "    // Darner and Suspect Native. One of the two is always 0, so this reads either.\n"
        "    uint4 vk_sh = ud[2u + min(ud[2].y, ud[2].z)];\n"
        "    uint cb0_base = ((vk_sh.y | vk_sh.z) & 3u) << 2u;",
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


# CNF 2 ABI (native root signature, everything in space100). Pixel constants are root CBVs: b10 = table B+1344, b8 = B+1280,
# b9 = B+1312, b15 = A+192, b16 = A+128 (its first dword is the value itself). Views come from the descriptor heap by ID: row
# (table offset / 32) of b2 for table B, and of b1 for the composites' A+672. In PQ and UI, b2 holds table A.
# A raw view's row is ID, stride in bits 8..23 (0 means 1), byte offset, element count (0xFFFFFFFF = unbounded); CNF returns
# 0 for reads past the end. Samplers are fixed slots of the sampler heap. Verified against all 14 programs in CNF's shaders.bin.
# The root signature is already 64 DWORDs, so the add-on's constants replace b13, which none of these programs reads.
CNF_RENODX_CBUFFER = ("cbuffer RenoDXConfig : register(b13, space50)", "cbuffer RenoDXConfig : register(b13, space100)")
CNF_KINDS = {**LMB_PC_KINDS, "CBuffer": 13, "SamplerState": 14}
CNF_SAMPLERS = {"_12": 130, "_13": 135, "_14": 142}
CNF_HELPERS = LMB_PC_HELPERS.replace("pc_", "cnf_").replace("min(id, 999999u)", "id") + (
    "SamplerState cnf_sampler(uint id) { return SamplerDescriptorHeap[id]; }\n"
    "struct CnfRaw\n{\n    uint4 row;\n    uint Load(uint off)\n    {\n"
    "        uint stride = (row.y >> 8u) & 0xFFFFu;\n"
    "        if (row.w != 0xFFFFFFFFu && off >= ((stride == 0u) ? 1u : stride) * row.w) return 0u;\n"
    "        return cnf_ByteAddressBuffer(row.x).Load(row.z + off);\n    }\n};\n"
    "CnfRaw cnf_raw(uint4 row) { CnfRaw r; r.row = row; return r; }\n"
)
# CNF sharpens the scene colour in PS_Composite itself (b10 row 85 holds the strength, 0 = off). Kept as CNF has it.
CNF_SHARPEN = """
float cnf_luma(float3 c) { return dot(c, float3(0.2125000059604644775390625f, 0.715399980545043945312500f, 0.07209999859333038330078125f)); }
float cnf_sharpen_tap(float2 uv, float exposure)
{
    float v = max(0.0f, cnf_luma(vk_b1216.SampleLevel(_12, uv, 0.0f).xyz)) * exposure;
    return sqrt(v / (v + 1.0f));
}
float3 cnf_sharpen(float3 c, float2 uv, float view_exposure)
{
    float strength = asfloat(vk_cb4[85].x);
    if (!(strength > 0.0f)) return c;
    float exposure = asfloat(cnf_a128[0].x) * view_exposure;
    float y = max(9.99999993922529029077850282192E-9f, exposure * cnf_luma(c));
    float e = sqrt(y / (y + 1.0f));
    if (!(e < 0.980000019073486328125f)) return c;
    float k = saturate((0.980000019073486328125f - e) * 8.0f) * strength;
    float2 texel = asfloat(vk_cb2659[4].xy);
    float4 taps = float4(cnf_sharpen_tap(float2(uv.x - texel.x, uv.y), exposure), cnf_sharpen_tap(float2(uv.x + texel.x, uv.y), exposure),
                         cnf_sharpen_tap(float2(uv.x, uv.y - texel.y), exposure), cnf_sharpen_tap(float2(uv.x, uv.y + texel.y), exposure));
    float lo = min(e, min(min(taps.x, taps.y), min(taps.z, taps.w)));
    float hi = max(e, max(max(taps.x, taps.y), max(taps.z, taps.w)));
    float range = k * 0.100000001490116119384765625f * (hi - lo);
    float v = e + (e - dot(taps, 0.25f)) * k;
    v = min(max(v, max(e * 0.5f, lo - range)), hi + range);
    v = clamp(v, 0.0f, 0.980000019073486328125f);
    float t = v * v;
    return c * (t / ((1.0f - t) * y));
}
"""


def cnf_replace(src: str, pairs) -> str:
    for old, new in pairs:
        assert src.count(old) == 1, f"cnf anchor: {old!r}"
        src = src.replace(old, new, 1)
    return src


def cnf_cbvs(regs):
    return [(0x52, r, CNF_KINDS["CBuffer"]) for r in regs]


def transform_composite_cnf(src: str, has_dm: bool, has_nmb: bool, has_mlut: bool, has_noise: bool):
    """Classic PS_Composite HLSL -> CNF 2 ABI. Returns (hlsl, layout fingerprint)."""
    src = transform_composite_vodka(src, has_dm, has_nmb, has_mlut, has_noise, has_vignette_lut=True)
    uv = "rdx_dm_uv" if has_dm else "float2(TEXCOORD.x, TEXCOORD.y)"
    scene = f"    float4 _760 = vk_b1216.Sample(_13, {uv});\n"
    src = cnf_replace(src, [
        ("cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n",
         "cbuffer CnfTableA : register(b1, space100) { uint4 cnf_a[4096]; };\n"
         "cbuffer CnfTableB : register(b2, space100) { uint4 cnf_b[4096]; };\n"
         "cbuffer CnfA192   : register(b15, space100) { uint4 cnf_a192[4096]; };\n"
         "cbuffer CnfA128   : register(b16, space100) { uint4 cnf_a128[4096]; };\n" + CNF_HELPERS),
        CNF_RENODX_CBUFFER,
        ("register(b128, space1)", "register(b10, space100)"),
        ("register(b129, space1)", "register(b8, space100)"),
        ("register(b130, space1)", "register(b9, space100)"),
        ("ByteAddressBuffer vk_raw_b96  : register(t128, space1);\n", "#define vk_raw_b96 cnf_raw(cnf_b[3])\n"),
        ("ByteAddressBuffer vk_raw_a192 : register(t129, space1);\n", ""),
        ("ByteAddressBuffer vk_raw_a128 : register(t130, space1);\n", ""),
        ("SamplerState _12 : register(s0, space0);", f"#define _12 cnf_sampler({CNF_SAMPLERS['_12']}u)"),
        ("SamplerState _13 : register(s1, space0);", f"#define _13 cnf_sampler({CNF_SAMPLERS['_13']}u)"),
        ("SamplerState _14 : register(s2, space0);", f"#define _14 cnf_sampler({CNF_SAMPLERS['_14']}u)\n" + CNF_SHARPEN),
        ("    uint vk_sh_w = ud[2u + ud[2].z].w;\n", ""),
        ("vk_raw_a128.Load((vk_sh_w >> 2u) & 12u)", "cnf_a128[0].x"),
        ("vk_raw_a192.Load(1520u + (vk_sh_w & 12u))", "cnf_a192[95].x"),
        ("uint _3207 = (vk_sh_w & 3u) << 2u;", "uint _3207 = 0u;"),
        (scene, scene + f"    _760.xyz = cnf_sharpen(_760.xyz, {uv}, TEXCOORD.z);\n"),
    ])
    if has_nmb and has_dm:  # CNF samples this layer with the same sampler in every variant
        src = cnf_replace(src, [("vk_b320.SampleLevel(_13,", "vk_b320.SampleLevel(_14,")])

    views = [(2, 3 * 4, CNF_KINDS["ByteAddressBuffer"])] + cnf_cbvs([1, 2, 8, 9, 10, 15, 16])
    views += [(0x53, slot, CNF_KINDS["SamplerState"]) for slot in CNF_SAMPLERS.values()]

    def bind(m):
        ty, table, off = m[1], m[2], int(m[3])
        assert off % 32 == 0
        views.append((1 if table == "a" else 2, off // 32 * 4, CNF_KINDS[ty]))
        return f"#define vk_{table}{off} cnf_{ty}(cnf_{table}[{off // 32}].x)"

    src = re.sub(r"(\w+)<float4>\s+vk_([ab])(\d+)\s*: register\(t\d+, space2\);", bind, src)
    code = re.sub(r"//[^\n]*", "", src)
    assert not re.search(r"ud\[|vk_sh_w|space(0|1|2|50)\b|register\([ts]", code)
    return src, lmb_pc_fingerprint(views)


def transform_pq_cnf(src: str):
    """PQ 6c948c6e/76cf2130 HLSL -> CNF 2 ABI. Returns (hlsl, layout fingerprint)."""
    src = cnf_replace(transform_pq_vodka(src), [
        ("SamplerState _s0 : register(s0, space0);", "#define _s0 cnf_sampler(130u)"),
        ("cbuffer UserData : register(b0, space0) { uint4 ud[3]; };\n",
         "cbuffer CnfTableA : register(b2, space100) { uint4 cnf_a[4096]; };\n" + CNF_HELPERS),
        CNF_RENODX_CBUFFER,
        ("register(b128, space1)", "register(b8, space100)"),
        ("register(b129, space1)", "register(b9, space100)"),
        ("ByteAddressBuffer      vk_cb0  : register(t128, space1);", "#define vk_cb0 cnf_raw(cnf_a[0])"),
        ("Texture2DArray<float4> vk_bn   : register(t0, space2);", "#define vk_bn cnf_Texture2DArray(cnf_a[1].x)"),
        ("Texture2D<float4>      vk_src  : register(t1, space2);", "#define vk_src cnf_Texture2D(cnf_a[2].x)"),
        ("    // Words 9 and 10 are the raw-view shifts and a zero added to rows: in that order in vodka and tequila, swapped in\n"
         "    // Darner and Suspect Native. One of the two is always 0, so this reads either.\n"
         "    uint4 vk_sh = ud[2u + min(ud[2].y, ud[2].z)];\n"
         "    uint cb0_base = ((vk_sh.y | vk_sh.z) & 3u) << 2u;", "    uint cb0_base = 0u;"),
    ])
    code = re.sub(r"//[^\n]*", "", src)
    assert not re.search(r"ud\[|space(0|1|2|50)\b|register\([ts]", code)
    return src, lmb_pc_fingerprint([(2, 0, 11), (2, 4, 7), (2, 8, 2), (0x53, 130, 14)] + cnf_cbvs([2, 8, 9]))


def transform_ui_cnf(src: str):
    """HDR UI 886e627b/6cf64d35 HLSL -> CNF 2 ABI. Returns (hlsl, layout fingerprint)."""
    src = cnf_replace(transform_ui_vodka(src), [
        ("SamplerState _s0 : register(s0, space0);", "#define _s0 cnf_sampler(130u)"),
        ("cbuffer VkCB1 : register(b128, space1)",
         "cbuffer CnfTableA : register(b2, space100) { uint4 cnf_a[4096]; };\n" + CNF_HELPERS + "cbuffer VkCB1 : register(b8, space100)"),
        CNF_RENODX_CBUFFER,
        ("register(b129, space1)", "register(b9, space100)"),
        ("Texture2DArray<float4> vk_bn  : register(t0, space2);", "#define vk_bn cnf_Texture2DArray(cnf_a[0].x)"),
        ("Texture2D<float4>      vk_src : register(t1, space2);", "#define vk_src cnf_Texture2D(cnf_a[1].x)"),
    ])
    code = re.sub(r"//[^\n]*", "", src)
    assert not re.search(r"ud\[|space(0|1|2|50)\b|register\([ts]", code)
    return src, lmb_pc_fingerprint([(2, 0, 7), (2, 4, 2), (0x53, 130, 14)] + cnf_cbvs([2, 8, 9]))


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
lmb_pc_layouts = []
cnf_layouts = []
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
    compiled[sym + "Tequila"] = compile_hlsl(transform_composite_vodka(hlsl, has_dm, has_nmb, has_mlut, has_noise, has_vignette_lut=True), fname + "_tequila")
    all_syms.append(sym + "Tequila")
    pc_hlsl, pc_print = transform_composite_lmb_pc(hlsl, has_dm, has_nmb, has_mlut, has_noise)
    compiled[sym + "LmbPc"] = compile_hlsl(pc_hlsl, fname + "_lmbpc")
    all_syms.append(sym + "LmbPc")
    lmb_pc_layouts.append((pc_print, has_dm | has_nmb << 1 | has_mlut << 2 | has_noise << 3, sym))
    cnf_hlsl, cnf_print = transform_composite_cnf(hlsl, has_dm, has_nmb, has_mlut, has_noise)
    compiled[sym + "Cnf"] = compile_hlsl(cnf_hlsl, fname + "_cnf")
    all_syms.append(sym + "Cnf")
    cnf_layouts.append((cnf_print, has_dm | has_nmb << 1 | has_mlut << 2 | has_noise << 3, sym))
assert len({p for p, _, _ in lmb_pc_layouts}) == 12, "LMB PC layouts are not distinct"
assert len({p for p, _, _ in cnf_layouts}) == 12, "CNF layouts are not distinct"

compiled["kRenoDxPq6c94"] = compile_hlsl(PQ_6C94_HLSL, "6c948c6e56430fb7_renodx")
compiled["kRenoDxPq6c94Uldc"] = compile_hlsl(transform_pq_abi(PQ_6C94_HLSL, "uldc"), "6c948c6e56430fb7_renodx_uldc")
compiled["kRenoDxPq6c94LmbT252"] = compile_hlsl(transform_pq_abi(PQ_6C94_HLSL, "lmb_t252"), "6c948c6e56430fb7_renodx_lmbt252")
compiled["kRenoDxPq6c94Vodka"] = compile_hlsl(transform_pq_vodka(PQ_6C94_HLSL), "6c948c6e56430fb7_renodx_vodka")
pc_hlsl, pc_pq_print = transform_pq_lmb_pc(PQ_6C94_HLSL)
compiled["kRenoDxPq6c94LmbPc"] = compile_hlsl(pc_hlsl, "6c948c6e56430fb7_renodx_lmbpc")
cnf_hlsl, cnf_pq_print = transform_pq_cnf(PQ_6C94_HLSL)
compiled["kRenoDxPq6c94Cnf"] = compile_hlsl(cnf_hlsl, "6c948c6e56430fb7_renodx_cnf")
compiled["kRenoDxUi886e"] = compile_hlsl(UI_886E_HLSL, "886e627be0526323_renodx")
compiled["kRenoDxUi886eUldc"] = compile_hlsl(transform_ui_abi(UI_886E_HLSL, "uldc"), "886e627be0526323_renodx_uldc")
compiled["kRenoDxUi886eLmbT252"] = compile_hlsl(transform_ui_abi(UI_886E_HLSL, "lmb_t252"), "886e627be0526323_renodx_lmbt252")
compiled["kRenoDxUi886eVodka"] = compile_hlsl(transform_ui_vodka(UI_886E_HLSL), "886e627be0526323_renodx_vodka")
cnf_hlsl, cnf_ui_print = transform_ui_cnf(UI_886E_HLSL)
compiled["kRenoDxUi886eCnf"] = compile_hlsl(cnf_hlsl, "886e627be0526323_renodx_cnf")
all_syms.extend([
    "kRenoDxPq6c94", "kRenoDxPq6c94Uldc", "kRenoDxPq6c94LmbT252", "kRenoDxPq6c94Vodka", "kRenoDxPq6c94LmbPc", "kRenoDxPq6c94Cnf",
    "kRenoDxUi886e", "kRenoDxUi886eUldc", "kRenoDxUi886eLmbT252", "kRenoDxUi886eVodka", "kRenoDxUi886eCnf",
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
    f.write("// LMB 0.9+ PC bindless: fingerprint of each program's view IDs (bank, dword, kind), see lmb_pc_fingerprint()\n")
    f.write("struct LmbPcLayout { uint64_t fingerprint; uint8_t variant_flags; };\n")
    f.write("static constexpr LmbPcLayout kLmbPcCompositeLayouts[12] = {\n")
    for pc_print, flags, sym in lmb_pc_layouts:
        f.write(f"    {{0x{pc_print:016X}ULL, {flags}u}}, // {sym}\n")
    f.write(f"}};\nstatic constexpr uint64_t kLmbPcPqLayout = 0x{pc_pq_print:016X}ULL;\n\n")
    f.write("// CNF 2: fingerprint of each program's constants, views and samplers, computed the same way; see transform_composite_cnf()\n")
    f.write("static constexpr LmbPcLayout kCnfCompositeLayouts[12] = {\n")
    for cnf_print, flags, sym in cnf_layouts:
        f.write(f"    {{0x{cnf_print:016X}ULL, {flags}u}}, // {sym}\n")
    f.write(f"}};\nstatic constexpr uint64_t kCnfPqLayout = 0x{cnf_pq_print:016X}ULL;\n")
    f.write(f"static constexpr uint64_t kCnfUiLayout = 0x{cnf_ui_print:016X}ULL;\n\n")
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
