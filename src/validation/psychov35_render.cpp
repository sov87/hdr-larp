#include "../larp_hdr_addon.cpp"
#include <DirectXPackedVector.h>
#include <wrl/client.h>

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "psychov35_preview.h"

using Microsoft::WRL::ComPtr;

struct Patch {
    std::array<float, 4> scene;
    const char *kind;
};

void require(HRESULT result, const char *operation) {
    if (FAILED(result)) {
        std::cerr << operation << " failed (0x" << std::hex << uint32_t(result) << ")\n";
        throw std::runtime_error(operation);
    }
}

std::vector<char> load_shader(const char *path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error(path);
    return {std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
}

ComPtr<ID3D12Resource> buffer(ID3D12Device *device, uint64_t size, D3D12_HEAP_TYPE type) {
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = type;
    D3D12_RESOURCE_DESC description{};
    description.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    description.Width = size;
    description.Height = description.DepthOrArraySize = description.MipLevels = 1;
    description.SampleDesc.Count = 1;
    description.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    const auto state = type == D3D12_HEAP_TYPE_UPLOAD
        ? D3D12_RESOURCE_STATE_GENERIC_READ : D3D12_RESOURCE_STATE_COPY_DEST;
    ComPtr<ID3D12Resource> result;
    require(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &description, state,
                                             nullptr, IID_PPV_ARGS(&result)), "Create buffer");
    return result;
}

template<class T>
ComPtr<ID3D12Resource> upload(ID3D12Device *device, const T &data) {
    const auto size = data.size() * sizeof(data[0]);
    auto result = buffer(device, size, D3D12_HEAP_TYPE_UPLOAD);
    void *mapped = nullptr;
    D3D12_RANGE no_read{0, 0};
    require(result->Map(0, &no_read, &mapped), "Map upload");
    std::memcpy(mapped, data.data(), size);
    result->Unmap(0, nullptr);
    return result;
}

ComPtr<ID3D12Resource> target(ID3D12Device *device, unsigned width, DXGI_FORMAT format) {
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_RESOURCE_DESC description{};
    description.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    description.Width = width;
    description.Height = description.DepthOrArraySize = description.MipLevels = 1;
    description.Format = format;
    description.SampleDesc.Count = 1;
    description.Flags = D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET;
    ComPtr<ID3D12Resource> result;
    require(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &description,
            D3D12_RESOURCE_STATE_RENDER_TARGET, nullptr, IID_PPV_ARGS(&result)), "Create render target");
    return result;
}

ComPtr<ID3D12RootSignature> create_root_signature(ID3D12Device *device) {
    D3D12_ROOT_PARAMETER1 parameters[4]{};
    parameters[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    parameters[0].Constants = {0, 0, 12};
    parameters[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
    parameters[1].Descriptor = {252, 1, D3D12_ROOT_DESCRIPTOR_FLAG_NONE};
    parameters[2] = parameters[1];
    parameters[2].Descriptor.ShaderRegister = 253;
    parameters[3].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    parameters[3].Constants = {13, 50, UINT(kShaderDataWords)};
    D3D12_STATIC_SAMPLER_DESC sampler{};
    sampler.Filter = D3D12_FILTER_MIN_MAG_MIP_POINT;
    sampler.AddressU = sampler.AddressV = sampler.AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
    sampler.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    sampler.MaxLOD = D3D12_FLOAT32_MAX;
    D3D12_VERSIONED_ROOT_SIGNATURE_DESC description{};
    description.Version = D3D_ROOT_SIGNATURE_VERSION_1_1;
    description.Desc_1_1 = {4, parameters, 1, &sampler,
        D3D12_ROOT_SIGNATURE_FLAG_CBV_SRV_UAV_HEAP_DIRECTLY_INDEXED};
    ComPtr<ID3DBlob> signature;
    ComPtr<ID3DBlob> diagnostics;
    const HRESULT status = D3D12SerializeVersionedRootSignature(&description, &signature, &diagnostics);
    if (diagnostics) std::cerr << static_cast<const char *>(diagnostics->GetBufferPointer()) << '\n';
    require(status, "Serialize root signature");
    ComPtr<ID3D12RootSignature> result;
    require(device->CreateRootSignature(0, signature->GetBufferPointer(), signature->GetBufferSize(),
                                       IID_PPV_ARGS(&result)), "Create root signature");
    return result;
}

ComPtr<ID3D12PipelineState> pipeline(ID3D12Device *device, ID3D12RootSignature *root,
                                    const std::vector<char> &vs, const std::vector<char> &ps,
                                    DXGI_FORMAT format) {
    D3D12_GRAPHICS_PIPELINE_STATE_DESC description{};
    description.pRootSignature = root;
    description.VS = {vs.data(), vs.size()};
    description.PS = {ps.data(), ps.size()};
    description.BlendState.RenderTarget[0].RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
    description.SampleMask = UINT_MAX;
    description.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    description.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    description.RasterizerState.DepthClipEnable = TRUE;
    description.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    description.NumRenderTargets = 1;
    description.RTVFormats[0] = format;
    description.SampleDesc.Count = 1;
    ComPtr<ID3D12PipelineState> result;
    require(device->CreateGraphicsPipelineState(&description, IID_PPV_ARGS(&result)), "Create graphics pipeline");
    return result;
}

void transition(ID3D12GraphicsCommandList *commands, ID3D12Resource *resource,
                D3D12_RESOURCE_STATES before, D3D12_RESOURCE_STATES after) {
    D3D12_RESOURCE_BARRIER barrier{};
    barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    barrier.Transition = {resource, D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES, before, after};
    commands->ResourceBarrier(1, &barrier);
}

ComPtr<ID3D12Resource> copy_target(ID3D12Device *device, ID3D12GraphicsCommandList *commands,
                                   ID3D12Resource *source) {
    const auto description = source->GetDesc();
    D3D12_PLACED_SUBRESOURCE_FOOTPRINT layout{};
    uint64_t size = 0;
    device->GetCopyableFootprints(&description, 0, 1, 0, &layout, nullptr, nullptr, &size);
    auto result = buffer(device, size, D3D12_HEAP_TYPE_READBACK);
    D3D12_TEXTURE_COPY_LOCATION from{};
    from.pResource = source;
    from.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    D3D12_TEXTURE_COPY_LOCATION to{};
    to.pResource = result.Get();
    to.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    to.PlacedFootprint = layout;
    commands->CopyTextureRegion(&to, 0, 0, 0, &from, nullptr);
    return result;
}

std::vector<Patch> patches() {
    std::vector<Patch> result;
    const auto neutral = [&](float value, const char *kind) {
        result.push_back({{value,value,value,1.f},kind});
    };
    neutral(0.f, "black");
    for (int step = 0; step <= 96; ++step) {
        neutral(1e-6f * std::exp2(float(step) / 8.f), "near_black");
    }
    for (int step = 70; step <= 1100; ++step) {
        neutral(float(step) * 1e-6f, "near_black");
    }
    std::sort(result.begin(), result.end(), [](const Patch &a, const Patch &b) {
        return a.scene[0] < b.scene[0];
    });
    neutral(.18f, "neutral_gray");
    neutral(1.f, "diffuse_white");
    result.push_back({{1.f,0.f,0.f,1.f},"red"});
    result.push_back({{0.f,1.f,0.f,1.f},"green"});
    result.push_back({{0.f,0.f,1.f,1.f},"blue"});
    result.push_back({{1.f,1.f,0.f,1.f},"yellow"});
    result.push_back({{1.f,0.f,1.f,1.f},"magenta"});
    result.push_back({{0.f,1.f,1.f,1.f},"cyan"});
    for (int step = 0; step <= 12; ++step) {
        neutral(2.f * std::exp2(float(step) * .5f), "highlight");
    }
    return result;
}

float pq_nits(uint32_t code) {
    const double p = std::pow(code / 1023.0, 32.0 / 2523);
    const double ratio = std::max(p - 3424.0 / 4096, 0.0) / (2413.0 / 128 - p * 2392.0 / 128);
    return float(10000 * std::pow(ratio, 16384.0 / 2610));
}

std::array<float, 3> display_rgb(const std::array<float, 3> &rgb, bool hdr10) {
    if (!hdr10) return rgb;
    const auto [r, g, b] = rgb;
    return {1.66049f*r - .58764f*g - .07285f*b,
            -.12455f*r + 1.13290f*g - .00835f*b,
            -.01815f*r - .10058f*g + 1.11873f*b};
}

int main(int argc, char **argv) try {
    if (argc < 8) {
        std::cerr << "Usage: psychov35_render VS PS encoder peak_nits scene_paper_white|preset background_anchor|preset hdr10|scrgb [--no-preview] [--capture=file]\n";
        return 2;
    }
    bool show_preview = true;
    std::ofstream capture;
    std::string capture_path;
    for (int index = 8; index < argc; ++index) {
        const std::string_view option(argv[index]);
        if (option == "--no-preview") {
            show_preview = false;
        } else if (option.starts_with("--capture=")) {
            capture_path = option.substr(std::string_view("--capture=").size());
            capture.open(capture_path);
            if (!capture) throw std::runtime_error("Open capture file");
        } else {
            throw std::runtime_error("Unknown render option");
        }
    }
    std::ostream &output = capture.is_open() ? capture : std::cout;
    Config config{};
    apply_preset(config, 7); // PsychoV35
    config.peak_nits = std::stof(argv[4]);
    if (std::string_view(argv[5]) != "preset") config.game_nits = std::stof(argv[5]);
    if (std::string_view(argv[6]) != "preset") config.psychov_background_anchor = std::stof(argv[6]);
    RenoDXShaderData preset = compute_shader_data(config, DisplayCaps{});
    // Model the production output hook with HDR UI synchronization active.
    preset.ui_flags = 1.f;
    const float peak = preset.peak_nits;
    const std::string mode = argv[7];
    if (mode != "hdr10" && mode != "scrgb") throw std::runtime_error("Invalid output mode");
    const bool hdr10 = mode == "hdr10";
    std::unique_ptr<PatchPreview> preview;
    if (show_preview) {
        std::wostringstream details;
        details << (hdr10 ? L"HDR10 PQ / BT.2020" : L"scRGB FP16") << L" | "
                << peak << L" nit Display peak | " << preset.game_nits << L" nit Scene paper white | "
                << preset.psychov_background_anchor << L" effective Background Anchor";
        preview = std::make_unique<PatchPreview>(hdr10, details.str(), capture_path);
    }
    const auto encoder_format = hdr10 ? DXGI_FORMAT_R10G10B10A2_UNORM : DXGI_FORMAT_R16G16B16A16_FLOAT;
    const auto test_patches = patches();
    const auto width = unsigned(test_patches.size());
    std::vector<std::array<float,4>> scene;
    for (const auto &patch : test_patches) scene.push_back(patch.scene);

    ComPtr<IDXGIFactory4> factory;
    ComPtr<IDXGIAdapter> adapter;
    ComPtr<ID3D12Device> device;
    require(CreateDXGIFactory2(0, IID_PPV_ARGS(&factory)), "Create DXGI factory");
    require(factory->EnumWarpAdapter(IID_PPV_ARGS(&adapter)), "Enumerate WARP adapter");
    require(D3D12CreateDevice(adapter.Get(), D3D_FEATURE_LEVEL_11_0, IID_PPV_ARGS(&device)), "Create WARP device");
    const auto root = create_root_signature(device.Get());
    const auto vs = load_shader(argv[1]);
    const auto mapper_pipeline = pipeline(device.Get(), root.Get(), vs, load_shader(argv[2]),
                                          DXGI_FORMAT_R16G16B16A16_FLOAT);
    const auto encoder_pipeline = pipeline(device.Get(), root.Get(), vs, load_shader(argv[3]), encoder_format);
    const auto linear = target(device.Get(), width, DXGI_FORMAT_R16G16B16A16_FLOAT);
    const auto encoded = target(device.Get(), width, encoder_format);
    const auto input = upload(device.Get(), scene);

    // Synthetic host constants. Unit gain, D65 adaptation and no dither
    // isolate the mapper and the output encoding from a captured scene.
    std::array<uint32_t, 24> output_settings{};
    const float xyz_to_bt2020[9] = {1.7166511880f,-.3556707838f,-.2533662814f,
                                    -.6666843518f,1.6164812366f,.0157685458f,
                                    .0176398574f,-.0427706133f,.9421031212f};
    const float bt2020_to_xyz[9] = {.6369580483f,.1446169036f,.1688809752f,
                                    .2627002120f,.6779980715f,.0593017165f,
                                    0.f,.0280726930f,1.0609850577f};
    for (unsigned i = 0; i < 9; ++i) {
        output_settings[i] = std::bit_cast<uint32_t>(xyz_to_bt2020[i] / (hdr10 ? 1.f : peak));
        output_settings[9+i] = std::bit_cast<uint32_t>(bt2020_to_xyz[i]);
    }
    output_settings[19] = std::bit_cast<uint32_t>(peak);
    output_settings[22] = hdr10 ? 3u : 2u;
    output_settings[23] = 1u;
    std::array<float, 40> input_settings{};
    input_settings[35] = 1.f;
    input_settings[37] = 1.f;
    const auto display = upload(device.Get(), output_settings);
    const auto calibration = upload(device.Get(), input_settings);
    const auto dither = upload(device.Get(), std::array<uint32_t, 24>{});
    const auto table = upload(device.Get(), std::array<uint32_t, 5>{2,4,1,3,4});
    const auto shifts = upload(device.Get(), std::array<uint32_t, 5>{});

    ComPtr<ID3D12DescriptorHeap> views;
    D3D12_DESCRIPTOR_HEAP_DESC view_desc{D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV, 5,
                                        D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE, 0};
    require(device->CreateDescriptorHeap(&view_desc, IID_PPV_ARGS(&views)), "Create shader descriptor heap");
    auto view = views->GetCPUDescriptorHandleForHeapStart();
    const auto view_stride = device->GetDescriptorHandleIncrementSize(view_desc.Type);
    D3D12_SHADER_RESOURCE_VIEW_DESC srv{};
    srv.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    srv.ViewDimension = D3D12_SRV_DIMENSION_BUFFER;
    srv.Buffer.NumElements = width;
    srv.Buffer.StructureByteStride = sizeof(scene[0]);
    device->CreateShaderResourceView(input.Get(), &srv, view);
    view.ptr += view_stride;
    device->CreateShaderResourceView(linear.Get(), nullptr, view);
    for (auto *resource : {display.Get(), calibration.Get(), dither.Get()}) {
        view.ptr += view_stride;
        srv.Format = DXGI_FORMAT_R32_TYPELESS;
        srv.Buffer.StructureByteStride = 0;
        srv.Buffer.NumElements = UINT(resource->GetDesc().Width / sizeof(uint32_t));
        srv.Buffer.Flags = D3D12_BUFFER_SRV_FLAG_RAW;
        device->CreateShaderResourceView(resource, &srv, view);
    }

    ComPtr<ID3D12DescriptorHeap> targets;
    D3D12_DESCRIPTOR_HEAP_DESC target_desc{D3D12_DESCRIPTOR_HEAP_TYPE_RTV, 2, D3D12_DESCRIPTOR_HEAP_FLAG_NONE, 0};
    require(device->CreateDescriptorHeap(&target_desc, IID_PPV_ARGS(&targets)), "Create RTV descriptor heap");
    auto linear_rtv = targets->GetCPUDescriptorHandleForHeapStart();
    auto encoded_rtv = linear_rtv;
    encoded_rtv.ptr += device->GetDescriptorHandleIncrementSize(target_desc.Type);
    device->CreateRenderTargetView(linear.Get(), nullptr, linear_rtv);
    device->CreateRenderTargetView(encoded.Get(), nullptr, encoded_rtv);

    ComPtr<ID3D12CommandQueue> queue;
    ComPtr<ID3D12CommandAllocator> allocator;
    ComPtr<ID3D12GraphicsCommandList> commands;
    D3D12_COMMAND_QUEUE_DESC queue_desc{};
    require(device->CreateCommandQueue(&queue_desc, IID_PPV_ARGS(&queue)), "Create command queue");
    require(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT, IID_PPV_ARGS(&allocator)),
            "Create command allocator");
    require(device->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator.Get(), nullptr,
                                       IID_PPV_ARGS(&commands)), "Create command list");

    const std::array<uint32_t, 12> user_data{};
    auto *view_heap = views.Get();
    commands->SetDescriptorHeaps(1, &view_heap);
    commands->SetGraphicsRootSignature(root.Get());
    commands->SetGraphicsRoot32BitConstants(0, UINT(user_data.size()), user_data.data(), 0);
    commands->SetGraphicsRootShaderResourceView(1, table->GetGPUVirtualAddress());
    commands->SetGraphicsRootShaderResourceView(2, shifts->GetGPUVirtualAddress());
    commands->SetGraphicsRoot32BitConstants(3, UINT(kShaderDataWords), &preset, 0);
    const D3D12_VIEWPORT viewport{0.f, 0.f, float(width), 1.f, 0.f, 1.f};
    const D3D12_RECT scissor{0, 0, LONG(width), 1};
    commands->RSSetViewports(1, &viewport);
    commands->RSSetScissorRects(1, &scissor);
    commands->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    commands->SetPipelineState(mapper_pipeline.Get());
    commands->OMSetRenderTargets(1, &linear_rtv, FALSE, nullptr);
    commands->DrawInstanced(3, 1, 0, 0);
    transition(commands.Get(), linear.Get(), D3D12_RESOURCE_STATE_RENDER_TARGET, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    commands->SetPipelineState(encoder_pipeline.Get());
    commands->OMSetRenderTargets(1, &encoded_rtv, FALSE, nullptr);
    commands->DrawInstanced(3, 1, 0, 0);
    transition(commands.Get(), linear.Get(), D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, D3D12_RESOURCE_STATE_COPY_SOURCE);
    transition(commands.Get(), encoded.Get(), D3D12_RESOURCE_STATE_RENDER_TARGET, D3D12_RESOURCE_STATE_COPY_SOURCE);
    const auto linear_readback = copy_target(device.Get(), commands.Get(), linear.Get());
    const auto encoded_readback = copy_target(device.Get(), commands.Get(), encoded.Get());
    require(commands->Close(), "Close command list");
    ID3D12CommandList *submit = commands.Get();
    queue->ExecuteCommandLists(1, &submit);

    ComPtr<ID3D12Fence> fence;
    require(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence)), "Create fence");
    require(queue->Signal(fence.Get(), 1), "Signal fence");
    const HANDLE event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (!event) throw std::runtime_error("Create fence event");
    const HRESULT fence_status = fence->SetEventOnCompletion(1, event);
    const DWORD wait_status = SUCCEEDED(fence_status) ? WaitForSingleObject(event, 30000) : WAIT_FAILED;
    CloseHandle(event);
    require(fence_status, "Arrange fence completion");
    if (wait_status != WAIT_OBJECT_0) throw std::runtime_error("Wait for render");
    require(device->GetDeviceRemovedReason(), "D3D12 render");

    void *linear_map = nullptr;
    void *encoded_map = nullptr;
    require(linear_readback->Map(0, nullptr, &linear_map), "Read linear AP1");
    require(encoded_readback->Map(0, nullptr, &encoded_map), "Read encoded output");
    const auto *ap1 = static_cast<const uint16_t *>(linear_map);
    const auto *pq10 = static_cast<const uint32_t *>(encoded_map);
    const auto *fp16 = static_cast<const uint16_t *>(encoded_map);
    using DirectX::PackedVector::XMConvertHalfToFloat;
    std::vector<std::array<float, 3>> near_black_preview, patches_preview;
    unsigned finite_count = 0;
    float brightest = 0.f;
    output << "kind,input_r,input_g,input_b,ap1_r,ap1_g,ap1_b,encoded_r,encoded_g,encoded_b\n";
    for (unsigned i = 0; i < width; ++i) {
        bool finite = true;
        std::array<float, 3> nits{};
        output << std::setprecision(9) << test_patches[i].kind;
        for (unsigned c = 0; c < 3; ++c) output << ',' << scene[i][c];
        for (unsigned c = 0; c < 3; ++c) {
            const float value = XMConvertHalfToFloat(ap1[i*4+c]);
            finite = finite && std::isfinite(value);
            output << ',' << value;
        }
        for (unsigned c = 0; c < 3; ++c) {
            output << ',';
            if (hdr10) {
                const uint32_t code = (pq10[i] >> (10*c)) & 1023u;
                output << code;
                nits[c] = pq_nits(code);
            } else {
                const float value = XMConvertHalfToFloat(fp16[i*4+c]);
                output << value;
                nits[c] = value * 80.f;
            }
        }
        output << '\n';
        if (finite) ++finite_count;
        const std::string_view kind(test_patches[i].kind);
        if (preview) {
            uint64_t packed = 0;
            if (hdr10) packed = pq10[i];
            else std::memcpy(&packed, fp16 + i*4, sizeof(packed));
            preview->add_encoded_patch(packed, kind == "near_black");
        }
        if (kind == "near_black") {
            near_black_preview.push_back(display_rgb(nits, hdr10));
        } else {
            patches_preview.push_back(display_rgb(nits, hdr10));
        }
        if (kind == "highlight") brightest = std::max(brightest, nits[0]);
    }
    D3D12_RANGE no_write{0, 0};
    linear_readback->Unmap(0, &no_write);
    encoded_readback->Unmap(0, &no_write);
    output.flush();
    if (capture.is_open()) capture.close();
    if (!output) throw std::runtime_error("Write capture");
    if (preview) preview->show_results(near_black_preview, patches_preview, finite_count, width, brightest);
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
