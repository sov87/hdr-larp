// larp-hdr.addon64 v1.3.0 - RenoDX HDR Add-on for larp (ReShade 6+)
// - Unlocks native HDR10 / scRGB presentation on larp-based builds and forks
//   via Xbox GDK HDR GUID discovery + DXGI SetColorSpace1 (steps aside if LARP_HDR=1 is active).
// - Injects a true pre-UI linear AP1 RenoDX tone mapper + OKLab/OKLCh color science + full-range
//   LUT2 highlight uncompression + HDR vignette fix into all 12 PS_Composite* variants
//   (Plain, DM, NMB, NMBDM, Noise*, MaskedLUTs*) via b13/space50.
// - Hooks final PQ display output (6c948c6e56430fb7), 1-plane HDR UI compositing (886e627be0526323),
//   and 2-plane host UI compositing (planes.rs) to bypass downstream Reinhard shoulder (including Vanilla+),
//   neutralize cb1 black_pt (0.04 nits) & contrast_s for true 0.0000 OLED blacks, and control UI Nits at all resolutions.
// - Provides a native "RenoDX" tab inside the ReShade overlay with 7 tone mappers, independent
//   Game & UI Nits, Shoulder Start / White Clip, OKLab grading sliders, presets, and diagnostics.

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <dxgi1_6.h>
#include <d3d12.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <shared_mutex>
#include <string>
#include <unordered_map>
#include <vector>

#define ImTextureID ImU64
#include <imgui.h>
#include <reshade.hpp>

#include "renodx_ps_dxil.h"

extern "C" __declspec(dllexport) const char *NAME = "RenoDX - larp HDR";
extern "C" __declspec(dllexport) const char *DESCRIPTION =
    "Native HDR10/scRGB unlock + pre-UI linear AP1 RenoDX tone mapper (all 12 composite variants), PQ shoulder bypass, HDR vignette fix, color grading, and ReShade RenoDX menu.";

namespace {

struct XDisplayHdrModeInfo {
    float minToneMapLuminance;
    float maxToneMapLuminance;
    float maxFullFrameToneMapLuminance;
};

struct LarpObject {
    void **vtable;
    const char *area_ptr;
    size_t area_len;
};

using TryEnableHdrFn = uint32_t(__stdcall *)(const void *self, uint32_t preference, XDisplayHdrModeInfo *info);

// Constant Xbox GDK GUIDs queried by the title at startup
static constexpr uint8_t kHdrProviderGuid[16] = {
    0x74, 0xfe, 0xf0, 0x03, 0xd9, 0xfd, 0x5c, 0x4e,
    0xb6, 0x30, 0xf9, 0x33, 0x9c, 0x47, 0xac, 0xc5
};
static constexpr uint8_t kHdrIidGuid[16] = {
    0x70, 0x76, 0xf0, 0x35, 0x6e, 0x70, 0xfb, 0x4b,
    0x94, 0x76, 0x09, 0x07, 0x98, 0xc5, 0xeb, 0xf3
};

// ReShade 6.x internal private-data GUID used by DXGISwapChain::SetColorSpace1 and
// d3d12::swapchain_impl::get_color_space() to track the swap chain's DXGI_COLOR_SPACE_TYPE.
static constexpr GUID kReShadeColorSpaceGuid = {
    0x018b57e4, 0x1493, 0x4953, {0xad, 0xf2, 0xde, 0x6d, 0x99, 0xcc, 0x05, 0xe5}
};

// Push-constant payload bound to register(b13, space50) in our RenoDX v1.1.0 pixel shaders
struct RenoDXShaderData {
    float tone_map_type;          // [0] 0=Vanilla+, 1=RenoDRT, 2=ACES, 3=DICE, 4=Reinhard, 5=Neutwo, 6=ExpRolloff, 7=PsychoV35
    float peak_nits;              // [1] Target display peak brightness (nits)
    float game_nits;              // [2] Paper white brightness (nits, ref 203)
    uint32_t heap_view_slot;      // [3] Host larp heap_view_slot (auto-detected from DXIL, default 606783)
    float exposure;               // [4] 1.0 = neutral
    float highlights;             // [5] 1.0 = neutral
    float shadows;                // [6] 1.0 = neutral
    float contrast;               // [7] 1.0 = neutral
    float saturation;             // [8] 1.0 = neutral (OKLab)
    float highlight_saturation;   // [9] 1.0 = neutral (OKLab)
    float blowout;                // [10] 0.0..1.0 (OKLab)
    float flare;                  // [11] 0.0..1.0 smooth near-black floor correction
    float hue_correction;         // [12] 0.0..1.0 (OKLCh hue preservation)
    float color_grade_strength;   // [13] 0.0..1.0 (anchored LUT1+LUT2 strength)
    float vignette_strength;      // [14] 0.0..1.0 (0 = remove HDR vignette)
    float flags;                  // [15] 1.0 = active
    float ui_nits;                // [16] Independent UI brightness (nits, <= 0 = game default)
    float white_clip;             // [17] White clip in paper-white multiples (<= 0 = auto)
    float shoulder_start;         // [18] Shoulder start fraction of peak (<= 0 = curve default)
    float ui_flags;               // [19] 1.0 = 6c948c6e + 886e627b cb1 black_pt/contrast_s bypass synced
    float psychov_cone_response_exponent; // [20]
    float psychov_adaptive_anchor;        // [21] Neutral BT.709 anchor, replicated to RGB
    float psychov_background_anchor;      // [22] Effective neutral BT.709 background anchor
    float psychov_gamut_compression;      // [23] 0.0..1.0
    float psychov_target_gamut;           // [24] 0=BT.709, 1=BT.2020
    float psychov_compression;            // [25] 0=automatic
    float psychov_human_gamut_conditioning; // [26] 0/1
    float psychov_gamut_fill;             // [27] 0/1
    float psychov_fit_mode;               // [28] 0..4
    float psychov_fit_power;              // [29] 0=exact
};
static_assert(sizeof(RenoDXShaderData) == 30 * sizeof(float), "RenoDXShaderData must be 30 floats");

enum ShaderKind : uint8_t {
    kShaderComposite      = 0,
    kShaderPqOutput       = 1,
    kShaderUiHdr          = 2,
    kShaderLarpPlanesUi   = 3,
    kShaderLarpPlanesBase = 4,
};

struct Config {
    // Display / Swapchain
    int mode = 1;                       // 0 = off, 1 = auto (when Windows HDR active), 2 = force
    float min_nits_override = -1.0f;    // < 0 = auto-detect from display (0.0 preserves true OLED black)
    float max_nits_override = 0.0f;     // <= 0 = auto-detect from display
    float max_ff_nits_override = 0.0f;  // <= 0 = auto-detect from display
    int send_metadata = 0;              // 0 = let Win11 DWM manage metadata (recommended), 1 = static HDR10 metadata
    int enable_tonemapper_hook = 1;     // 1 = inject pre-UI RenoDX tonemapper + PQ/UI hooks

    // RenoDX Tone Mapping & Color Grading
    int enabled = 1;                    // Master RenoDX toggle
    int tone_map_type = 1;              // 0=Vanilla+, 1=RenoDRT, 2=ACES, 3=DICE, 4=Reinhard, 5=Neutwo, 6=ExpRolloff, 7=PsychoV35
    float peak_nits = 0.0f;             // <= 0 = auto-sync with detected display max nits
    float game_nits = 203.0f;           // Paper white (nits)
    float ui_nits = 0.0f;               // <= 0 = game default; > 0 = independent UI brightness (nits)
    float white_clip = 0.0f;            // <= 0 = curve auto; > 0 = white clip (paper-white multiples)
    float shoulder_start = 0.0f;        // <= 0 = curve auto; > 0 = shoulder fraction of peak (0.15..0.80)
    float exposure = 1.0f;
    float highlights = 1.0f;
    float shadows = 1.0f;
    float contrast = 1.0f;
    float saturation = 1.0f;
    float highlight_saturation = 1.0f;
    float blowout = 0.0f;
    float flare = 0.0f;
    float hue_correction = 0.75f;       // OKLCh hue preservation (0.75 = <1.5 deg hue error on bright sunsets)
    float color_grade_strength = 1.0f;
    float psychov_cone_response_exponent = 1.0f;
    float psychov_adaptive_anchor = 0.18f;
    float psychov_background_anchor = 0.18f;
    float psychov_gamut_compression = 1.0f;
    int psychov_target_gamut = 1;       // 0=BT.709, 1=BT.2020
    float psychov_compression = 1.0f;   // 0=automatic
    int psychov_human_gamut_conditioning = 0;
    int psychov_gamut_fill = 0;
    int psychov_fit_mode = 2;           // 0=none, 1=RGB clip, 2=A exact, 3=A smooth, 4=contrast trade
    float psychov_fit_power = 0.0f;     // 0=exact
    float vignette_strength = 0.0f;         // Default 0.0 in Reference preset to eliminate radial HDR vignettes
    float screen_gradient_strength = 0.0f;  // Default 0.0 = remove timecycle dark-edge screen gradient (bilateral-grid-safe)
};

struct DisplayCaps {
    bool initialized = false;
    bool windows_hdr_active = false;
    float min_nits = 0.0f;
    float max_nits = 1000.0f;
    float max_ff_nits = 250.0f;
};

// Fixed lock-free table for tracked Composite + PQ + UI + 2-plane compositor PSOs (64 slots with freed-slot reuse — fixes H5)
static constexpr size_t kMaxTrackedPsos = 64;
struct AtomicTrackedPso {
    std::atomic<uint64_t> pipeline_handle{0};
    std::atomic<uint64_t> layout_handle{0};
    std::atomic<uint32_t> param_index{UINT32_MAX};
    std::atomic<uint8_t>  kind{kShaderComposite};
    std::atomic<uint8_t>  pw_word{1};
    std::atomic<uint8_t>  flags_word{2};
};

// Per-command-list active tracked PSO state attached directly via ReShade private data (fixes M1:
// unlimited command lists, O(1) lookup, and safe when Reset() and Draw() run on different threads)
struct __declspec(uuid("4a9f2d81-7b3e-4c19-9f5a-8d2e1b6c3a40")) ActiveCmdPso {
    uint64_t layout_handle = 0;
    uint32_t param_index = UINT32_MAX;
    uint8_t  kind = kShaderComposite;
    uint8_t  pw_word = 1;
    uint8_t  flags_word = 2;
    bool     active = false;
};

struct PlanesLayoutInfo {
    uint32_t param_index = UINT32_MAX;
    uint32_t word_count = 0;
};

// Global state
std::mutex g_cfg_mutex;
Config g_cfg{};
std::atomic<int> g_enable_tonemapper_hook{1}; // Atomic copy for lock-free pipeline creation checks (M6)

std::mutex g_caps_mutex;
DisplayCaps g_last_caps{};
bool g_caps_from_containing_output = false; // H3: don't let native try_enable_hdr clobber exact ContainingOutput peak
uint32_t g_last_sc_width = 0;
uint32_t g_last_sc_height = 0;
int g_last_sc_format = 0;
int g_last_sc_colorspace = 0;
uint32_t g_last_rs_colorspace = 0;

// Formal C++20 UB-free atomic seqlock snapshot of RenoDXShaderData (30 DWORDs)
static constexpr size_t kShaderDataWords = 30;
std::mutex g_shader_data_write_mutex;
std::atomic<uint64_t> g_shader_data_seq{0};
std::atomic<uint32_t> g_shader_data_words[kShaderDataWords]{};

std::atomic<bool> g_hook_installed{false};
std::atomic<bool> g_hdr_applied{false};
std::atomic<bool> g_last_sc_is_pq{false};
TryEnableHdrFn g_orig_try_enable_hdr = nullptr;
void **g_patched_slot = nullptr;

// Pipeline layout & PSO tracking (thread-safe across larp's multi-threaded PSO compilers)
std::shared_mutex g_layout_mutex;
std::unordered_map<uint64_t, uint32_t> g_layout_param_index;
std::unordered_map<uint64_t, PlanesLayoutInfo> g_planes_layout_info;

std::mutex g_pso_write_mutex;
AtomicTrackedPso g_renodx_psos[kMaxTrackedPsos];
std::atomic<uint32_t> g_renodx_pso_highwater{0};
std::atomic<uint32_t> g_comp_pso_count{0};
std::atomic<uint32_t> g_pq_pso_count{0};
std::atomic<uint32_t> g_ui_pso_count{0};
std::atomic<uint32_t> g_planes_ui_pso_count{0};
std::atomic<bool>     g_ui_synced_frame{false}; // Latched per-frame on present so 886e627b & 6c948c6e never disagree mid-frame
std::atomic<uint64_t> g_comp_draw_count{0};
std::atomic<uint64_t> g_pq_draw_count{0};
std::atomic<uint64_t> g_ui_draw_count{0};
std::atomic<uint64_t> g_planes_ui_draw_count{0};
std::atomic<uint32_t> g_detected_heap_view_slot{606783u};
std::atomic<bool>     g_host_no_gradient{false};
std::atomic<bool>     g_host_no_overlay{false};
std::atomic<bool>     g_host_no_vignette{false};
std::atomic<float>    g_screen_gradient_strength{0.0f};

// Thread-local staging buffers for create_pipeline_layout & create_pipeline -> init_pipeline
thread_local std::vector<reshade::api::pipeline_layout_param> tl_layout_params;
thread_local uint32_t tl_replaced_param_index = UINT32_MAX;
thread_local uint8_t  tl_replaced_kind = kShaderComposite;
thread_local uint8_t  tl_replaced_variant = 0;
thread_local bool     tl_in_planes_override = false;

uint64_t fnv1a64(const void *data, size_t size) {
    const auto *bytes = reinterpret_cast<const uint8_t *>(data);
    uint64_t h = 0xcbf29ce484222325ULL;
    for (size_t i = 0; i < size; ++i) {
        h ^= bytes[i];
        h *= 0x100000001b3ULL;
    }
    return h;
}

uint32_t read_u32_le(const uint8_t *p) {
    uint32_t v = 0;
    std::memcpy(&v, p, sizeof(v));
    return v;
}

// Generic DXBC ISG1/OSG1 Pixel Shader signature matcher (0 false positives across 50,142 cached shaders)
bool matches_ps_dxbc_signature(const void *code, size_t code_size, size_t min_size, size_t max_size, uint64_t want_isg1, uint64_t want_osg1) {
    if (!code || code_size < min_size || code_size > max_size) return false;
    const auto *b = reinterpret_cast<const uint8_t *>(code);
    if (std::memcmp(b, "DXBC", 4) != 0) return false;
    const uint32_t total_size = read_u32_le(b + 24);
    const uint32_t chunk_count = read_u32_le(b + 28);
    if (total_size > code_size || chunk_count == 0 || chunk_count > 32) return false;
    if (32u + chunk_count * 4u > code_size) return false;

    bool is_ps = false;
    bool isg_ok = false;
    bool osg_ok = false;
    for (uint32_t i = 0; i < chunk_count; ++i) {
        const uint32_t off = read_u32_le(b + 32u + i * 4u);
        if (off + 8u > code_size) continue;
        const uint32_t clen = read_u32_le(b + off + 4u);
        if (off + 8u + clen > code_size) continue;
        if (std::memcmp(b + off, "DXIL", 4) == 0 && clen >= 4u) {
            const uint32_t pver = read_u32_le(b + off + 8u);
            if (((pver >> 16u) & 0xFFFFu) == 0u) is_ps = true;
        } else if (std::memcmp(b + off, "ISG1", 4) == 0) {
            if (fnv1a64(b + off, 8u + clen) == want_isg1) isg_ok = true;
        } else if (std::memcmp(b + off, "OSG1", 4) == 0) {
            if (fnv1a64(b + off, 8u + clen) == want_osg1) osg_ok = true;
        }
    }
    return is_ps && isg_ok && osg_ok;
}

bool matches_composite_dxbc_signature(const void *code, size_t code_size) {
    return matches_ps_dxbc_signature(code, code_size, 12000u, 65536u, kCompIsg1Hash, kCompOsg1Hash) ||
           matches_ps_dxbc_signature(code, code_size, 12000u, 65536u, kCompDxcIsg1Hash, kCompDxcOsg1Hash);
}

bool matches_pq_dxbc_signature(const void *code, size_t code_size) {
    return matches_ps_dxbc_signature(code, code_size, 8000u, 16000u, kPqIsg1Hash, kPqOsg1Hash) ||
           matches_ps_dxbc_signature(code, code_size, 8000u, 16000u, kPqDxcIsg1Hash, kPqDxcOsg1Hash);
}

bool matches_ui_dxbc_signature(const void *code, size_t code_size) {
    return matches_ps_dxbc_signature(code, code_size, 4000u, 12000u, kUiIsg1Hash, kUiOsg1Hash);
}

// Match larp's host 2-plane UI compositor pixel shader (SM 5.x SHEX/SHDR with ST.2084 PQ + BT.709->BT.2020 constants)
// and optionally extract exact paper_white_nits / flags DWORD offsets from RDEF.
bool matches_larp_planes_ps(const void *code, size_t code_size, uint8_t &out_pw_word, uint8_t &out_flags_word) {
    out_pw_word = 1u;
    out_flags_word = 2u;
    if (!code || code_size < 512u || code_size > 32768u) return false;
    const auto *b = reinterpret_cast<const uint8_t *>(code);
    if (std::memcmp(b, "DXBC", 4) != 0) return false;
    const uint32_t total_size = read_u32_le(b + 24);
    const uint32_t chunk_count = read_u32_le(b + 28);
    if (total_size > code_size || chunk_count == 0 || chunk_count > 32) return false;
    if (32u + chunk_count * 4u > code_size) return false;

    bool has_shex_ps = false;
    uint32_t const_mask = 0;
    const uint8_t *rdef_body = nullptr;
    uint32_t rdef_len = 0;

    for (uint32_t i = 0; i < chunk_count; ++i) {
        const uint32_t off = read_u32_le(b + 32u + i * 4u);
        if (off + 8u > code_size) continue;
        const uint32_t clen = read_u32_le(b + off + 4u);
        if (off + 8u + clen > code_size) continue;
        if ((std::memcmp(b + off, "SHEX", 4) == 0 || std::memcmp(b + off, "SHDR", 4) == 0) && clen >= 8u) {
            const uint8_t *body = b + off + 8u;
            const uint32_t ver = read_u32_le(body);
            if (((ver >> 16u) & 0xFFFFu) == 0u) { // SM 4/5 Pixel Shader
                has_shex_ps = true;
                for (uint32_t pos = 0; pos + 4u <= clen; pos += 4u) {
                    const uint32_t w = read_u32_le(body + pos);
                    if (w == 0x429DB000u)      const_mask |= 1u << 0; // 78.84375f (PQ M2)
                    else if (w == 0x3E232000u) const_mask |= 1u << 1; // 0.1593017578125f (PQ M1)
                    else if (w == 0x3F560000u) const_mask |= 1u << 2; // 0.8359375f (PQ C1)
                    else if (w == 0x4196D000u) const_mask |= 1u << 3; // 18.8515625f (PQ C2)
                    else if (w == 0x41958000u) const_mask |= 1u << 4; // 18.6875f (PQ C3)
                    else if (w == 0x3F209D8Bu) const_mask |= 1u << 5; // 0.6274039f (BT.709->BT.2020 R.r)
                }
            }
        } else if (std::memcmp(b + off, "RDEF", 4) == 0 && clen >= 28u) {
            rdef_body = b + off + 8u;
            rdef_len = clen;
        }
    }

    if (!has_shex_ps || const_mask != 0x3Fu) return false;

    // Optional RDEF reflection pass to auto-detect exact DWORD offsets across forks
    if (rdef_body && rdef_len >= 28u) {
        const uint32_t cb_count = read_u32_le(rdef_body + 0u);
        const uint32_t cb_off   = read_u32_le(rdef_body + 4u);
        const uint32_t target   = read_u32_le(rdef_body + 16u);
        const bool is_rd11 = (rdef_len >= 60u) && (((target >> 8u) & 0xFFu) >= 5u) && (read_u32_le(rdef_body + 32u) == 60u);
        const uint32_t cb_stride  = is_rd11 ? read_u32_le(rdef_body + 36u) : 24u;
        const uint32_t var_stride = is_rd11 ? read_u32_le(rdef_body + 44u) : 24u;
        if (cb_count > 0u && cb_count <= 16u && cb_stride >= 24u && cb_stride <= 128u && var_stride >= 24u && var_stride <= 128u) {
            for (uint32_t cbi = 0; cbi < cb_count; ++cbi) {
                const uint64_t cpos = static_cast<uint64_t>(cb_off) + static_cast<uint64_t>(cbi) * cb_stride;
                if (cpos + 24u > rdef_len) break;
                const uint32_t var_count = read_u32_le(rdef_body + cpos + 4u);
                const uint32_t var_off   = read_u32_le(rdef_body + cpos + 8u);
                if (var_count > 32u) continue;
                for (uint32_t vi = 0; vi < var_count; ++vi) {
                    const uint64_t vpos = static_cast<uint64_t>(var_off) + static_cast<uint64_t>(vi) * var_stride;
                    if (vpos + 12u > rdef_len) break;
                    const uint32_t vname_off = read_u32_le(rdef_body + vpos + 0u);
                    const uint32_t start_off = read_u32_le(rdef_body + vpos + 4u);
                    if (vname_off >= rdef_len || (start_off & 3u) != 0u || start_off >= 32u) continue;
                    const char *vname = reinterpret_cast<const char *>(rdef_body + vname_off);
                    const size_t max_len = rdef_len - vname_off;
                    const size_t vlen = strnlen(vname, max_len);
                    if (vlen == max_len) continue; // not null-terminated within chunk
                    if (std::strcmp(vname, "paper_white_nits") == 0 || std::strcmp(vname, "paper_white") == 0) {
                        out_pw_word = static_cast<uint8_t>(start_off / 4u);
                    } else if (std::strcmp(vname, "flags") == 0) {
                        out_flags_word = static_cast<uint8_t>(start_off / 4u);
                    }
                }
            }
        }
    }
    return true;
}

// Lightweight, bounds-checked LLVM 3.7 DXIL bitcode analyzer:
// - Verifies PS_Composite unique table/CB offsets (1296, 992, 1216, 1248, 1280, 1344) -> 0 false positives on any fork,
//   including when LARP_NO_VIGNETTE / LARP_NO_SCREEN_GRADIENT / LARP_NO_SCREEN_OVERLAY / LARP_NO_DOF are active.
// - Detects exact DM (+960: add_960 >= 2), NMB (+320), MaskedLUTs (+1088), Noise (+96: add_96 >= 2),
//   and host-stripped PostFX passes (vignette 576, screen gradient 656/720, screen overlay 1168).
// - Extracts the host fork's exact heap_view_slot (constant in [100000..999998], e.g. 606783)
struct DxilAnalysis {
    bool parsed = false;
    bool has_comp_sig = false;
    bool has_dm = false;
    bool has_nmb = false;
    bool has_mlut = false;
    bool has_noise = false;
    bool has_vig_const = false;
    bool has_grad_const = false;
    bool has_overlay_const = false;
    uint32_t heap_view_slot = 0;
};

struct DxilBitReader {
    const uint8_t *data = nullptr;
    size_t total_bits = 0;
    size_t bitpos = 0;
    bool eof = false;

    uint64_t read(uint32_t n) {
        if (n == 0) return 0;
        if (n > 64 || bitpos + n > total_bits) {
            eof = true;
            bitpos = total_bits;
            return 0;
        }
        uint64_t v = 0;
        for (uint32_t i = 0; i < n; ++i) {
            const size_t bi = bitpos >> 3;
            v |= (static_cast<uint64_t>((data[bi] >> (bitpos & 7)) & 1u)) << i;
            ++bitpos;
        }
        return v;
    }

    uint64_t vbr(uint32_t w) {
        if (w < 2 || w > 32) { eof = true; return 0; }
        uint64_t v = 0;
        uint32_t shift = 0;
        const uint64_t mask = (1ULL << (w - 1)) - 1ULL;
        const uint64_t cont = 1ULL << (w - 1);
        for (uint32_t iter = 0; iter < 16 && !eof; ++iter) {
            const uint64_t chunk = read(w);
            if (shift < 64) v |= (chunk & mask) << shift;
            if ((chunk & cont) == 0) return v;
            shift += (w - 1);
        }
        eof = true;
        return v;
    }

    void align32() {
        const size_t rem = bitpos & 31u;
        if (rem != 0) bitpos = std::min(bitpos + (32u - rem), total_bits);
    }
};

struct BcAbbrevOp {
    uint8_t kind = 0; // 0=lit, 1=fixed, 2=vbr, 3=array, 4=char6, 5=blob
    uint32_t arg = 0;
};

DxilAnalysis analyze_ps_dxil(const void *code, size_t code_size) {
    DxilAnalysis out{};
    if (!code || code_size < 64u) return out;
    const auto *b = reinterpret_cast<const uint8_t *>(code);
    if (std::memcmp(b, "DXBC", 4) != 0) return out;
    const uint32_t chunk_count = read_u32_le(b + 28);
    if (chunk_count == 0 || chunk_count > 32 || 32u + chunk_count * 4u > code_size) return out;

    const uint8_t *bc = nullptr;
    size_t bc_sz = 0;
    for (uint32_t i = 0; i < chunk_count; ++i) {
        const uint32_t off = read_u32_le(b + 32u + i * 4u);
        if (off + 32u > code_size) continue;
        const uint32_t clen = read_u32_le(b + off + 4u);
        if (off + 8u + clen > code_size) continue;
        if (std::memcmp(b + off, "DXIL", 4) == 0 && clen >= 24u) {
            const uint32_t rel_bc = read_u32_le(b + off + 24u);
            const uint32_t sz_bc = read_u32_le(b + off + 28u);
            const size_t abs_bc = static_cast<size_t>(off) + 16u + rel_bc;
            if (sz_bc >= 8u && abs_bc + sz_bc <= code_size && b[abs_bc] == 'B' && b[abs_bc + 1] == 'C') {
                bc = b + abs_bc + 4u;
                bc_sz = sz_bc - 4u;
                break;
            }
        }
    }
    if (!bc || bc_sz < 4u) return out;

    DxilBitReader r{bc, bc_sz * 8u, 0, false};
    std::unordered_map<uint32_t, std::vector<std::vector<BcAbbrevOp>>> block_info_abbrevs;

    uint32_t comp_mask = 0; // bits 0..5 for 1296, 992, 1216, 1248, 1280, 1344
    uint32_t hv_candidate = 0;
    uint32_t hv_count = 0;
    int64_t val_idx = 0;
    int64_t id_960 = -1;
    int64_t id_96 = -1;
    int64_t fn_inst_idx = 0;
    uint32_t add_960_cnt = 0;
    uint32_t add_96_cnt = 0;
    bool in_fn = false;

    auto read_abbrev_def = [&](std::vector<BcAbbrevOp> &ops) -> bool {
        const uint64_t nops = r.vbr(5);
        if (r.eof || nops > 64) return false;
        ops.clear();
        ops.reserve(static_cast<size_t>(nops));
        for (uint64_t i = 0; i < nops && !r.eof; ++i) {
            if (r.read(1) != 0) {
                ops.push_back({0u, static_cast<uint32_t>(r.vbr(8))});
            } else {
                const uint8_t enc = static_cast<uint8_t>(r.read(3));
                const uint32_t arg = (enc == 1u || enc == 2u) ? static_cast<uint32_t>(r.vbr(5)) : 0u;
                ops.push_back({enc, arg});
            }
        }
        return !r.eof;
    };

    auto parse_block = [&](auto &&self, uint32_t cur_bid, uint32_t abbrev_w, int depth, size_t limit_bits) -> void {
        if (depth > 8 || abbrev_w < 2 || abbrev_w > 16 || r.eof) return;
        std::vector<std::vector<BcAbbrevOp>> local_abbrevs;
        auto it_bi = block_info_abbrevs.find(cur_bid);
        if (it_bi != block_info_abbrevs.end()) local_abbrevs = it_bi->second;

        uint32_t rec_guard = 0;
        std::vector<uint64_t> rec;
        while (!r.eof && r.bitpos + abbrev_w <= limit_bits && ++rec_guard < 100000u) {
            const uint64_t eid = r.read(abbrev_w);
            if (eid == 0) {
                r.align32();
                return;
            } else if (eid == 1) {
                const uint32_t sub_id = static_cast<uint32_t>(r.vbr(8));
                const uint32_t sub_w = static_cast<uint32_t>(r.vbr(4));
                r.align32();
                const uint64_t sub_words = r.read(32);
                const size_t end_pos = std::min(r.bitpos + static_cast<size_t>(sub_words) * 32u, limit_bits);
                if (sub_id == 0) {
                    uint32_t bi_target = UINT32_MAX;
                    while (!r.eof && r.bitpos + sub_w <= end_pos) {
                        const uint64_t beid = r.read(sub_w);
                        if (beid == 0) { r.align32(); break; }
                        else if (beid == 2) {
                            std::vector<BcAbbrevOp> ops;
                            if (!read_abbrev_def(ops)) break;
                            if (bi_target != UINT32_MAX && block_info_abbrevs[bi_target].size() < 256) {
                                block_info_abbrevs[bi_target].push_back(std::move(ops));
                            }
                        } else if (beid == 3) {
                            const uint64_t code = r.vbr(6);
                            const uint64_t nops = r.vbr(6);
                            uint64_t first = 0;
                            for (uint64_t k = 0; k < nops && !r.eof; ++k) {
                                const uint64_t v = r.vbr(6);
                                if (k == 0) first = v;
                            }
                            if (code == 1 && nops >= 1) bi_target = static_cast<uint32_t>(first);
                        } else {
                            break;
                        }
                    }
                    r.bitpos = end_pos;
                } else if (sub_id == 8 || sub_id == 11 || sub_id == 12) {
                    const bool was_fn = in_fn;
                    if (sub_id == 12) {
                        in_fn = true;
                        fn_inst_idx = val_idx;
                    }
                    self(self, sub_id, sub_w, depth + 1, end_pos);
                    in_fn = was_fn;
                    r.bitpos = end_pos;
                } else {
                    r.bitpos = end_pos;
                }
            } else if (eid == 2) {
                std::vector<BcAbbrevOp> ops;
                if (!read_abbrev_def(ops)) return;
                if (local_abbrevs.size() < 256) local_abbrevs.push_back(std::move(ops));
            } else {
                uint32_t code = 0;
                rec.clear();
                if (eid == 3) {
                    code = static_cast<uint32_t>(r.vbr(6));
                    const uint64_t nops = r.vbr(6);
                    if (nops > 4096) { r.eof = true; return; }
                    for (uint64_t k = 0; k < nops && !r.eof; ++k) rec.push_back(r.vbr(6));
                } else {
                    const size_t aidx = static_cast<size_t>(eid - 4);
                    if (aidx >= local_abbrevs.size()) { r.eof = true; return; }
                    const auto &ops = local_abbrevs[aidx];
                    for (size_t oi = 0; oi < ops.size() && !r.eof; ++oi) {
                        const auto &op = ops[oi];
                        if (op.kind == 0u) rec.push_back(op.arg);
                        else if (op.kind == 1u) rec.push_back(r.read(op.arg));
                        else if (op.kind == 2u) rec.push_back(r.vbr(op.arg));
                        else if (op.kind == 3u) {
                            const uint64_t n = r.vbr(6);
                            if (oi + 1 >= ops.size() || n > 65536) { r.eof = true; return; }
                            const auto &eop = ops[++oi];
                            for (uint64_t k = 0; k < n && !r.eof; ++k) {
                                if (eop.kind == 1u) r.read(eop.arg);
                                else if (eop.kind == 2u) r.vbr(eop.arg);
                                else if (eop.kind == 4u) r.read(6);
                            }
                        } else if (op.kind == 4u) rec.push_back(r.read(6));
                        else if (op.kind == 5u) {
                            const uint64_t n = r.vbr(6);
                            r.align32();
                            r.bitpos = std::min(r.bitpos + static_cast<size_t>(n) * 8u, limit_bits);
                            r.align32();
                        }
                    }
                    if (rec.empty()) continue;
                    code = static_cast<uint32_t>(rec[0]);
                    rec.erase(rec.begin());
                }

                if (cur_bid == 8 && (code == 7u || code == 8u || code == 9u)) {
                    ++val_idx;
                } else if (cur_bid == 11) {
                    if (code != 1u) {
                        if (code == 4u && !rec.empty()) {
                            const uint64_t v = rec[0];
                            const int64_t sv = (v & 1ULL) ? -static_cast<int64_t>(v >> 1) : static_cast<int64_t>(v >> 1);
                            if (sv == 320) out.has_nmb = true;
                            else if (sv == 1088) out.has_mlut = true;
                            else if (sv == 960 && id_960 < 0 && !in_fn) id_960 = val_idx;
                            else if (sv == 96 && id_96 < 0 && !in_fn) id_96 = val_idx;
                            else if (sv == 576) out.has_vig_const = true;
                            else if (sv == 656 || sv == 720) out.has_grad_const = true;
                            else if (sv == 1168) out.has_overlay_const = true;
                            else if (sv == 1296) comp_mask |= 1u << 0;
                            else if (sv == 992) comp_mask |= 1u << 1;
                            else if (sv == 1216) comp_mask |= 1u << 2;
                            else if (sv == 1248) comp_mask |= 1u << 3;
                            else if (sv == 1280) comp_mask |= 1u << 4;
                            else if (sv == 1344) comp_mask |= 1u << 5;
                            else if (sv >= 100000 && sv <= 999998) {
                                const uint32_t c = static_cast<uint32_t>(sv);
                                if (hv_count == 0) { hv_candidate = c; hv_count = 1; }
                                else if (hv_candidate != c) { ++hv_count; }
                            }
                        }
                        if (in_fn) ++fn_inst_idx;
                        else ++val_idx;
                    }
                } else if (cur_bid == 12) {
                    if (code == 2u && rec.size() >= 3 && rec[2] == 0u) {
                        const int64_t a = fn_inst_idx - static_cast<int64_t>(rec[0]);
                        const int64_t b_op = fn_inst_idx - static_cast<int64_t>(rec[1]);
                        if (id_960 >= 0 && (a == id_960 || b_op == id_960)) ++add_960_cnt;
                        if (id_96 >= 0 && (a == id_96 || b_op == id_96)) ++add_96_cnt;
                    }
                    if (code != 1u && code != 10u && code != 11u && code != 12u && code != 15u &&
                        code != 24u && code != 31u && code != 32u && code != 35u && code != 36u &&
                        code != 39u && code != 42u) {
                        ++fn_inst_idx;
                    }
                }
            }
        }
    };

    parse_block(parse_block, UINT32_MAX, 2u, 0, r.total_bits);
    out.parsed = !r.eof;
    out.has_comp_sig = (comp_mask == 0x3Fu);
    out.has_dm = (add_960_cnt >= 2u);
    out.has_noise = (add_96_cnt >= 2u) || out.has_mlut;
    if (hv_count == 1u) out.heap_view_slot = hv_candidate;
    return out;
}

std::wstring get_addon_dir() {
    wchar_t path[MAX_PATH] = {};
    HMODULE self = nullptr;
    if (GetModuleHandleExW(
            GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
            reinterpret_cast<LPCWSTR>(&get_addon_dir), &self)) {
        GetModuleFileNameW(self, path, MAX_PATH);
        wchar_t *slash = wcsrchr(path, L'\\');
        if (slash) *(slash + 1) = L'\0';
    }
    return path;
}

void log_info(const char *fmt, ...) {
    char buf[1024];
    va_list args;
    va_start(args, fmt);
    vsnprintf(buf, sizeof(buf), fmt, args);
    va_end(args);
    reshade::log::message(reshade::log::level::info, buf);
}

void log_warn(const char *fmt, ...) {
    char buf[1024];
    va_list args;
    va_start(args, fmt);
    vsnprintf(buf, sizeof(buf), fmt, args);
    va_end(args);
    reshade::log::message(reshade::log::level::warning, buf);
}

float read_ini_float(const wchar_t *ini, const wchar_t *sec, const wchar_t *key, float fallback) {
    wchar_t buf[64] = {};
    GetPrivateProfileStringW(sec, key, L"", buf, 64, ini);
    if (buf[0] == L'\0') return fallback;
    wchar_t *end = nullptr;
    float v = wcstof(buf, &end);
    return (end != buf && std::isfinite(v)) ? v : fallback;
}

void write_ini_int(const wchar_t *ini, const wchar_t *sec, const wchar_t *key, int val) {
    wchar_t buf[32];
    swprintf_s(buf, L"%d", val);
    WritePrivateProfileStringW(sec, key, buf, ini);
}

void write_ini_float(const wchar_t *ini, const wchar_t *sec, const wchar_t *key, float val) {
    wchar_t buf[32];
    swprintf_s(buf, L"%.4f", val);
    WritePrivateProfileStringW(sec, key, buf, ini);
}

void resolve_effective_nits(const Config &cfg, const DisplayCaps &caps, float &min_nits, float &max_nits, float &max_ff_nits) {
    min_nits = (cfg.min_nits_override >= 0.0f) ? cfg.min_nits_override : caps.min_nits;
    max_nits = (cfg.max_nits_override > 0.0f) ? cfg.max_nits_override : caps.max_nits;
    max_ff_nits = (cfg.max_ff_nits_override > 0.0f) ? cfg.max_ff_nits_override : caps.max_ff_nits;
    min_nits = std::clamp(min_nits, 0.0f, 10.0f);
    max_nits = std::clamp(max_nits, 100.0f, 10000.0f);
    max_ff_nits = std::clamp(max_ff_nits, 50.0f, max_nits);
}

RenoDXShaderData compute_shader_data(const Config &cfg, const DisplayCaps &caps) {
    float min_nits = 0.0f, disp_max_nits = 1000.0f, disp_max_ff = 250.0f;
    resolve_effective_nits(cfg, caps, min_nits, disp_max_nits, disp_max_ff);
    const float target_peak = (cfg.peak_nits > 0.0f) ? cfg.peak_nits : disp_max_nits;

    RenoDXShaderData d{};
    d.tone_map_type = static_cast<float>(cfg.tone_map_type);
    d.peak_nits = std::clamp(target_peak, 200.0f, 4000.0f);
    d.game_nits = std::clamp(cfg.game_nits, 80.0f, 500.0f);
    d.heap_view_slot = g_detected_heap_view_slot.load(std::memory_order_relaxed);
    d.exposure = cfg.exposure;
    d.highlights = cfg.highlights;
    d.shadows = cfg.shadows;
    d.contrast = cfg.contrast;
    d.saturation = cfg.saturation;
    d.highlight_saturation = cfg.highlight_saturation;
    d.blowout = cfg.blowout;
    d.flare = cfg.flare;
    d.hue_correction = cfg.hue_correction;
    d.color_grade_strength = cfg.color_grade_strength;
    d.vignette_strength = cfg.vignette_strength;
    d.flags = cfg.enabled ? 1.0f : 0.0f;
    d.ui_nits = (cfg.ui_nits > 0.5f) ? std::clamp(cfg.ui_nits, 50.0f, 500.0f) : 0.0f;
    d.white_clip = (cfg.white_clip > 0.5f) ? std::clamp(cfg.white_clip, 4.0f, 50.0f) : 0.0f;
    d.shoulder_start = (cfg.shoulder_start > 0.05f) ? std::clamp(cfg.shoulder_start, 0.15f, 0.80f) : 0.0f;
    d.psychov_cone_response_exponent = std::clamp(cfg.psychov_cone_response_exponent, 0.1f, 4.0f);
    d.psychov_adaptive_anchor = std::clamp(cfg.psychov_adaptive_anchor, 0.001f, 4.0f);
    // Match the PsychoV35 shader's peak in Scene paper white units. Leave room
    // for the cone response's 1 - anchor_power denominator below the peak.
    const float scene_peak = d.peak_nits / std::min(d.game_nits, d.peak_nits);
    const float background_anchor_limit = std::min(4.0f, 0.99f * scene_peak);
    d.psychov_background_anchor = std::clamp(cfg.psychov_background_anchor, 0.001f, background_anchor_limit);
    d.psychov_gamut_compression = std::clamp(cfg.psychov_gamut_compression, 0.0f, 1.0f);
    d.psychov_target_gamut = static_cast<float>(std::clamp(cfg.psychov_target_gamut, 0, 1));
    d.psychov_compression = std::clamp(cfg.psychov_compression, 0.0f, 4.0f);
    d.psychov_human_gamut_conditioning = cfg.psychov_human_gamut_conditioning ? 1.0f : 0.0f;
    d.psychov_gamut_fill = cfg.psychov_gamut_fill ? 1.0f : 0.0f;
    d.psychov_fit_mode = static_cast<float>(std::clamp(cfg.psychov_fit_mode, 0, 4));
    d.psychov_fit_power = std::clamp(cfg.psychov_fit_power, 0.0f, 8.0f);
    d.ui_flags = 0.0f; // Dynamically populated per bind when 6c948c6e + 886e627b are both active in HDR
    return d;
}

void publish_shader_data_from(const Config &cfg, const DisplayCaps &caps) {
    g_screen_gradient_strength.store(std::clamp(cfg.screen_gradient_strength, 0.0f, 1.0f), std::memory_order_relaxed);
    const RenoDXShaderData d = compute_shader_data(cfg, caps);
    uint32_t words[kShaderDataWords];
    static_assert(sizeof(words) == sizeof(RenoDXShaderData), "word array must match RenoDXShaderData");
    std::memcpy(words, &d, sizeof(words));

    std::lock_guard<std::mutex> wlock(g_shader_data_write_mutex);
    const uint64_t seq = g_shader_data_seq.load(std::memory_order_relaxed);
    g_shader_data_seq.store(seq + 1, std::memory_order_relaxed);
    std::atomic_thread_fence(std::memory_order_release);
    for (size_t i = 0; i < kShaderDataWords; ++i) {
        g_shader_data_words[i].store(words[i], std::memory_order_relaxed);
    }
    g_shader_data_seq.store(seq + 2, std::memory_order_release);
}

void publish_shader_data_locked_cfg(const Config &cfg) {
    DisplayCaps caps{};
    {
        std::lock_guard<std::mutex> lock(g_caps_mutex);
        caps = g_last_caps;
    }
    publish_shader_data_from(cfg, caps);
}

void publish_shader_data() {
    Config cfg{};
    {
        std::lock_guard<std::mutex> lock(g_cfg_mutex);
        cfg = g_cfg;
    }
    publish_shader_data_locked_cfg(cfg);
}

RenoDXShaderData read_shader_data_lockfree() {
    uint32_t words[kShaderDataWords];
    for (;;) {
        const uint64_t s1 = g_shader_data_seq.load(std::memory_order_acquire);
        if (s1 & 1u) continue;
        for (size_t i = 0; i < kShaderDataWords; ++i) {
            words[i] = g_shader_data_words[i].load(std::memory_order_relaxed);
        }
        std::atomic_thread_fence(std::memory_order_acquire);
        const uint64_t s2 = g_shader_data_seq.load(std::memory_order_relaxed);
        if (s1 == s2) {
            RenoDXShaderData out{};
            std::memcpy(&out, words, sizeof(out));
            return out;
        }
    }
}

void save_config_to_ini(const Config &c) {
    std::wstring ini = get_addon_dir() + L"larp-hdr.ini";
    write_ini_int(ini.c_str(), L"HDR", L"Mode", c.mode);
    write_ini_float(ini.c_str(), L"HDR", L"MinNits", c.min_nits_override);
    write_ini_float(ini.c_str(), L"HDR", L"MaxNits", c.max_nits_override);
    write_ini_float(ini.c_str(), L"HDR", L"MaxFullFrameNits", c.max_ff_nits_override);
    write_ini_int(ini.c_str(), L"HDR", L"SendHDR10MetaData", c.send_metadata);
    write_ini_int(ini.c_str(), L"HDR", L"EnableTonemapperHook", c.enable_tonemapper_hook);

    write_ini_int(ini.c_str(), L"RenoDX", L"Enabled", c.enabled);
    write_ini_int(ini.c_str(), L"RenoDX", L"ToneMapType", c.tone_map_type);
    write_ini_float(ini.c_str(), L"RenoDX", L"PeakNits", c.peak_nits);
    write_ini_float(ini.c_str(), L"RenoDX", L"GameNits", c.game_nits);
    write_ini_float(ini.c_str(), L"RenoDX", L"UiNits", c.ui_nits);
    write_ini_float(ini.c_str(), L"RenoDX", L"WhiteClip", c.white_clip);
    write_ini_float(ini.c_str(), L"RenoDX", L"ShoulderStart", c.shoulder_start);
    write_ini_float(ini.c_str(), L"RenoDX", L"Exposure", c.exposure);
    write_ini_float(ini.c_str(), L"RenoDX", L"Highlights", c.highlights);
    write_ini_float(ini.c_str(), L"RenoDX", L"Shadows", c.shadows);
    write_ini_float(ini.c_str(), L"RenoDX", L"Contrast", c.contrast);
    write_ini_float(ini.c_str(), L"RenoDX", L"Saturation", c.saturation);
    write_ini_float(ini.c_str(), L"RenoDX", L"HighlightSaturation", c.highlight_saturation);
    write_ini_float(ini.c_str(), L"RenoDX", L"Blowout", c.blowout);
    write_ini_float(ini.c_str(), L"RenoDX", L"Flare", c.flare);
    write_ini_float(ini.c_str(), L"RenoDX", L"HueCorrection", c.hue_correction);
    write_ini_float(ini.c_str(), L"RenoDX", L"ColorGradeStrength", c.color_grade_strength);
    write_ini_float(ini.c_str(), L"RenoDX", L"PsychoVConeResponseExponent", c.psychov_cone_response_exponent);
    write_ini_float(ini.c_str(), L"RenoDX", L"PsychoVAdaptiveAnchor", c.psychov_adaptive_anchor);
    write_ini_float(ini.c_str(), L"RenoDX", L"PsychoVBackgroundAnchor", c.psychov_background_anchor);
    write_ini_float(ini.c_str(), L"RenoDX", L"PsychoVGamutCompression", c.psychov_gamut_compression);
    write_ini_int(ini.c_str(), L"RenoDX", L"PsychoVTargetGamut", c.psychov_target_gamut);
    write_ini_float(ini.c_str(), L"RenoDX", L"PsychoVCompression", c.psychov_compression);
    write_ini_int(ini.c_str(), L"RenoDX", L"PsychoVHumanGamutConditioning", c.psychov_human_gamut_conditioning);
    write_ini_int(ini.c_str(), L"RenoDX", L"PsychoVGamutFill", c.psychov_gamut_fill);
    write_ini_int(ini.c_str(), L"RenoDX", L"PsychoVFitMode", c.psychov_fit_mode);
    write_ini_float(ini.c_str(), L"RenoDX", L"PsychoVFitPower", c.psychov_fit_power);
    write_ini_float(ini.c_str(), L"RenoDX", L"VignetteStrength", c.vignette_strength);
    write_ini_float(ini.c_str(), L"RenoDX", L"ScreenGradientStrength", c.screen_gradient_strength);
}

bool env_flag_on(const wchar_t *name) {
    wchar_t buf[16] = {};
    DWORD n = GetEnvironmentVariableW(name, buf, 16);
    if (n == 0 || n >= 16) return false;
    const wchar_t *p = buf;
    while (*p == L' ' || *p == L'\t') ++p;
    return (*p == L'1') && (p[1] == L'\0' || p[1] == L' ' || p[1] == L'\t');
}

float composite_strip_flags_float() {
    uint32_t mask = 0;
    if (g_host_no_gradient.load(std::memory_order_relaxed)) mask |= 1u;
    if (g_host_no_overlay.load(std::memory_order_relaxed))  mask |= 2u;
    if (g_host_no_vignette.load(std::memory_order_relaxed)) mask |= 4u;
    return static_cast<float>(mask);
}

void detect_host_postfx_env() {
    if (env_flag_on(L"LARP_NO_SCREEN_GRADIENT") || env_flag_on(L"DARNER_NO_SCREEN_GRADIENT")) {
        g_host_no_gradient.store(true, std::memory_order_relaxed);
    }
    if (env_flag_on(L"LARP_NO_SCREEN_OVERLAY") || env_flag_on(L"DARNER_NO_SCREEN_OVERLAY")) {
        g_host_no_overlay.store(true, std::memory_order_relaxed);
    }
    if (env_flag_on(L"LARP_NO_VIGNETTE") || env_flag_on(L"DARNER_NO_VIGNETTE")) {
        g_host_no_vignette.store(true, std::memory_order_relaxed);
    }
}

void load_config() {
    detect_host_postfx_env();
    Config copy{};
    bool write_default = false;
    {
        std::lock_guard<std::mutex> lock(g_cfg_mutex);
        std::wstring ini = get_addon_dir() + L"larp-hdr.ini";
        if (GetFileAttributesW(ini.c_str()) == INVALID_FILE_ATTRIBUTES) {
            copy = g_cfg;
            write_default = true;
        } else {
            g_cfg.mode = GetPrivateProfileIntW(L"HDR", L"Mode", 1, ini.c_str());
            g_cfg.min_nits_override = read_ini_float(ini.c_str(), L"HDR", L"MinNits", -1.0f);
            g_cfg.max_nits_override = read_ini_float(ini.c_str(), L"HDR", L"MaxNits", 0.0f);
            g_cfg.max_ff_nits_override = read_ini_float(ini.c_str(), L"HDR", L"MaxFullFrameNits", 0.0f);
            g_cfg.send_metadata = GetPrivateProfileIntW(L"HDR", L"SendHDR10MetaData", 0, ini.c_str());
            g_cfg.enable_tonemapper_hook = GetPrivateProfileIntW(L"HDR", L"EnableTonemapperHook", 1, ini.c_str());

            g_cfg.enabled = GetPrivateProfileIntW(L"RenoDX", L"Enabled", 1, ini.c_str());
            g_cfg.tone_map_type = std::clamp(static_cast<int>(GetPrivateProfileIntW(L"RenoDX", L"ToneMapType", 1, ini.c_str())), 0, 7);
            const float ini_peak = read_ini_float(ini.c_str(), L"RenoDX", L"PeakNits", 0.0f);
            g_cfg.peak_nits = (ini_peak <= 0.0f) ? 0.0f : std::clamp(ini_peak, 200.0f, 4000.0f);
            g_cfg.game_nits = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"GameNits", 203.0f), 80.0f, 500.0f);
            const float ini_ui = read_ini_float(ini.c_str(), L"RenoDX", L"UiNits", 0.0f);
            g_cfg.ui_nits = (ini_ui <= 0.5f) ? 0.0f : std::clamp(ini_ui, 50.0f, 500.0f);
            const float ini_wc = read_ini_float(ini.c_str(), L"RenoDX", L"WhiteClip", 0.0f);
            g_cfg.white_clip = (ini_wc <= 0.5f) ? 0.0f : std::clamp(ini_wc, 4.0f, 50.0f);
            const float ini_sh = read_ini_float(ini.c_str(), L"RenoDX", L"ShoulderStart", 0.0f);
            g_cfg.shoulder_start = (ini_sh <= 0.05f) ? 0.0f : std::clamp(ini_sh, 0.15f, 0.80f);
            g_cfg.exposure = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"Exposure", 1.0f), 0.0f, 2.0f);
            g_cfg.highlights = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"Highlights", 1.0f), 0.0f, 2.0f);
            g_cfg.shadows = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"Shadows", 1.0f), 0.0f, 2.0f);
            g_cfg.contrast = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"Contrast", 1.0f), 0.0f, 2.0f);
            g_cfg.saturation = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"Saturation", 1.0f), 0.0f, 2.0f);
            g_cfg.highlight_saturation = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"HighlightSaturation", 1.0f), 0.0f, 2.0f);
            g_cfg.blowout = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"Blowout", 0.0f), 0.0f, 1.0f);
            g_cfg.flare = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"Flare", 0.0f), 0.0f, 1.0f);
            g_cfg.hue_correction = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"HueCorrection", 0.75f), 0.0f, 1.0f);
            g_cfg.color_grade_strength = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"ColorGradeStrength", 1.0f), 0.0f, 1.0f);
            g_cfg.psychov_cone_response_exponent = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"PsychoVConeResponseExponent", 1.0f), 0.1f, 4.0f);
            g_cfg.psychov_adaptive_anchor = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"PsychoVAdaptiveAnchor", 0.18f), 0.001f, 4.0f);
            g_cfg.psychov_background_anchor = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"PsychoVBackgroundAnchor", 0.18f), 0.001f, 4.0f);
            g_cfg.psychov_gamut_compression = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"PsychoVGamutCompression", 1.0f), 0.0f, 1.0f);
            g_cfg.psychov_target_gamut = std::clamp(static_cast<int>(GetPrivateProfileIntW(L"RenoDX", L"PsychoVTargetGamut", 1, ini.c_str())), 0, 1);
            g_cfg.psychov_compression = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"PsychoVCompression", 1.0f), 0.0f, 4.0f);
            g_cfg.psychov_human_gamut_conditioning = GetPrivateProfileIntW(L"RenoDX", L"PsychoVHumanGamutConditioning", 0, ini.c_str()) != 0;
            g_cfg.psychov_gamut_fill = GetPrivateProfileIntW(L"RenoDX", L"PsychoVGamutFill", 0, ini.c_str()) != 0;
            g_cfg.psychov_fit_mode = std::clamp(static_cast<int>(GetPrivateProfileIntW(L"RenoDX", L"PsychoVFitMode", 2, ini.c_str())), 0, 4);
            g_cfg.psychov_fit_power = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"PsychoVFitPower", 0.0f), 0.0f, 8.0f);
            g_cfg.vignette_strength = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"VignetteStrength", 0.0f), 0.0f, 1.0f);
            g_cfg.screen_gradient_strength = std::clamp(read_ini_float(ini.c_str(), L"RenoDX", L"ScreenGradientStrength", 0.0f), 0.0f, 1.0f);
            copy = g_cfg;
        }
        g_enable_tonemapper_hook.store(copy.enable_tonemapper_hook, std::memory_order_relaxed);
    }
    if (write_default) {
        save_config_to_ini(copy);
    }
    publish_shader_data_locked_cfg(copy);
}

Config snapshot_config() {
    std::lock_guard<std::mutex> lock(g_cfg_mutex);
    return g_cfg;
}

bool read_output_desc(IDXGIOutput *output, DXGI_OUTPUT_DESC1 &desc) {
    if (!output) return false;
    IDXGIOutput6 *output6 = nullptr;
    bool ok = false;
    if (SUCCEEDED(output->QueryInterface(__uuidof(IDXGIOutput6), reinterpret_cast<void **>(&output6))) && output6) {
        ok = SUCCEEDED(output6->GetDesc1(&desc));
        output6->Release();
    }
    return ok;
}

void fill_caps_from_desc(const DXGI_OUTPUT_DESC1 &desc, DisplayCaps &caps) {
    caps.initialized = true;
    const bool is_hdr = (desc.ColorSpace == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020);
    caps.windows_hdr_active = is_hdr;
    if (is_hdr) {
        // Preserve 0.0 nits for OLEDs (DXGI reports MinLuminance == 0.0f on true-black displays).
        caps.min_nits = (std::isfinite(desc.MinLuminance) && desc.MinLuminance >= 0.0f && desc.MinLuminance < 10.0f)
                            ? desc.MinLuminance
                            : 0.0f;
        caps.max_nits = (std::isfinite(desc.MaxLuminance) && desc.MaxLuminance >= 100.0f && desc.MaxLuminance <= 10000.0f)
                            ? desc.MaxLuminance
                            : 1000.0f;
        caps.max_ff_nits = (std::isfinite(desc.MaxFullFrameLuminance) && desc.MaxFullFrameLuminance >= 50.0f &&
                            desc.MaxFullFrameLuminance <= caps.max_nits)
                               ? desc.MaxFullFrameLuminance
                               : (caps.max_nits * 0.25f);
    }
}

DisplayCaps query_display_caps(IDXGIOutput *preferred_output = nullptr) {
    DisplayCaps caps{};
    {
        std::lock_guard<std::mutex> lock(g_caps_mutex);

        if (preferred_output) {
            DXGI_OUTPUT_DESC1 desc{};
            if (read_output_desc(preferred_output, desc)) {
                log_info("DXGI ContainingOutput cs=%d min=%.4f max=%.1f maxFF=%.1f",
                         static_cast<int>(desc.ColorSpace),
                         desc.MinLuminance, desc.MaxLuminance, desc.MaxFullFrameLuminance);
                fill_caps_from_desc(desc, caps);
                g_last_caps = caps;
                g_caps_from_containing_output = true;
                goto done;
            }
        }

        HMONITOR target_mon = nullptr;
        if (HWND fg = GetForegroundWindow()) {
            DWORD pid = 0;
            GetWindowThreadProcessId(fg, &pid);
            if (pid == GetCurrentProcessId()) {
                target_mon = MonitorFromWindow(fg, MONITOR_DEFAULTTOPRIMARY);
            }
        }

        IDXGIFactory1 *factory = nullptr;
        HRESULT hr = CreateDXGIFactory1(__uuidof(IDXGIFactory1), reinterpret_cast<void **>(&factory));
        if (FAILED(hr) || !factory) {
            log_warn("CreateDXGIFactory1 failed (hr=0x%08X).", static_cast<unsigned>(hr));
            return g_last_caps;
        }

        bool found_target = false;
        bool found_hdr = false;
        for (UINT ai = 0; !found_target; ++ai) {
            IDXGIAdapter1 *adapter = nullptr;
            if (factory->EnumAdapters1(ai, &adapter) == DXGI_ERROR_NOT_FOUND) break;
            if (!adapter) continue;

            for (UINT oi = 0; !found_target; ++oi) {
                IDXGIOutput *output = nullptr;
                if (adapter->EnumOutputs(oi, &output) == DXGI_ERROR_NOT_FOUND) break;
                if (!output) continue;

                DXGI_OUTPUT_DESC1 desc{};
                if (read_output_desc(output, desc)) {
                    const bool is_hdr = (desc.ColorSpace == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020);
                    log_info("DXGI Output[%u:%u] cs=%d min=%.4f max=%.1f maxFF=%.1f",
                             ai, oi, static_cast<int>(desc.ColorSpace),
                             desc.MinLuminance, desc.MaxLuminance, desc.MaxFullFrameLuminance);
                    if (target_mon && desc.Monitor == target_mon) {
                        fill_caps_from_desc(desc, caps);
                        found_target = true;
                    } else if (is_hdr && !found_hdr) {
                        fill_caps_from_desc(desc, caps);
                        found_hdr = true;
                    }
                }
                output->Release();
            }
            adapter->Release();
        }
        factory->Release();
        g_last_caps = caps;
    }
done:
    publish_shader_data();
    return caps;
}

// ---------------------------------------------------------------------------
// Xbox GDK XDisplayTryEnableHdrMode VTable Hook
// ---------------------------------------------------------------------------
uint32_t __stdcall hook_try_enable_hdr(const void *self, uint32_t preference, XDisplayHdrModeInfo *info) {
    uint32_t orig_res = 2;
    if (g_orig_try_enable_hdr) {
        orig_res = g_orig_try_enable_hdr(self, preference, info);
        if (orig_res == 1) {
            if (info) {
                // H3: Query DXGI display caps once on first call so OLED 0.0000 min_nits fix applies even on startup calls
                bool need_initial_query = false;
                {
                    std::lock_guard<std::mutex> lock(g_caps_mutex);
                    need_initial_query = !g_last_caps.initialized;
                }
                if (need_initial_query) {
                    query_display_caps();
                }

                float orig_min = info->minToneMapLuminance;
                float orig_max = info->maxToneMapLuminance;
                float orig_ff  = info->maxFullFrameToneMapLuminance;
                bool need_publish = false;
                {
                    std::lock_guard<std::mutex> lock(g_caps_mutex);
                    const bool had_hdr_caps = g_last_caps.initialized && g_last_caps.windows_hdr_active;
                    g_last_caps.windows_hdr_active = true;
                    // M8: Preserve true 0.0000 OLED min_nits only if DXGI detected it on an active HDR output
                    if (had_hdr_caps && g_last_caps.min_nits <= 0.0001f && info->minToneMapLuminance > 0.0001f) {
                        info->minToneMapLuminance = g_last_caps.min_nits;
                    }
                    // H3: Never clobber exact ContainingOutput max_nits with generic native values
                    if (!g_caps_from_containing_output) {
                        if (std::isfinite(orig_max) && orig_max >= 100.0f) {
                            g_last_caps.max_nits = orig_max;
                            need_publish = true;
                        }
                        if (std::isfinite(orig_ff) && orig_ff >= 50.0f) {
                            g_last_caps.max_ff_nits = orig_ff;
                        }
                    }
                    g_last_caps.initialized = true;
                }
                log_info("Native larp try_enable_hdr(pref=%u) -> Enabled (1): min=%.4f->%.4f max=%.1f maxFF=%.1f",
                         preference, orig_min, info->minToneMapLuminance, orig_max, orig_ff);
                if (need_publish) publish_shader_data();
            } else {
                log_info("Native larp try_enable_hdr(pref=%u) -> Enabled (1); passing through.", preference);
            }
            return orig_res;
        }
    }

    const Config cfg = snapshot_config();
    const DisplayCaps caps = query_display_caps();
    if (cfg.mode == 0 || (cfg.mode == 1 && !caps.windows_hdr_active)) {
        log_info("try_enable_hdr(pref=%u) -> Disabled (mode=%d, windows_hdr=%d)",
                 preference, cfg.mode, caps.windows_hdr_active ? 1 : 0);
        return orig_res;
    }

    float min_nits = 0.0f, max_nits = 1000.0f, max_ff_nits = 250.0f;
    resolve_effective_nits(cfg, caps, min_nits, max_nits, max_ff_nits);
    if (info) {
        info->minToneMapLuminance = min_nits;
        info->maxToneMapLuminance = max_nits;
        info->maxFullFrameToneMapLuminance = max_ff_nits;
    }

    log_info("try_enable_hdr(pref=%u) -> Enabled (1), nits: min=%.4f, max=%.1f, maxFF=%.1f (windows_hdr=%d)",
             preference, min_nits, max_nits, max_ff_nits, caps.windows_hdr_active ? 1 : 0);
    return 1; // XDisplayHdrModeResult::Enabled
}

bool ptr_in_range(const void *p, uintptr_t base, uintptr_t end, size_t size = sizeof(void *)) {
    uintptr_t a = reinterpret_cast<uintptr_t>(p);
    return a >= base && (a + size) <= end && (a + size) >= a;
}

bool try_validate_and_patch_object(uintptr_t cand_ptr, uintptr_t img_base, uintptr_t img_end) {
    if (!ptr_in_range(reinterpret_cast<const void *>(cand_ptr), img_base, img_end, sizeof(LarpObject)))
        return false;

    const auto *obj = reinterpret_cast<const LarpObject *>(cand_ptr);
    if (obj->area_len != 3) return false;
    if (!ptr_in_range(obj->area_ptr, img_base, img_end, 3)) return false;
    if (std::memcmp(obj->area_ptr, "hdr", 3) != 0) return false;

    if (!ptr_in_range(obj->vtable, img_base, img_end, 5 * sizeof(void *))) return false;
    if (obj->vtable[1] != obj->vtable[2]) return false;
    if (!ptr_in_range(obj->vtable[4], img_base, img_end, 1)) return false;

    void **slot = &obj->vtable[4];
    DWORD old_prot = 0;
    if (!VirtualProtect(slot, sizeof(void *), PAGE_READWRITE, &old_prot)) {
        log_warn("VirtualProtect failed on HDR_VTABLE[4] (err=%lu)", GetLastError());
        return false;
    }

    g_orig_try_enable_hdr = reinterpret_cast<TryEnableHdrFn>(
        InterlockedExchangePointer(slot, reinterpret_cast<void *>(&hook_try_enable_hdr)));
    g_patched_slot = slot;

    DWORD tmp = 0;
    VirtualProtect(slot, sizeof(void *), old_prot, &tmp);

    log_info("Patched HDR_VTABLE[4] at %p (orig=%p, hook=%p)",
             static_cast<void *>(slot),
             reinterpret_cast<void *>(g_orig_try_enable_hdr),
             reinterpret_cast<void *>(&hook_try_enable_hdr));
    return true;
}

bool install_larp_hdr_hook() {
    if (g_hook_installed.exchange(true)) return g_patched_slot != nullptr;

    HMODULE exe = GetModuleHandleW(nullptr);
    if (!exe) return false;

    auto *base = reinterpret_cast<const uint8_t *>(exe);
    auto *dos = reinterpret_cast<const IMAGE_DOS_HEADER *>(base);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) return false;
    auto *nt = reinterpret_cast<const IMAGE_NT_HEADERS64 *>(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE) return false;

    const uintptr_t img_base = reinterpret_cast<uintptr_t>(base);
    const uintptr_t img_end = img_base + nt->OptionalHeader.SizeOfImage;

    const auto *sec = IMAGE_FIRST_SECTION(nt);
    for (WORD i = 0; i < nt->FileHeader.NumberOfSections; ++i, ++sec) {
        if (sec->Characteristics & IMAGE_SCN_MEM_EXECUTE) continue;
        if (!(sec->Characteristics & IMAGE_SCN_MEM_READ)) continue;
        if (sec->Misc.VirtualSize < 40) continue;

        const uint8_t *s_start = base + sec->VirtualAddress;
        const size_t s_len = sec->Misc.VirtualSize;
        if (reinterpret_cast<uintptr_t>(s_start) + s_len > img_end) continue;

        for (size_t off = 0; off + 32 <= s_len; off += 8) {
            const bool pair_fwd =
                (std::memcmp(s_start + off, kHdrProviderGuid, 16) == 0 &&
                 std::memcmp(s_start + off + 16, kHdrIidGuid, 16) == 0);
            const bool pair_rev =
                (!pair_fwd &&
                 std::memcmp(s_start + off, kHdrIidGuid, 16) == 0 &&
                 std::memcmp(s_start + off + 16, kHdrProviderGuid, 16) == 0);
            if (!pair_fwd && !pair_rev) continue;

            if (off + 40 <= s_len) {
                uintptr_t cand = *reinterpret_cast<const uintptr_t *>(s_start + off + 32);
                if (try_validate_and_patch_object(cand, img_base, img_end)) return true;
            }
            if (off >= 8) {
                uintptr_t cand = *reinterpret_cast<const uintptr_t *>(s_start + off - 8);
                if (try_validate_and_patch_object(cand, img_base, img_end)) return true;
            }
        }
    }

    log_warn("Could not locate larp HDR_VTABLE via Xbox GDK GUIDs (non-larp host or changed layout).");
    return false;
}

void remove_larp_hdr_hook() {
    if (g_patched_slot && g_orig_try_enable_hdr) {
        DWORD old_prot = 0;
        if (VirtualProtect(g_patched_slot, sizeof(void *), PAGE_READWRITE, &old_prot)) {
            InterlockedExchangePointer(g_patched_slot, reinterpret_cast<void *>(g_orig_try_enable_hdr));
            DWORD tmp = 0;
            VirtualProtect(g_patched_slot, sizeof(void *), old_prot, &tmp);
        }
        g_patched_slot = nullptr;
    }
}

// ---------------------------------------------------------------------------
// Swapchain HDR10 / scRGB Color Space + ReShade Notification
// ---------------------------------------------------------------------------
void apply_hdr_colorspace(reshade::api::swapchain *swapchain, const char *reason) {
    if (!swapchain) return;
    auto *sc = reinterpret_cast<IDXGISwapChain *>(swapchain->get_native());
    if (!sc) return;

    IDXGISwapChain3 *sc3 = nullptr;
    if (FAILED(sc->QueryInterface(__uuidof(IDXGISwapChain3), reinterpret_cast<void **>(&sc3))) || !sc3) {
        log_warn("(%s) Swapchain does not implement IDXGISwapChain3.", reason);
        return;
    }

    DXGI_SWAP_CHAIN_DESC1 desc{};
    if (SUCCEEDED(sc3->GetDesc1(&desc))) {
        IDXGIOutput *containing_output = nullptr;
        sc3->GetContainingOutput(&containing_output);
        const DisplayCaps caps = query_display_caps(containing_output);
        if (containing_output) containing_output->Release();

        const Config cfg = snapshot_config();

        DXGI_COLOR_SPACE_TYPE target_cs = DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709;
        bool is_hdr_fmt = false;

        if (desc.Format == DXGI_FORMAT_R10G10B10A2_UNORM) {
            target_cs = DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020; // HDR10 PQ
            is_hdr_fmt = true;
        } else if (desc.Format == DXGI_FORMAT_R16G16B16A16_FLOAT) {
            target_cs = DXGI_COLOR_SPACE_RGB_FULL_G10_NONE_P709; // scRGB
            is_hdr_fmt = true;
        }

        const bool hdr_allowed = (cfg.mode == 2) || (cfg.mode == 1 && caps.windows_hdr_active);

        if (is_hdr_fmt && hdr_allowed) {
            UINT support = 0;
            HRESULT hr_chk = sc3->CheckColorSpaceSupport(target_cs, &support);
            HRESULT hr_set = sc3->SetColorSpace1(target_cs);
            HRESULT hr_priv = E_FAIL;
            if (SUCCEEDED(hr_set)) {
                g_hdr_applied.store(true, std::memory_order_relaxed);
                g_last_sc_is_pq.store(target_cs == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020, std::memory_order_relaxed);
                hr_priv = sc3->SetPrivateData(kReShadeColorSpaceGuid, sizeof(target_cs), &target_cs);
            }
            const auto rs_cs = swapchain->get_color_space();
            {
                std::lock_guard<std::mutex> lock(g_caps_mutex);
                g_last_sc_width = desc.Width;
                g_last_sc_height = desc.Height;
                g_last_sc_format = static_cast<int>(desc.Format);
                g_last_sc_colorspace = static_cast<int>(target_cs);
                g_last_rs_colorspace = static_cast<uint32_t>(rs_cs);
            }
            log_info("(%s) SwapChain %ux%u fmt=%d -> SetColorSpace1(%d) hr=0x%08X (support=0x%X, chk=0x%08X), SetPrivateData hr=0x%08X, ReShade cs=%u",
                     reason, desc.Width, desc.Height, static_cast<int>(desc.Format),
                     static_cast<int>(target_cs), static_cast<unsigned>(hr_set), support, static_cast<unsigned>(hr_chk),
                     static_cast<unsigned>(hr_priv), static_cast<unsigned>(rs_cs));

            if (SUCCEEDED(hr_set) && cfg.send_metadata && target_cs == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020) {
                IDXGISwapChain4 *sc4 = nullptr;
                if (SUCCEEDED(sc3->QueryInterface(__uuidof(IDXGISwapChain4), reinterpret_cast<void **>(&sc4))) && sc4) {
                    float min_nits = 0.0f, max_nits = 1000.0f, max_ff_nits = 250.0f;
                    resolve_effective_nits(cfg, caps, min_nits, max_nits, max_ff_nits);

                    DXGI_HDR_METADATA_HDR10 meta{};
                    meta.RedPrimary[0] = 35400;   meta.RedPrimary[1] = 14600;
                    meta.GreenPrimary[0] = 8500;  meta.GreenPrimary[1] = 39850;
                    meta.BluePrimary[0] = 6550;   meta.BluePrimary[1] = 2300;
                    meta.WhitePoint[0] = 15635;   meta.WhitePoint[1] = 16450;
                    meta.MaxMasteringLuminance = static_cast<UINT>(std::lround(std::clamp(max_nits, 1.0f, 10000.0f)));
                    meta.MinMasteringLuminance = static_cast<UINT>(std::lround(std::clamp(min_nits * 10000.0f, 0.0f, 50000.0f)));
                    meta.MaxContentLightLevel = 0;
                    meta.MaxFrameAverageLightLevel = 0;

                    HRESULT hr_meta = sc4->SetHDRMetaData(DXGI_HDR_METADATA_TYPE_HDR10, sizeof(meta), &meta);
                    log_info("SetHDRMetaData(HDR10, max=%u nits, min=%.4f nits, maxCLL=0, maxFALL=0) hr=0x%08X",
                             meta.MaxMasteringLuminance, min_nits, static_cast<unsigned>(hr_meta));
                    sc4->Release();
                }
            }
        } else {
            const auto rs_cs = swapchain->get_color_space();
            const bool native_hdr_active =
                is_hdr_fmt &&
                (rs_cs == reshade::api::color_space::hdr10_pq ||
                 rs_cs == reshade::api::color_space::scrgb);
            {
                std::lock_guard<std::mutex> lock(g_caps_mutex);
                g_last_sc_width = desc.Width;
                g_last_sc_height = desc.Height;
                g_last_sc_format = static_cast<int>(desc.Format);
                g_last_sc_colorspace = native_hdr_active
                                           ? static_cast<int>(target_cs)
                                           : static_cast<int>(DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709);
                g_last_rs_colorspace = static_cast<uint32_t>(rs_cs);
            }
            if (native_hdr_active) {
                g_hdr_applied.store(true, std::memory_order_relaxed);
                g_last_sc_is_pq.store(rs_cs == reshade::api::color_space::hdr10_pq, std::memory_order_relaxed);
                log_info("(%s) SwapChain %ux%u fmt=%d -> Native HDR already active (ReShade cs=%u); keeping host color space",
                         reason, desc.Width, desc.Height, static_cast<int>(desc.Format), static_cast<unsigned>(rs_cs));
            } else if (g_hdr_applied.exchange(false, std::memory_order_relaxed)) {
                g_last_sc_is_pq.store(false, std::memory_order_relaxed);
                DXGI_COLOR_SPACE_TYPE sdr_cs = DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709;
                HRESULT hr_set = sc3->SetColorSpace1(sdr_cs);
                if (SUCCEEDED(hr_set)) {
                    sc3->SetPrivateData(kReShadeColorSpaceGuid, sizeof(sdr_cs), &sdr_cs);
                }
                IDXGISwapChain4 *sc4 = nullptr;
                if (SUCCEEDED(sc3->QueryInterface(__uuidof(IDXGISwapChain4), reinterpret_cast<void **>(&sc4))) && sc4) {
                    sc4->SetHDRMetaData(DXGI_HDR_METADATA_TYPE_NONE, 0, nullptr);
                    sc4->Release();
                }
                log_info("(%s) SwapChain %ux%u fmt=%d -> Restored SDR color space (hr=0x%08X) & cleared HDR metadata",
                         reason, desc.Width, desc.Height, static_cast<int>(desc.Format), static_cast<unsigned>(hr_set));
            } else {
                g_last_sc_is_pq.store(false, std::memory_order_relaxed);
                log_info("(%s) SwapChain %ux%u fmt=%d (SDR format or HDR disabled, no HDR colorspace set)",
                         reason, desc.Width, desc.Height, static_cast<int>(desc.Format));
            }
        }
    }
    sc3->Release();
}

void on_init_swapchain(reshade::api::swapchain *swapchain, bool resize) {
    if (!swapchain) return;
    if (swapchain->get_device()->get_api() != reshade::api::device_api::d3d12) return;
    apply_hdr_colorspace(swapchain, resize ? "resize" : "init_swapchain");
}

// Latch lockstep CB1 true-black sync once per frame boundary so 886e627b and 6c948c6e never disagree mid-frame
void on_present(reshade::api::command_queue *, reshade::api::swapchain *, const reshade::api::rect *, const reshade::api::rect *, uint32_t, const reshade::api::rect *) {
    const bool synced = g_hdr_applied.load(std::memory_order_relaxed) &&
                        g_pq_pso_count.load(std::memory_order_relaxed) > 0u &&
                        (g_ui_pso_count.load(std::memory_order_relaxed) > 0u ||
                         g_planes_ui_draw_count.load(std::memory_order_relaxed) > 0u);
    g_ui_synced_frame.store(synced, std::memory_order_relaxed);
}

// ---------------------------------------------------------------------------
// Pre-UI RenoDX Tonemapper (all 12 PS_Composite*) + Final PQ Output (6c948c6e)
// ---------------------------------------------------------------------------
bool on_create_pipeline_layout(reshade::api::device *device, uint32_t &param_count, reshade::api::pipeline_layout_param *&params) {
    if (!device || device->get_api() != reshade::api::device_api::d3d12) return false;
    if (g_enable_tonemapper_hook.load(std::memory_order_relaxed) == 0) return false;
    if (param_count == 0 || !params) return false;

    constexpr uint32_t kPixelBit = static_cast<uint32_t>(reshade::api::shader_stage::pixel);
    constexpr uint32_t kAllowedStages = kPixelBit | static_cast<uint32_t>(reshade::api::shader_stage::vertex);
    bool has_pixel_stage = false;
    bool has_disallowed_stage = false;
    bool has_ps_ud = false;
    uint32_t ps_ud_count = 0;
    bool has_ps_t252 = false;
    bool has_ps_t253 = false;
    uint32_t ps_other_params = 0;
    uint32_t ps_static_samplers = 0;
    uint32_t est_dwords = 0;
    auto check_vis = [&](reshade::api::shader_stage vis) {
        const uint32_t bits = static_cast<uint32_t>(vis);
        if (bits & kPixelBit) has_pixel_stage = true;
        if (bits & ~kAllowedStages) has_disallowed_stage = true;
    };
    auto check_ps_binding = [&](reshade::api::descriptor_type dtype, uint32_t reg, uint32_t space, uint32_t count) {
        const bool is_srv =
            dtype == reshade::api::descriptor_type::shader_resource_view ||
            dtype == reshade::api::descriptor_type::buffer_shader_resource_view;
        if (is_srv && space == 1u && count == 1u) {
            if (reg == 252u) { has_ps_t252 = true; return; }
            if (reg == 253u) { has_ps_t253 = true; return; }
        }
        ++ps_other_params;
    };
    for (uint32_t i = 0; i < param_count; ++i) {
        const auto &p = params[i];
        if (p.type == reshade::api::pipeline_layout_param_type::push_constants) {
            if (p.push_constants.dx_register_space == 50) return false; // already injected
            check_vis(p.push_constants.visibility);
            if (static_cast<uint32_t>(p.push_constants.visibility) & kPixelBit) {
                if (p.push_constants.dx_register_index == 0u &&
                    p.push_constants.dx_register_space == 0u &&
                    p.push_constants.count >= 9u && p.push_constants.count <= 16u) {
                    has_ps_ud = true;
                    ps_ud_count = p.push_constants.count;
                } else {
                    ++ps_other_params;
                }
            }
            est_dwords += p.push_constants.count;
        } else if (p.type == reshade::api::pipeline_layout_param_type::push_descriptors) {
            check_vis(p.push_descriptors.visibility);
            if (static_cast<uint32_t>(p.push_descriptors.visibility) & kPixelBit) {
                check_ps_binding(p.push_descriptors.type, p.push_descriptors.dx_register_index, p.push_descriptors.dx_register_space, p.push_descriptors.count);
            }
            est_dwords += 2u;
        } else if (p.type == reshade::api::pipeline_layout_param_type::descriptor_table_with_flags ||
                   p.type == reshade::api::pipeline_layout_param_type::push_descriptors_with_ranges_and_flags) {
            const uint32_t rc = p.descriptor_table_with_flags.count;
            const auto *r = p.descriptor_table_with_flags.ranges;
            bool is_static_sampler = false;
            if (rc > 0 && r) {
                if (rc == 1 && r[0].static_samplers != nullptr) {
                    is_static_sampler = true;
                }
                for (uint32_t j = 0; j < rc; ++j) {
                    check_vis(r[j].visibility);
                    if (static_cast<uint32_t>(r[j].visibility) & kPixelBit) {
                        if (r[j].static_samplers != nullptr) {
                            ps_static_samplers += std::max(1u, r[j].count);
                        } else {
                            check_ps_binding(r[j].type, r[j].dx_register_index, r[j].dx_register_space, r[j].count);
                        }
                    }
                }
            }
            // M7: ReShade 6.x pads static-sampler slots with 1 dummy DWORD root constant in D3D12
            est_dwords += is_static_sampler ? 1u : 2u;
        } else {
            const uint32_t rc = p.descriptor_table.count;
            const auto *r = p.descriptor_table.ranges;
            if (rc > 0 && r) {
                for (uint32_t j = 0; j < rc; ++j) {
                    check_vis(r[j].visibility);
                    if (static_cast<uint32_t>(r[j].visibility) & kPixelBit) {
                        check_ps_binding(r[j].type, r[j].dx_register_index, r[j].dx_register_space, r[j].count);
                    }
                }
            }
            est_dwords += 2u;
        }
    }

    // Narrowly match only the exact pixel root-signature shapes shared by:
    // - PS_Composite* (b0/space0 + t252 + t253 + 3 static samplers)
    // - 6c948c6e PQ output (b0/space0 + t252 + t253 + 1 static sampler)
    // - 886e627b HDR UI composite (b0/space0 + t252 + 1 static sampler, no t253)
    const bool match_comp_or_pq = has_ps_t252 && has_ps_t253 && (ps_static_samplers == 1u || ps_static_samplers == 3u);
    const bool match_ui_hdr = has_ps_t252 && !has_ps_t253 && (ps_static_samplers == 1u) && (ps_ud_count == 12u) && (param_count <= 7u);
    if (!has_pixel_stage || has_disallowed_stage ||
        !has_ps_ud || (!match_comp_or_pq && !match_ui_hdr) ||
        ps_other_params != 0u ||
        param_count > 10u ||
        (est_dwords + static_cast<uint32_t>(kShaderDataWords)) > 64u) {
        return false;
    }

    tl_layout_params.assign(params, params + param_count);
    reshade::api::pipeline_layout_param extra{};
    extra.type = reshade::api::pipeline_layout_param_type::push_constants;
    extra.push_constants.binding = 0;
    extra.push_constants.dx_register_index = 13;
    extra.push_constants.dx_register_space = 50;
    extra.push_constants.count = static_cast<uint32_t>(kShaderDataWords);
    extra.push_constants.visibility = reshade::api::shader_stage::pixel;
    tl_layout_params.push_back(extra);

    param_count = static_cast<uint32_t>(tl_layout_params.size());
    params = tl_layout_params.data();
    return true;
}

// Inspect finalized `params` directly instead of relying on thread_local state
void on_init_pipeline_layout(reshade::api::device *device, uint32_t param_count, const reshade::api::pipeline_layout_param *params, reshade::api::pipeline_layout layout) {
    if (!device || device->get_api() != reshade::api::device_api::d3d12) return;
    if (layout.handle == 0 || !params) return;

    constexpr uint32_t kPixelBit = static_cast<uint32_t>(reshade::api::shader_stage::pixel);
    uint32_t planes_pc_idx = UINT32_MAX;
    uint32_t planes_pc_words = 0;
    bool planes_has_t0 = false;
    // larp-dilih >= 1.3 binds t0 + t1 in one SRV range (planes.rs `over` plane for LARP_FUSED_COMPOSITE);
    // older larp forks bind t0 alone. The planes PS signature match is the real discriminator.
    auto planes_srv_count_ok = [](uint32_t n) { return n >= 1u && n <= 2u; };

    for (uint32_t i = 0; i < param_count; ++i) {
        const auto &p = params[i];
        if (p.type == reshade::api::pipeline_layout_param_type::push_constants) {
            if (p.push_constants.dx_register_index == 13 &&
                p.push_constants.dx_register_space == 50 &&
                p.push_constants.count >= static_cast<uint32_t>(kShaderDataWords)) {
                std::unique_lock<std::shared_mutex> lock(g_layout_mutex);
                g_layout_param_index[layout.handle] = i;
                return;
            }
            if ((static_cast<uint32_t>(p.push_constants.visibility) & kPixelBit) != 0u &&
                p.push_constants.dx_register_index == 0u &&
                p.push_constants.dx_register_space == 0u &&
                p.push_constants.count >= 2u && p.push_constants.count <= 8u) {
                planes_pc_idx = i;
                planes_pc_words = p.push_constants.count;
            }
        } else if (p.type == reshade::api::pipeline_layout_param_type::push_descriptors) {
            if ((static_cast<uint32_t>(p.push_descriptors.visibility) & kPixelBit) != 0u &&
                p.push_descriptors.type == reshade::api::descriptor_type::shader_resource_view &&
                p.push_descriptors.dx_register_index == 0u && p.push_descriptors.dx_register_space == 0u &&
                planes_srv_count_ok(p.push_descriptors.count)) {
                planes_has_t0 = true;
            }
        } else if (p.type == reshade::api::pipeline_layout_param_type::descriptor_table_with_flags ||
                   p.type == reshade::api::pipeline_layout_param_type::push_descriptors_with_ranges_and_flags) {
            const uint32_t rc = p.descriptor_table_with_flags.count;
            const auto *r = p.descriptor_table_with_flags.ranges;
            for (uint32_t j = 0; j < rc && r; ++j) {
                if ((static_cast<uint32_t>(r[j].visibility) & kPixelBit) != 0u &&
                    r[j].static_samplers == nullptr &&
                    r[j].type == reshade::api::descriptor_type::shader_resource_view &&
                    r[j].dx_register_index == 0u && r[j].dx_register_space == 0u && planes_srv_count_ok(r[j].count)) {
                    planes_has_t0 = true;
                }
            }
        } else if (p.type == reshade::api::pipeline_layout_param_type::descriptor_table) {
            const uint32_t rc = p.descriptor_table.count;
            const auto *r = p.descriptor_table.ranges;
            for (uint32_t j = 0; j < rc && r; ++j) {
                if ((static_cast<uint32_t>(r[j].visibility) & kPixelBit) != 0u &&
                    r[j].type == reshade::api::descriptor_type::shader_resource_view &&
                    r[j].dx_register_index == 0u && r[j].dx_register_space == 0u && planes_srv_count_ok(r[j].count)) {
                    planes_has_t0 = true;
                }
            }
        }
    }

    if (param_count <= 6u && planes_has_t0 && planes_pc_idx != UINT32_MAX) {
        std::unique_lock<std::shared_mutex> lock(g_layout_mutex);
        g_planes_layout_info[layout.handle] = PlanesLayoutInfo{planes_pc_idx, planes_pc_words};
    }
}

void on_destroy_pipeline_layout(reshade::api::device *, reshade::api::pipeline_layout layout) {
    if (layout.handle == 0) return;
    std::unique_lock<std::shared_mutex> lock(g_layout_mutex);
    g_layout_param_index.erase(layout.handle);
    g_planes_layout_info.erase(layout.handle);
}

void select_composite_dxil(uint8_t variant_flags, const void *&out_code, size_t &out_size) {
    const uint8_t dm_nmb = variant_flags & 3u;
    if (variant_flags & 4u) {
        // MaskedLUTs (+Noise)
        switch (dm_nmb) {
            case 1u: out_code = kRenoDxCompMLUTDM;    out_size = sizeof(kRenoDxCompMLUTDM);    break;
            case 2u: out_code = kRenoDxCompMLUTNMB;   out_size = sizeof(kRenoDxCompMLUTNMB);   break;
            case 3u: out_code = kRenoDxCompMLUTNMBDM; out_size = sizeof(kRenoDxCompMLUTNMBDM); break;
            default: out_code = kRenoDxCompMLUT;      out_size = sizeof(kRenoDxCompMLUT);      break;
        }
    } else if (variant_flags & 8u) {
        // Noise (film grain)
        switch (dm_nmb) {
            case 1u: out_code = kRenoDxCompNoiseDM;    out_size = sizeof(kRenoDxCompNoiseDM);    break;
            case 2u: out_code = kRenoDxCompNoiseNMB;   out_size = sizeof(kRenoDxCompNoiseNMB);   break;
            case 3u: out_code = kRenoDxCompNoiseNMBDM; out_size = sizeof(kRenoDxCompNoiseNMBDM); break;
            default: out_code = kRenoDxCompNoise;      out_size = sizeof(kRenoDxCompNoise);      break;
        }
    } else {
        switch (dm_nmb) {
            case 1u: out_code = kRenoDxCompDM;    out_size = sizeof(kRenoDxCompDM);    break;
            case 2u: out_code = kRenoDxCompNMB;   out_size = sizeof(kRenoDxCompNMB);   break;
            case 3u: out_code = kRenoDxCompNMBDM; out_size = sizeof(kRenoDxCompNMBDM); break;
            default: out_code = kRenoDxCompPlain; out_size = sizeof(kRenoDxCompPlain); break;
        }
    }
}

bool on_create_pipeline(reshade::api::device *device, reshade::api::pipeline_layout layout, uint32_t subobject_count, const reshade::api::pipeline_subobject *subobjects) {
    tl_replaced_param_index = UINT32_MAX;
    tl_replaced_kind = kShaderComposite;
    tl_replaced_variant = 0;
    if (!device || device->get_api() != reshade::api::device_api::d3d12) return false;
    if (g_enable_tonemapper_hook.load(std::memory_order_relaxed) == 0 || !subobjects) return false;

    for (uint32_t i = 0; i < subobject_count; ++i) {
        if (subobjects[i].type != reshade::api::pipeline_subobject_type::pixel_shader) continue;
        auto *shader = static_cast<reshade::api::shader_desc *>(subobjects[i].data);
        if (!shader || !shader->code) return false;

        const size_t sz = shader->code_size;
        bool matched = false;
        uint8_t kind = kShaderComposite;
        uint8_t variant_flags = 0;

        // 1. Check final PQ display output shader (6c948c6e56430fb7)
        bool pq_size_hit = false;
        for (const auto &entry : kKnownPqShaders) {
            if (sz == entry.size) {
                pq_size_hit = true;
                break;
            }
        }
        if (pq_size_hit) {
            const uint64_t h = fnv1a64(shader->code, sz);
            for (const auto &entry : kKnownPqShaders) {
                if (sz == entry.size && h == entry.hash) {
                    matched = true;
                    kind = kShaderPqOutput;
                    break;
                }
            }
        }
        if (!matched && matches_pq_dxbc_signature(shader->code, sz)) {
            matched = true;
            kind = kShaderPqOutput;
        }

        // 2. Check HDR UI compositing shader (886e627be0526323)
        if (!matched) {
            bool ui_size_hit = false;
            for (const auto &entry : kKnownUiShaders) {
                if (sz == entry.size) {
                    ui_size_hit = true;
                    break;
                }
            }
            if (ui_size_hit) {
                const uint64_t h = fnv1a64(shader->code, sz);
                for (const auto &entry : kKnownUiShaders) {
                    if (sz == entry.size && h == entry.hash) {
                        matched = true;
                        kind = kShaderUiHdr;
                        break;
                    }
                }
            }
            if (!matched && matches_ui_dxbc_signature(shader->code, sz)) {
                matched = true;
                kind = kShaderUiHdr;
            }
        }

        if (!matched) {
            // 3. Check known PS_Composite* hashes (shader-replace + 12 larp-dilih + 12 standard larp/cnf)
            bool size_hit = false;
            for (const auto &entry : kKnownCompositeShaders) {
                if (sz == entry.size) {
                    size_hit = true;
                    break;
                }
            }
            if (size_hit) {
                const uint64_t h = fnv1a64(shader->code, sz);
                for (const auto &entry : kKnownCompositeShaders) {
                    if (sz == entry.size && h == entry.hash) {
                        matched = true;
                        kind = kShaderComposite;
                        variant_flags = entry.variant_flags;
                        break;
                    }
                }
            }
            // 4. Universal DXBC ISG1/OSG1 + DXIL bitcode analyzer for any larp fork (exact DM/NMB/MLUT/Noise + heap_view_slot)
            if (!matched && matches_composite_dxbc_signature(shader->code, sz)) {
                const DxilAnalysis dx = analyze_ps_dxil(shader->code, sz);
                if (dx.parsed && dx.has_comp_sig) {
                    matched = true;
                    kind = kShaderComposite;
                    variant_flags = (dx.has_dm ? 1u : 0u) | (dx.has_nmb ? 2u : 0u) |
                                    (dx.has_mlut ? 4u : 0u) | (dx.has_noise ? 8u : 0u);
                    if (dx.heap_view_slot != 0u) {
                        const uint32_t prev = g_detected_heap_view_slot.exchange(dx.heap_view_slot, std::memory_order_relaxed);
                        if (prev != dx.heap_view_slot) {
                            log_info("Auto-detected host heap_view_slot=%u (was %u)", dx.heap_view_slot, prev);
                        }
                    }
                    log_info("PS_Composite matched via DXIL analyzer (size=%zu, hash=0x%016llX, variant=%u [DM=%u NMB=%u MLUT=%u NOISE=%u], heap_slot=%u)",
                             sz, static_cast<unsigned long long>(fnv1a64(shader->code, sz)),
                             static_cast<unsigned>(variant_flags),
                             dx.has_dm ? 1u : 0u, dx.has_nmb ? 1u : 0u, dx.has_mlut ? 1u : 0u, dx.has_noise ? 1u : 0u,
                             dx.heap_view_slot);
                }
            }
        }

        if (!matched) return false;

        // Also detect host heap_view_slot and host-stripped PostFX passes (NoGrad/NoOverlay/NoVig)
        if (kind == kShaderPqOutput || kind == kShaderUiHdr || kind == kShaderComposite) {
            const DxilAnalysis dx = analyze_ps_dxil(shader->code, sz);
            if (dx.parsed) {
                if (dx.heap_view_slot != 0u) {
                    const uint32_t prev = g_detected_heap_view_slot.exchange(dx.heap_view_slot, std::memory_order_relaxed);
                    if (prev != dx.heap_view_slot) {
                        log_info("Auto-detected host heap_view_slot=%u from %s shader (was %u)",
                                 dx.heap_view_slot,
                                 kind == kShaderPqOutput ? "PQ" : (kind == kShaderUiHdr ? "UI" : "Composite"),
                                 prev);
                    }
                }
                if (kind == kShaderComposite && dx.has_comp_sig) {
                    if (!dx.has_grad_const && !g_host_no_gradient.exchange(true, std::memory_order_relaxed)) {
                        log_info("Auto-detected host LARP_NO_SCREEN_GRADIENT in PS_Composite; preserving screen-gradient strip.");
                    }
                    if (!dx.has_overlay_const && !g_host_no_overlay.exchange(true, std::memory_order_relaxed)) {
                        log_info("Auto-detected host LARP_NO_SCREEN_OVERLAY in PS_Composite; preserving screen-overlay strip.");
                    }
                    if (!dx.has_vig_const && !g_host_no_vignette.exchange(true, std::memory_order_relaxed)) {
                        log_info("Auto-detected host LARP_NO_VIGNETTE in PS_Composite; preserving vignette strip.");
                    }
                }
            }
        }

        uint32_t param_idx = UINT32_MAX;
        {
            std::shared_lock<std::shared_mutex> lock(g_layout_mutex);
            auto it = g_layout_param_index.find(layout.handle);
            if (it != g_layout_param_index.end()) param_idx = it->second;
        }
        if (param_idx == UINT32_MAX) {
            const char *kname = (kind == kShaderPqOutput) ? "PQ-output" : ((kind == kShaderUiHdr) ? "HDR-UI" : "PS_Composite");
            log_warn("Matched %s pixel shader (size=%zu), but its root signature lacks b13/space50; skipping.", kname, sz);
            return false;
        }

        if (kind == kShaderPqOutput) {
            shader->code = kRenoDxPq6c94;
            shader->code_size = sizeof(kRenoDxPq6c94);
        } else if (kind == kShaderUiHdr) {
            shader->code = kRenoDxUi886e;
            shader->code_size = sizeof(kRenoDxUi886e);
        } else {
            const void *rep_code = nullptr;
            size_t rep_size = 0;
            select_composite_dxil(variant_flags, rep_code, rep_size);
            shader->code = rep_code;
            shader->code_size = rep_size;
        }
        tl_replaced_param_index = param_idx;
        tl_replaced_kind = kind;
        tl_replaced_variant = variant_flags;
        return true;
    }
    return false;
}

void on_init_pipeline(reshade::api::device *device, reshade::api::pipeline_layout layout, uint32_t subobject_count, const reshade::api::pipeline_subobject *subobjects, reshade::api::pipeline pipeline) {
    if (!device || device->get_api() != reshade::api::device_api::d3d12) return;
    if (tl_replaced_param_index != UINT32_MAX && pipeline.handle != 0) {
        const uint8_t kind = tl_replaced_kind;
        const uint8_t variant = tl_replaced_variant;
        const uint32_t param_idx = tl_replaced_param_index;
        bool stored = false;
        {
            std::lock_guard<std::mutex> lock(g_pso_write_mutex);
            const uint32_t hw = g_renodx_pso_highwater.load(std::memory_order_relaxed);
            uint32_t slot = hw;
            // H5: Reuse any freed (zeroed) slot before expanding highwater
            for (uint32_t i = 0; i < hw; ++i) {
                if (g_renodx_psos[i].pipeline_handle.load(std::memory_order_relaxed) == 0) {
                    slot = i;
                    break;
                }
            }
            if (slot < kMaxTrackedPsos) {
                g_renodx_psos[slot].layout_handle.store(layout.handle, std::memory_order_relaxed);
                g_renodx_psos[slot].param_index.store(param_idx, std::memory_order_relaxed);
                g_renodx_psos[slot].kind.store(kind, std::memory_order_relaxed);
                g_renodx_psos[slot].pw_word.store(1u, std::memory_order_relaxed);
                g_renodx_psos[slot].flags_word.store(2u, std::memory_order_relaxed);
                g_renodx_psos[slot].pipeline_handle.store(pipeline.handle, std::memory_order_release);
                if (slot == hw) {
                    g_renodx_pso_highwater.store(hw + 1, std::memory_order_release);
                }
                if (kind == kShaderPqOutput) {
                    g_pq_pso_count.fetch_add(1, std::memory_order_relaxed);
                } else if (kind == kShaderUiHdr) {
                    g_ui_pso_count.fetch_add(1, std::memory_order_relaxed);
                } else {
                    g_comp_pso_count.fetch_add(1, std::memory_order_relaxed);
                }
                stored = true;
            }
        }
        if (stored) {
            const char *kdesc = (kind == kShaderPqOutput)
                                    ? "PQ output & cb1 fix"
                                    : ((kind == kShaderUiHdr) ? "HDR UI brightness hook" : "pre-UI tonemapper");
            log_info("Injected RenoDX %s (variant=%u) into PSO (handle=0x%llX, root_param=%u)",
                     kdesc,
                     static_cast<unsigned>(variant),
                     static_cast<unsigned long long>(pipeline.handle),
                     param_idx);
        } else {
            log_warn("RenoDX tracked PSO table full (%zu slots); could not register handle=0x%llX",
                     kMaxTrackedPsos, static_cast<unsigned long long>(pipeline.handle));
        }
    } else if (pipeline.handle != 0 && subobjects && g_enable_tonemapper_hook.load(std::memory_order_relaxed) != 0) {
        // Check for larp's 2-plane host HDR UI compositor PSO (planes.rs, blend_enable[0] == true)
        PlanesLayoutInfo pinfo{};
        bool is_planes_layout = false;
        {
            std::shared_lock<std::shared_mutex> lock(g_layout_mutex);
            auto it = g_planes_layout_info.find(layout.handle);
            if (it != g_planes_layout_info.end()) {
                pinfo = it->second;
                is_planes_layout = true;
            }
        }
        if (is_planes_layout) {
            const reshade::api::shader_desc *ps_desc = nullptr;
            bool blend_on = false;
            for (uint32_t i = 0; i < subobject_count; ++i) {
                if (subobjects[i].type == reshade::api::pipeline_subobject_type::pixel_shader && subobjects[i].data) {
                    ps_desc = static_cast<const reshade::api::shader_desc *>(subobjects[i].data);
                } else if (subobjects[i].type == reshade::api::pipeline_subobject_type::blend_state && subobjects[i].data) {
                    const auto *bd = static_cast<const reshade::api::blend_desc *>(subobjects[i].data);
                    blend_on = bd->blend_enable[0];
                }
            }
            uint8_t pw_word = 1u, flags_word = 2u;
            if (ps_desc && ps_desc->code &&
                matches_larp_planes_ps(ps_desc->code, ps_desc->code_size, pw_word, flags_word) &&
                pw_word < pinfo.word_count && flags_word < pinfo.word_count && pw_word != flags_word) {
                const uint8_t pkind = blend_on ? kShaderLarpPlanesUi : kShaderLarpPlanesBase;
                bool stored = false;
                {
                    std::lock_guard<std::mutex> lock(g_pso_write_mutex);
                    const uint32_t hw = g_renodx_pso_highwater.load(std::memory_order_relaxed);
                    uint32_t slot = hw;
                    for (uint32_t i = 0; i < hw; ++i) {
                        if (g_renodx_psos[i].pipeline_handle.load(std::memory_order_relaxed) == 0) {
                            slot = i;
                            break;
                        }
                    }
                    if (slot < kMaxTrackedPsos) {
                        g_renodx_psos[slot].layout_handle.store(layout.handle, std::memory_order_relaxed);
                        g_renodx_psos[slot].param_index.store(pinfo.param_index, std::memory_order_relaxed);
                        g_renodx_psos[slot].kind.store(pkind, std::memory_order_relaxed);
                        g_renodx_psos[slot].pw_word.store(pw_word, std::memory_order_relaxed);
                        g_renodx_psos[slot].flags_word.store(flags_word, std::memory_order_relaxed);
                        g_renodx_psos[slot].pipeline_handle.store(pipeline.handle, std::memory_order_release);
                        if (slot == hw) {
                            g_renodx_pso_highwater.store(hw + 1, std::memory_order_release);
                        }
                        if (blend_on) {
                            g_planes_ui_pso_count.fetch_add(1, std::memory_order_relaxed);
                        }
                        stored = true;
                    }
                }
                if (stored) {
                    log_info("Hooked host %s compositor PSO (handle=0x%llX, root_param=%u, pw_word=%u, flags_word=%u)",
                             blend_on ? "2-plane HDR UI" : "base-plane HDR",
                             static_cast<unsigned long long>(pipeline.handle),
                             pinfo.param_index, static_cast<unsigned>(pw_word), static_cast<unsigned>(flags_word));
                }
            }
        }
    }
    tl_replaced_param_index = UINT32_MAX;
    tl_replaced_kind = kShaderComposite;
    tl_replaced_variant = 0;
}

void on_destroy_pipeline(reshade::api::device *, reshade::api::pipeline pipeline) {
    const uint32_t hw = g_renodx_pso_highwater.load(std::memory_order_acquire);
    if (pipeline.handle == 0 || hw == 0) return;
    bool found = false;
    for (uint32_t i = 0; i < hw; ++i) {
        if (g_renodx_psos[i].pipeline_handle.load(std::memory_order_acquire) == pipeline.handle) {
            found = true;
            break;
        }
    }
    if (!found) return;

    std::lock_guard<std::mutex> lock(g_pso_write_mutex);
    const uint32_t n = g_renodx_pso_highwater.load(std::memory_order_relaxed);
    for (uint32_t i = 0; i < n; ++i) {
        if (g_renodx_psos[i].pipeline_handle.load(std::memory_order_relaxed) == pipeline.handle) {
            const uint8_t kind = g_renodx_psos[i].kind.load(std::memory_order_relaxed);
            g_renodx_psos[i].pipeline_handle.store(0, std::memory_order_release);
            if (kind == kShaderPqOutput) {
                g_pq_pso_count.fetch_sub(1, std::memory_order_relaxed);
            } else if (kind == kShaderUiHdr) {
                g_ui_pso_count.fetch_sub(1, std::memory_order_relaxed);
            } else if (kind == kShaderLarpPlanesUi) {
                g_planes_ui_pso_count.fetch_sub(1, std::memory_order_relaxed);
            } else if (kind == kShaderLarpPlanesBase) {
                // No separate counter
            } else {
                g_comp_pso_count.fetch_sub(1, std::memory_order_relaxed);
            }
        }
    }
}

void on_init_command_list(reshade::api::command_list *cmd_list) {
    if (!cmd_list || cmd_list->get_device()->get_api() != reshade::api::device_api::d3d12) return;
    if (!cmd_list->get_private_data<ActiveCmdPso>()) {
        cmd_list->create_private_data<ActiveCmdPso>();
    }
}

void on_destroy_command_list(reshade::api::command_list *cmd_list) {
    if (!cmd_list) return;
    if (cmd_list->get_private_data<ActiveCmdPso>()) {
        cmd_list->destroy_private_data<ActiveCmdPso>();
    }
}

void on_reset_command_list(reshade::api::command_list *cmd_list) {
    if (!cmd_list) return;
    if (auto *st = cmd_list->get_private_data<ActiveCmdPso>()) {
        st->active = false;
        st->layout_handle = 0;
        st->param_index = UINT32_MAX;
    }
}

// Lock-free hot path: zero mutexes, acquire ordering (M6), null-handle guard (H5), per-cmd-list state (M1)
void on_bind_pipeline(reshade::api::command_list *cmd_list, reshade::api::pipeline_stage stages, reshade::api::pipeline pipeline) {
    if ((stages & reshade::api::pipeline_stage::pixel_shader) == static_cast<reshade::api::pipeline_stage>(0)) return;
    auto *st = cmd_list ? cmd_list->get_private_data<ActiveCmdPso>() : nullptr;

    // H5: Never match zeroed/destroyed slots on null pipeline handle
    if (pipeline.handle == 0) {
        if (st) st->active = false;
        return;
    }

    const uint32_t hw = g_renodx_pso_highwater.load(std::memory_order_acquire);
    if (hw == 0) return;

    for (uint32_t i = 0; i < hw; ++i) {
        if (g_renodx_psos[i].pipeline_handle.load(std::memory_order_acquire) == pipeline.handle) {
            const reshade::api::pipeline_layout layout = {g_renodx_psos[i].layout_handle.load(std::memory_order_relaxed)};
            const uint32_t param_idx = g_renodx_psos[i].param_index.load(std::memory_order_relaxed);
            const uint8_t kind = g_renodx_psos[i].kind.load(std::memory_order_relaxed);
            if (cmd_list && layout.handle != 0 && param_idx != UINT32_MAX) {
                if (kind == kShaderLarpPlanesUi || kind == kShaderLarpPlanesBase) {
                    if (st) {
                        st->layout_handle = layout.handle;
                        st->param_index = param_idx;
                        st->kind = kind;
                        st->pw_word = g_renodx_psos[i].pw_word.load(std::memory_order_relaxed);
                        st->flags_word = g_renodx_psos[i].flags_word.load(std::memory_order_relaxed);
                        st->active = true;
                    }
                    return;
                }
                RenoDXShaderData data = read_shader_data_lockfree();
                data.heap_view_slot = g_detected_heap_view_slot.load(std::memory_order_relaxed);
                const bool hdr_on = g_hdr_applied.load(std::memory_order_relaxed);
                if (kind == kShaderComposite) {
                    data.ui_nits = g_screen_gradient_strength.load(std::memory_order_relaxed);
                    data.ui_flags = composite_strip_flags_float();
                } else {
                    if (!hdr_on) data.ui_nits = 0.0f;
                    data.ui_flags = (hdr_on && g_ui_synced_frame.load(std::memory_order_relaxed)) ? 1.0f : 0.0f;
                }
                cmd_list->push_constants(reshade::api::shader_stage::pixel, layout, param_idx, 0,
                                         static_cast<uint32_t>(kShaderDataWords), &data);
                if (st) {
                    st->layout_handle = layout.handle;
                    st->param_index = param_idx;
                    st->kind = kind;
                    st->active = true;
                }
                if (kind == kShaderPqOutput) {
                    g_pq_draw_count.fetch_add(1, std::memory_order_relaxed);
                } else if (kind == kShaderUiHdr) {
                    g_ui_draw_count.fetch_add(1, std::memory_order_relaxed);
                } else {
                    g_comp_draw_count.fetch_add(1, std::memory_order_relaxed);
                }
            }
            return;
        }
    }

    // Non-tracked PSO bound on this command list -> clear active state
    if (st && st->active) {
        st->active = false;
    }
}

// H4 + M1:
// 1. For our b13/space50 shaders: if larp re-calls SetGraphicsRootSignature without re-calling SetPipelineState,
//    it re-pushes UserData (param 0); re-push b13/space50 immediately whenever a tracked PSO is still bound.
// 2. For larp's 2-plane host UI compositor (planes.rs): live-override paper_white_nits (and enable HDR10 UI flag
//    bit 1 if larp-hdr unlocked HDR without LARP_HDR=1) right after larp pushes [exposure_mul, paper_white_nits, flags].
void on_push_constants(reshade::api::command_list *cmd_list, reshade::api::shader_stage stages, reshade::api::pipeline_layout layout, uint32_t layout_param, uint32_t first, uint32_t count, const void *values) {
    if (!cmd_list) return;
    if ((stages & reshade::api::shader_stage::pixel) == static_cast<reshade::api::shader_stage>(0)) return;
    auto *st = cmd_list->get_private_data<ActiveCmdPso>();
    if (!st || !st->active) return;

    if (st->kind == kShaderLarpPlanesUi || st->kind == kShaderLarpPlanesBase) {
        if (tl_in_planes_override || !values || count < 2u) return;
        if (st->layout_handle != layout.handle || layout_param != st->param_index) return;
        if (first > st->pw_word || st->pw_word >= first + count ||
            first > st->flags_word || st->flags_word >= first + count) return;
        const bool hdr_on = g_hdr_applied.load(std::memory_order_relaxed);
        const bool sc_is_pq = g_last_sc_is_pq.load(std::memory_order_relaxed);
        if (!hdr_on || !sc_is_pq) return;

        const auto *words = static_cast<const uint32_t *>(values);
        const uint32_t orig_flags = words[st->flags_word - first];

        if (st->kind == kShaderLarpPlanesBase) {
            // Standalone larp-hdr HDR10 unlock without LARP_HDR=1 on stretched/letterboxed/ultrawide outputs:
            // ensure planes.rs base-plane pass knows the back buffer is PQ (flags |= 1) if exposure_mul != 1.0.
            if ((orig_flags & 1u) == 0u) {
                const uint32_t new_flags = orig_flags | 1u;
                tl_in_planes_override = true;
                cmd_list->push_constants(reshade::api::shader_stage::pixel, layout, layout_param,
                                         st->flags_word, 1u, &new_flags);
                tl_in_planes_override = false;
            }
            return;
        }

        g_planes_ui_draw_count.fetch_add(1, std::memory_order_relaxed);
        const RenoDXShaderData data = read_shader_data_lockfree();

        tl_in_planes_override = true;
        if ((orig_flags & 2u) != 0u) {
            // Native LARP_HDR=1 2-plane UI overlay: override paper_white_nits when user sets UI Brightness
            if (data.flags > 0.5f && data.ui_nits > 0.5f) {
                cmd_list->push_constants(reshade::api::shader_stage::pixel, layout, layout_param,
                                         st->pw_word, 1u, &data.ui_nits);
            }
        } else {
            // Standalone larp-hdr HDR10 unlock without LARP_HDR=1: convert SDR UI plane to PQ & apply UI Brightness
            const float pw = (data.flags > 0.5f && data.ui_nits > 0.5f) ? data.ui_nits : 203.0f;
            const uint32_t new_flags = orig_flags | 2u;
            cmd_list->push_constants(reshade::api::shader_stage::pixel, layout, layout_param,
                                     st->pw_word, 1u, &pw);
            cmd_list->push_constants(reshade::api::shader_stage::pixel, layout, layout_param,
                                     st->flags_word, 1u, &new_flags);
        }
        tl_in_planes_override = false;
        return;
    }

    if (st->layout_handle == layout.handle && layout_param != st->param_index) {
        RenoDXShaderData data = read_shader_data_lockfree();
        data.heap_view_slot = g_detected_heap_view_slot.load(std::memory_order_relaxed);
        const bool hdr_on = g_hdr_applied.load(std::memory_order_relaxed);
        if (st->kind == kShaderComposite) {
            data.ui_nits = g_screen_gradient_strength.load(std::memory_order_relaxed);
            data.ui_flags = composite_strip_flags_float();
        } else {
            if (!hdr_on) data.ui_nits = 0.0f;
            data.ui_flags = (hdr_on && g_ui_synced_frame.load(std::memory_order_relaxed)) ? 1.0f : 0.0f;
        }
        cmd_list->push_constants(reshade::api::shader_stage::pixel, layout, st->param_index, 0,
                                 static_cast<uint32_t>(kShaderDataWords), &data);
    }
}

// ---------------------------------------------------------------------------
// Native RenoDX ReShade ImGui Overlay Tab
// ---------------------------------------------------------------------------
const char *colorspace_name(int cs) {
    switch (cs) {
        case DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020: return "HDR10 (ST.2084 PQ / BT.2020)";
        case DXGI_COLOR_SPACE_RGB_FULL_G10_NONE_P709:    return "scRGB (Linear FP16)";
        case DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709:    return "SDR (Rec.709)";
        default:                                         return "Unknown";
    }
}

void apply_preset(Config &c, int preset_id) {
    c.enabled = 1;
    c.game_nits = 203.0f;
    c.white_clip = 0.0f;
    c.shoulder_start = 0.0f;
    c.exposure = 1.0f;
    c.highlights = 1.0f;
    c.shadows = 1.0f;
    c.contrast = 1.0f;
    c.saturation = 1.0f;
    c.highlight_saturation = 1.0f;
    c.blowout = 0.0f;
    c.flare = 0.0f;
    c.hue_correction = 0.75f;
    c.color_grade_strength = 1.0f;
    c.screen_gradient_strength = 0.0f;
    switch (preset_id) {
        case 0: // Reference (RenoDRT)
            c.tone_map_type = 1;
            c.vignette_strength = 0.0f;
            break;
        case 1: // Neutwo (Smooth)
            c.tone_map_type = 5;
            c.vignette_strength = 0.0f;
            break;
        case 2: // Exp Rolloff
            c.tone_map_type = 6;
            c.vignette_strength = 0.0f;
            break;
        case 3: // ACES Filmic
            c.tone_map_type = 2;
            c.hue_correction = 0.80f;
            c.vignette_strength = 0.0f;
            break;
        case 4: // DICE Neutral
            c.tone_map_type = 3;
            c.vignette_strength = 0.0f;
            break;
        case 5: // Vanilla+ (No Vignette)
            c.tone_map_type = 0;
            c.vignette_strength = 0.0f;
            break;
        case 6: // Off / Vanilla
            c.enabled = 0;
            c.tone_map_type = 0;
            c.vignette_strength = 1.0f;
            c.screen_gradient_strength = 1.0f;
            break;
        case 7: // PsychoV35
            c.tone_map_type = 7;
            c.shadows = 0.5f;
            c.contrast = 1.25f;
            c.saturation = 1.25f;
            c.flare = 0.0f;
            c.psychov_cone_response_exponent = 1.0f;
            c.psychov_adaptive_anchor = 0.18f;
            c.psychov_background_anchor = 0.18f;
            c.psychov_gamut_compression = 1.0f;
            c.psychov_target_gamut = 1;
            c.psychov_compression = 1.0f;
            c.psychov_human_gamut_conditioning = 0;
            c.psychov_gamut_fill = 0;
            c.psychov_fit_mode = 2;
            c.psychov_fit_power = 0.0f;
            c.vignette_strength = 0.0f;
            break;
    }
}

void draw_renodx_overlay(reshade::api::effect_runtime *) {
    DisplayCaps caps{};
    uint32_t sc_w = 0, sc_h = 0, rs_cs = 0;
    int sc_fmt = 0, sc_cs = 0;
    {
        std::lock_guard<std::mutex> lock(g_caps_mutex);
        caps = g_last_caps;
        sc_w = g_last_sc_width;
        sc_h = g_last_sc_height;
        sc_fmt = g_last_sc_format;
        sc_cs = g_last_sc_colorspace;
        rs_cs = g_last_rs_colorspace;
    }

    const uint32_t comp_psos = g_comp_pso_count.load(std::memory_order_relaxed);
    const uint64_t comp_draws = g_comp_draw_count.load(std::memory_order_relaxed);
    const uint32_t pq_psos = g_pq_pso_count.load(std::memory_order_relaxed);
    const uint64_t pq_draws = g_pq_draw_count.load(std::memory_order_relaxed);
    const uint32_t ui_psos = g_ui_pso_count.load(std::memory_order_relaxed);
    const uint64_t ui_draws = g_ui_draw_count.load(std::memory_order_relaxed);
    const uint32_t planes_ui_psos = g_planes_ui_pso_count.load(std::memory_order_relaxed);
    const uint64_t planes_ui_draws = g_planes_ui_draw_count.load(std::memory_order_relaxed);
    const bool ui_synced = g_hdr_applied.load(std::memory_order_relaxed) && pq_psos > 0u && (ui_psos > 0u || planes_ui_draws > 0u);

    // Status Banner
    ImGui::Text("RenoDX HDR v1.3.0 (larp-hdr.addon64)");
    ImGui::Separator();

    if (sc_cs == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020 || sc_cs == DXGI_COLOR_SPACE_RGB_FULL_G10_NONE_P709) {
        ImGui::TextColored(ImVec4(0.30f, 0.95f, 0.45f, 1.0f), "Output: %s (%ux%u, fmt=%d, ReShade cs=%u)",
                           colorspace_name(sc_cs), sc_w, sc_h, sc_fmt, rs_cs);
    } else {
        ImGui::TextColored(ImVec4(1.00f, 0.70f, 0.25f, 1.0f), "Output: %s (%ux%u, fmt=%d)",
                           colorspace_name(sc_cs), sc_w, sc_h, sc_fmt);
    }

    ImGui::Text("Display: min=%.4f nits | peak=%.0f nits | maxFF=%.0f nits | WinHDR=%s",
                caps.min_nits, caps.max_nits, caps.max_ff_nits, caps.windows_hdr_active ? "ON" : "OFF");

    const bool host_no_grad = g_host_no_gradient.load(std::memory_order_relaxed);
    const bool host_no_ovl  = g_host_no_overlay.load(std::memory_order_relaxed);
    const bool host_no_vig  = g_host_no_vignette.load(std::memory_order_relaxed);
    char strip_tag[64] = "";
    if (host_no_grad || host_no_ovl || host_no_vig) {
        std::snprintf(strip_tag, sizeof(strip_tag), " [Host:%s%s%s]",
                      host_no_vig ? " NoVig" : "",
                      host_no_grad ? " NoGrad" : "",
                      host_no_ovl ? " NoOverlay" : "");
    }

    if (comp_draws > 0) {
        ImGui::TextColored(ImVec4(0.30f, 0.95f, 0.45f, 1.0f),
                           "Pre-UI Composite Hook (all 12 variants): ACTIVE (%u PSOs, %llu binds)%s",
                           comp_psos, static_cast<unsigned long long>(comp_draws), strip_tag);
    } else if (comp_psos > 0) {
        ImGui::TextColored(ImVec4(0.95f, 0.85f, 0.30f, 1.0f),
                           "Pre-UI Composite Hook: Loaded (%u PSOs, waiting for scene draw)", comp_psos);
    } else {
        ImGui::TextColored(ImVec4(1.00f, 0.55f, 0.35f, 1.0f),
                           "Pre-UI Composite Hook: Not matched yet (loading)");
    }

    if (pq_draws > 0) {
        ImGui::TextColored(ImVec4(0.30f, 0.95f, 0.45f, 1.0f),
                           "PQ Output Hook (6c948c6e): ACTIVE (%u PSO, %llu binds)%s",
                           pq_psos, static_cast<unsigned long long>(pq_draws),
                           ui_synced ? " [True-Black CB1 Sync]" : "");
    } else if (pq_psos > 0) {
        ImGui::TextColored(ImVec4(0.95f, 0.85f, 0.30f, 1.0f),
                           "PQ Output Hook: Loaded (%u PSO)", pq_psos);
    }

    if (planes_ui_draws > 0) {
        ImGui::TextColored(ImVec4(0.30f, 0.95f, 0.45f, 1.0f),
                           "HDR UI Hook (2-Plane Compositor): ACTIVE (%u PSO, %llu draws)",
                           planes_ui_psos, static_cast<unsigned long long>(planes_ui_draws));
    }
    if (ui_draws > 0) {
        ImGui::TextColored(ImVec4(0.30f, 0.95f, 0.45f, 1.0f),
                           "HDR UI Hook (886e627b): ACTIVE (%u PSO, %llu binds)",
                           ui_psos, static_cast<unsigned long long>(ui_draws));
    } else if (planes_ui_draws == 0 && (ui_psos > 0 || planes_ui_psos > 0)) {
        ImGui::TextColored(ImVec4(0.95f, 0.85f, 0.30f, 1.0f),
                           "HDR UI Hook: Loaded (%u 1-plane, %u 2-plane PSO)", ui_psos, planes_ui_psos);
    }

    ImGui::Spacing();
    ImGui::Separator();

    bool live_changed = false;
    bool save_ini = false;
    Config cfg_copy{};
    {
        std::lock_guard<std::mutex> lock(g_cfg_mutex);

        // Presets
        ImGui::Text("Presets:");
        if (ImGui::Button("Reference (RenoDRT)")) { apply_preset(g_cfg, 0); live_changed = save_ini = true; }
        ImGui::SameLine();
        if (ImGui::Button("Neutwo")) { apply_preset(g_cfg, 1); live_changed = save_ini = true; }
        ImGui::SameLine();
        if (ImGui::Button("Exp Rolloff")) { apply_preset(g_cfg, 2); live_changed = save_ini = true; }
        ImGui::SameLine();
        if (ImGui::Button("ACES")) { apply_preset(g_cfg, 3); live_changed = save_ini = true; }
        if (ImGui::Button("DICE")) { apply_preset(g_cfg, 4); live_changed = save_ini = true; }
        ImGui::SameLine();
        if (ImGui::Button("Vanilla+ (No Vignette)")) { apply_preset(g_cfg, 5); live_changed = save_ini = true; }
        ImGui::SameLine();
        if (ImGui::Button("Off (Vanilla)")) { apply_preset(g_cfg, 6); live_changed = save_ini = true; }
        ImGui::SameLine();
        if (ImGui::Button("PsychoV35")) { apply_preset(g_cfg, 7); live_changed = save_ini = true; }

        ImGui::Spacing();

        bool master_on = (g_cfg.enabled != 0);
        if (ImGui::Checkbox("Enable RenoDX Tone Mapping & OKLab Grading", &master_on)) {
            g_cfg.enabled = master_on ? 1 : 0;
            live_changed = save_ini = true;
        }

        ImGui::Spacing();
        if (ImGui::CollapsingHeader("Tone Mapping & Brightness", ImGuiTreeNodeFlags_DefaultOpen)) {
            static const char *kTmNames[] = {
                "Vanilla+ (Native)",
                "RenoDRT (Recommended)",
                "ACES Filmic",
                "DICE / Frostbite",
                "Reinhard",
                "Neutwo (Smooth Perceptual)",
                "Exponential Rolloff",
                "PsychoV35"
            };
            if (ImGui::Combo("Tone Mapper", &g_cfg.tone_map_type, kTmNames, 8)) {
                live_changed = save_ini = true;
            }
            if (g_cfg.tone_map_type == 7) {
                ImGui::TextWrapped("PsychoV35 bypasses the final CES/ACES LUT. Color Grade Strength blends the signal entering the 3D grading LUTs with their fully graded result in scene-linear space. Exposure, highlights, shadows, contrast, purity, peak, paper white, and the PsychoV35 controls below apply; legacy mapper-only controls are hidden.");
            }

            float eff_min = 0.0f, eff_disp_max = 1000.0f, eff_ff = 250.0f;
            resolve_effective_nits(g_cfg, caps, eff_min, eff_disp_max, eff_ff);
            float peak_ui = (g_cfg.peak_nits > 0.0f) ? g_cfg.peak_nits : eff_disp_max;
            if (ImGui::SliderFloat("Peak Brightness (nits)", &peak_ui, 200.0f, 4000.0f, "%.0f nits")) {
                g_cfg.peak_nits = peak_ui;
                live_changed = true;
            }
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
            ImGui::SameLine();
            if (ImGui::Button("Auto##peak")) {
                g_cfg.peak_nits = 0.0f;
                live_changed = save_ini = true;
            }

            if (ImGui::SliderFloat("Game Brightness / Paper White", &g_cfg.game_nits, 80.0f, 500.0f, "%.0f nits")) {
                live_changed = true;
            }
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

            float ui_disp = (g_cfg.ui_nits > 0.5f) ? g_cfg.ui_nits : 203.0f;
            const char *ui_fmt = (g_cfg.ui_nits > 0.5f) ? "%.0f nits" : "Game Default (drag to set)";
            if (ImGui::SliderFloat("UI Brightness", &ui_disp, 50.0f, 500.0f, ui_fmt)) {
                g_cfg.ui_nits = ui_disp;
                live_changed = true;
            }
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
            if (ImGui::IsItemHovered()) {
                ImGui::SetTooltip("Independent HUD/menu brightness (supports both 1-plane 4K and 2-plane 1440p/ultrawide HDR modes).");
            }
            ImGui::SameLine();
            if (ImGui::Button("Auto##ui")) {
                g_cfg.ui_nits = 0.0f;
                live_changed = save_ini = true;
            }

            if (g_cfg.tone_map_type != 7) {
                float sh_pct = (g_cfg.shoulder_start > 0.05f) ? (g_cfg.shoulder_start * 100.0f) : 45.0f;
                const char *sh_fmt = (g_cfg.shoulder_start > 0.05f) ? "%.0f%% of Peak" : "Curve Default (drag to set)";
                if (ImGui::SliderFloat("Shoulder Start", &sh_pct, 15.0f, 80.0f, sh_fmt)) {
                    g_cfg.shoulder_start = sh_pct * 0.01f;
                    live_changed = true;
                }
                if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                if (ImGui::IsItemHovered()) {
                    ImGui::SetTooltip("Applies to RenoDRT, ACES, DICE, Reinhard, and Exponential Rolloff (ignored by Vanilla+ and Neutwo).");
                }
                ImGui::SameLine();
                if (ImGui::Button("Auto##sh")) {
                    g_cfg.shoulder_start = 0.0f;
                    live_changed = save_ini = true;
                }

                float wc_ui = (g_cfg.white_clip > 0.5f) ? g_cfg.white_clip : 10.0f;
                const char *wc_fmt = (g_cfg.white_clip > 0.5f) ? "%.1fx PW" : "Curve Default (drag to set)";
                if (ImGui::SliderFloat("White Clip", &wc_ui, 4.0f, 50.0f, wc_fmt)) {
                    g_cfg.white_clip = wc_ui;
                    live_changed = true;
                }
                if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                if (ImGui::IsItemHovered()) {
                    ImGui::SetTooltip("Scene luminance (in multiples of Paper White) mapped to Peak.\nApplies to RenoDRT, ACES, Reinhard, and Neutwo.");
                }
                ImGui::SameLine();
                if (ImGui::Button("Auto##wc")) {
                    g_cfg.white_clip = 0.0f;
                    live_changed = save_ini = true;
                }
            }

            float vig_pct = g_cfg.vignette_strength * 100.0f;
            if (ImGui::SliderFloat("HDR Vignette Strength", &vig_pct, 0.0f, 100.0f, "%.0f%%")) {
                g_cfg.vignette_strength = vig_pct * 0.01f;
                live_changed = true;
            }
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
            if (ImGui::IsItemHovered()) {
                ImGui::SetTooltip("Controls both pre-tonemap and post-tonemap Reinhard HDR radial vignettes.\n0%% removes radial vignettes completely; 100%% is stock.");
            }

            float grad_pct = g_cfg.screen_gradient_strength * 100.0f;
            if (ImGui::SliderFloat("Screen Gradient (Dark Edges)", &grad_pct, 0.0f, 100.0f, "%.0f%%")) {
                g_cfg.screen_gradient_strength = grad_pct * 0.01f;
                live_changed = true;
            }
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
            if (ImGui::IsItemHovered()) {
                ImGui::SetTooltip("Controls the timecycle top/bottom/side dark-edge screen gradient (postfx_grad_*).\n0%% removes dark edges safely without bilateral-grid block halos; 100%% is stock.");
            }

            float cg_pct = g_cfg.color_grade_strength * 100.0f;
            if (ImGui::SliderFloat("Color Grade Strength (LUT)", &cg_pct, 0.0f, 100.0f, "%.0f%%")) {
                g_cfg.color_grade_strength = cg_pct * 0.01f;
                live_changed = true;
            }
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
            if (g_cfg.tone_map_type == 7 && ImGui::IsItemHovered()) {
                ImGui::SetTooltip("0%% uses the signal before the 3D grading LUT stack; 100%% uses its full graded output. The blend is scene-linear and happens before PsychoV35.");
            }
        }

        const char *grading_header = (g_cfg.tone_map_type == 7)
            ? "Color Grading (PsychoV35)"
            : "Color Grading (OKLab / OKLCh)";
        if (ImGui::CollapsingHeader(grading_header, ImGuiTreeNodeFlags_DefaultOpen)) {
            if (ImGui::SliderFloat("Exposure", &g_cfg.exposure, 0.0f, 2.0f, "%.2f")) live_changed = true;
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

            if (ImGui::SliderFloat("Highlights", &g_cfg.highlights, 0.0f, 2.0f, "%.2f")) live_changed = true;
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

            if (ImGui::SliderFloat("Shadows", &g_cfg.shadows, 0.0f, 2.0f, "%.2f")) live_changed = true;
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

            if (g_cfg.tone_map_type == 7) {
                if (ImGui::SliderFloat("Black Floor / Flare Fix", &g_cfg.flare, 0.0f, 1.0f, "%.2f")) live_changed = true;
                if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                if (ImGui::IsItemHovered()) {
                    ImGui::SetTooltip("Increasing strength smoothly lowers raised near-blacks toward 0 nits; 0 disables the fix.");
                }
            }

            if (ImGui::SliderFloat("Contrast", &g_cfg.contrast, 0.0f, 2.0f, "%.2f")) live_changed = true;
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

            const char *purity_label = (g_cfg.tone_map_type == 7)
                ? "PsychoV Purity"
                : "Saturation (OKLab)";
            if (ImGui::SliderFloat(purity_label, &g_cfg.saturation, 0.0f, 2.0f, "%.2f")) live_changed = true;
            if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

            if (g_cfg.tone_map_type != 7) {
                if (ImGui::SliderFloat("Highlight Saturation (OKLab)", &g_cfg.highlight_saturation, 0.0f, 2.0f, "%.2f")) live_changed = true;
                if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

                if (ImGui::SliderFloat("Blowout / Dechroma (OKLab)", &g_cfg.blowout, 0.0f, 1.0f, "%.2f")) live_changed = true;
                if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

                if (ImGui::SliderFloat("Hue Correction (OKLCh)", &g_cfg.hue_correction, 0.0f, 1.0f, "%.2f")) live_changed = true;
                if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

                if (ImGui::SliderFloat("Black Floor / Flare Fix", &g_cfg.flare, 0.0f, 1.0f, "%.2f")) live_changed = true;
                if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                if (ImGui::IsItemHovered()) {
                    ImGui::SetTooltip("Smoothly lowers residual raised black floor toward true 0.0000 OLED black without hard shadow crushing.");
                }
            } else {
                ImGui::Spacing();
                if (ImGui::CollapsingHeader("PsychoV35 Advanced")) {
                    if (ImGui::SliderFloat("Cone Response Exponent", &g_cfg.psychov_cone_response_exponent, 0.1f, 4.0f, "%.2f")) live_changed = true;
                    if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                    if (ImGui::IsItemHovered()) {
                        ImGui::SetTooltip("Scales PsychoV35's cone-response power independently of Contrast.");
                    }

                    if (ImGui::SliderFloat("Adaptation Anchor", &g_cfg.psychov_adaptive_anchor, 0.001f, 4.0f, "%.3f")) live_changed = true;
                    if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                    if (ImGui::IsItemHovered()) {
                        ImGui::SetTooltip("Neutral BT.709 scene-linear value used for PsychoV35 adaptation.");
                    }

                    if (ImGui::SliderFloat("Background Anchor", &g_cfg.psychov_background_anchor, 0.001f, 4.0f, "%.3f")) live_changed = true;
                    if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                    if (ImGui::IsItemHovered()) {
                        ImGui::SetTooltip("BT.709 scene-linear background adaptation value; 0.18 matches the neutral anchor.");
                    }
                    const float effective_anchor = compute_shader_data(g_cfg, caps).psychov_background_anchor;
                    if (effective_anchor < g_cfg.psychov_background_anchor) {
                        ImGui::Text("Effective Background Anchor: %.4f (capped by peak)", effective_anchor);
                    }

                    if (ImGui::SliderFloat("Gamut Compression", &g_cfg.psychov_gamut_compression, 0.0f, 1.0f, "%.2f")) live_changed = true;
                    if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;

                    static const char *kPsychoVGamutNames[] = {"BT.709", "BT.2020"};
                    if (ImGui::Combo("Target Gamut", &g_cfg.psychov_target_gamut, kPsychoVGamutNames, 2)) {
                        live_changed = save_ini = true;
                    }

                    if (ImGui::SliderFloat("Response Compression", &g_cfg.psychov_compression, 0.0f, 4.0f, "%.2f")) live_changed = true;
                    if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                    if (ImGui::IsItemHovered()) {
                        ImGui::SetTooltip("0 selects PsychoV35's automatic compression; 1.0 is its standard response.");
                    }

                    bool human_conditioning = (g_cfg.psychov_human_gamut_conditioning != 0);
                    if (ImGui::Checkbox("Human Gamut Conditioning", &human_conditioning)) {
                        g_cfg.psychov_human_gamut_conditioning = human_conditioning ? 1 : 0;
                        live_changed = save_ini = true;
                    }
                    if (ImGui::IsItemHovered()) {
                        ImGui::SetTooltip("Conditions inputs outside PsychoV35's supported response gamut; this can alter extreme colors. Off by default.");
                    }

                    bool gamut_fill = (g_cfg.psychov_gamut_fill != 0);
                    if (ImGui::Checkbox("Gamut Fill", &gamut_fill)) {
                        g_cfg.psychov_gamut_fill = gamut_fill ? 1 : 0;
                        live_changed = save_ini = true;
                    }

                    static const char *kPsychoVFitNames[] = {
                        "None",
                        "RGB Clip",
                        "A Exact (Recommended)",
                        "A Smooth",
                        "Contrast Trade (Diagnostic)"
                    };
                    if (ImGui::Combo("Gamut Fit", &g_cfg.psychov_fit_mode, kPsychoVFitNames, 5)) {
                        live_changed = save_ini = true;
                    }

                    if (ImGui::SliderFloat("Fit Power", &g_cfg.psychov_fit_power, 0.0f, 8.0f, "%.2f")) live_changed = true;
                    if (ImGui::IsItemDeactivatedAfterEdit()) save_ini = true;
                    if (ImGui::IsItemHovered()) {
                        ImGui::SetTooltip("0 uses exact fitting; positive values control smooth-fit behavior where supported by the selected fit mode.");
                    }
                }
            }

            if (ImGui::Button("Reset Grading Sliders")) {
                g_cfg.exposure = 1.0f;
                g_cfg.highlights = 1.0f;
                g_cfg.shadows = 1.0f;
                g_cfg.contrast = 1.0f;
                g_cfg.saturation = 1.0f;
                g_cfg.highlight_saturation = 1.0f;
                g_cfg.blowout = 0.0f;
                g_cfg.flare = 0.0f;
                g_cfg.hue_correction = 0.75f;
                g_cfg.color_grade_strength = 1.0f;
                g_cfg.white_clip = 0.0f;
                g_cfg.shoulder_start = 0.0f;
                g_cfg.psychov_cone_response_exponent = 1.0f;
                g_cfg.psychov_adaptive_anchor = 0.18f;
                g_cfg.psychov_background_anchor = 0.18f;
                g_cfg.psychov_gamut_compression = 1.0f;
                g_cfg.psychov_target_gamut = 1;
                g_cfg.psychov_compression = 1.0f;
                g_cfg.psychov_human_gamut_conditioning = 0;
                g_cfg.psychov_gamut_fill = 0;
                g_cfg.psychov_fit_mode = 2;
                g_cfg.psychov_fit_power = 0.0f;
                live_changed = save_ini = true;
            }
        }

        if (ImGui::CollapsingHeader("Display & Swapchain (Restart to apply)")) {
            static const char *kModeNames[] = {"Disabled", "Auto (Windows HDR)", "Force Enable"};
            if (ImGui::Combo("HDR Unlock Mode", &g_cfg.mode, kModeNames, 3)) save_ini = true;

            bool meta = (g_cfg.send_metadata != 0);
            if (ImGui::Checkbox("Send Static HDR10 Metadata (off recommended on Win11)", &meta)) {
                g_cfg.send_metadata = meta ? 1 : 0;
                save_ini = true;
            }

            bool hook_on = (g_cfg.enable_tonemapper_hook != 0);
            if (ImGui::Checkbox("Enable Pre-UI Tonemapper Shader Hook", &hook_on)) {
                g_cfg.enable_tonemapper_hook = hook_on ? 1 : 0;
                g_enable_tonemapper_hook.store(g_cfg.enable_tonemapper_hook, std::memory_order_relaxed);
                save_ini = true;
            }

            if (ImGui::Button("Save to larp-hdr.ini")) {
                save_ini = true;
            }
        }

        if (live_changed || save_ini) {
            cfg_copy = g_cfg;
        }
    }

    // M6: Publish lock-free snapshot and perform INI disk I/O outside g_cfg_mutex
    if (live_changed) {
        publish_shader_data_from(cfg_copy, caps);
    }
    if (save_ini) {
        save_config_to_ini(cfg_copy);
    }
}

} // namespace

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID) {
    switch (reason) {
        case DLL_PROCESS_ATTACH:
            if (!reshade::register_addon(hinst)) return FALSE;
            load_config();
            log_info("Loaded larp-hdr RenoDX v1.3.0 (mode=%d, tm_hook=%d, tm_type=%d)",
                     g_cfg.mode, g_cfg.enable_tonemapper_hook, g_cfg.tone_map_type);
            install_larp_hdr_hook();
            reshade::register_event<reshade::addon_event::init_swapchain>(on_init_swapchain);
            reshade::register_event<reshade::addon_event::present>(on_present);
            reshade::register_event<reshade::addon_event::create_pipeline_layout>(on_create_pipeline_layout);
            reshade::register_event<reshade::addon_event::init_pipeline_layout>(on_init_pipeline_layout);
            reshade::register_event<reshade::addon_event::destroy_pipeline_layout>(on_destroy_pipeline_layout);
            reshade::register_event<reshade::addon_event::create_pipeline>(on_create_pipeline);
            reshade::register_event<reshade::addon_event::init_pipeline>(on_init_pipeline);
            reshade::register_event<reshade::addon_event::destroy_pipeline>(on_destroy_pipeline);
            reshade::register_event<reshade::addon_event::init_command_list>(on_init_command_list);
            reshade::register_event<reshade::addon_event::destroy_command_list>(on_destroy_command_list);
            reshade::register_event<reshade::addon_event::bind_pipeline>(on_bind_pipeline);
            reshade::register_event<reshade::addon_event::push_constants>(on_push_constants);
            reshade::register_event<reshade::addon_event::reset_command_list>(on_reset_command_list);
            reshade::register_overlay("RenoDX", draw_renodx_overlay);
            reshade::register_overlay(nullptr, draw_renodx_overlay);
            break;
        case DLL_PROCESS_DETACH:
            reshade::unregister_overlay("RenoDX", draw_renodx_overlay);
            reshade::unregister_overlay(nullptr, draw_renodx_overlay);
            reshade::unregister_event<reshade::addon_event::reset_command_list>(on_reset_command_list);
            reshade::unregister_event<reshade::addon_event::push_constants>(on_push_constants);
            reshade::unregister_event<reshade::addon_event::bind_pipeline>(on_bind_pipeline);
            reshade::unregister_event<reshade::addon_event::destroy_command_list>(on_destroy_command_list);
            reshade::unregister_event<reshade::addon_event::init_command_list>(on_init_command_list);
            reshade::unregister_event<reshade::addon_event::destroy_pipeline>(on_destroy_pipeline);
            reshade::unregister_event<reshade::addon_event::init_pipeline>(on_init_pipeline);
            reshade::unregister_event<reshade::addon_event::create_pipeline>(on_create_pipeline);
            reshade::unregister_event<reshade::addon_event::destroy_pipeline_layout>(on_destroy_pipeline_layout);
            reshade::unregister_event<reshade::addon_event::init_pipeline_layout>(on_init_pipeline_layout);
            reshade::unregister_event<reshade::addon_event::create_pipeline_layout>(on_create_pipeline_layout);
            reshade::unregister_event<reshade::addon_event::present>(on_present);
            reshade::unregister_event<reshade::addon_event::init_swapchain>(on_init_swapchain);
            remove_larp_hdr_hook();
            reshade::unregister_addon(hinst);
            break;
    }
    return TRUE;
}
