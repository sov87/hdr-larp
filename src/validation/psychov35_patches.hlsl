#define main unused_composite
#include "../hdr_shaders/7c649c422f6208e4_renodx_plain.pixel.hlsl"
#undef main

struct PatchVertex
{
    float4 position : SV_Position;
    float4 color : COLOR0;
    float2 uv : TEXCOORD0;
};

PatchVertex vs_patch(uint index : SV_VertexID)
{
    PatchVertex output;
    float2 uv = float2((index << 1u) & 2u, index & 2u);
    output.position = float4(uv * float2(2.f, -2.f) + float2(-1.f, 1.f), 0.f, 1.f);
    output.color = 1.f;
    output.uv = uv;
    return output;
}

float4 ps_patch(float4 position : SV_Position) : SV_Target0
{
    StructuredBuffer<float4> patches = ResourceDescriptorHeap[0];
    float3 scene = patches[uint(position.x)].rgb;
    float peak = max(rdx_peak_nits, 100.f);
    float paper_white = clamp(rdx_game_nits, 50.f, peak);
    return float4(rdx_tonemap_psychov35(scene, peak / paper_white) * paper_white, 1.f);
}
