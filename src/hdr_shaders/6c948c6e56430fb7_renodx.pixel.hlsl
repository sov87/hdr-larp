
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
