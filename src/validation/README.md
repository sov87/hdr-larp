# PsychoV35 rendered patch validation

Run from the project root with Windows, the x64 Visual C++ build tools, and a Windows SDK that includes DXC.

```powershell
powershell.exe -NoProfile -File .\src\validation\render-psychov35.ps1 -Capture hdr10-patches.csv
powershell.exe -NoProfile -File .\src\validation\check-psychov35-hdr10.ps1 -Capture hdr10-patches.csv
```

The first command opens a window that stays up until closed. With Windows HDR active, it presents the measured patches directly in the selected HDR10 or scRGB swap chain. The upper strip shows unboosted near-black patches. The lower strip shows black, gray, diffuse white, saturated colors, and the highlight ramp. If Windows HDR or the selected swap chain format is unavailable, the window labels its SDR fallback and boosts near-black for visibility. The CSV retains the original sample values in either case, and `<capture>.preview.txt` records which presentation mode was used. Use `-NoPreview` for unattended runs.

The runner uses Direct3D 12 WARP to render the production PsychoV35 wrapper from synthetic extended linear BT.709 patches. It loads the preset and computes the shader constants through the same code as the add-on. It passes the rendered FP16 AP1 texture through the production output pixel shader, then reads back the R10G10B10A2 HDR10 target. The CSV contains the input, linear AP1 and encoded RGB for each patch. The `-Mode scrgb` option captures the production scRGB encoding in an FP16 target. See [scRGB parity](scrgb-parity.md) for capture comparison.

The mapper is fed directly at the game’s grade output. Synthetic host constants apply unit gain, D65 adaptation and disable dither. This check covers the mapper, encoder and target precision. Live captures are needed to verify the game’s grade, HUD white independence and the display’s measured output.

## HDR10 baseline

The default is the PsychoV35 preset with a 700-nit Display peak, 203-nit Scene paper white and 0.18 effective Background Anchor. The checker verifies the complete patch sequence, exact black, finite mapped values, valid 10-bit PQ codes, ordered neutral ramps, multiple nonblack PQ codes in the reproduced failure range, and a highlight within 2% of the Display peak. At this calibration it also checks the gray, diffuse white, and saturated color reference values within one PQ code per channel. Ramp checks allow PQ code ties, and the peak ceiling allows the D3D12 float-to-UNORM tolerance of 0.6 code.

The original curve produced NaNs in the mapped target across positive near-black inputs and the encoder wrote PQ 0. With the toe, inputs from 0.0001 to 0.0002 span PQ codes 4 through 7. Across 1,150 rendered patches, the before and after values differed only below 0.0008471 in the near-black ramp. Gray, diffuse white, saturated colors and the highlight ramp matched exactly.

| Test patch | HDR10 PQ 10-bit RGB |
| --- | --- |
| Black | 0, 0, 0 |
| Neutral gray | 420, 420, 420 |
| Diffuse white | 613, 613, 613 |
| Red | 560, 310, 4 |
| Green | 497, 607, 338 |
| Blue | 310, 0, 598 |
| Yellow | 609, 614, 356 |
| Magenta | 572, 318, 604 |
| Cyan | 518, 606, 612 |
| Brightest neutral highlight | 729, 729, 729 (697.41 nits decoded) |

Pass the same `-PeakNits`, `-ScenePaperWhite`, and `-BackgroundAnchor` values to the renderer and checker for other calibrations. For example, at a 700-nit Display peak and 200-nit Scene paper white, use `-ScenePaperWhite 200 -BackgroundAnchor 4` to render a saved setting of 4.0 with the effective anchor capped to 3.465. Other anchors can put this near-black range below PQ resolution, so the checker requires distinguishable codes in that range at the stock anchor.
