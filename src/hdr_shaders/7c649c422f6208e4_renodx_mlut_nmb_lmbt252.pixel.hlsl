// 7c649c422f6208e4, pixel: the final picture's full-screen pass: one triangle (vertex
// program 7affbd5bbaa830f3, which stays the translation) over the 3840x2160 output, no depth test, no blend.
// What the values mean is not read here; the arithmetic is the translation's, which is the console's.
//
// What it reads. User data dword 8 is table A (root parameter 0), dword 9 table B (root parameter 1). The
// program's constants are in the constant view at table B +0x540 (console s[52:55], s_load_dwordx4 at 0x70,
// kept for the whole program; "row 0xNNN" below is its 16 bytes at 0xNNN); B +0x500 (s[60:63], 0x114; read
// at 0x1360, 0x1580) and B +0x520 (0xaf8; read at 0xb40) are two more constant views. Textures: B +0x400
// (0xec), +0x4c0 (0x170), +0x80 at the texels (2, 0), (3, 0), (4, 0) (0x184, 0x2b0, 0x9fc), +0x480 (0x4e8),
// +0x100 (0x5f4), +0x1c0 1-D (0x714, 0x86c), +0x4a0 3-D (0xa8c), +0x3a0 (0xa98), +0x4e0 (0xbbc), +0x2c0 1-D
// (0xcfc, 0xd90, 0xe20), +0x240 3-D (0xeb4), +0x300 3-D (0xf20), +0x460 (0xf94), +0xc0 3-D (0xfd0), +0x3e0
// 3-D (0x1118), +0xa0 1-D (0x1274), +0x420 (0x1530); table A +0x2a0, a 2-D array at the pixel's x and y & 63
// and a layer (0xb5c, 0xb64, 0x1590). Buffers: B +0 and B +0x20 by format (0x558, 0x58c; 0x1130, 0x1144), and
// the raw views A +0x80 (0x50c), A +0xc0 (0xb00, 0x155c) and B +0x60 (0xec0, 0xf2c, 0xf54) by s_buffer_load.
// It writes target 0 (0x163c exp mrt0) and nothing else.
//
// The code: the translation as the game made it,
// decompiled in two steps (dxil-spirv, then SPIRV-Cross), with one change to the SPIR-V between them:
// dxil-spirv's helper for a
// first-lane read (a ballot of the lanes that are no helpers, its lowest bit, a shuffle), which SPIRV-Cross
// cannot write, is OpGroupNonUniformBroadcastFirst, written WaveReadLaneFirst, the translation's own operation.
// Variables keep the decompile's numbers; CB4(o) / CB1(o) read
// the row / dword of B +0x540 at byte o as the translation does; r<hex> is a row so read once, t<hex> the slot
// of the texture at that byte of table B.
//
// The interface is the translation's (README "The one rule"): user data b0 space0, 12 dwords (8: table A, 9:
// table B); t252 and t253 space1; the immediate samplers s0..s2; views from the heap typed as the
// translation's handles. The signature is the translation's, part for part (ISG1, OSG1, the interpolation
// modes): SV_Position (register 0, xyzw, x and y read, noperspective), TEXCOORD0 (register 1, xyzw, xyz read,
// linear), TEXCOORD1 (register 2, x, linear); SV_Target0 (register 0, xyzw). The vertex program's outputs are
// SV_Position, TEXCOORD0 and TEXCOORD1 at the same registers and masks. The outputs are 32-bit floats, as the
// translation's: the console packs them to f16 rounding toward zero (0x1634 v_cvt_pkrtz_f16_f32); the host's
// output merger converts the 32-bit value to the target's format.
//
// No wave operation. The console's twelve v_readfirstlane are each lane's own value: each reads a value that
// is the same in every lane, written under the EXEC the read runs under (whole-quad mode from 0x20; the only
// narrower EXEC before 0x5bc is 0x470-0x4b0, which writes none of them):
// - 0x310, 0x328, 0x330, 0x348, 0x358, 0x360, 0x36c, 0x388, 0x3a8, 0x3b4: sums, products and maxima of
//   scalars (rows 0x290-0x31c, s_buffer_load at 0x100, 0x1e0 and 0xe4; dword 0x320 at 0x17c; the earlier
//   reads) and of the texels
//   (2, 0) and (3, 0) of B +0x80 (image_load at 0x184 and 0x2b0: address the literal v6 = 2 and 3 at 0x168 and
//   0x2a0, descriptor s[44:51]);
// - 0x5b4, 0x5bc: element 0 of the buffer at B +0 (buffer_load_format_x / _xy at 0x558, 0x58c: offset 0,
//   descriptor s[68:71]) or the dwords 0x3e8, 0x3ec, on dword 0x410 (s[8:9], 0x14c; the scalar branches at
//   0x554 and 0x588), through v_max_f32 clamp (0x57c, 0x5ac).
// The branch at 0x5c8 on the last two is each lane's own. Nothing depends on the host's wave width.
//
// Reads. Each list word, slot, handle and constant is read once, a local, at the first point that has its
// offset and dominates every use; the tables' lists do not change within a draw (larp-gpu draw.rs,
// table_lists), and the program writes no memory. The translation read B +0x540's list word and made its handle
// in each of 35 blocks; here once (cb), as the console keeps s[52:55]. Read at several places and here once:
// - rows 0x510 (0x9c, 0xbfc), 0x500 (0xb8 and 0xc5c, both where 0x514 is not 0), 0x260 (0x40c, 0x8d8), 0x3c0
//   (0x9c0, 0xa1c), 0x520 (0xb18, 0xbfc); 0x540 (0xc90, 0xd24, 0xdb8, three per-lane branches) at the top of the
//   branch on 0x500 (0xc50); row 0x400, or row 0x380 and dword 0x390, on 0x410 at the top of the branch at 0x5c8
//   (0x640, 0x6b8-0x728, 0x7a4, 0x810-0x880; 0x664-0x670, 0x7d0-0x7dc), every path of which reads them;
// - the list words of B +0x540, A +0xc0, A +0x2a0 and B +0x500 at the top; B +0x80 where 0x184 reads it, its
//   descriptor (0x58) serving 0x9fc too;
//   B +0x1c0 where 0x410 is not 0 and 0x40c is 0, both its samples' condition; B +0x2c0 at the top of the
//   branch on 0x500, its three samples in per-lane branches; B +0x60 and its shift once, before the test at
//   0xec0-0xed0;
// - element 0 of the buffer at B +0 (0x558 and 0x58c read it twice) and the dword 0x5f0 of A +0xc0 (0xb00,
//   0x155c).
// Computed once: the falloff from rows 0x250, 0x270 and 0x280 (0x424-0x4b0, again at 0x8f8-0x984 with the same
// operands), where 0x26c is not 0, which both uses test. Its two arms under EXEC (0x470 v_cmpx_gt_f32 1.0,
// 0x484 the other lanes) are each lane's own branch; the translation computed both and selected.
//
// Bounds:
// - the reads of the tables' lists (t252): no bound on their offset;
// - each slot keeps min(word, 999999), and 606783 (the heap view's slot here) for a word with bit 31 set;
// - the constant views' offsets keep min(base + row, 2147483584): base is the list word << 4, which the listing
//   does not bound;
// - the raw views A +0x80, A +0xc0 and B +0x60: no bound and no wrap test on offset + shift, the offsets being
//   literals (0 at 0x50c; 0x5f0 at 0xb00 and 0x155c; 0 at 0xec0, 0x10-0x2c at 0xf2c, 0x30-0x34 at 0xf54) and
//   the shift a dword of t253 (0 to 12); the index into t253 keeps min(word, 2097151), after which its second
//   bound (2147483584) never applies;
// - the typed buffers' element indices 0 (0x558, 0x58c, 0x1130: no index) and 1 (0x1144, v7 = 1 at 0x112c):
//   literals, no bound.
//
// Arithmetic as the translation does it (larp-shader emit/lower.rs): v_mul_legacy_f32 a multiply under a
// select that gives +0 where an operand is 0; v_max_f32 / v_min_f32 with the select that orders -0 below +0;
// v_med3_f32 with its NaN test; v_fma_f32 / v_fmac_f32 mad; the clamp modifier saturate; precise kept on every
// statement that has it. The host's plain form where the form shows the two give the same value:
// - 9 v_max_f32 of a value with itself under clamp (0x4d4, 0x57c, 0x5ac, 0x744, 0x898, 0x160c-0x1624): max(x, x)
//   is x, a NaN too; saturate(x), and at 0x744 and 0x898, of a value clamped already (0x57c, 0x5ac), the value;
// - 7 v_max_f32 with a literal that is not a zero (1e-6 at 0x648, 0x7ac, 0x1324-0x1334; 1e-8 at 0xa70; 0.01
//   at 0x1448): the select for two zeros never takes; max;
// - 9 v_max_f32 of 0 and x (0x46c, 0xbec-0xbf4, 0x114c-0x1154, 0x1450, 0x1454): +0 for +-0 and a NaN, x above
//   0, +0 below; max_zero(x);
// - 3 v_med3_f32 of x, 0 and 0.5 (0x12c0-0x12d0): bounds literal and ordered; clamp(x, 0, 0.5);
// - 10 v_mul_legacy_f32 by a literal that is not a zero, where only the sign of a zero result differs and
//   nothing reads it: by -10 (0x474), 10 (0x490) and 14 (0x1050-0x1060), into exp2; by 0.96875 (0xa78), into
//   x * f + 1/64 with f = 1 / max(1e-8, y), finite; by 0.7154 (0x528, again at
//   0x9dc, one value in the translation), whose sum (0x530-0x538) is read only by
//   0.04 + x, max(1e-6, x), log2(c + x) (log2 of either zero is -inf), r * x - 10 and 1e-8 + x; by 0.5149,
//   0.2654 and 0.0248 (0x13e0-0x13f0), whose sums are read only by max(0.01, x) and max_zero.
// The operands only those forms read are gone.
//
// Not established:
// - The decompile is taken to compute what the translation computes (dxil-spirv and SPIRV-Cross); the results
//   were not compared with the translation's or the console's by running either. The compiled samples, texture
//   loads and output stores match the translation's in number.
// - No pipeline was made of this file with the translated vertex program offline (the offline check makes none);
//   the signature was compared part for part with the translation's and with 7affbd5bbaa830f3's outputs.
// - The t253 shift is taken to be 0, 4, 8 or 12 as the README states; the raw views' offsets without a bound
//   rest on it.
// - Every other legacy multiply, min/max select and median keeps the translation's form: an operand is a title
//   constant, a texture's value or one made from them, which the listing does not show finite, or not 0 where
//   the other is infinite or NaN; the sign of a zero is not shown unread. max_zero and the plain forms are taken
//   to treat a denormal as the translation's selects do.
// - v_rcp_f32, v_log_f32, v_exp_f32, v_sqrt_f32 and the conversions are the host's, which may differ from the
//   console's in the last bits and out of range; the console's fused multiply-adds are mad, which the host may
//   round as a multiply and an add; the host's samplers filter their own way; the f16 packing rounding toward
//   zero (above) is not made.
//
// Names are the decompile's; what the title calls the values is not known.

cbuffer UserData : register(b0, space0) { uint4 ud[1]; };   // LMB compact: ud[0].x=tblB, ud[0].z=tblA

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


ByteAddressBuffer _9 : register(t252, space1);    // the tables' lists of view slots

SamplerState _12 : register(s2, space0);
SamplerState _13 : register(s3, space0);
SamplerState _14 : register(s0, space0);

ByteAddressBuffer heap_bab(uint i) { ByteAddressBuffer r = ResourceDescriptorHeap[i]; return r; }
// A row (16 bytes) and a dword of the constant view cb at byte off, as the translation reads them.
#define CB4(off) asfloat(cb.Load4(min(cb_base + (off##u), 2147483584u)))
#define CB1(off) asfloat(cb.Load(min(cb_base + (off##u), 2147483584u)))
Texture2D<float4> heap_tex2d(uint i) { Texture2D<float4> r = ResourceDescriptorHeap[i]; return r; }
Buffer<float4> heap_buf(uint i) { Buffer<float4> r = ResourceDescriptorHeap[i]; return r; }
Texture1D<float4> heap_tex1d(uint i) { Texture1D<float4> r = ResourceDescriptorHeap[i]; return r; }
Texture3D<float4> heap_tex3d(uint i) { Texture3D<float4> r = ResourceDescriptorHeap[i]; return r; }
Texture2DArray<float4> heap_tex2darr(uint i) { Texture2DArray<float4> r = ResourceDescriptorHeap[i]; return r; }

// The console's v_max_f32 of 0 and x as the translation gives it: +0 for +-0 and a NaN, x above 0.
float max_zero(float x) { return x > 0.0f ? x : 0.0f; }

static float4 gl_FragCoord;
static float4 TEXCOORD;
static float TEXCOORD_1;
static float4 SV_Target;

// The translation's signature: SV_Position (register 0), TEXCOORD0 float4 (1), TEXCOORD1 float (2); SV_Target0.
struct SPIRV_Cross_Input
{
    float4 gl_FragCoord : SV_Position;
    float4 TEXCOORD : TEXCOORD0;
    float TEXCOORD_1 : TEXCOORD1;
};

struct SPIRV_Cross_Output
{
    float4 SV_Target : SV_Target0;
};

void frag_main()
{
    uint4 _498 = ud[0];
    uint rdx_hv_slot = (rdx_heap_view_slot > 0u) ? rdx_heap_view_slot : 606783u;
    uint _499 = _498.x;
    uint _502 = ((_499 >> 5u) << 2u);
    uint _515 = _498.z;
    uint _523 = (((_499 + 128u) >> 5u) << 2u);
    uint _527 = (((_515 + 672u) >> 5u) << 2u);
    uint _531 = (((_515 + 192u) >> 5u) << 2u);
    // Table B +0x540: the constant view the program reads its constants from (console s[52:55], 0x70).
    uint cb_word = _9.Load(((_499 + 1344u) >> 5u) << 2u);
    bool cb_hi = (cb_word >> 31u) != 0u;
    uint cb_base = cb_hi ? (cb_word << 4u) : 0u;
    uint cb_slot = cb_hi ? rdx_hv_slot : min((cb_word) & 0x1FFFFFFFu, 999999u);
    ByteAddressBuffer cb = heap_bab(cb_slot);
    // The list words read at more than one place, each once here, where every use is dominated:
    // table A +0xc0 (console 0xb00, 0x155c), A +0x2a0 (0xb5c, 0x1590), B +0x500 (0x1360, 0x1580).
    uint _2561 = _9.Load(_531);
    uint _2680 = min((_9.Load(_527)) & 0x1FFFFFFFu, 999999u);
    uint _4012 = _9.Load(((_499 + 1280u) >> 5u) << 2u);
    bool _4014 = (_4012 >> 31u) != 0u;
    uint _4016 = _4014 ? (_4012 << 4u) : 0u;
    uint _4018 = _4014 ? rdx_hv_slot : min((_4012) & 0x1FFFFFFFu, 999999u);
    bool rdx_is_hdr = (asuint(asfloat(heap_bab(_4018).Load4(min(_4016, 2147483584u))).w) != 0u);
    float4 r510 = CB4(1296);   // 0x510: .y 0x514 (0x9c), .w 0x51c (0xbfc)
    uint _564 = asuint(r510.y);
    bool _565 = _564 != 0u;
    uint _592;
    float4 r500 = 0.0f;        // 0x500: .x (0xb8), .yz (0xc5c, read only where _565)
    if (_564 == 0u)
    {
        _592 = 0u;
    }
    else
    {
        r500 = CB4(1280);
        _592 = (asuint(r500.x) != 0u) ? 4294967295u : 0u;
    }
    float4 _620 = CB4(784);
    float _621 = _620.x;
    float _622 = _620.y;
    float _623 = _620.z;
    float _624 = _620.w;
    float4 _647 = CB4(0);
    float _648 = _647.z;
    float4 _665 = CB4(656);
    float4 _685 = CB4(672);
    float4 _705 = CB4(688);
    float4 _725 = CB4(704);
    float _726 = _725.x;
    float _727 = _725.y;
    float _728 = _725.z;
    float _729 = _725.w;
    precise float _28 = _647.w + 1.0f;
    precise float _29 = TEXCOORD.y - _685.w;
    float _737 = saturate(_29);
    bool _738 = cb.Load(min(cb_base + 1040u, 2147483584u)) != 0u;
    precise float _30 = _726 * _737;
    precise float _31 = saturate(((_726 == 0.0f) || (_737 == 0.0f)) ? 0.0f : _30) - _705.w;
    float _744 = saturate(_31);
    precise float _32 = _28 - heap_tex2d(min((_9.Load(((_499 + 1024u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).SampleLevel(_12, float2(TEXCOORD.x, TEXCOORD.y), 0.0f).x;
    precise float _33 = 1.0f / _32;
    precise float _34 = _648 * _33;
    float _748 = ((_648 == 0.0f) || (_33 == 0.0f)) ? 0.0f : _34;
    float4 _760 = heap_tex2d(min((_9.Load(((_499 + 1216u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));
    float4 rdx_nmb = heap_tex2d(min((_9.Load(((_499 + 320u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).SampleLevel(_14, float2(TEXCOORD.x, TEXCOORD.y), 0.0f);
    _760.xyz = mad(1.0f - rdx_nmb.w, _760.xyz, rdx_nmb.xyz);
    float _761 = _760.x;
    float _762 = _760.y;
    float _763 = _760.z;
    float _769 = CB1(800);
    uint _770 = asuint(_769);
    uint _776 = min((_9.Load(_523)) & 0x1FFFFFFFu, 999999u);
    float4 _780 = heap_tex2d(_776).Load(int3(uint2(2u, 0u), 0u));
    float _781 = _780.x;
    float _782 = _780.y;
    float _783 = _780.z;
    precise float _35 = _727 * TEXCOORD.y;
    precise float _36 = _665.w + saturate(((_727 == 0.0f) || (TEXCOORD.y == 0.0f)) ? 0.0f : _35);
    float _789 = saturate(_36);
    float _790 = mad(_728, _781, _665.x);
    uint _791 = asuint(_790);
    float _792 = mad(_728, _781, _665.y);
    uint _793 = asuint(_792);
    float _794 = mad(_728, _781, _665.z);
    uint _795 = asuint(_794);
    float _796 = mad(_729, _782, _685.y);
    uint _797 = asuint(_796);
    float _804 = (((_770 | _791) & 2147483647u) == 0u) ? asfloat(_770 & _791) : max(_769, _790);
    float _811 = (((_770 | _793) & 2147483647u) == 0u) ? asfloat(_770 & _793) : max(_769, _792);
    float _818 = (((_770 | _795) & 2147483647u) == 0u) ? asfloat(_770 & _795) : max(_769, _794);
    float _819 = mad(_729, _782, _685.x);
    uint _820 = asuint(_819);
    float _821 = mad(_729, _782, _685.z);
    uint _822 = asuint(_821);
    float4 _838 = CB4(720);
    float _839 = _838.x;
    float4 _858 = CB4(736);
    float4 _878 = CB4(752);
    float4 _898 = CB4(768);
    float _900 = _898.y;
    float _901 = _898.z;
    float _902 = _898.w;
    float _909 = (((_770 | _797) & 2147483647u) == 0u) ? asfloat(_770 & _797) : max(_769, _796);
    float _916 = (((_770 | _820) & 2147483647u) == 0u) ? asfloat(_770 & _820) : max(_769, _819);
    float _923 = (((_770 | _822) & 2147483647u) == 0u) ? asfloat(_770 & _822) : max(_769, _821);
    float _924 = mad(_839, _783, _705.x);
    uint _925 = asuint(_924);
    float _926 = mad(_839, _783, _705.y);
    uint _927 = asuint(_926);
    float _928 = mad(_839, _783, _705.z);
    uint _929 = asuint(_928);
    float _936 = (((_770 | _925) & 2147483647u) == 0u) ? asfloat(_770 & _925) : max(_769, _924);
    float _943 = (((_770 | _927) & 2147483647u) == 0u) ? asfloat(_770 & _927) : max(_769, _926);
    float _950 = (((_770 | _929) & 2147483647u) == 0u) ? asfloat(_770 & _929) : max(_769, _928);
    precise float _37 = _936 + _804;
    precise float _38 = _943 + _811;
    precise float _39 = _950 + _818;
    precise float _40 = (-0.0f) - _916;
    precise float _41 = (-0.0f) - _909;
    precise float _42 = (-0.0f) - _923;
    float _954 = mad(_623, mad(_37, 0.5f, _40), _916);
    float _955 = mad(_623, mad(_38, 0.5f, _41), _909);
    float _956 = mad(_623, mad(_39, 0.5f, _42), _923);
    precise float _43 = _954 - _804;
    precise float _44 = _955 - _811;
    precise float _45 = _956 - _818;
    precise float _46 = _950 - _956;
    float _957 = mad(_43, _789, _804);
    float _958 = mad(_44, _789, _811);
    float _959 = mad(_45, _789, _818);
    precise float _47 = _936 - _954;
    precise float _48 = _943 - _955;
    precise float _49 = mad(_46, _744, _956) - _959;
    precise float _50 = TEXCOORD.x - _878.x;
    float _963 = saturate(_50);
    precise float _51 = mad(_47, _744, _954) - _957;
    precise float _52 = mad(_48, _744, _955) - _958;
    float _964 = mad(_49, TEXCOORD.y, _959);
    precise float _53 = _900 * _963;
    float _970 = mad(_51, TEXCOORD.y, _957);
    float _971 = mad(_52, TEXCOORD.y, _958);
    precise float _54 = saturate(((_900 == 0.0f) || (_963 == 0.0f)) ? 0.0f : _53) - _898.x;
    float _972 = saturate(_54);
    float4 _974 = heap_tex2d(_776).Load(int3(uint2(3u, 0u), 0u));
    float _975 = _974.x;
    float _976 = _974.y;
    float _977 = _974.z;
    precise float _55 = _901 * TEXCOORD.x;
    precise float _56 = _858.x + saturate(((_901 == 0.0f) || (TEXCOORD.x == 0.0f)) ? 0.0f : _55);
    float _983 = saturate(_56);
    float _984 = mad(_622, _977, _878.y);
    uint _985 = asuint(_984);
    float _986 = mad(_902, _975, _838.y);
    uint _987 = asuint(_986);
    float _988 = mad(_622, _977, _878.z);
    uint _989 = asuint(_988);
    float _990 = mad(_622, _977, _878.w);
    uint _991 = asuint(_990);
    float _992 = mad(_902, _975, _838.z);
    uint _993 = asuint(_992);
    uint _1001 = asuint((((_770 | _985) & 2147483647u) == 0u) ? asfloat(_770 & _985) : max(_769, _984));
    float _1008 = (((_770 | _987) & 2147483647u) == 0u) ? asfloat(_770 & _987) : max(_769, _986);
    float _1009 = mad(_621, _976, _858.y);
    uint _1010 = asuint(_1009);
    uint _1018 = asuint((((_770 | _991) & 2147483647u) == 0u) ? asfloat(_770 & _991) : max(_769, _990));
    float _1019 = mad(_621, _976, _858.z);
    uint _1020 = asuint(_1019);
    uint _1032 = asuint((((_770 | _989) & 2147483647u) == 0u) ? asfloat(_770 & _989) : max(_769, _988));
    float _1033 = mad(_902, _975, _838.w);
    uint _1034 = asuint(_1033);
    float _1035 = mad(_621, _976, _858.w);
    uint _1036 = asuint(_1035);
    float _1046 = (((_770 | _993) & 2147483647u) == 0u) ? asfloat(_770 & _993) : max(_769, _992);
    float _1050 = asfloat(_1001);
    precise float _57 = _1050 + _1008;
    uint _1051 = asuint(_57);
    float _1058 = (((_770 | _1034) & 2147483647u) == 0u) ? asfloat(_770 & _1034) : max(_769, _1033);
    float _1065 = (((_770 | _1010) & 2147483647u) == 0u) ? asfloat(_770 & _1010) : max(_769, _1009);
    float _1072 = (((_770 | _1020) & 2147483647u) == 0u) ? asfloat(_770 & _1020) : max(_769, _1019);
    float _1079 = (((_770 | _1036) & 2147483647u) == 0u) ? asfloat(_770 & _1036) : max(_769, _1035);
    float _1083 = asfloat(_1032);
    precise float _58 = _1083 + _1046;
    uint _1084 = asuint(_58);
    float2 _1094 = CB4(80).xy;
    float _1095 = _1094.x;
    float _1101 = asfloat(_1018);
    precise float _59 = _1101 + _1058;
    uint _1102 = asuint(_59);
    precise float _60 = (-0.0f) - _1065;
    uint _1108 = asuint(mad(asfloat(_1051), 0.5f, _60));
    precise float _61 = (-0.0f) - _1072;
    uint _1114 = asuint(mad(asfloat(_1084), 0.5f, _61));
    float _1117 = mad(asfloat(_1108), _624, _1065);
    precise float _62 = (-0.0f) - _1079;
    float _1123 = mad(_624, mad(asfloat(_1102), 0.5f, _62), _1079);
    precise float _63 = _1117 - _1008;
    uint _1124 = asuint(_63);
    float _1126 = mad(asfloat(_1114), _624, _1072);
    precise float _64 = _1101 - _1123;
    precise float _65 = _1126 - _1046;
    uint _1130 = asuint(_65);
    float _1132 = mad(asfloat(_1124), _983, _1008);
    precise float _66 = _1123 - _1058;
    float _1136 = mad(_66, _983, _1058);
    precise float _67 = _1083 - _1126;
    float _1138 = mad(asfloat(_1130), _983, _1046);
    precise float _68 = _1050 - _1117;
    precise float _69 = mad(_64, _972, _1123) - _1136;
    precise float _70 = mad(_67, _972, _1126) - _1138;
    precise float _71 = mad(_68, _972, _1117) - _1132;
    float _1142 = mad(_69, TEXCOORD.x, _1136);
    float _1143 = mad(_70, TEXCOORD.x, _1138);
    float _1144 = mad(_71, TEXCOORD.x, _1132);
    precise float _72 = _970 * _761;
    float _1148 = ((_970 == 0.0f) || (_761 == 0.0f)) ? 0.0f : _72;
    precise float _73 = _971 * _762;
    float _1152 = ((_971 == 0.0f) || (_762 == 0.0f)) ? 0.0f : _73;
    precise float _74 = _1148 * _1144;
    float _1156 = ((_1148 == 0.0f) || (_1144 == 0.0f)) ? 0.0f : _74;
    precise float _75 = _1152 * _1143;
    float _1161 = ((_1152 == 0.0f) || (_1143 == 0.0f)) ? 0.0f : _75;
    precise float _76 = _964 * _763;
    float _1166 = ((_964 == 0.0f) || (_763 == 0.0f)) ? 0.0f : _76;
    precise float _77 = _1166 * _1142;
    float _1170 = ((_1166 == 0.0f) || (_1142 == 0.0f)) ? 0.0f : _77;
    uint rdx_strip_mask = uint(rdx_ui_flags + 0.5f);
    if ((rdx_strip_mask & 1u) != 0u) { _1156 = _761; _1161 = _762; _1170 = _763; }
    // Row 0x260 (.w 0x26c: console 0x40c, 0x8d8) and the falloff from rows 0x250, 0x270 and 0x280 that the
    // console computes twice with the same operands (0x424-0x4b0 and 0x8f8-0x984): once, here, where 0x26c is
    // not 0 (both uses test it). The console's two arms under EXEC (0x470 v_cmpx_gt_f32 1.0, 0x484 the other
    // lanes) are each lane's own branch.
    float4 _2181 = CB4(608);
    float _2185 = _2181.w;
    uint _1336 = 0u;
    if (asuint(_2185) != 0u)
    {
        float4 _1228 = CB4(592);
        float _1231 = _1228.z;
        float _1232 = _1228.w;
        float4 _1248 = CB4(624);
        float _1249 = _1248.x;
        float _1251 = _1248.z;
        float4 _1262 = CB4(640);
        float _1264 = _1262.w;
        precise float _78 = TEXCOORD.x - _1228.x;
        precise float _79 = TEXCOORD.y - _1228.y;
        precise float _80 = _1251 * _78;
        bool _1266 = _78 == 0.0f;
        precise float _81 = _1249 * _78;
        float _1272 = mad(_1248.w, _79, ((_1251 == 0.0f) || _1266) ? 0.0f : _80);
        float _1273 = mad(_1248.y, _79, ((_1249 == 0.0f) || _1266) ? 0.0f : _81);
        precise float _82 = _1232 * _1272;
        float _1277 = ((_1232 == 0.0f) || (_1272 == 0.0f)) ? 0.0f : _82;
        precise float _83 = _1231 * _1273;
        float _1281 = ((_1231 == 0.0f) || (_1273 == 0.0f)) ? 0.0f : _83;
        precise float _84 = (-0.0f) - _1262.x;
        float _1283 = mad(_1281, _1281, mad(_1277, _1277, _84));
        precise float _85 = _1264 * _1283;
        float _1288 = ((_1264 == 0.0f) || (_1283 == 0.0f)) ? 0.0f : _85;
        float _1293 = max_zero(_1288);
        float _1330;
        if (1.0f > _1293)
        {
            precise float _86 = (-10.0f) * _1293;
            precise float _87 = 1.0f - exp2(_86);
            _1330 = _87;
        }
        else
        {
            precise float _88 = (-2.0f) + _1293;
            precise float _89 = (-1.0f) + _1293;
            precise float _90 = 10.0f * _88;
            precise float _91 = 0.9980499744415283203125f + ((0.0f < _89) ? exp2(_90) : 0.0f);
            _1330 = _91;
        }
        precise float _92 = _2185 * _1330;
        _1336 = asuint(((_2185 == 0.0f) || (_1330 == 0.0f)) ? 0.0f : _92);
    }
    uint _1370;
    uint _1371;
    uint _1372;
    if (asuint(_1095) == 0u)
    {
        _1370 = asuint(_1156);
        _1371 = asuint(_1170);
        _1372 = asuint(_1161);
    }
    else
    {
        float _1349 = asfloat(_1336);
        float _1356 = saturate(mad(saturate(_1349), _1094.y, _1095));
        float4 _1359 = heap_tex2d(min((_9.Load(((_499 + 1152u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));
        precise float _93 = _1359.x - _1156;
        precise float _94 = _1359.y - _1161;
        precise float _95 = _1359.z - _1170;
        _1370 = asuint(mad(_93, _1356, _1156));
        _1371 = asuint(mad(_95, _1356, _1170));
        _1372 = asuint(mad(_94, _1356, _1161));
    }
    uint _1377 = _9.Load(((_515 + 128u) >> 5u) << 2u);
    bool rdx_a128_hi = (_1377 >> 31u) != 0u;
    uint _1378 = rdx_a128_hi ? rdx_hv_slot : min((_1377) & 0x1FFFFFFFu, 999999u);
    uint rdx_a128_off = min(rdx_a128_hi ? (_1377 << 4u) : ((_1377 >> 27u) & 12u), 2147483584u);
    float _1392 = asfloat(heap_bab(_1378).Load(rdx_a128_off));
    float _1393 = asfloat(_1372);
    precise float _96 = _1392 * _1393;
    bool _1394 = _1392 == 0.0f;
    float _1397 = (_1394 || (_1393 == 0.0f)) ? 0.0f : _96;
    float _1399 = asfloat(_1370);
    precise float _97 = _1392 * _1399;
    float _1402 = (_1394 || (_1399 == 0.0f)) ? 0.0f : _97;
    float _1404 = asfloat(_1371);
    precise float _98 = _1392 * _1404;
    float _1407 = (_1394 || (_1404 == 0.0f)) ? 0.0f : _98;
    precise float _99 = 0.7153999805450439453125f * _1397;
    float _1412 = mad(0.07209999859333038330078125f, _1407, mad(0.2125000059604644775390625f, _1402, _99));
    precise float _100 = 0.039999999105930328369140625f + _1412;
    precise float _101 = 1.0f / _100;
    precise float _102 = 0.039999999105930328369140625f * _101;
    // Element 0 of the buffer at table B +0 (console 0x558 .x, 0x58c .xy: the same element twice) or row 0x3e0
    // (.z 0x3e8 at 0x564, .w 0x3ec at 0x598), on 0x410 (_738): one read.
    uint _1453;
    uint _1498;
    if (_738)
    {
        float4 b0 = heap_buf(min((_9.Load(_502)) & 0x1FFFFFFFu, 999999u)).Load(0u);
        _1453 = asuint(b0.x);
        _1498 = asuint(b0.y);
    }
    else
    {
        float4 r3e0 = CB4(992);
        _1453 = asuint(r3e0.z);
        _1498 = asuint(r3e0.w);
    }
    float _1454 = asfloat(_1453);
    float _1459 = saturate(_1454);
    uint _1460 = asuint(_1459);
    float _1499 = asfloat(_1498);
    float _1504 = saturate(_1499);
    uint _1505 = asuint(_1504);
    uint _2153;
    if (((_1505) | (_1460)) == 0u)
    {
        _2153 = asuint(TEXCOORD.z);
    }
    else
    {
        // Row 0x400 where 0x410 is not 0 (_738), else row 0x380 and dword 0x390: each read at two places of this
        // branch (0x640, 0x6b8-0x734, 0x7a4, 0x810-0x88c; 0x664-0x678, 0x7d0-0x7f8), once here. The list word of
        // the 1-D texture at table B +0x1c0 (console 0x6a8), sampled at 0x714 and 0x86c where 0x40c is 0, once.
        uint _1707 = (((_499 + 448u) >> 5u) << 2u);
        float4 r400 = 0.0f;
        float4 r380 = 0.0f;
        float r390 = 0.0f;
        uint t1c0 = 0u;
        if (_738)
        {
            r400 = CB4(1024);
            if (asuint(r400.w) == 0u)
            {
                t1c0 = min((_9.Load(_1707)) & 0x1FFFFFFFu, 999999u);
            }
        }
        else
        {
            r380 = CB4(896);
            r390 = CB1(912);
        }
        float4 _1532 = heap_tex2d(min((_9.Load(((_499 + 256u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));
        float _1533 = _1532.x;
        float _1534 = _1532.y;
        float _1535 = _1532.z;
        float3 _1558 = CB4(1072).xyz;
        float _1559 = _1558.y;
        float _1561 = _1558.z;
        precise float _103 = _1392 * _1534;
        float _1565 = (_1394 || (_1534 == 0.0f)) ? 0.0f : _103;
        precise float _104 = _1392 * _1533;
        precise float _105 = _1392 * _1535;
        precise float _106 = 0.7153999805450439453125f * _1565;
        float _1575 = mad(0.07209999859333038330078125f, (_1394 || (_1535 == 0.0f)) ? 0.0f : _105, mad(0.2125000059604644775390625f, (_1394 || (_1533 == 0.0f)) ? 0.0f : _104, (_1565 == 0.0f) ? 0.0f : _106));
        float _1577 = min(_1575, _1559);
        float _1590 = ((((asuint(_1575) & 2147483647u) > 2139095040u) || ((asuint(_1559) & 2147483647u) > 2139095040u)) || ((asuint(_1561) & 2147483647u) > 2139095040u)) ? min(_1577, _1561) : max(_1577, min(max(_1575, _1559), _1561));
        uint _1667;
        if (_738)
        {
            float _1653 = r400.x;
            precise float _110 = 1.0f / max(9.9999999747524270787835121154785e-07f, _1590);
            precise float _111 = _1653 * _110;
            _1667 = asuint(log2(((_1653 == 0.0f) || (_110 == 0.0f)) ? 0.0f : _111));
        }
        else
        {
            float4 _1620 = r380;
            precise float _107 = _1620.w + _1590;
            float _1631 = log2(_107);
            precise float _108 = _1620.z + mad(r390, _1590, -10.0f);
            precise float _109 = 0.693147182464599609375f * _1631;
            _1667 = asuint(mad(_1620.y, (_1631 == 0.0f) ? 0.0f : _109, _108));
        }
        float4 _1695 = CB4(1008);
        float _1696 = _1695.x;
        uint _1697 = asuint(_1696);
        float _1698 = _1695.y;
        uint _1699 = asuint(_1698);
        float _1700 = _1695.z;
        uint _1701 = asuint(_1700);
        float _1702 = _1695.w;
        uint _1703 = asuint(_1702);
        uint _1832;
        if (_738)
        {
            uint _1805;
            if (asuint(r400.w) == 0u)
            {
                precise float _112 = _1698 - _1696;
                float _1759 = asfloat(_1667);
                float _1760 = min(_1759, _1696);
                precise float _113 = 1.0f / _112;
                precise float _114 = (((((_1667 & 2147483647u) > 2139095040u) || ((_1697 & 2147483647u) > 2139095040u)) || ((_1699 & 2147483647u) > 2139095040u)) ? min(_1760, _1698) : max(_1760, min(max(_1759, _1696), _1698))) - _1696;
                precise float _115 = _114 * _113;
                float4 _1787 = heap_tex1d(t1c0).SampleLevel(_13, ((_114 == 0.0f) || (_113 == 0.0f)) ? 0.0f : _115, 0.0f);
                float _1788 = _1787.x;
                float _1790 = min(_1788, _1700);
                _1805 = asuint(((((asuint(_1788) & 2147483647u) > 2139095040u) || ((_1701 & 2147483647u) > 2139095040u)) || ((_1703 & 2147483647u) > 2139095040u)) ? min(_1790, _1702) : max(_1790, min(max(_1788, _1700), _1702)));
            }
            else
            {
                _1805 = asuint(r400.z);
            }
            _1832 = asuint(mad(r400.y, asfloat(_1805), asfloat(_1667)));
        }
        else
        {
            _1832 = _1667;
        }
        float4 _1860 = CB4(1056);
        float _1861 = _1860.x;
        float _1863 = _1860.y;
        float _1865 = _1860.z;
        float _1866 = _1860.w;
        float _1872 = asfloat(_1832);
        float _1873 = min(_1872, _1861);
        bool _1881 = (asuint(_1861) & 2147483647u) > 2139095040u;
        bool _1883 = (asuint(_1863) & 2147483647u) > 2139095040u;
        float _1886 = ((((_1832 & 2147483647u) > 2139095040u) || _1881) || _1883) ? min(_1873, _1863) : max(_1873, min(max(_1872, _1861), _1863));
        float _1893 = abs(_1886);
        precise float _116 = _1866 * _1893;
        bool _1894 = _1866 == 0.0f;
        precise float _117 = _1865 + mad((_1894 || (_1893 == 0.0f)) ? 0.0f : _116, asfloat(((0.0f < _1886) || (0.0f > _1886)) ? (1065353216u | (2147483648u & asuint(_1886))) : 0u), _1886);
        float _1902 = min(_117, _1861);
        precise float _118 = (((((asuint(_117) & 2147483647u) > 2139095040u) || _1881) || _1883) ? min(_1902, _1863) : max(_1902, min(max(_117, _1861), _1863))) - TEXCOORD_1;
        float _1912 = mad(_1459, _118, TEXCOORD_1);
        uint _2108;
        if (_738)
        {
            float _1975 = r400.x;
            precise float _122 = 1.0f / max(9.9999999747524270787835121154785e-07f, _1412);
            precise float _123 = _1975 * _122;
            float _1987 = log2(((_1975 == 0.0f) || (_122 == 0.0f)) ? 0.0f : _123);
            uint _2082;
            if (asuint(r400.w) == 0u)
            {
                precise float _124 = _1698 - _1696;
                float _2037 = min(_1987, _1696);
                precise float _125 = 1.0f / _124;
                precise float _126 = (((((asuint(_1987) & 2147483647u) > 2139095040u) || ((_1697 & 2147483647u) > 2139095040u)) || ((_1699 & 2147483647u) > 2139095040u)) ? min(_2037, _1698) : max(_2037, min(max(_1987, _1696), _1698))) - _1696;
                precise float _127 = _126 * _125;
                float4 _2064 = heap_tex1d(t1c0).SampleLevel(_13, ((_126 == 0.0f) || (_125 == 0.0f)) ? 0.0f : _127, 0.0f);
                float _2065 = _2064.x;
                float _2067 = min(_2065, _1700);
                _2082 = asuint(((((asuint(_2065) & 2147483647u) > 2139095040u) || ((_1701 & 2147483647u) > 2139095040u)) || ((_1703 & 2147483647u) > 2139095040u)) ? min(_2067, _1702) : max(_2067, min(max(_2065, _1700), _1702)));
            }
            else
            {
                _2082 = asuint(r400.z);
            }
            _2108 = asuint(mad(r400.y, asfloat(_2082), _1987));
        }
        else
        {
            float4 _1941 = r380;
            precise float _119 = _1941.w + _1412;
            float _1951 = log2(_119);
            precise float _120 = 0.693147182464599609375f * _1951;
            precise float _121 = _1941.z + mad(r390, _1412, -10.0f);
            _2108 = asuint(mad(_1941.y, (_1951 == 0.0f) ? 0.0f : _120, _121));
        }
        float _2109 = asfloat(_2108);
        float _2110 = min(_2109, _1861);
        float _2119 = ((((_2108 & 2147483647u) > 2139095040u) || _1881) || _1883) ? min(_2110, _1863) : max(_2110, min(max(_2109, _1861), _1863));
        float _2131 = abs(_2119);
        precise float _128 = _1866 * _2131;
        precise float _129 = _1865 + mad((_1894 || (_2131 == 0.0f)) ? 0.0f : _128, asfloat(((0.0f < _2119) || (0.0f > _2119)) ? (1065353216u | (2147483648u & asuint(_2119))) : 0u), _2119);
        float _2139 = min(_129, _1861);
        precise float _130 = (((((asuint(_129) & 2147483647u) > 2139095040u) || _1881) || _1883) ? min(_2139, _1863) : max(_2139, min(max(_129, _1861), _1863))) - _1912;
        _2153 = asuint(exp2(mad(_1504, _130, _1912)));
    }
    {
        float4 rdx_ncfg = CB4(96);
        float2 rdx_nuv = frac(mad(rdx_ncfg.w, float2(1.6f * TEXCOORD.x, 0.9f * TEXCOORD.y), rdx_ncfg.xy));
        rdx_nuv = min(rdx_nuv, asfloat(0x3F7FFFFFu));
        float rdx_ns = heap_tex2d(min((_9.Load(((_499 + 608u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, rdx_nuv).w;
        float rdx_nd = rdx_mul_legacy(rdx_ns - 0.5f, _1412);
        _1402 = max(0.5f * _1402, mad(rdx_ncfg.z, rdx_nd, _1402));
        _1397 = max(0.5f * _1397, mad(rdx_ncfg.z, rdx_nd, _1397));
        _1407 = max(0.5f * _1407, mad(rdx_ncfg.z, rdx_nd, _1407));
    }
    uint _2334;
    uint _2335;
    uint _2336;
    if (asuint(_2185) == 0u)
    {
        _2334 = asuint(_1397);
        _2335 = asuint(_1402);
        _2336 = asuint(_1407);
    }
    else
    {
        float _2324 = asfloat(_1336);
        if ((rdx_strip_mask & 4u) != 0u) { _2324 = 0.0f; }
        else if (rdx_flags > 0.5f) { _2324 *= saturate(rdx_vignette_strength); }
        precise float _146 = (-0.0f) - _1402;
        precise float _147 = (-0.0f) - _1407;
        precise float _148 = (-0.0f) - _1397;
        _2334 = asuint(mad(mad(_2181.y, _1397, _148), _2324, _1397));
        _2335 = asuint(mad(mad(_2181.x, _1402, _146), _2324, _1402));
        _2336 = asuint(mad(mad(_2181.z, _1407, _147), _2324, _1407));
    }
    if (((rdx_strip_mask & 1u) == 0u) && (rdx_flags > 0.5f) && (rdx_ui_nits < 0.999f))
    {
        float rdx_gs = saturate(rdx_ui_nits);
        float3 rdx_g = clamp(float3(_970 * _1144, _971 * _1143, _964 * _1142), 0.05f, 4.0f);
        float3 rdx_undo = lerp(1.0f / rdx_g, float3(1.0f, 1.0f, 1.0f), rdx_gs);
        _2335 = asuint(asfloat(_2335) * rdx_undo.r);
        _2334 = asuint(asfloat(_2334) * rdx_undo.g);
        _2336 = asuint(asfloat(_2336) * rdx_undo.b);
    }
    // The dword at byte 0x5f0 of the buffer at table A +0xc0, plus its view's shift (console 0xb00, 0x155c),
    // and with it the layer of the 2-D array at A +0x2a0 both reads take (0xb48, 0x1578): once.
    bool rdx_a192_hi = (_2561 >> 31u) != 0u;
    uint rdx_a192_slot = rdx_a192_hi ? rdx_hv_slot : min((_2561) & 0x1FFFFFFFu, 999999u);
    uint rdx_a192_base = rdx_a192_hi ? (_2561 << 4u) : ((_2561 >> 27u) & 12u);
    uint _2673 = heap_bab(rdx_a192_slot).Load(rdx_safe_raw_off(rdx_a192_base, 1520u)) & 31u;
    uint _3412;
    uint _3413;
    uint _3414;
    if (_565)
    {
        uint _2556;
        float4 _2503 = CB4(960);
        if (asuint(_2503.x) == 0u)
        {
            _2556 = 1065353216u;
        }
        else
        {
            float4 _2475 = heap_tex2d(_776).Load(int3(uint2(4u, 0u), 0u));
            float _2515 = log2(TEXCOORD.z);
            precise float _159 = 9.9999999392252902907785028219223e-09f + _1412;
            float _2516 = log2(_159);
            precise float _160 = 9.9999999392252902907785028219223e-09f + _2475.y;
            precise float _161 = 9.9999999392252902907785028219223e-09f + _2475.z;
            float _2517 = log2(_160);
            precise float _162 = log2(_161) - _2517;
            precise float _163 = _2516 - _2517;
            precise float _164 = _2515 + _2516;
            precise float _165 = 0.96875f * _163;
            precise float _166 = 1.0f / max(9.9999999392252902907785028219223e-09f, _162);
            float4 _2532 = heap_tex3d(min((_9.Load(((_499 + 1184u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, float3(TEXCOORD.x, TEXCOORD.y, mad(_165, _166, 0.015625f)));
            float _2533 = _2532.x;
            float _2534 = _2532.y;
            float4 _2537 = heap_tex2d(min((_9.Load(((_499 + 928u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));
            float _2538 = _2537.x;
            precise float _167 = 1.0f / _2534;
            precise float _168 = _2533 * _167;
            float _2547 = asfloat((0.001000000047497451305389404296875f > _2534) ? asuint(_2538) : asuint(((_2533 == 0.0f) || (_167 == 0.0f)) ? 0.0f : _168));
            precise float _169 = _2538 - _2547;
            precise float _170 = _2547 + _2515;
            precise float _171 = (-2.4739310741424560546875f) - _164;
            float _2548 = mad(CB1(976), _169, _170);
            precise float _172 = 2.4739310741424560546875f + _2548;
            precise float _173 = _164 - _2548;
            _2556 = asuint(exp2(mad(asfloat((0.0f < _172) ? asuint(_2503.z) : asuint(_2503.y)), _172, mad(_2503.w, _173, _171))));
        }
        float2 _2604 = CB4(64).xy;
        float _2605 = _2604.x;
        float _2606 = _2604.y;
        float4 r520 = CB4(1312);
        float3 _2617 = r520.xyz;
        float _2620 = _2617.z;
        uint _2633 = 63u & uint(int(gl_FragCoord.x));
        uint _2634 = 63u & uint(int(gl_FragCoord.y));
        float _2635 = asfloat(_2556);
        float _2636 = asfloat(_2335);
        precise float _174 = _2635 * _2636;
        bool _2637 = _2635 == 0.0f;
        float _2641 = asfloat(_2336);
        precise float _175 = _2635 * _2641;
        uint _2653 = _9.Load(((_499 + 1312u) >> 5u) << 2u);
        bool _2655 = (_2653 >> 31u) != 0u;
        uint _2659 = _2655 ? rdx_hv_slot : min((_2653) & 0x1FFFFFFFu, 999999u);
        uint _2663 = min(((_2655 ? (_2653 << 4u) : 0u) + 64u), 2147483584u) >> 2u;
        float2 _2670 = asfloat(heap_bab(_2659).Load4(_2663 * 4).xy);
        float _2671 = _2670.x;
        float _2672 = _2670.y;
        precise float _176 = _2671 * _2606;
        bool _2690 = _2606 == 0.0f;
        precise float _177 = _2672 * _2606;
        float _2700 = asfloat(_2334);
        precise float _178 = _2635 * _2700;
        float4 _2707 = heap_tex2d(min((_9.Load(((_499 + 1248u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_14, float2(mad(((_2671 == 0.0f) || _2690) ? 0.0f : _176, mad(heap_tex2darr(_2680).Load(int4(uint3(_2633, _2634, _2673), 0u)).x, 2.0f, -1.0f), TEXCOORD.x), mad(((_2672 == 0.0f) || _2690) ? 0.0f : _177, mad(heap_tex2darr(_2680).Load(int4(uint3(_2634, _2633, _2673), 0u)).x, 2.0f, -1.0f), TEXCOORD.y)));
        float _2708 = _2707.x;
        float _2709 = _2707.y;
        float _2710 = _2707.z;
        precise float _179 = _1392 * _2708;
        precise float _180 = _1392 * _2709;
        precise float _181 = _1392 * _2710;
        float _2720 = mad(_2605, (_1394 || (_2708 == 0.0f)) ? 0.0f : _179, (_2637 || (_2636 == 0.0f)) ? 0.0f : _174);
        float _2721 = mad(_2605, (_1394 || (_2709 == 0.0f)) ? 0.0f : _180, (_2637 || (_2700 == 0.0f)) ? 0.0f : _178);
        float _2722 = mad(_2605, (_1394 || (_2710 == 0.0f)) ? 0.0f : _181, (_2637 || (_2641 == 0.0f)) ? 0.0f : _175);
        precise float _182 = _2720 * TEXCOORD.z;
        bool _2724 = TEXCOORD.z == 0.0f;
        float _2726 = ((_2720 == 0.0f) || _2724) ? 0.0f : _182;
        precise float _183 = _2721 * TEXCOORD.z;
        float _2730 = ((_2721 == 0.0f) || _2724) ? 0.0f : _183;
        uint _2731 = asuint(_2730);
        precise float _184 = _2722 * TEXCOORD.z;
        float _2734 = ((_2722 == 0.0f) || _2724) ? 0.0f : _184;
        float _2739 = max_zero(_2726);
        float _2744 = max_zero(_2730);
        float _2749 = max_zero(_2734);
        uint _2820;
        uint _2821;
        uint _2822;
        if (asuint(_2617.y) == 0u)
        {
            _2820 = asuint(_2744);
            _2821 = asuint(_2739);
            _2822 = asuint(_2749);
        }
        else
        {
            float4 _2773 = r510;
            float _2774 = _2773.w;
            float _2780 = r520.x;
            precise float _185 = 1.0f / _2780;
            precise float _186 = _2739 * _185;
            bool _2782 = _185 == 0.0f;
            precise float _187 = _2744 * _185;
            precise float _188 = _2749 * _185;
            float _2791 = log2(((_2739 == 0.0f) || _2782) ? 0.0f : _186);
            float _2792 = log2(((_2744 == 0.0f) || _2782) ? 0.0f : _187);
            float _2793 = log2(((_2749 == 0.0f) || _2782) ? 0.0f : _188);
            precise float _189 = _2774 * _2791;
            bool _2794 = _2774 == 0.0f;
            precise float _190 = _2774 * _2792;
            float _2801 = exp2((_2794 || (_2791 == 0.0f)) ? 0.0f : _189);
            precise float _191 = _2774 * _2793;
            float _2805 = exp2((_2794 || (_2792 == 0.0f)) ? 0.0f : _190);
            float _2806 = exp2((_2794 || (_2793 == 0.0f)) ? 0.0f : _191);
            precise float _192 = _2780 * _2801;
            bool _2807 = _2780 == 0.0f;
            precise float _193 = _2780 * _2805;
            precise float _194 = _2780 * _2806;
            _2820 = asuint((_2807 || (_2805 == 0.0f)) ? 0.0f : _193);
            _2821 = asuint((_2807 || (_2801 == 0.0f)) ? 0.0f : _192);
            _2822 = asuint((_2807 || (_2806 == 0.0f)) ? 0.0f : _194);
        }
        uint _3086;
        uint _3087;
        uint _3088;
        if (4294967295u == _592)
        {
            float4 _2854 = CB4(1328);
            float _2855 = _2854.x;
            float _2856 = _2854.y;
            float _2857 = _2854.z;
            float _2858 = _2854.w;
            float3 _2869 = r500.xyz;
            float _2870 = _2869.y;
            float _2871 = _2869.z;
            uint _2875 = (((_499 + 704u) >> 5u) << 2u);
            uint t2c0 = min((_9.Load(_2875)) & 0x1FFFFFFFu, 999999u);
            float2 r540 = CB4(1344).xy;
            float _2876 = asfloat(_2821);
            bool _2877 = _2855 > _2876;
            bool _2878 = _2856 < _2876;
            bool _2879 = !_2878;
            uint _2924;
            uint _2925;
            if (_2877 ? false : _2879)
            {
                _2924 = _2821;
                _2925 = _2731;
            }
            else
            {
                float2 _2905 = r540;
                uint _2913;
                if (_2877)
                {
                    precise float _195 = _2876 - _2855;
                    _2913 = asuint(mad(_2905.x, _195, _2857));
                }
                else
                {
                    _2913 = _2731;
                }
                uint _2921;
                uint _2922;
                if (_2877 || _2879)
                {
                    _2921 = _2913;
                    _2922 = _2913;
                }
                else
                {
                    precise float _196 = _2876 - _2856;
                    uint _2919 = asuint(mad(_2905.y, _196, _2858));
                    _2921 = _2919;
                    _2922 = _2919;
                }
                _2924 = _2921;
                _2925 = _2922;
            }
            uint _2944;
            if (_2877 || _2878)
            {
                _2944 = _2924;
            }
            else
            {
                _2944 = asuint(heap_tex1d(t2c0).SampleLevel(_13, mad(_2870, asfloat(_2924), _2871), 0.0f).x);
            }
            float _2945 = asfloat(_2820);
            bool _2946 = _2855 > _2945;
            bool _2947 = _2856 < _2945;
            bool _2948 = !_2947;
            uint _2992;
            if (_2946 ? false : _2948)
            {
                _2992 = _2820;
            }
            else
            {
                float2 _2974 = r540;
                uint _2982;
                if (_2946)
                {
                    precise float _197 = _2945 - _2855;
                    _2982 = asuint(mad(_2974.x, _197, _2857));
                }
                else
                {
                    _2982 = _2925;
                }
                uint _2990;
                if (_2946 || _2948)
                {
                    _2990 = _2982;
                }
                else
                {
                    precise float _198 = _2945 - _2856;
                    _2990 = asuint(mad(_2974.y, _198, _2858));
                }
                _2992 = _2990;
            }
            uint _3011;
            if (_2946 || _2947)
            {
                _3011 = _2992;
            }
            else
            {
                _3011 = asuint(heap_tex1d(t2c0).SampleLevel(_13, mad(_2870, asfloat(_2992), _2871), 0.0f).x);
            }
            float _3012 = asfloat(_2822);
            bool _3013 = _2855 > _3012;
            bool _3014 = _2856 < _3012;
            bool _3015 = !_3014;
            uint _3061;
            uint _3062;
            if (_3013 ? false : _3015)
            {
                _3061 = _592;
                _3062 = _2822;
            }
            else
            {
                float2 _3041 = r540;
                uint _3049;
                if (_3013)
                {
                    precise float _199 = _3012 - _2855;
                    _3049 = asuint(mad(_3041.x, _199, _2857));
                }
                else
                {
                    _3049 = _592;
                }
                uint _3058;
                uint _3059;
                if (_3013 || _3015)
                {
                    _3058 = _3049;
                    _3059 = _2822;
                }
                else
                {
                    precise float _200 = _3012 - _2856;
                    _3058 = asuint(mad(_3041.y, _200, _2858));
                    _3059 = asuint(_200);
                }
                _3061 = _3058;
                _3062 = _3059;
            }
            uint _3082;
            uint _3083;
            uint _3084;
            if (_3013 || _3014)
            {
                _3082 = _3011;
                _3083 = _2944;
                _3084 = _3061;
            }
            else
            {
                _3082 = _3011;
                _3083 = _2944;
                _3084 = asuint(heap_tex1d(t2c0).SampleLevel(_13, mad(_2870, asfloat(_3062), _2871), 0.0f).x);
            }
            _3086 = _3082;
            _3087 = _3083;
            _3088 = _3084;
        }
        else
        {
            _3086 = _2820;
            _3087 = _2821;
            _3088 = _2822;
        }
        precise float _201 = 0.00310505204834043979644775390625f + asfloat(_3087);
        precise float _202 = 0.00310505204834043979644775390625f + asfloat(_3088);
        precise float _203 = 0.00310505204834043979644775390625f + asfloat(_3086);
        uint _3095 = (((_499 + 96u) >> 5u) << 2u);
        uint _3100 = _9.Load(_3095);
        bool rdx_b96_hi = (_3100 >> 31u) != 0u;
        uint _3101 = rdx_b96_hi ? rdx_hv_slot : min((_3100) & 0x1FFFFFFFu, 999999u);
        float4 _3131 = heap_tex3d(min((_9.Load(((_499 + 576u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).SampleLevel(_13, float3(mad(0.069264076650142669677734375f, log2(_201), 0.5922052860260009765625f), mad(0.069264076650142669677734375f, log2(_203), 0.5922052860260009765625f), mad(0.069264076650142669677734375f, log2(_202), 0.5922052860260009765625f)), 0.0f);
        float _3132 = _3131.x;
        float _3134 = _3131.y;
        float _3136 = _3131.z;
        uint _3358;
        uint _3359;
        uint _3360;
        uint _3207 = rdx_b96_hi ? (_3100 << 4u) : ((_3100 >> 27u) & 12u);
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
            float3 ml_luma_rgb = heap_tex2d(min((_9.Load(((_499 + 224u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y)).xyz;
            float ml_luma = mad(0.072200000286102294921875f, ml_luma_rgb.z, mad(0.2125999927520751953125f, ml_luma_rgb.x, 0.715200006961822509765625f * ml_luma_rgb.y));
            float4 ml_m03 = saturate(ml_gain * heap_tex2d(min((_9.Load(((_499 + 352u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_12, float2(TEXCOORD.x, TEXCOORD.y)));
            float2 ml_m45 = saturate(ml_gain * heap_tex2d(min((_9.Load(((_499 + 416u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_12, float2(TEXCOORD.x, TEXCOORD.y)).xy);
            const uint ml_lut_offs[6] = { 640u, 512u, 1088u, 384u, 864u, 480u };
            const float ml_masks[6] = { ml_m03.x, ml_m03.y, ml_m03.z, ml_m03.w, ml_m45.x, ml_m45.y };
            [unroll]
            for (uint ml_i = 0u; ml_i < 6u; ++ml_i)
            {
                float ml_w = rdx_mul_legacy(ml_luma, ml_masks[ml_i]);
                if (ml_w != 0.0f)
                {
                    float3 ml_s = heap_tex3d(min((_9.Load(((_499 + ml_lut_offs[ml_i]) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).SampleLevel(_13, mad(0.96969699859619140625f, ml_c, 0.01515151560306549072265625f), 0.0f).xyz;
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
            float3 ml_base768 = heap_tex3d(min((_9.Load(((_499 + 768u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).SampleLevel(_13, mad(0.96969699859619140625f, ml_c, 0.01515151560306549072265625f), 0.0f).xyz;
            float z768_0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 16u)));
            float s768_0 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 20u)));
            float z768_1 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 24u)));
            float s768_1 = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 28u)));
            float b768   = asfloat(rdx_ml_cb.Load(rdx_safe_raw_off(_3207, 32u)));
            float dw768  = saturate(((z768_1 > _748) ? saturate(rdx_mul_legacy(_748 - z768_0, s768_0)) : saturate(rdx_mul_legacy(-s768_1, _748 - z768_1) + 1.0f)) + b768);
            ml_c = mad(ml_base768 - ml_c, dw768, ml_c);

            float4 _3316 = heap_tex2d(min((_9.Load(((_499 + 1120u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, float2(TEXCOORD.x, TEXCOORD.y));
            float ml_1120_luma = mad(0.072200000286102294921875f, _3316.z, mad(0.2125999927520751953125f, _3316.x, rdx_mul_legacy(0.715200006961822509765625f, _3316.y)));
            float3 ml_base192 = heap_tex3d(min((_9.Load(((_499 + 192u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).SampleLevel(_13, mad(0.96969699859619140625f, ml_c, 0.01515151560306549072265625f), 0.0f).xyz;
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
        }
        precise float _228 = (-0.4183773100376129150390625f) + asfloat(_3358);
        precise float _229 = (-0.4183773100376129150390625f) + asfloat(_3359);
        precise float _230 = (-0.4183773100376129150390625f) + asfloat(_3360);
        precise float _231 = 1.0f / _2620;
        precise float _232 = 14.0f * _228;
        precise float _233 = 14.0f * _229;
        precise float _234 = 14.0f * _230;
        precise float _235 = _2620 + (-1.0f);
        precise float _236 = _235 * _231;
        bool _3372 = _231 == 0.0f;
        float _3374 = ((_235 == 0.0f) || _3372) ? 0.0f : _236;
        precise float _237 = 0.5f * _231;
        float _3376 = _3372 ? 0.0f : _237;
        int rdx_tm = (int)round(rdx_tone_map_type);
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
            uint rdx_lut_slot = min((_9.Load(((_499 + 992u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u);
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
        _3414 = asuint(rdx_out.z);
    }
    else
    {
        uint _2345 = min((_9.Load(((_499 + 32u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u);
        float4 _2349 = heap_buf(_2345).Load(0u);
        float _2350 = _2349.x;
        float _2351 = _2349.y;
        float _2352 = _2349.z;
        float _2353 = asfloat(_2336);
        float _2354 = asfloat(_2153);
        precise float _149 = _2353 * _2354;
        bool _2356 = _2354 == 0.0f;
        float _2358 = ((_2353 == 0.0f) || _2356) ? 0.0f : _149;
        float _2360 = asfloat(_2335);
        precise float _150 = _2360 * _2354;
        float _2363 = ((_2360 == 0.0f) || _2356) ? 0.0f : _150;
        float _2365 = asfloat(_2334);
        precise float _151 = _2365 * _2354;
        float _2368 = ((_2365 == 0.0f) || _2356) ? 0.0f : _151;
        float4 _2371 = heap_buf(_2345).Load(1u);
        float _2372 = _2371.x;
        float _2373 = _2371.y;
        float _2374 = _2371.z;
        float _2379 = max_zero(_2358);
        float _2383 = max_zero(_2363);
        float _2387 = max_zero(_2368);
        precise float _152 = 1.0f / mad(mad(_2383, _2350, _2351), _2383, _2374);
        precise float _153 = 1.0f / mad(mad(_2379, _2350, _2351), _2379, _2374);
        precise float _154 = 1.0f / mad(mad(_2387, _2350, _2351), _2387, _2374);
        precise float _155 = (-0.0f) - _2371.w;
        float _2400 = mad(mad(mad(_2383, _2350, _2372), _2383, _2373), _152, _155);
        float _2401 = mad(mad(mad(_2379, _2350, _2372), _2379, _2373), _153, _155);
        float _2402 = mad(mad(mad(_2387, _2350, _2372), _2387, _2373), _154, _155);
        precise float _156 = _2401 * _2352;
        bool _2404 = _2352 == 0.0f;
        precise float _157 = _2400 * _2352;
        precise float _158 = _2402 * _2352;
        _3412 = asuint(saturate(((_2400 == 0.0f) || _2404) ? 0.0f : _157));
        _3413 = asuint(saturate(((_2402 == 0.0f) || _2404) ? 0.0f : _158));
        _3414 = asuint(saturate(((_2401 == 0.0f) || _2404) ? 0.0f : _156));
    }
    float4 _3442 = CB4(544);
    float _3443 = _3442.x;
    uint _3444 = asuint(_3443);
    float _3445 = _3442.y;
    uint _3446 = asuint(_3445);
    float _3447 = _3442.z;
    uint _3448 = asuint(_3447);
    float _3449 = _3442.w;
    uint _3690;
    uint _3691;
    uint _3692;
    if ((asuint(_3449) == 0u) || ((rdx_strip_mask & 4u) != 0u) || (rdx_flags > 0.5f && rdx_vignette_strength <= 0.001f))
    {
        _3690 = _3412;
        _3691 = _3413;
        _3692 = _3414;
    }
    else
    {
        float4 _3482 = CB4(528);
        float _3485 = _3482.z;
        float _3486 = _3482.w;
        float4 _3502 = CB4(560);
        float _3503 = _3502.x;
        float _3505 = _3502.z;
        float4 _3519 = CB4(576);
        float _3521 = _3519.z;
        float _3522 = _3519.w;
        precise float _238 = TEXCOORD.x - _3482.x;
        precise float _239 = TEXCOORD.y - _3482.y;
        precise float _240 = _3505 * _238;
        bool _3536 = _238 == 0.0f;
        precise float _241 = _3503 * _238;
        float _3542 = mad(_3502.w, _239, ((_3505 == 0.0f) || _3536) ? 0.0f : _240);
        float _3543 = mad(_3502.y, _239, ((_3503 == 0.0f) || _3536) ? 0.0f : _241);
        precise float _242 = _3486 * _3542;
        float _3547 = ((_3486 == 0.0f) || (_3542 == 0.0f)) ? 0.0f : _242;
        precise float _243 = _3485 * _3543;
        float _3551 = ((_3485 == 0.0f) || (_3543 == 0.0f)) ? 0.0f : _243;
        precise float _244 = (-0.0f) - _3519.x;
        float _3553 = mad(_3551, _3551, mad(_3547, _3547, _244));
        precise float _245 = _3553 * _3522;
        float4 _3560 = heap_tex1d(min((_9.Load(((_499 + 160u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, saturate(((_3553 == 0.0f) || (_3522 == 0.0f)) ? 0.0f : _245));
        float _3561 = _3560.w;
        bool _3563 = _3521 > 1.0f;
        precise float _246 = _3449 * _3561;
        float _3567 = ((_3449 == 0.0f) || (_3561 == 0.0f)) ? 0.0f : _246;
        if (rdx_flags > 0.5f) { _3567 *= saturate(rdx_vignette_strength); }
        uint _3589;
        uint _3590;
        uint _3591;
        if (_3521 <= 1.0f)
        {
            _3589 = _3412;
            _3590 = _3413;
            _3591 = _3414;
        }
        else
        {
            float _3571 = asfloat(_3412);
            precise float _247 = _3521 + _3571;
            float _3572 = asfloat(_3413);
            precise float _248 = _3521 + _3572;
            float _3573 = asfloat(_3414);
            precise float _249 = _3521 + _3573;
            precise float _250 = 1.0f / _247;
            precise float _251 = 1.0f / _248;
            precise float _252 = 1.0f / _249;
            precise float _253 = _3571 * _250;
            precise float _254 = _3572 * _251;
            precise float _255 = _3573 * _252;
            _3589 = asuint(((_3571 == 0.0f) || (_250 == 0.0f)) ? 0.0f : _253);
            _3590 = asuint(((_3572 == 0.0f) || (_251 == 0.0f)) ? 0.0f : _254);
            _3591 = asuint(((_3573 == 0.0f) || (_252 == 0.0f)) ? 0.0f : _255);
        }
        float _3623 = asfloat(_3589);
        precise float _256 = asfloat(_3563 ? asuint(clamp(_3443, 0.0f, 0.5f)) : _3444) - _3623;
        float _3625 = asfloat(_3590);
        precise float _257 = asfloat(_3563 ? asuint(clamp(_3445, 0.0f, 0.5f)) : _3446) - _3625;
        float _3627 = asfloat(_3591);
        precise float _258 = asfloat(_3563 ? asuint(clamp(_3447, 0.0f, 0.5f)) : _3448) - _3627;
        float _3628 = mad(_256, _3567, _3623);
        float _3630 = mad(_257, _3567, _3625);
        float _3632 = mad(_258, _3567, _3627);
        uint _3686;
        uint _3687;
        uint _3688;
        if (_3563)
        {
            precise float _259 = 1.0f - _3628;
            precise float _260 = 1.0f - _3630;
            precise float _261 = 1.0f - _3632;
            precise float _262 = _3521 * _3628;
            bool _3640 = _3521 == 0.0f;
            float _3643 = (_3640 || (_3628 == 0.0f)) ? 0.0f : _262;
            precise float _263 = _3521 * _3630;
            float _3646 = (_3640 || (_3630 == 0.0f)) ? 0.0f : _263;
            precise float _264 = _3521 * _3632;
            float _3670 = (_3640 || (_3632 == 0.0f)) ? 0.0f : _264;
            precise float _265 = 1.0f / max(9.9999999747524270787835121154785e-07f, _259);
            precise float _266 = 1.0f / max(9.9999999747524270787835121154785e-07f, _260);
            precise float _267 = 1.0f / max(9.9999999747524270787835121154785e-07f, _261);
            precise float _268 = _3643 * _265;
            precise float _269 = _3646 * _266;
            precise float _270 = _3670 * _267;
            _3686 = asuint(((_3643 == 0.0f) || (_265 == 0.0f)) ? 0.0f : _268);
            _3687 = asuint(((_3646 == 0.0f) || (_266 == 0.0f)) ? 0.0f : _269);
            _3688 = asuint(((_3670 == 0.0f) || (_267 == 0.0f)) ? 0.0f : _270);
        }
        else
        {
            _3686 = asuint(_3628);
            _3687 = asuint(_3630);
            _3688 = asuint(_3632);
        }
        _3690 = _3686;
        _3691 = _3687;
        _3692 = _3688;
    }
    uint _3781;
    uint _3782;
    uint _3783;
    if (_565)
    {
        _3781 = _3690;
        _3782 = _3691;
        _3783 = _3692;
    }
    else
    {
        float4 _3719 = asfloat(heap_bab(_4018).Load4(min(_4016 + 32u, 2147483584u)));
        float _3720 = _3719.w;
        float3 _3733 = asfloat(heap_bab(_4018).Load4(min(_4016 + 48u, 2147483584u)).xyz);
        float _3734 = _3733.x;
        float _3735 = _3733.y;
        float _3737 = asfloat(_3690);
        float _3738 = log2(_3737);
        float _3740 = asfloat(_3691);
        float _3741 = log2(_3740);
        float _3742 = asfloat(_3692);
        float _3743 = log2(_3742);
        precise float _271 = _3720 * _3737;
        bool _3744 = _3720 == 0.0f;
        precise float _272 = _3734 * _3738;
        bool _3749 = _3734 == 0.0f;
        precise float _273 = _3734 * _3741;
        precise float _274 = _3734 * _3743;
        precise float _275 = _3720 * _3740;
        precise float _276 = _3720 * _3742;
        precise float _277 = (-0.0f) - _3733.z;
        _3781 = (0.003130800090730190277099609375f > _3737) ? asuint((_3744 || (_3737 == 0.0f)) ? 0.0f : _271) : asuint(mad(exp2((_3749 || (_3738 == 0.0f)) ? 0.0f : _272), _3735, _277));
        _3782 = (0.003130800090730190277099609375f > _3740) ? asuint((_3744 || (_3740 == 0.0f)) ? 0.0f : _275) : asuint(mad(exp2((_3749 || (_3741 == 0.0f)) ? 0.0f : _273), _3735, _277));
        _3783 = (0.003130800090730190277099609375f > _3742) ? asuint((_3744 || (_3742 == 0.0f)) ? 0.0f : _276) : asuint(mad(exp2((_3749 || (_3743 == 0.0f)) ? 0.0f : _274), _3735, _277));
    }
    float _3784 = asfloat(_3781);
    precise float _278 = 0.514900028705596923828125f * _3784;
    precise float _279 = 0.265399992465972900390625f * _3784;
    precise float _280 = 0.02480000071227550506591796875f * _3784;
    float4 _3816 = CB4(1104);
    float _3820 = _3816.w;
    float2 _3830 = CB4(1120).xy;
    float _3833 = asfloat(_3782);
    float4 _3852 = CB4(1152);
    float _3855 = _3852.z;
    float _3856 = _3852.w;
    float _3858 = asfloat(_3783);
    float _3859 = mad(0.1606999933719635009765625f, _3858, mad(0.324400007724761962890625f, _3833, _278));
    float _3861 = mad(0.06419999897480010986328125f, _3858, mad(0.67040002346038818359375f, _3833, _279));
    float _3863 = mad(0.85039997100830078125f, _3858, mad(0.1247999966144561767578125f, _3833, _280));
    float _3875 = max_zero(_3861);
    precise float _281 = 1.0f / max(0.00999999977648258209228515625f, _3859);
    precise float _282 = (max_zero(_3863)) + _3875;
    float _3881 = saturate(mad((_101 == 0.0f) ? 0.0f : _102, _3830.x, _3830.y));
    float _3884 = mad(mad(_282, _281, 1.0f), 1.33000004291534423828125f, -1.67999994754791259765625f);
    precise float _283 = _3884 * _3875;
    float _3888 = ((_3884 == 0.0f) || (_3875 == 0.0f)) ? 0.0f : _283;
    precise float _284 = _3820 * _3888;
    float _3892 = ((_3820 == 0.0f) || (_3888 == 0.0f)) ? 0.0f : _284;
    precise float _285 = (-0.0f) - _3784;
    precise float _286 = (-0.0f) - _3833;
    precise float _287 = (-0.0f) - _3858;
    float _3896 = mad(mad(_3892, _3816.x, _285), _3881, _3784);
    float _3898 = mad(mad(_3892, _3816.y, _286), _3881, _3833);
    float _3900 = mad(mad(_3892, _3816.z, _287), _3881, _3858);
    uint _3972;
    uint _3973;
    uint _3974;
    if ((asuint(_3856) == 0u) || ((rdx_strip_mask & 2u) != 0u))
    {
        _3972 = asuint(_3896);
        _3973 = asuint(_3898);
        _3974 = asuint(_3900);
    }
    else
    {
        float4 _3932 = CB4(1168);
        float _3933 = _3932.x;
        float _3936 = _3932.w;
        precise float _288 = 0.5f - _3852.y;
        precise float _289 = 0.5f - _3852.x;
        precise float _290 = _3932.y - _3933;
        precise float _291 = _3932.z - _3936;
        precise float _292 = (-0.5f) + TEXCOORD.x;
        precise float _293 = (-0.5f) + TEXCOORD.y;
        precise float _294 = 1.0f / mad(_290, TEXCOORD.x, _3933);
        precise float _295 = _3855 * _292;
        bool _3951 = _3855 == 0.0f;
        precise float _296 = _3855 * _293;
        precise float _297 = 1.0f / mad(_291, TEXCOORD.y, _3936);
        float4 _3962 = heap_tex2d(min((_9.Load(((_499 + 1056u) >> 5u) << 2u)) & 0x1FFFFFFFu, 999999u)).Sample(_13, float2(mad((_3951 || (_292 == 0.0f)) ? 0.0f : _295, _297, _289), mad((_3951 || (_293 == 0.0f)) ? 0.0f : _296, _294, _288)));
        precise float _298 = _3962.x - _3896;
        precise float _299 = _3962.y - _3898;
        precise float _300 = _3962.z - _3900;
        _3972 = asuint(mad(_3856, _298, _3896));
        _3973 = asuint(mad(_3856, _299, _3898));
        _3974 = asuint(mad(_3856, _300, _3900));
    }
    float3 _4053 = CB4(384).xyz;
    float _4068 = asfloat(_3973);
    precise float _301 = 0.7153999805450439453125f * _4068;
    float _4071 = asfloat(_3972);
    float _4073 = asfloat(_3974);
    float _4074 = mad(0.07209999859333038330078125f, _4073, mad(0.2125000059604644775390625f, _4071, (_4068 == 0.0f) ? 0.0f : _301));
    uint _4075 = asuint(_4074);
    bool _4076 = asuint(asfloat(heap_bab(_4018).Load4(min(_4016, 2147483584u))).w) == 0u;
    float _4077 = mad(heap_tex2darr(_2680).Load(int4(uint3(63u & uint(gl_FragCoord.x), 63u & uint(gl_FragCoord.y), _2673), 0u)).x, 2.0f, -1.0f);
    uint _4078 = asuint(_4077);
    uint _4096;
    if (_4076)
    {
        _4096 = _4078;
    }
    else
    {
        precise float _302 = 1.0f - abs(_4077);
        precise float _303 = 1.0f - sqrt(_302);
        float _4090 = asfloat(((0.0f < _4077) || (0.0f > _4077)) ? (1065353216u | (2147483648u & _4078)) : 0u);
        precise float _304 = _303 * _4090;
        _4096 = asuint(((_303 == 0.0f) || (_4090 == 0.0f)) ? 0.0f : _304);
    }
    float _4097 = asfloat(_4096);
    float _4098 = mad(_4053.x, _4097, _4071);
    uint _4099 = asuint(_4098);
    float _4100 = mad(_4053.y, _4097, _4068);
    uint _4101 = asuint(_4100);
    float _4102 = mad(_4053.z, _4097, _4073);
    uint _4103 = asuint(_4102);
    uint _4131;
    uint _4132;
    uint _4133;
    uint _4134;
    if (_4076)
    {
        _4131 = asuint(saturate(_4098));
        _4132 = asuint(saturate(_4074));
        _4133 = asuint(saturate(_4100));
        _4134 = asuint(saturate(_4102));
    }
    else
    {
        _4131 = _4099;
        _4132 = _4075;
        _4133 = _4101;
        _4134 = _4103;
    }
    SV_Target.x = asfloat(_4131);
    SV_Target.y = asfloat(_4133);
    SV_Target.z = asfloat(_4134);
    SV_Target.w = asfloat(_4132);
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    TEXCOORD = stage_input.TEXCOORD;
    TEXCOORD_1 = stage_input.TEXCOORD_1;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output.SV_Target = SV_Target;
    return stage_output;
}
