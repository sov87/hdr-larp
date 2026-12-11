# Compare HDR10 and scRGB patch captures

Run these commands from the project root with Python 3 and the [render prerequisites](README.md). Each render shows the patch preview and writes its readback. Close the first preview to run the second.

```powershell
powershell.exe -NoProfile -File .\src\validation\render-psychov35.ps1 -Capture hdr10-patches.csv
powershell.exe -NoProfile -File .\src\validation\render-psychov35.ps1 -Mode scrgb -Capture scrgb-patches.csv
python .\src\validation\check-psychov35-parity.py hdr10-patches.csv scrgb-patches.csv --peak-nits 700
```

For the capped-anchor case, use a 700-nit Display peak, 200-nit Scene paper white and the corresponding effective Background Anchor of `3.465` in both formats. The overlay regression covers how this effective value is selected and how the requested value persists. The render comparison uses paired patch inputs and checks that the two captures have identical finite linear AP1 values before encoding.

The comparison decodes HDR10 PQ to linear BT.2020 nits and transforms scRGB from linear BT.709 to the same coordinates at 80 nits per scRGB unit. Each channel’s precision intervals must overlap. HDR10 uses the Direct3D float-to-UNORM allowance of 0.6 code values (`D3D12_FLOAT32_TO_INTEGER_TOLERANCE_IN_ULP` in the Windows SDK). For scRGB, conversion to a binary16 render target rounds toward zero, so each interval extends to the next representable value away from zero before conversion to BT.2020. The comparison accounts for PQ clipping negative BT.2020 channels at zero. The decoded scRGB luminance calculation retains signed values. [Direct3D data conversion rules](https://microsoft.github.io/DirectX-Specs/d3d/archive/D3D11_3_FunctionalSpec.htm)

## Render-target results

Both paired captures covered 1,150 patches, including black, near-black, gray, diffuse white, saturated colors and the highlight ramp. All paired colors agreed within output precision and both formats decoded exact black to zero.

| Calibration at 700-nit Display peak | HDR10 peak | scRGB peak | Largest decoded luminance difference |
| --- | ---: | ---: | ---: |
| 203-nit Scene paper white, 0.18 effective anchor | 697.41 nits | 697.01 nits | 3.040 nits |
| 200-nit Scene paper white, 3.465 capped effective anchor | 697.41 nits | 699.51 nits | 2.284 nits |

The capped capture had finite output and ordered neutral samples. At that extreme setting both formats collapsed the preset checker’s `0.0001`–`0.0002` range to black. The four recovered HDR10 codes in that range apply to the stock Background Anchor. These results measure the shader and render targets with synthetic host constants. Live scRGB swapchain capture, HUD white independence and physical display output remain unverified.
