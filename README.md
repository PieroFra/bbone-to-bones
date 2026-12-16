# BBone to Bones

[![Blender](https://img.shields.io/badge/Blender-4.2%20LTS%20%7C%205.x-orange)](https://www.blender.org)
[![License](https://img.shields.io/badge/License-GPL--3.0--or--later-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.1.0-blue)](CHANGELOG.md)
[![Tests](https://img.shields.io/badge/Tests-18%20suites%20%2F%20153%20checks-brightgreen)](tools/scripts/run_gates.ps1)
[![Godot](https://img.shields.io/badge/Godot-4.7.2%20%7C%204.3-478cbf)](tests/run.py)
[![Unity](https://img.shields.io/badge/Unity-6000.6.6f1-black)](tests/run.py)
[![Unreal](https://img.shields.io/badge/Unreal-FBX%20%26%20glTF-0e1128)](tests/run.py)
[![Downloads](https://img.shields.io/github/downloads/PieroFra/bbone-to-bones/total?label=downloads)](https://github.com/PieroFra/bbone-to-bones/releases)

Converts Blender Bendy Bones (B-Bones) into standard deform bone chains, with automatic weight transfer, animation baking, and export presets for **Unity**, **Unreal Engine**, and **Godot**.

## Quick Install

- **Recommended Blender Version:** **Blender 5.2 LTS** (tested locally & CI) · **Minimum:** **Blender 4.2 LTS**.

1. **Blender Extensions (Recommended):** open `Edit > Preferences > Get Extensions`, search **BBone to Bones** ([extensions.blender.org/add-ons/bbone-to-bones](https://extensions.blender.org/add-ons/bbone-to-bones/)), and click **Install**.
2. **GitHub Release ZIP (Alternative):** download [bbone_to_bones-1.0.1.zip](https://github.com/PieroFra/bbone-to-bones/releases/download/v1.0.1/bbone_to_bones-1.0.1.zip) from the [v1.0.1 Release](https://github.com/PieroFra/bbone-to-bones/releases/tag/v1.0.1), then install via `Edit > Preferences > Add-ons > Install from Disk...` (or `Get Extensions > Install from Disk...`).
3. Enable **BBone to Bones** and open **3D Viewport > Sidebar (`N`) > BBone to Bones**.

## Short Demo

https://github.com/user-attachments/assets/3f188918-f509-4a3e-bc65-c17692b87a5e

[Download the v1.0.1 Release](https://github.com/PieroFra/bbone-to-bones/releases/tag/v1.0.1)

## Concrete Example of the Result

Verified on `tests/fixture.blend` (`RigTest`, `13` bones / `12` Bendy Bones) in Blender `5.2.0 LTS`:

- **Before:** `12` Bendy Bones (`bbone_segments = 8`, non-exportable curve deformation).
- **After (`Convert All`):** `96` parented `<name>_seg_00..07` deform bones (`13 -> 109` total bones), skin weights blended across curved joints within `< 0.001 m` (`9.90e-07 m` max delta), deform influences capped (`<= 4`), and `btob.export_rig` exports an engine-ready `GODOT` `.glb` (`206,336` bytes).
- **Reversible (`Revert to BBones`):** removes generated segment bones and restores the exact `13` original Bendy Bones and weights (`109 -> 13`).

## Release & Publication Status

| Channel | Status |
|---|---|
| **Blender Extensions** | `v1.0.1` — **Approved & Live** on [extensions.blender.org/add-ons/bbone-to-bones](https://extensions.blender.org/add-ons/bbone-to-bones/) (Min Blender `4.2.0`) |
| **GitHub Release** | [`v1.0.1`](https://github.com/PieroFra/bbone-to-bones/releases/tag/v1.0.1) (`bbone_to_bones-1.0.1.zip` + SHA256) |
| **Local Validated** | `v1.1.0` — `18` suites / `153` checks on Blender `5.2.0 LTS` (`ALL_GATES_OK`, UI probe IT/EN `flagged=0`, clean install & `bbone_to_bones-1.1.0.zip` validated) |

## Key Features

1. **Non-destructive `Revert to BBones`** (`btob.revert_to_bbones`): deletes generated segment bones and transfers skin weights back onto the original bendy bones at any time (verified in [`tests/run.py`](tests/run.py)).
2. **Curved joint boundary blending**: blends the last segment endpoint onto the connected child bone's first segment ([`core/weights.py`](core/weights.py)), keeping posed and baked vertex positions within `< 0.001 m` of the source B-Bone deformation (`9.90e-07 m` max delta in [`tests/run.py`](tests/run.py)).
3. **One-click deform-only influence cap** (`btob.limit_influences`): caps per-vertex weights on deform bones only and preserves non-deform vertex groups (`ClothPin`, masks, physics pins) in one click, without having to switch Blender's native `Limit Total` subset to `Pose Bone Deform` manually ([`tests/run.py`](tests/run.py)).
4. **Multi-Action / NLA Bake & Linear Skin (LBS)**:
   - **All Actions** (`bake_all_actions`): bakes and exports every armature Action and NLA strip, with full support for Blender 4.2 Actions and Blender 5.x Slotted Actions ([`core/bake.py`](core/bake.py)).
   - **Linear Skin (LBS)** (`disable_preserve_volume`): turns off Dual Quaternion `Preserve Volume` on Armature modifiers at export so Blender matches the Linear Blend Skinning used by game engines ([`core/export.py`](core/export.py)).
5. **5 Engine Export Presets + Export Cleanup (v1.1.0)**:
   - Presets: `UNITY` (FBX), `UNITY_GLTF` (`.glb`), `UNREAL` (FBX), `UNREAL_GLTF` (`.glb`), and `GODOT` (`.glb`), exporting deform bones only (`add_leaf_bones=False` by default, `use_connect=False` segment chains).
   - Optional **Export Clean Names** (`export_clean_names`) and **Flatten Deform** (`flatten_deform_hierarchy`) on `Export Copy` strip `DEF-`/`DEF_` prefixes, sanitize engine-unsafe characters (`<= 63` UTF-8 bytes), and bypass intermediate non-deform parents without altering the original rig.
6. **Curvature-Adaptive Segment Budget (v1.1.0)**:
   - Choose `Native / Max` (respecting per-bone `btob_max_segments`), `Adaptive Error` (`Max Curve Err (mm)`), or `Target Total Bones` to reduce segment bone count on straight chains while keeping curved joint accuracy within `< 0.001 m`.

## What v1.0 Promises

The 1.0.0 release closes the v1.0 roadmap cycle: no new features, but written,
test-enforced guarantees.

- **Stable API and identifiers**: no property of `BBoneToBonesSettings`, no
  `btob.*` operator `bl_idname`, no PropertyGroup name (`bbone_to_bones_settings`),
  no constraint name (`BTOB_FollowBBone`), no `_seg_XX` naming scheme will be
  renamed or removed. `.blend` files saved with 0.1.0-0.3.0 open and keep working.
- **One-click revert, even after an All Actions bake**: a converted rig returns
  to the original B-Bones with weights, children, and `use_deform` restored,
  dead keyframe curves included.
- **Non-destructive Export Copy**: `btob.export_copy` never modifies a curve, a
  weight, or a bone of the original armature — with All Actions and Selected
  Bones Only too; if it fails, the original is still intact.
- **Real chain length everywhere**: bake, follow, and pose read the segments
  that actually exist, even after a `Max Segments` change (the real chain, not
  the assumed one).
- **`btob.check_rig` is read-only**: it names what is wrong in a converted rig
  in one line and never modifies it, with an explicit path for LOD changes.
- **Honest numbers**: the test counts quoted in this README come from the gate
  log (`18 suites, 153 checks` on Blender 5.2), not from estimates.

## Usage (3D Viewport > Sidebar > BBone to Bones)

1. **Convert Segments** (`btob.convert_segments`) - replaces each bendy bone with a chain of `<name>_seg_00..XX` deform bones (or only the current selection when **Selected Bones Only** is enabled).
2. **Transfer Weights** (`btob.transfer_weights`) - splits and normalizes skin weights from the bendy bones onto the segment chains with curved joint boundary blending.
3. **Add Follow / Bake Animation** (`btob.add_constraints`, `btob.bake_animation`) - binds segment bones to the B-Bone curve and bakes keyframes across the active Action or **All Actions**.
4. **Export Rig** (`btob.export_rig`) - caps influences, applies **Linear Skin (LBS)**, and exports `.fbx` or `.glb` using the chosen engine preset.

 Or click **Convert All** (`btob.convert_all`) to run steps 1-3 in a single operation, and **Revert to BBones** (`btob.revert_to_bbones`) whenever you want to return to the original B-Bone rig.

## Tested Versions & Engine Verification

- **Blender**: `4.2.23 LTS` and `5.2.3 LTS` on Ubuntu and Windows ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)), plus `5.2.0 LTS` locally.
- **Godot Engine**: `4.7.2-stable` (latest stable) and `4.3-stable` (headless `.glb` import, skeleton, skin, and animation verification).
- **Unity**: `6000.6.6f1` (`-batchmode` `.fbx` prefab, `SkinnedMeshRenderer`, 96 segment bones, and `AnimationClip` verification).
- **Unreal Engine**: `UNREAL` (`.fbx`) and `UNREAL_GLTF` (`.glb`) presets verified via round-trip reimport in [`tests/run.py`](tests/run.py) and FBX/glTF inspection.

## Tests

Run the deterministic headless test suite (builds its own multi-chain B-Bone fixture in memory):

```sh
blender -b -noaudio --python tests/run.py
```

The full gate runs every suite in `tests/` (`18` suites, `153` checks, measured from
`tools\scripts\run_gates.ps1` on Blender 5.2: `GATE2 totals suites=18 passed=153 failed=0`), the UI probe
(`UI_SUMMARY ... flagged=0` for both languages) and packaging + clean-install
validation, closing with `ALL_GATES_OK`:

```powershell
.\tools\scripts\run_gates.ps1
```

## Packaging

Building the release archives is a local step: the add-on folder is staged and
zipped, the checksum and the file manifest are written next to it, and the
result is validated with a clean install in an isolated Blender profile.

Builds `dist/bbone_to_bones-<version>.zip` alongside its `.sha256` checksum and file manifest, and validates clean installation in an isolated Blender profile. The package ships exactly 18 `.py` modules (root, `core/`, `ui/`) plus 3 doc/meta files; nothing else.

## Part of the Rigging Suite

BBone to Bones is fully **standalone** with **zero dependencies**: it keeps its own `BBone to Bones` Sidebar tab. When installed alongside **CTRL_DEF** or **A.C.T.D.** the panel adds quick handoff buttons (`Generate CTRL`, `Bind CTRL to DEF`, `Apply ACTD`), so all three rigging tools share one workflow with no extra setup.

If a rigging or export step slows you down, open an issue with the workflow you want automated next.

Developed with AI assistance under the author's direction, review, and responsibility.

## Known limitations / Compatibility

This addon converts Bendy Bones to standard deform bone chains, supports weight transfer, animation bake, and export for Unity, Unreal, and Godot. The minimum required Blender version is 4.2.0. Tested environments include Blender 4.2.23 LTS and 5.2.3 LTS on Ubuntu/Windows (CI), and 5.2.0 LTS locally. Note that 4.2 compatibility is only validated via CI, not locally.

- Export targets game engines (FBX/glTF) using Linear Blend Skinning.
- Conversion creates chains with `use_connect=False`.
- Revert to BBones requires the generated segments to exist.
- The B-Bone curve is approximated using finite segments (pose tolerance < 0.001 m).

## Feedback & Reviews

If BBone to Bones saves you time, please consider leaving a rating or review on [Blender Extensions](https://extensions.blender.org/add-ons/bbone-to-bones/) — it helps other riggers find the addon. Bug reports and feature suggestions are welcome on [GitHub Issues](https://github.com/PieroFra/bbone-to-bones/issues).

## Credits / Support / Report a bug

Report bugs or suggest features via GitHub Issues: https://github.com/PieroFra/bbone-to-bones/issues. This project utilizes AI assistance but is developed under the direction, review, and full responsibility of the author. Please open issues detailing the complete workflow to facilitate automation.
