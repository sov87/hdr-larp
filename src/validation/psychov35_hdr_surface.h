#pragma once

#include <d3d11.h>
#include <dxgi1_6.h>
#include <wrl/client.h>

#include <algorithm>
#include <cstdint>
#include <span>
#include <vector>

// The preview copies the encoded samples without converting their transfer function or primaries.
class HdrPatchSurface {
public:
    static constexpr unsigned near_black_height = 66;
    static constexpr unsigned patch_row = 98;
    static constexpr unsigned height = patch_row + 84;

    const char *present(HWND canvas, bool hdr10, unsigned width,
                        std::span<const uint64_t> near_black, std::span<const uint64_t> patches) {
        using Microsoft::WRL::ComPtr;
        ComPtr<IDXGIFactory2> factory;
        if (FAILED(CreateDXGIFactory1(IID_PPV_ARGS(&factory)))) return "DXGI factory unavailable";
        auto adapter = hdr_adapter(factory.Get(), MonitorFromWindow(canvas, MONITOR_DEFAULTTONEAREST));
        if (!adapter) return "Windows HDR is not active on this display";

        ComPtr<ID3D11Device> device;
        ComPtr<ID3D11DeviceContext> context;
        if (FAILED(D3D11CreateDevice(adapter.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, 0,
                                    nullptr, 0, D3D11_SDK_VERSION, &device, nullptr, &context))) {
            return "hardware D3D11 device unavailable";
        }
        DXGI_SWAP_CHAIN_DESC1 description{};
        description.Width = width;
        description.Height = height;
        description.Format = hdr10 ? DXGI_FORMAT_R10G10B10A2_UNORM : DXGI_FORMAT_R16G16B16A16_FLOAT;
        description.SampleDesc.Count = 1;
        description.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
        description.BufferCount = 2;
        description.Scaling = DXGI_SCALING_NONE;
        description.SwapEffect = DXGI_SWAP_EFFECT_FLIP_SEQUENTIAL;
        description.AlphaMode = DXGI_ALPHA_MODE_IGNORE;
        ComPtr<IDXGISwapChain1> chain;
        if (FAILED(factory->CreateSwapChainForHwnd(device.Get(), canvas, &description, nullptr, nullptr, &chain))) {
            return "HDR swap chain creation failed";
        }
        const auto color_space = hdr10 ? DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020
                                       : DXGI_COLOR_SPACE_RGB_FULL_G10_NONE_P709;
        ComPtr<IDXGISwapChain3> color_chain;
        UINT support = 0;
        if (FAILED(chain.As(&color_chain)) || FAILED(color_chain->CheckColorSpaceSupport(color_space, &support)) ||
            !(support & DXGI_SWAP_CHAIN_COLOR_SPACE_SUPPORT_FLAG_PRESENT) ||
            FAILED(color_chain->SetColorSpace1(color_space))) {
            return "the selected swap chain color space is unavailable";
        }
        ComPtr<ID3D11Texture2D> back_buffer;
        if (FAILED(chain->GetBuffer(0, IID_PPV_ARGS(&back_buffer)))) return "HDR back buffer unavailable";
        if (hdr10) {
            write_frame<uint32_t>(context.Get(), back_buffer.Get(), width, near_black, patches, 3u << 30);
        } else {
            write_frame<uint64_t>(context.Get(), back_buffer.Get(), width, near_black, patches, uint64_t{0x3c00} << 48);
        }
        ShowWindow(canvas, SW_SHOWNA);
        if (chain->Present(1, 0) != S_OK) return "Windows did not present the HDR frame";
        chain_ = std::move(chain);
        return nullptr;
    }

    void reset() { chain_.Reset(); }

private:
    static Microsoft::WRL::ComPtr<IDXGIAdapter1> hdr_adapter(IDXGIFactory2 *factory, HMONITOR monitor) {
        using Microsoft::WRL::ComPtr;
        for (unsigned adapter_index = 0;; ++adapter_index) {
            ComPtr<IDXGIAdapter1> adapter;
            if (factory->EnumAdapters1(adapter_index, &adapter) != S_OK) return {};
            for (unsigned output_index = 0;; ++output_index) {
                ComPtr<IDXGIOutput> output;
                if (adapter->EnumOutputs(output_index, &output) != S_OK) break;
                ComPtr<IDXGIOutput6> advanced;
                DXGI_OUTPUT_DESC1 description{};
                if (SUCCEEDED(output.As(&advanced)) && SUCCEEDED(advanced->GetDesc1(&description)) &&
                    description.Monitor == monitor && description.ColorSpace == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020) {
                    return adapter;
                }
            }
        }
    }

    template<class Pixel>
    static void write_frame(ID3D11DeviceContext *context, ID3D11Texture2D *back_buffer, unsigned width,
                            std::span<const uint64_t> near_black, std::span<const uint64_t> patches, Pixel black) {
        std::vector<Pixel> pixels(size_t(width) * height, black);
        const auto stripe = [&](std::span<const uint64_t> samples, unsigned from, unsigned to) {
            if (samples.empty()) return;
            std::vector<Pixel> row(width);
            for (unsigned x = 0; x < width; ++x) row[x] = Pixel(samples[size_t(x) * samples.size() / width]);
            for (unsigned y = from; y < to; ++y) {
                std::copy(row.begin(), row.end(), pixels.data() + size_t(y) * width);
            }
        };
        stripe(near_black, 0, near_black_height);
        stripe(patches, patch_row, height);
        context->UpdateSubresource(back_buffer, 0, nullptr, pixels.data(), UINT(width * sizeof(Pixel)), 0);
    }

    Microsoft::WRL::ComPtr<IDXGISwapChain1> chain_;
};
