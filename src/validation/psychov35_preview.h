#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#include "psychov35_hdr_surface.h"

class PatchPreview {
public:
    PatchPreview(bool hdr10, std::wstring details, std::string capture_path)
        : hdr10_(hdr10), details_(std::move(details)), capture_path_(std::move(capture_path)) {
        WNDCLASSW type{};
        type.lpfnWndProc = window_proc;
        type.hInstance = GetModuleHandleW(nullptr);
        type.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
        type.hbrBackground = GetSysColorBrush(COLOR_WINDOW);
        type.lpszClassName = preview_class;
        if (!RegisterClassW(&type)) throw std::runtime_error("Register preview window");
        type.lpfnWndProc = DefWindowProcW;
        type.hbrBackground = nullptr;
        type.lpszClassName = canvas_class;
        if (!RegisterClassW(&type)) throw std::runtime_error("Register HDR patch canvas");
        window_ = CreateWindowExW(0, preview_class, L"PsychoV35 HDR validation",
            WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_CLIPCHILDREN,
            CW_USEDEFAULT, CW_USEDEFAULT, 1024, 440,
            nullptr, nullptr, type.hInstance, this);
        if (!window_) throw std::runtime_error("Create preview window");
        ShowWindow(window_, SW_SHOWNORMAL);
        UpdateWindow(window_);
    }

    void add_encoded_patch(uint64_t patch, bool near_black) {
        (near_black ? encoded_near_black_ : encoded_patches_).push_back(patch);
    }

    void show_results(const std::vector<std::array<float, 3>> &near_black,
                      const std::vector<std::array<float, 3>> &patches,
                      unsigned finite_count, unsigned sample_count, float brightest) {
        for (const auto &sample : near_black) near_black_.push_back(color(sample, true));
        for (const auto &sample : patches) patches_.push_back(color(sample, false));
        status_ = std::to_wstring(finite_count) + L" of " + std::to_wstring(sample_count) +
            L" mapped samples finite. Brightest test patch: " +
            std::to_wstring(std::lround(brightest)) + L" nits. Close this window to finish.";
        refresh_surface();
        MSG message{};
        while (GetMessageW(&message, nullptr, 0, 0) > 0) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }

private:
    static constexpr wchar_t preview_class[] = L"PsychoV35PatchPreview";
    static constexpr wchar_t canvas_class[] = L"PsychoV35HdrPatchCanvas";

    void refresh_surface() {
        if (encoded_patches_.empty()) return;
        surface_.reset();
        if (canvas_) DestroyWindow(canvas_);
        RECT client{};
        GetClientRect(window_, &client);
        const int width = std::max(1L, client.right - 48);
        canvas_ = CreateWindowExW(0, canvas_class, nullptr, WS_CHILD,
            24, 164, width, HdrPatchSurface::height, window_, nullptr, GetModuleHandleW(nullptr), nullptr);
        const char *failure = canvas_ ? surface_.present(canvas_, hdr10_, unsigned(width),
                                                         encoded_near_black_, encoded_patches_)
                                      : "preview canvas unavailable";
        if (failure) {
            if (canvas_) DestroyWindow(canvas_);
            canvas_ = nullptr;
        }
        const char *mode = hdr10_ ? "HDR10 PQ / BT.2020 (R10G10B10A2)" : "scRGB linear / BT.709 (FP16)";
        const std::string result = failure ? std::string("SDR fallback: ") + failure
                                          : std::string("Native HDR preview: ") + mode;
        presentation_.assign(result.begin(), result.end());
        std::cerr << result << '\n';
        if (!capture_path_.empty()) {
            std::ofstream status(capture_path_ + ".preview.txt");
            if (!(status << result << '\n')) std::cerr << "Could not save preview presentation status.\n";
        }
        InvalidateRect(window_, nullptr, TRUE);
    }

    static COLORREF color(const std::array<float, 3> &nits, bool boost) {
        const auto channel = [boost](float value) {
            if (!std::isfinite(value) || value <= 0.f) return 0;
            const float mapped = boost ? std::log1p(value * 100000.f) / std::log(20000.f)
                                       : std::pow(value / (value + 100.f), 1.f / 2.2f);
            return int(std::lround(255.f * std::clamp(mapped, 0.f, 1.f)));
        };
        return RGB(channel(nits[0]), channel(nits[1]), channel(nits[2]));
    }

    static void text(HDC dc, int x, int y, const std::wstring &value) {
        TextOutW(dc, x, y, value.data(), int(value.size()));
    }

    static void swatches(HDC dc, int y, int width, int height, const std::vector<COLORREF> &samples) {
        if (samples.empty()) return;
        // Group neighboring dense patches when the client is narrower than the sample count.
        const int swatch_count = std::min(width, int(samples.size()));
        for (int i = 0; i < swatch_count; ++i) {
            const RECT tile{24 + i * width / swatch_count, y,
                            24 + (i + 1) * width / swatch_count, y + height};
            const HBRUSH brush = CreateSolidBrush(samples[size_t(i) * samples.size() / swatch_count]);
            FillRect(dc, &tile, brush);
            DeleteObject(brush);
        }
    }

    void paint(HWND window) const {
        PAINTSTRUCT paint_state{};
        HDC dc = BeginPaint(window, &paint_state);
        SelectObject(dc, GetStockObject(DEFAULT_GUI_FONT));
        SetBkMode(dc, TRANSPARENT);
        RECT client{};
        GetClientRect(window, &client);
        const int width = std::max(1L, client.right - 48);
        text(dc, 24, 20, presentation_);
        text(dc, 24, 46, details_);
        text(dc, 24, 75, status_);
        if (canvas_) {
            text(dc, 24, 111, L"Top: near-black patches at their measured luminance");
            text(dc, 24, 133, L"Bottom: exact black, gray, diffuse white, saturated colors and highlight ramp");
        } else {
            text(dc, 24, 126, L"Near-black patches, boosted for SDR visibility");
            swatches(dc, 150, width, 66, near_black_);
            text(dc, 24, 237, L"Black, gray, diffuse white, saturated colors and highlight ramp");
            swatches(dc, 261, width, 84, patches_);
        }
        EndPaint(window, &paint_state);
    }

    static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM w_param, LPARAM l_param) {
        if (message == WM_NCCREATE) {
            const auto *creation = reinterpret_cast<const CREATESTRUCTW *>(l_param);
            SetWindowLongPtrW(window, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(creation->lpCreateParams));
        }
        auto *self = reinterpret_cast<PatchPreview *>(GetWindowLongPtrW(window, GWLP_USERDATA));
        if (message == WM_PAINT && self) {
            self->paint(window);
            return 0;
        }
        if (message == WM_DESTROY) {
            PostQuitMessage(0);
            return 0;
        }
        if (self && (message == WM_EXITSIZEMOVE || message == WM_DISPLAYCHANGE)) self->refresh_surface();
        return DefWindowProcW(window, message, w_param, l_param);
    }

    bool hdr10_;
    HWND window_ = nullptr;
    HWND canvas_ = nullptr;
    HdrPatchSurface surface_;
    std::wstring details_;
    std::string capture_path_;
    std::wstring presentation_ = L"Preparing HDR preview…";
    std::wstring status_ = L"Rendering and reading back D3D12 patches…";
    std::vector<COLORREF> near_black_;
    std::vector<COLORREF> patches_;
    std::vector<uint64_t> encoded_near_black_;
    std::vector<uint64_t> encoded_patches_;
};
