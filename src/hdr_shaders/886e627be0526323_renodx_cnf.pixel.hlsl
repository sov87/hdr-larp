
cbuffer CnfTableA : register(b2, space100) { uint4 cnf_a[4096]; };
Texture1D<float4> cnf_Texture1D(uint id) { return ResourceDescriptorHeap[id]; }
Texture2D<float4> cnf_Texture2D(uint id) { return ResourceDescriptorHeap[id]; }
Texture3D<float4> cnf_Texture3D(uint id) { return ResourceDescriptorHeap[id]; }
Texture2DArray<float4> cnf_Texture2DArray(uint id) { return ResourceDescriptorHeap[id]; }
Buffer<float4> cnf_Buffer(uint id) { return ResourceDescriptorHeap[id]; }
ByteAddressBuffer cnf_ByteAddressBuffer(uint id) { return ResourceDescriptorHeap[id]; }
SamplerState cnf_sampler(uint id) { return SamplerDescriptorHeap[id]; }
struct CnfRaw
{
    uint4 row;
    uint Load(uint off)
    {
        uint stride = (row.y >> 8u) & 0xFFFFu;
        if (row.w != 0xFFFFFFFFu && off >= ((stride == 0u) ? 1u : stride) * row.w) return 0u;
        return cnf_ByteAddressBuffer(row.x).Load(row.z + off);
    }
};
CnfRaw cnf_raw(uint4 row) { CnfRaw r; r.row = row; return r; }
cbuffer VkCB1 : register(b8, space100) { uint4 vk_cb1[4096]; };
cbuffer VkCB2 : register(b9, space100) { uint4 vk_cb2[4096]; };
#define vk_bn cnf_Texture2DArray(cnf_a[0].x)
#define vk_src cnf_Texture2D(cnf_a[1].x)
#define _s0 cnf_sampler(130u)

cbuffer RenoDXConfig : register(b13, space100)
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

    float4 src = vk_src.SampleLevel(_s0, input.uv, 0.0f);
    uint4 row48 = vk_cb2[3];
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

    float pw_hi      = asfloat(vk_cb1[5].x);
    float4 row96     = asfloat(vk_cb1[6]);
    float pw_lo      = row96.z;
    float knee_y     = row96.w;
    float black_pt   = asfloat(vk_cb1[7].z);
    float gain       = asfloat(vk_cb1[8].w);
    float contrast_s = asfloat(vk_cb1[9].y);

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

    uint4 dither_cfg = vk_cb2[2];
    if (dither_cfg.x != 0u)
    {
        uint frame_idx = vk_cb2[5].w;
        int2 px = int2(uint2(input.pos.xy) & 63u);
        int slice = (dither_cfg.y != 0u) ? int(frame_idx & 31u) : 31;
        float n = mad(vk_bn.Load(int4(px, slice, 0)).x, 2.0f, -1.0f);
        if (dither_cfg.z != 0u)
        {
            float sgn = (n > 0.0f) ? 1.0f : ((n < 0.0f) ? -1.0f : 0.0f);
            n = (1.0f - sqrt(max(1.0f - abs(n), 0.0f))) * sgn;
        }
        out_rgb = mad(asfloat(dither_cfg.w), n, out_rgb);
    }

    return float4(out_rgb, out_a);
}
