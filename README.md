# hdr-larp

A **ReShade 6.8+** add-on (`larp-hdr.addon64`) that unlocks and fixes native **HDR10 / scRGB** rendering for **`larp`** and **`larp`-based forks** (including **`larp-more-better` (LMB `0.9.1` bindless + `0.8.1+` `space4`/`space2` + `0.6.3+` zero-HLSL ULDC & `0.6.2`)**, **`vodka` (`0.8+` promoted `space1`/`space2`)**, **`larp-dilih`**, **CNF 2**, and other D3D12 forks).

> **Note:** No ReShade binaries (`dxgi.dll`) or third-party shader packs are bundled in this repository or its releases. Please download **ReShade 6.8.0 (with full add-on support)** directly from [reshade.me](https://reshade.me/).

---

## Features

- **Native HDR10 / scRGB Unlock (Cross-Fork):** Dynamically locates `larp`'s `XDisplayTryEnableHdrMode` vtable via constant Xbox GDK GUIDs — no custom `larp.exe` fork required. Reports accurate Windows HDR display capabilities (preserving `0.0000` nits for OLEDs) and automatically steps aside if the host fork already enables HDR natively (`LARP_HDR=1`).
- **ReShade HDR10 Overlay & Analysis Fix:** Configures `DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020` (HDR10) or `DXGI_COLOR_SPACE_RGB_FULL_G10_NONE_P709` (scRGB) and updates ReShade's internal swapchain color space state before runtime initialization, preventing pure-black ReShade menus and enabling accurate HDR10 analysis tools.
- **Lock-Free Pre-UI Official RenoDX HDR Tone Mapping (All 12 `PS_Composite*` Variants, Multi-ABI):** Integrates the official MIT-licensed [`clshortfuse/renodx`](https://github.com/clshortfuse/renodx) HLSL shader library (`renodx::tonemap::renodrt`, `renodx::tonemap::aces::RGCAndRRTAndODT`, `renodx::tonemap::dice`, `renodx::tonemap::Neutwo`, `renodx::tonemap::ExponentialRollOff`, `renodx::tonemap::UpgradeToneMap`, `renodx::draw::ApplyPerChannelCorrection`, `renodx::color::grade::UserColorGrading`, and `PsychoV35`) across all 12 post-process variants (`Plain`, `DM`, `NMB`, `NMBDM`, `Noise*`, `MaskedLUTs*`) and all 4 host D3D12 ABIs (**Classic `larp` / `larp-dilih`**, **`larp-more-better` `0.8.1+` `space4`/`space2` & `0.6.3+` ULDC / `0.6.2`**, and **`vodka` `0.8+` promoted `space1`/`space2`**). Works directly in the title's verified linear **BT.709 (D65)** pre-`LUT2` working space and outputs signed **AP1 (D60)** into `6c948c6e` for lossless **BT.2020** wide-gamut presentation. Supports both **Direct `LUT1`** (default — preserves 100% of `LUT1` + depth-masked creative grading while bypassing `LUT2`'s ACES curve to avoid double tone mapping) and **`UpgradeToneMap`** (preserves `LUT2`'s ACES shadows/midtones while recovering uncompressed HDR highlights, with optional `ApplyPerChannelCorrection`). `Vanilla+ (Native)` preserves the title's native `LUT2` shadows, midtones, and colors while adapting only the upper highlight shoulder to your display's configured `Peak Brightness`. Also includes `PsychoV35` with its native response, adaptation, gamut compression/fitting, and conditioning controls.
- **Lockstep PQ Output (`6c948c6e`) & Dual-Path HDR UI (`886e627b` + 2-Plane Compositor) Sync:** Bypasses the downstream Reinhard highlight shoulder across all active modes (including `Vanilla+`) and neutralizes the post-composite `0.04`-nit `black_pt` and integer-truncated `contrast_s` in lockstep, guaranteeing true `0.0000` OLED blacks and exact peak nits immune to in-game HDR intensity/black-level sliders. Adds an independent **`UI Brightness`** slider (`50–500 nits`) that works in **both** 1-plane native 4K mode (`886e627b`) and 2-plane custom-resolution / 1440p / ultrawide / Series S mode (`planes` host compositor).
- **Live ReShade Overlay Tab (`Home` -> `RenoDX`):**
  - **Presets:** `Reference (RenoDRT)`, `Neutwo`, `Exp Rolloff`, `ACES`, `DICE`, `Vanilla+ (No Vignette)`, `Off (Vanilla)`, `PsychoV35` (Shadows `0.5`, Contrast `1.25`, Purity `1.25`, Black Floor / Flare Fix `0`)
  - **Tone Mappers:** `Vanilla+ (Native)`, `RenoDRT (Official Daniele)`, `ACES (Official RRT+ODT)`, `DICE (Official)`, `Reinhard (RenoDRT-Reinhard)`, `Neutwo (RenoDRT-Neutwo)`, `Exponential Rolloff (Official)`, `PsychoV35`
  - **Independent Brightness & Curve Controls:** `Peak Brightness`, `Game Brightness / Paper White`, `UI Brightness`, `White Clip` (official RenoDX default `100`), `Shoulder Start` (`DICE` / `Exponential Rolloff`), `HDR Vignette Strength`, `Screen Gradient (Dark Edges)`, `Color Grade Strength (LUT)`
  - **RenoDX Advanced (Official):** `LUT2 Pipeline Mode` (`Bypass LUT2 / Direct LUT1` vs `UpgradeToneMap`), `Scaling Method` (`Luminance`, `Per-Channel`, `Max-Channel`), `Hue Processor` (`OKLab`, `ICtCp`, `darktable UCS`), `Working Color Space` (`BT.709`, `BT.2020`, `AP1`), `Gamma Correction` (`None`, `2.2`, `2.4`), and `ApplyPerChannelCorrection` (`Blowout Restoration`, `Grade Hue Correction`, `Grade Chrominance Correction`)
  - **PsychoV35 Controls:** Exposure, Highlights, Shadows, Black Floor / Flare Fix, Contrast, and Purity remain prominent; increasing the fix smoothly lowers raised near-blacks toward 0 nits, while exact black remains 0. Algorithm-specific response, adaptation, and gamut options are grouped under the collapsed `PsychoV35 Advanced` section. The LUT-strength slider blends the signal entering the 3D grading LUTs with the fully graded output before PsychoV35; `100%` is the default. Signed AP1 values are retained through HDR color conversion; PQ necessarily encodes only nonnegative final BT.2020 channels.
  - **Other Mapper Grading Controls:** Exposure, Highlights, Shadows, Contrast, Saturation (OKLab), Highlight Saturation (OKLab), Blowout/Dechroma (OKLab), Hue Correction (OKLCh), Black Floor / Flare Fix (auto-saved to `larp-hdr.ini`)

---

## Requirements

- **Windows 10 / 11** with **Windows HDR enabled** (`Win + Alt + B`)
  - Running the official **Windows HDR Calibration** app from the Microsoft Store is strongly recommended so Windows reports accurate peak/minimum nits to `larp` and `hdr-larp`.
- **DirectX 12** backend on `larp` or any D3D12 `larp`-based fork
- **ReShade 6.8.0 (or newer) with Full Add-on Support** from [reshade.me](https://reshade.me/)

---

## Installation & ReShade 6.8.0 Setup Guide

### Step 1: Download & Install ReShade 6.8.0 (Full Add-on Support)
1. Go to [reshade.me](https://reshade.me/) and download **ReShade 6.8.0 with full add-on support** (`ReShade_Setup_6.8.0_Addon.exe`).
   > **Important:** You **must** choose the **"with full add-on support"** download — the standard ReShade build disables add-ons and will not load `larp-hdr.addon64`.
2. Run `ReShade_Setup_6.8.0_Addon.exe`.
3. Click **Browse** and select `larp.exe` inside your `larp` (or fork's) `bin\` folder (for example, `...\larp\bin\larp.exe`).
4. Select **DirectX 10/11/12** as the rendering API.
5. *(Optional)* On the effect packages screen, you can check **[Lilium's HDR Shaders](https://github.com/EndlesslyFlowering/ReShade_HDR_shaders)** (`EndlesslyFlowering/ReShade_HDR_shaders`) if you want an HDR10 nit waveform / gamut analyzer overlay. Otherwise, click **Skip** / **Next** to finish.
6. Confirm that `dxgi.dll` now exists in your `bin\` folder next to `larp.exe`.

### Step 2: Install `hdr-larp`
1. Download the latest release zip (or `larp-hdr.addon64` + `ReShade.ini`) from the [**Releases**](https://github.com/sov87/hdr-larp/releases) page.
2. Copy `larp-hdr.addon64` into your `bin\` folder — **next to `larp.exe` and `dxgi.dll`**.
3. Copy the included starter [`ReShade.ini`](ReShade.ini) into your `bin\` folder (or merge the following sections into your existing `ReShade.ini`):
   ```ini
   [ADDON]
   AddonPath=.
   DisabledAddons=generic_depth@ReShade,effect_runtime_sync@ReShade

   [STYLE]
   HdrOverlayBrightness=203.000000
   HdrOverlayOverwriteColorSpaceTo=0
   ```
   > **Why disable `generic_depth` and `effect_runtime_sync`?** Disabling those two built-in ReShade add-ons avoids unnecessary per-draw tracking overhead across `larp`'s large pipeline count.

### Step 3: Fork-Specific Notes
- **`larp-more-better` (LMB `0.9.1`, `0.8.1+`, `0.6.3+` zero-HLSL & `0.6.2`):** Supported natively out of the box — no `bin\shader-replace\` files needed. `larp-hdr.addon64` detects LMB's `0.9` bindless pipelines, native ULDC (`b0`/`b1 space3`), `space4` static-view / `space2` promoted-CBV pipelines, and compact `t252` shader ABIs automatically, supplies parameters via LMB's 2-DWORD Root CBV `b13/space50` slot, and hooks `6c948c6e` PQ output to eliminate the 600-nit launch peak clamp. Leave LMB's built-in `hdr_tonemap` set to **`off`** (recommended).
- **`vodka` (`0.8+` promoted `space1`/`space2`):** Supported natively out of the box across all 12 `PS_Composite*` variants, `6c948c6e` PQ output, and `886e627b` HDR UI, with automatic auxiliary swapchain filtering (`< 320x200`).
- **`tequila` (`0.8.1` to `1.1.0` and `2.0.0-rc1`, native version):** Supported across all 12 `PS_Composite*` variants, `6c948c6e` PQ output, and HDR UI: both the title's `886e627b` and tequila's own interface compositor (`0.8.0` to `2.0.0-rc1`), which it uses at 1440p, ultrawide and by default at 4K. **UI Brightness** overrides tequila's **HDR HUD brightness** for the HUD and menus; tequila's F9/F10 panels keep tequila's value. With a tequila version the add-on doesn't know yet, UI Brightness uses a fallback if the new version still looks compatible; the **RenoDX** tab then shows `[Fallback: Tequila]`, or says that it could not be used. Install the add-on and ReShade into `native\`, next to `native\tequila.exe`. In the launcher choose **HDR10**, not **RenoDX HDR**: the latter applies tequila's own tone mapping (since `1.0.0` in the game's color LUTs, before that on the finished picture) on top of the add-on's, and before `1.0.0` UI Brightness usually has no effect with it.
- **`Darner` (`v2026.12.25.01` to `v2026.12.28.01`, native version):** Uses the same shader layouts as tequila. Install the add-on and ReShade into `native\`, next to `native\darner.exe`, and turn on Darner's own HDR. **UI Brightness** overrides Darner's **HDR paper white** for the HUD and menus; Darner's own panels keep Darner's value. Darner versions the add-on doesn't know yet use the same fallback as tequila's (`[Fallback: Darner]`).
- **Suspect Native (`3.1.1`):** A modified Darner, so it uses the same hooks and shader layouts (HDR10 output layout found and tested by flipthemes). Enable HDR in Windows and in Suspect Native. Install the add-on and ReShade next to the generated `suspect-native.exe`, by default in `%LOCALAPPDATA%\Suspect\native\native\`. Set the gameplay peak and **UI Brightness** in the **RenoDX** tab.
- **CNF 2 (build `ee424ca0e9`):** Supported across all 12 `PS_Composite*` variants and the PQ output. **UI Brightness** is applied in CNF's own present pass; on **Auto**, the HUD uses the paper white from the game's HDR settings. Install the add-on and ReShade into `bin\`, next to `cnf.exe`, and turn on HDR in CNF. CNF's own sharpening keeps working with the add-on's tone mapping. The **RenoDX** tab shows `[CNF]` when the shaders are recognised.
- **`larp-dilih` & forks with native `LARP_HDR=1`:** You can keep `LARP_HDR=1` enabled — `larp-hdr.addon64` detects native HDR automatically, steps aside for the HDR mode toggle, preserves true `0.0000` OLED black, and still injects the pre-UI tone mapper, PQ shoulder bypass, and ReShade HDR10 overlay fix. On `larp-dilih 1.2.4+`, leave dilih's built-in `hdr_tonemap` set to **`off`** so it does not conflict with the add-on's `b13/space50` constant buffer slot.
- **Forks without native HDR (or with stuttering native HDR):** Leave the fork's native HDR option **off** and let `larp-hdr.addon64` unlock native HDR10/scRGB presentation directly.

### Step 4: First Launch & In-Game Calibration
1. Make sure **Windows HDR is ON** (`Win + Alt + B`) before launching `larp.exe`.
2. Launch `larp.exe` and enable **HDR** in the title's Display settings.
3. Press **`Home`** to open the ReShade overlay and switch to the **`RenoDX`** tab (also accessible under the **Add-ons** tab).
4. Verify the status lines at the top of the `RenoDX` panel show green:
   - `Output: HDR10 (ST.2084 PQ / BT.2020)` (or `scRGB (Linear FP16)`)
   - `Pre-UI Composite Hook (all 12 variants): ACTIVE`
   - `PQ Output Hook (6c948c6e): ACTIVE [True-Black CB1 Sync]`
   - `HDR UI Hook (886e627b): ACTIVE` (native 4K 1-plane) or `HDR UI Hook (2-Plane Compositor): ACTIVE` (1440p / ultrawide / custom res 2-plane)
5. Pick a preset or tune to your display:
   - **Recommended starting point:** `Reference (RenoDRT)` (or `Neutwo` / `Exp Rolloff`), **Peak Brightness** on `Auto` (or your display's measured peak nits), **Game Brightness / Paper White** at `203 nits` (`150–300 nits` to taste), **UI Brightness** on `Auto` (or `120–200 nits`), **HDR Vignette Strength** at `0%`.
   - **OLED users:** If dark scenes appear slightly lifted, adjust **Black Floor / Flare Fix** (`0.05–0.20`) for smooth true-black rolloff without hard shadow clipping.
   - All changes apply live and save automatically to `larp-hdr.ini`.

---

## Troubleshooting

- **First launch after installing/updating takes longer to compile shaders:** `larp` compiles thousands of D3D12 pipelines when the GPU driver shader cache is cold. On NVIDIA GPUs, open **NVIDIA Control Panel -> Manage 3D Settings -> Shader Cache Size** and set it to **Unlimited** (or **100 GB**) so cached pipelines are not evicted between runs.
- **ReShade menu does not open or `Larp HDR` tab is missing:** Double-check that you installed **ReShade 6.8.0 with Full Add-on Support** (not the standard build), that `larp-hdr.addon64` is in the same `bin\` folder as `dxgi.dll`, and that `AddonPath=.` is set in `ReShade.ini`.
- **ReShade menu is pure black or washed out in HDR:** Verify `larp-hdr.addon64` is listed as loaded in `ReShade.log` and `HdrOverlayBrightness=203.000000` is set in `ReShade.ini`.
- **Want to compare against stock HDR:** Click the **`Off (Vanilla)`** preset in the `Larp HDR` tab (instant live toggle, no restart required).

---

## Building from Source (`src/`)

### Requirements
- **Visual Studio 2022** (MSVC x64 C++20)
- *(Only if modifying the HLSL shaders)* **Windows 10/11 SDK** (`dxc.exe`) + **Python 3**

### Compile `larp-hdr.addon64`
```bat
cd src
build.cmd
```
This outputs `src\larp-hdr.addon64` with `/DEBUG:NONE` and zero external runtime dependencies beyond Windows `dxgi.dll` / `user32.dll`.

### Recompile Embedded Shader Bytecode (`src/renodx_ps_dxil.h`)
If you edit the HLSL tone-mapping code in `src\build_renodx_shader.py`:
```bat
cd src
python build_renodx_shader.py
build.cmd
```
`build_renodx_shader.py` automatically locates `dxc.exe` from `PATH` or installed Windows Kits (or set `DXC=path\to\dxc.exe`).

---

## Credits & Acknowledgments

- **[ReShade](https://github.com/crosire/reshade)** by Patrick Mours (`crosire`) — ReShade 6.8.0 Add-on API (BSD 3-Clause)
- **[Dear ImGui](https://github.com/ocornut/imgui)** by Omar Cornut (`ocornut`) — Overlay UI headers (MIT)
- **[RenoDX](https://github.com/clshortfuse/renodx)** by Carlos Lopez (`clshortfuse`) & contributors — official MIT-licensed HLSL shader library (`src/hdr_shaders/RENODX_LICENSE.txt`: RenoDRT, ACES RRT+ODT, DICE, Neutwo, Exponential Rolloff, UpgradeToneMap, ApplyPerChannelCorrection, UserColorGrading, and PsychoV35) (MIT)
- **`larp`, [`larp-more-better`](https://git.gtahub.st/larp-more-better/larp-more-better), & [DropItLikeItsHot (`larp-dilih`)](https://github.com/RicerBoy/DropItLikeItsHot)** contributors — `larp` runtime, native HDR groundwork, ULDC shader ABI, and `7c649c422f6208e4.pixel.hlsl` replacement shader base (GPL-3.0-or-later)
- **[Lilium's HDR Shaders](https://github.com/EndlesslyFlowering/ReShade_HDR_shaders)** by Lilium (`EndlesslyFlowering`) — recommended optional HDR analysis tool (linked only; not bundled)

---

## License

Licensed under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)** — see [`LICENSE`](LICENSE).  
Full third-party license texts and attributions are provided in [`THIRD_PARTY_NOTICES.txt`](THIRD_PARTY_NOTICES.txt).
