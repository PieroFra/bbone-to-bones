# Changelog

All notable changes to BBone to Bones are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-04

Stability release that closes the v1.0 roadmap cycle: no new features, the
existing ones made honest, diagnosable, and test-enforced.

### Added

- `btob.check_rig` read-only diagnostics: per-chain report of LOD resampled
  segments, missing follow constraints, converted sources still `use_deform`,
  leftover `BTOB_FollowBBone` constraints, actions with curves on missing
  segments, and rigged meshes without segment groups; explicit revert > convert
  path when `Max Segments` changed on an already converted rig
- Real chain length: bake, follow, and pose read the segments that exist
  (`existing_segment_count`), so `Max Segments` resampling produces fully
  animated chains (`tests/test_chain_length_suite.py`)
- Compatibility suite 1.0 (`tests/test_compat_suite.py`): frozen identifiers of
  `BBoneToBonesSettings`, `btob.*` operator `bl_idname`s, PropertyGroup and
  constraint name, `_seg_XX` schema; `.blend` fixtures saved with 0.2.1 and
  0.3.0 reopened and walked through convert > bake > revert
- Pre-flight diagnostics computed outside `draw()` (pure core function, batched
  over vertices, cache invalidated by armature, frame, selection, and settings
  version)

### Changed

- `Export Copy` fully non-destructive with `bake_all_actions=True`: carries all
  actions and NLA tracks used by the copy, never writes into the user's
  actions, and closes with a `data_path` comparison; honors `Selected Bones
  Only`
- `Revert to BBones` complete after an All Actions bake: walks every action of
  the armature (active, NLA strips, file actions) and removes the curves of the
  deleted segments, reporting how many and from which actions
- Single gate `tools/scripts/run_gates.ps1`: all 15 suites (131 checks),
  `tests/test_v030.py` reads manifest and `core.VERSION` instead of a hardcoded
  version, README/AGENTS counts come from the gate log

## [0.3.0] - 2026-11-27

### Added

- Segment Count Cap / LOD Resampling (`max_segments`: `0` = usa `bone.bbone_segments`, `2..32` = resample uniforme)
- Non-Destructive `Export Copy` one-click (`btob.export_copy`) per esportare senza alterare il rig B-Bone originale
- Pre-flight Diagnostics compatto nel Sidebar (B-Bone convertibili, segmenti previsti, warning `Preserve Volume` e `> 4` influenze)

### Changed

- Hardening `blender_manifest.toml` (`paths_exclude_pattern` esteso per escludere tool e file di sviluppo)

## [0.2.1] - 2026-11-05

### Fixed

- Fix NameError nel revert dei segmenti ai bone bendy originali
- Hardening della conversione e di `Revert to BBones` (messaggi d'errore e controlli d'ingresso)

### Changed

- Suite dedicate estese a 7 (revert, segmenti core, pesi/bake, export, operatori UI, meta addon)

## [0.2.0] - 2026-11-04

### Added

- Conversione predefinita delle sole ossa deformanti con `deform_bones_only`
- Opzione `add_live_follow` per i follow constraint immediati
- Refactor modulare: `core/revert.py`, `ui/operator_*`

### Changed

- Umanizzazione della documentazione

## [0.1.1] - 2026-11-04

### Removed

- Rigging suite tab sync and the `Animation` tag, requested by the Blender
  Extensions review, together with the related panel code and tests.

### Changed

- Dropped the remaining internal tooling references and local scratch paths
  from the repository and the packaging script.

### Docs

- Added the GitHub downloads badge and cleaned up the install and packaging sections.

## [0.1.0] - 2026-11-02

### Added

- B-Bone to bone-chain conversion (`btob.convert_segments`, `btob.convert_all`).
- Skin weight transfer with curved joint boundary blending (`btob.transfer_weights`).
- Follow constraints and animation baking, including All Actions and NLA
  (`btob.add_constraints`, `btob.bake_animation`).
- Deform-only influence cap that keeps non-deform vertex groups
  (`btob.limit_influences`).
- Non-destructive revert to B-Bones (`btob.revert_to_bbones`).
- Linear Skin (LBS) switch and five engine export presets: `UNITY`,
  `UNITY_GLTF`, `UNREAL`, `UNREAL_GLTF`, `GODOT` (`btob.export_rig`).
- Headless test suite in `tests/run.py`.
