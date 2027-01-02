# AGENTS.md: supporting a new `larp` build or fork

This guide is for agents fixing `larp-hdr.addon64` after a fork (LMB, tequila, vodka, dilih, ...) changes its shaders.
The usual symptom is an overlay stuck on **waiting to match** for the Pre-UI Composite hook.

## How the add-on works

The forks translate the same console shaders to DXIL. The add-on hooks pipeline creation through ReShade, recognises three
kinds of pixel shader, and swaps in its own versions:

| Kind | Title programs | Job |
|---|---|---|
| Composite (12 variants) | see [Reference](#reference) | pre-UI tone mapping |
| PQ output | `6c948c6e56430fb7`, `76cf21306691cd0c` | final HDR10 encode |
| HDR UI | `886e627be0526323`, `6cf64d35bc433830` | UI brightness (LMB 0.9, native tequila, Darner and CNF 2 use their own 2-plane compositors, hooked separately) |

The *maths* in these programs is the same across forks. What changes is the **binding ABI**: which registers, spaces, root
parameters or heap IDs supply the same textures and constants. So a fix is normally: identify the new ABI, retarget the existing
HLSL to it, and detect it. Don't rewrite the tone mapper.

Replacements read their settings from `b13, space50`. The add-on appends that parameter to the root signature, or reuses the
host's if it already has one.

| File | Role |
|---|---|
| `src/larp_hdr_addon.cpp` | hooks, DXIL analyzer, ABI selection, constant binding, overlay |
| `src/build_renodx_shader.py` | base HLSL, one `transform_*` per ABI, compiler, header writer |
| `src/renodx_ps_dxil.h` | **generated**: signature hashes, layout fingerprints, compiled shaders |
| `src/hdr_shaders/*.hlsl` | generated HLSL, committed (the `.dxil`/`.cso` files are git-ignored) |

## Known ABIs (`enum ShaderAbi`)

| ABI | Host | Constants and tables | Views |
|---|---|---|---|
| Classic 0 | larp, dilih | user data `b0`; tables via `t252`/`t253 space1` | heap, by table word |
| LmbUldc 1 | LMB 0.6.3+ | flat tables `b0`/`b1 space3`; promoted CBVs in `space2` (0.8+) | heap, or static `space4` (0.8+) |
| LmbT252 2 | LMB 0.6.x | compact user data, `t252` only | heap |
| VodkaPromoted 3 | vodka 0.8+; tequila PQ/UI | `b128..b130`, raw `t128..t130`, `space1` | `t0..tN space2` |
| TequilaPromoted 4 | tequila 0.8.1 composites | as Vodka | as Vodka plus the B+160 vignette LUT at `t6`, so later registers are +1 |
| LmbPc 5 | LMB 0.9+ | root CBVs `b0`, `b1`, `b3` | heap IDs in `b4`/`b5`; NMB uses static `t0..t20 space4` |
| Cnf 6 | CNF 2 | root CBVs in `space100`: composite `b10`, `b8`, `b9`, `b15`, `b16`; PQ and UI `b8`, `b9` | heap IDs in `b2` (row = table offset / 32, `.x`), composite `A+672` in `b1`; samplers at heap slots 130/135/142 |

Tables are named by byte offset: `A+672`, `B+1344`. These offsets are the stable identity of each input across forks, so describe
every new layout in terms of them.

CNF 2's root signature already takes 64 DWORDs, so nothing can be appended. Its replacements read their settings from `b13, space100`,
a root CBV that none of the replaced programs use (only a ped decal does). The add-on binds it at each draw, issues the draw itself and then
restores the host's value (`borrows_cbv`). Check that `b13` is still unused when CNF changes. CNF also sharpens the scene colour inside the
composites (`b10` row 85); `CNF_SHARPEN` in the generator reproduces it.

### Host interface compositors

Where the host keeps the interface in a plane of its own, the title's UI program is created but never bound: the overlay stays on
**HDR UI Hook: Loaded** and UI Brightness does nothing. The host's compositor is then steered through its root constants, not replaced:

- larp/LMB `planes.rs`: SM5, up to 8 constants, found by its PQ constants (`matches_larp_planes_ps`).
- CNF 2's present pass (`kShaderCnfPlanes`): SM6, 22 constants at `b0` and one table of `t0..t3`. Found by that root signature and the `ISG1`/`OSG1`
  hashes, in two forms (the one for frame generation has a second render target). Word 16 is the number of planes, 17 and 18 say that the picture and the
  interface are SDR, 19 is the white in nits for both. UI Brightness replaces word 19 only when the interface alone is SDR. The pipeline is bound through the
  command list's `Reset`, not `SetPipelineState`. In game, CNF never creates the title's UI program here, so the overlay has no HDR UI line without this hook.
- native tequila and Darner `screen.hlsl` (`texel`): SM6.6, 21 (tequila up to 0.8.2-rc4), 23 (tequila 0.8.2-rc5 to 2.0.0-rc1) or 19 (Darner) constants at `b0`, found by exact hash (`kKnownTequilaScreens`). `what` (word 2) says
  whether the interface's white is `white` (word 3) or `shines` (word 16, tequila only). From tequila 1.0.0 on, its RenoDX HDR (bit 64) uses `shines` for the interface too; before that it left the word at 0. Since 1.2.0-rc1 a negative `shines` selects linear blending, so UI Brightness must keep its sign, and the pixel shader takes an `EDGES` input, which gives it a second `ISG1` hash (`kTequilaScreenEdgesIsg1Hash`). If the signature changes again, neither the hash list nor the fallback matches and nothing is logged. A new version logs a warning with its size and hash; check the
  constant order in `screen.rs` before adding it.
  A program with fewer than 19 constants is ignored (CNF 2's downscaler has the same signature and 16).
  An unknown hash with 19 or more constants uses a fallback: `recognize_tequila_words` checks each draw's constants and UI Brightness is applied only if
  they pass. Tequila (21 or more) is known by word 15, always 203; Darner by word 15 at 0 and a tint (words 16 to 18) that keeps grey's BT.2020 luminance.
  Both need plausible sizes and nits and no unknown flags. The overlay shows `[Fallback: Tequila]` or `[Fallback: Darner]` and a note, or that it was
  rejected. A new flag in `what` needs `kTqKnownBits` or `kDarnerKnownBits` extended. Still add the new hash once the version is checked.

## Process

### 1. Read the logs before the code

In the game folder, read `ReShade.log` (also `ReShade.log2`, etc.) and the host's own log (for LMB, `larp-startup.log`).

- `matched via DXIL analyzer` with no `Injected`: the ABI or root signature step rejected it.
- Neither line for the composite: detection failed. Continue below.
- `Injected` followed by the host reporting pipeline error `0x80004005`: a replacement built for the wrong ABI went into the
  pipeline. The host may silently fall back to an older path, so the game can look half-working.

Check that the installed add-on is the build you think it is (hash it). Check the game's version from its files or logs, not the
folder name.

### 2. Get the real shaders and layouts

Work from the shaders the game actually creates, not only from the fork's source.

- **Shaders:** scan the fork's shader store for `DXBC` containers, using the size at +24 and part count at +28. Compare FNV-1a64
  hashes of the `ISG1`/`OSG1` parts, including each 8-byte part header, with the constants at the top of `renodx_ps_dxil.h`.
  - LMB: `cache\baked\shaders\shaders.data` and the older `cache\shaders\shaders.data`. Scan both, as they can hold different forms.
  - tequila: `native\render.pack`.
- **Disassembly:** `dxc -dumpbin file.dxil`.
- **Binding metadata:** both stores keep records mapping each table offset to its register or ID (tequila `VSH5`, LMB `VPC9`).
  Parse these: they give the exact layout, and are far more reliable than guessing from similar-looking samples. The record formats are
  in each fork's source and change with version.
- **Root signatures:** LMB saves serialized blobs in `cache\baked\pipelines\root-signatures.bin`.
- **Source:** clone the tag that matches the installed version. Look for the ABI version constant, the pixel emitter and any built-in HDR or tone-map
  join.

Collect **every form** of each program, not just the first hit:

- All 12 composite variants. One variant may use a different layout from the rest (LMB 0.9's `6318f669`).
- With and without the host's own tone mapper joined in, because users have either setting.
- Quad-mask forms, which contain `discard`. **Never replace these**; our shaders don't implement the mask.
- Legacy fallback forms the host may still create.

### 3. Write the layout down and check it

For each program, tabulate: table offset, register/space or ID location, view type; constant banks; raw buffers; samplers; user
data. Confirm the layout is the same across all cached builds of a program. Then follow the handles in the disassembly and
confirm they agree with the metadata. Check in particular:

- **Samplers.** Classic, Vodka and Tequila use `s0/s1/s2` for point/bilinear/trilinear. LMB's global bank uses `s2/s3/s0`.
- **Raw buffers.** `B+96`, `A+128`, `A+192` (read at +1520) and PQ `A+0` need a byte offset. Each ABI supplies it differently (`t253`, packed shift
  bits, a user-data word, a `b5` dword). In the promoted PQ program the shifts and an always-zero row offset share `b0` words 9 and 10, in either
  order (vodka, tequila: shifts first; Darner, Suspect Native: zero first). The replacement accepts both.
- **Clamps and masks** the host applies to IDs and offsets. Copy them.
- **Order of heap IDs.** Views used only by the vertex shader can take a slot (LMB 0.9: `B+896`).

### 4. Add the shader target

In `build_renodx_shader.py`, add or parameterise a transform and add it to the variants loop, symbol list and header writer.
`transform_composite_vodka` is the best base: it reduces every input to a named symbol (`vk_b1024`, `vk_raw_a192`, `vk_cb4`),
so a new ABI only has to redefine those. `transform_composite_lmb_pc` shows this.

Assert that every text anchor exists before replacing it. A silent no-op `str.replace` gives a shader that compiles and reads the
wrong data. Check for leftovers with comments stripped, since old comments mention `space1` etc.

**Compiler and header pitfalls:**

- Use dxc from **Windows SDK 10.0.26100**; set `DXC` to its full path. The generator otherwise prefers `dxc` on `PATH` (often the
  Vulkan SDK's), which changes every existing blob.
- The full generator also needs original game shaders that aren't in the repo (`--orig-dxil`, `--orig-6c94`, `--orig-886e`). Without
  them, load the script up to `compiled = {}` with `exec`, call the transforms and `compile_hlsl` yourself, and insert the new arrays
  into the committed header.
- Either way, assert that removing your additions gives back the committed header exactly. Existing blobs must not change.

### 5. Add detection

In `larp_hdr_addon.cpp`:

1. `DxilAnalysis` / `analyze_ps_dxil`: set a flag from the `PSV0` bindings, then identify the variant in the final `if/else`.
2. `ShaderAbi`: add a value.
3. `on_create_pipeline_layout`: recognise the root signature if `b13/space50` must be added. It must stay within 64 DWORDs. If
   the host already has that slot, leave the layout alone; `on_init_pipeline_layout` records its index.
4. `on_create_pipeline`: choose the ABI, and reject forms that must not be replaced.
5. `select_composite_dxil`, the PQ and UI branches, and the overlay `abi_tag`.

Rules:

- **Never let an unknown layout fall through to Classic.** That caused LMB 0.9's refused PQ pipelines.
- Prefer an exact layout check over heuristics such as counting samples. LMB 0.9 hashes the sorted set of (bank, index, view kind);
  `lmb_pc_fingerprint()` in Python and the C++ must stay identical.
- If the fork is recognised but the layout isn't, skip it and log a warning with the fingerprint.

Analyzer pitfalls:

- The bitcode reader is minimal. dxc-encoded modules store small constants and aggregates in forms that are decoded only when
  `promoted_abi` is set. If constants seem to be missing, start there.
- Value numbering counts every call as producing a value, so tracking is off by one after a void call such as `discard`. Such programs
  still set `has_discard`, but their fingerprint is meaningless.

### 6. Build

Run `src\build.cmd` by its full path from PowerShell. It finds VS 2022 and writes `src\larp-hdr.addon64`, overwriting any local
build there.

### 7. Verify offline

Compiling proves very little. Before asking anyone to start the game:

1. **Static check:** parse the generated HLSL and compare every (table offset, location, view type), raw offset and constant bank
   with the host's metadata, for every variant. This is what catches a swapped texture; pipeline creation won't.
2. **Pipeline probe:** a small D3D12 program, run with ReShade's `dxgi.dll`, a `ReShade.ini` and the add-on beside it. It creates
   the host's root signature and a full-screen pipeline for each extracted shader.
   - The vertex shader's outputs must match the pixel shader's inputs. Composites take `TEXCOORD0` (float4) and `TEXCOORD1` (float);
     PQ and UI take a `COLOR0` and a `TEXCOORD0` (float2).
   - Run the **old** add-on too. It should reproduce the reported failure; if it doesn't, the probe isn't testing the right thing.
   - Read `ReShade.log` as well as the results. `S_OK` can mean the shader was simply not replaced.
3. **Stale pipeline cache:** hosts pass a `CachedPSO` blob made from their own shader. Save one without ReShade, pass it with the
   add-on loaded, and compare `GetCachedBlob` output to confirm the replacement is used.
4. **Regression:** rerun the previously supported forks' shaders with the new build.

The probe can also draw: render each extracted shader and its replacement with the same random textures and constants, and compare the
pixels with the `Off (Vanilla)` settings. They should match to float precision. The one known exception on every fork is the title's procedural
film grain after tone mapping (noise and MLUT variants, on when `B+1344` byte 144 is not 0), which the shared HLSL doesn't implement.

Random inputs say nothing about the real picture, so say plainly that image quality is untested until someone checks in game.

### 8. Finish

- Update the fork's entry (and the intro line) in `README.md`, including which host HDR or tone-map setting to use.
- Ask before writing to a game folder. Check the game is closed, back up the old add-on under a new name that doesn't end in
  `.addon64`, copy, and compare the files.
- In game, the overlay should show the hook matched with the right ABI tag. Check highlights, dark scenes and UI brightness.
- Commit or push only when asked. Don't commit extracted game shaders.

## Reference

Variant flags: DM = 1, NMB = 2, MLUT = 4, NOISE = 8. MLUT variants also set NOISE.

| Program | Flags | Variant | | Program | Flags | Variant |
|---|---|---|---|---|---|---|
| `7c649c422f6208e4` | 0 | plain | | `5970ee6dbc47ec61` | 10 | noise, NMB |
| `bfd618d6a92d6fbd` | 1 | DM | | `edc1d860ca8cdb6f` | 11 | noise, NMB, DM |
| `6318f669e4f17d65` | 2 | NMB | | `be9c4e3519c1360a` | 12 | MLUT |
| `04162eaed327d750` | 3 | NMB, DM | | `7e423c68e6346a24` | 13 | MLUT, DM |
| `21da915f3071c7a5` | 8 | noise | | `31d25b75128c30a0` | 14 | MLUT, NMB |
| `0d516ef9c316e80e` | 9 | noise, DM | | `7a5b7c591df68abf` | 15 | MLUT, NMB, DM |

Composite inputs:

- **Constants:** `B+1344` (main), `B+1280`, `B+1312`
- **Raw buffers:** `B+96`, `A+128`, `A+192`
- **Views:** `A+672` (Texture2DArray), plus the table B list with types and per-variant conditions in `b_entries` of
  `transform_composite_vodka`
- **Variant markers:** `B+960` means DM, `B+320` NMB, `B+1088` MLUT, `B+608` noise or MLUT

PQ inputs: `A+0` raw, `A+32` blue noise (Texture2DArray), `A+64` source (Texture2D), `A+96` and `A+128` constants.
