# Changelog

All notable changes to BBone to Bones are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-12-16

### Added

- **Export Bone-Name Sanitizer (`core/export.py::sanitize_export_bone_names`, `export_clean_names`)**: non-destructive cleanup on the export copy stripping `DEF-`/`DEF_` prefixes (case-insensitive), replacing engine-unsafe characters with `_`, collapsing/trimming `_`, falling back to `bone`, deduplicating deterministically (`_01`, `_02`, ...), enforcing Blender's 63-byte UTF-8 limit on character boundaries, and remapping bones (cycle-safe two-pass), constraints, mesh vertex groups, and both Blender 4.2 legacy `fcurves` and 5.x slotted `channelbags` (`"` and `'` quote-safe).
- **Flat Deform Hierarchy (`core/export.py::flatten_non_deform_parents`, `flatten_deform_hierarchy`)**: single Edit Mode pass on the export copy before baking, reparenting deforming bones onto their nearest deforming ancestor (`use_connect = False`) so intermediate non-deform control/helper bones do not survive as empty hierarchy nodes.
- **Curvature-Adaptive Segment Budget & Per-Chain Override (`core/segments.py`, `core/diagnostics.py`)**: added `estimate_chain_curvature_error` and `resolve_chain_segment_counts` supporting `NATIVE_OR_CAP` (default, honoring per-bone custom property `btob_max_segments`), `ADAPTIVE_ERROR` (`adaptive_error_mm`), and `TARGET_TOTAL_BONES` (`target_total_bones`), plus `est_max_curve_err_m` and `segment_budget_mode` in `preflight_check` and `_rig_fingerprint`.
- **Tests**: added `tests/test_export_sanitizer_suite.py` (5 checks) and `tests/test_adaptive_lod_suite.py` (5 checks, including Before/After adaptive LOD benchmark with `<= 0.001 m` pose match).
- **Local Gate**: `18` suites, `153` checks passed, `0` failed (`GATE2 totals suites=18 passed=153 failed=0`), UI probe `48` labels IT/EN (`flagged=0`, `UI_PROBE_MATH_OK`), `ALL_GATES_OK | zip=bbone_to_bones-1.1.0.zip`.

## [1.0.1] - 2026-12-14

### Fixed

- Multi-action and NLA bake isolation (`core/bake.py`): added `_reset_pose_bones` to reset pose transforms and B-Bone pose offsets (`bbone_curvein*/out*`, `bbone_rollin/out`, `bbone_easein/out`, `bbone_scalein/out`) between actions, and temporarily disables `animation_data.use_nla` during individual action bakes in `bake_segments_animation(..., all_actions=True)` before restoring state in `finally`.
- Partial conversion weight handling (`core/weights.py`, `ui/operator_weights.py`, `ui/operator_convert.py`): `_bbone_source_kind` only classifies a vertex group as a B-Bone source when `<name>_seg_00` exists (and belongs to `allowed_sources` if provided), keeping unconverted bendy bone weights intact during `Selected Bones Only` runs; `transfer_bbone_weights` accepts `bone_names`, and `_next_chain_segment_group` prefers direct child bones when multiple bones meet at a tail.
- Partial revert parenting (`core/revert.py`): `_revert_children` reparents still-converted child segment chains (`<child>_seg_00`) back to the reverted source bone before deleting its segments so child chains are never orphaned.
- Pre-flight segment validation (`core/segments.py`): `collect_segment_specs` rejects zero-length bones and `_seg_XX` names exceeding Blender's 63-byte UTF-8 limit before entering Edit Mode, raising `ValueError` without dirtying the rig.
- Multi-scene export and operator scope (`core/export.py`, `ui/operator_check.py`, `ui/operator_export.py`, `ui/operator_weights.py`): `export_rig` and `export_copy` accept `scene` and filter view-layer selection safely when meshes live in other scenes; `btob.limit_influences` forwards `mesh_objs=meshes`; `btob.transfer_weights` checks converted segments with `deform_only=False`.

### Tests

- Added `tests/test_bug_hunt_suite.py` (12 checks): covers `Selected Bones Only` convert and weight transfer, partial revert parenting, multi-action/NLA isolation, empty and 0-bbone `export_copy`, multi-scene `export_rig`/`export_copy`, overlong bone names and zero-scale errors, a realistic multi-chain rig (`Spine`, `Arm_L`, `Tail`, `ClothPin`, `MCH_TailHandle`), all 5 engine presets (`UNITY`, `UNITY_GLTF`, `UNREAL`, `UNREAL_GLTF`, `GODOT`) with reimport checks, `.blend` fixtures round-trip, all 11 operators on empty/plain armatures, and LOD cap + `Preserve Volume` + half-converted `check_rig`.
- Local suite total: 16 suites, 143 checks passed, 0 failed (`test_bug_hunt_suite.py` 12/12 plus prior 15 suites 131/131).
- Blender 5.2.0 LTS UI probe (`flagged=0`, 43 labels IT/EN) and GUI gate passed (`11/11` operators plus unregister/register lifecycle, logged in `docs/GUI_GATE_REPORT.md`).

## [1.0.0] - 2026-12-04

Stability release closing the v1.0 roadmap cycle. Adds no new features; locks down existing behavior with diagnostics and tests.

### Added

- `btob.check_rig` read-only diagnostics: per-chain report of LOD resampled segments, missing follow constraints, converted sources still `use_deform`, leftover `BTOB_FollowBBone` constraints, actions with curves on missing segments, and rigged meshes without segment groups; reports the revert and re-convert path when `Max Segments` changed on an already converted rig.
- Real chain length (`tests/test_chain_length_suite.py`): bake, follow, and pose read the segments that actually exist (`existing_segment_count`), so `Max Segments` resampling produces fully animated chains.
- Compatibility suite 1.0 (`tests/test_compat_suite.py`): frozen identifiers for `BBoneToBonesSettings`, `btob.*` operator `bl_idname`s, PropertyGroup and constraint names, and the `_seg_XX` schema; `.blend` fixtures saved with 0.2.1 and 0.3.0 reopen and run through convert, bake, and revert.
- Pre-flight diagnostics computed outside `draw()` (pure core function, batched over vertices, cache invalidated by armature, frame, selection, and settings version).

### Changed

- `Export Copy` is non-destructive with `bake_all_actions=True`: carries all actions and NLA tracks used by the copy, never writes into the user's actions, closes with a `data_path` comparison, and honors `Selected Bones Only`.
- `Revert to BBones` cleans up after an All Actions bake: walks every action of the armature (active, NLA strips, file actions) and removes curves targeting deleted segments, reporting how many were removed and from which actions.
- Unified gate `tools/scripts/run_gates.ps1`: 15 suites (131 checks), `tests/test_v030.py` reads the manifest and `core.VERSION` instead of a hardcoded version, and README/AGENTS counts come directly from the gate log.

## [0.3.0] - 2026-11-27

### Added

- Segment Count Cap / LOD Resampling (`max_segments`: `0` uses `bone.bbone_segments`, `2..32` resamples uniformly).
- Non-destructive one-click `Export Copy` (`btob.export_copy`) to export without altering the original B-Bone rig.
- Compact Pre-flight Diagnostics in the Sidebar (convertible B-Bones, expected segments, warnings for `Preserve Volume` and `> 4` influences).

### Changed

- Hardened `blender_manifest.toml` (`paths_exclude_pattern` expanded to exclude development tools and scratch files).

## [0.2.1] - 2026-11-05

### Fixed

- Fixed a `NameError` when reverting segments back to the original bendy bones.
- Hardened conversion and `Revert to BBones` input validation and error messages.

### Changed

- Expanded dedicated test suites to 7 (revert, core segments, weights/bake, export, UI operators, add-on metadata).

## [0.2.0] - 2026-11-04

### Added

- Default conversion of deform bones only via `deform_bones_only`.
- Option `add_live_follow` for immediate follow constraints.
- Modular split: `core/revert.py` and `ui/operator_*`.

### Changed

- Cleaned up documentation prose.

## [0.1.1] - 2026-11-04

### Removed

- Rigging suite tab sync and the `Animation` tag, as requested by the Blender Extensions review, together with the related panel code and tests.

### Changed

- Dropped remaining internal tooling references and local scratch paths from the repository and packaging script.

### Docs

- Added the GitHub downloads badge and cleaned up the install and packaging sections.

## [0.1.0] - 2026-11-02

### Added

- B-Bone to bone-chain conversion (`btob.convert_segments`, `btob.convert_all`).
- Skin weight transfer with curved joint boundary blending (`btob.transfer_weights`).
- Follow constraints and animation baking, including All Actions and NLA (`btob.add_constraints`, `btob.bake_animation`).
- Deform-only influence cap that keeps non-deform vertex groups (`btob.limit_influences`).
- Non-destructive revert to B-Bones (`btob.revert_to_bbones`).
- Linear Skin (LBS) switch and five engine export presets: `UNITY`, `UNITY_GLTF`, `UNREAL`, `UNREAL_GLTF`, `GODOT` (`btob.export_rig`).
- Headless test suite in `tests/run.py`.
