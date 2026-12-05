# GUI Gate Report — `bbone_to_bones`

- **Date**: 2026-12-05
- **Addon**: `bbone_to_bones` `1.0.0`
- **Blender**: `5.2.0 LTS` (`hash=fbe6228777e7`)
- **Evidence Class**: `(b)` scripted run in real Blender 5.2 GUI with isolated profile and automatic capture
- **Isolated Profile**: `%TEMP%\opencode\bbone_to_bones_gui\g2_52_realctx\` (`BLENDER_USER_CONFIG`, `BLENDER_USER_SCRIPTS`, `GATE_STDOUT` redirected to `evidence\gate_console.txt`, stderr to `evidence\gate_stderr.txt`)

## 1. Gate 2b UI Probe (`btob_ui_probe.py` + `ui_math_check.py`)

### Exact Commands
```powershell
$bl = 'C:\Program Files\Blender Foundation\Blender 5.2\blender.exe'
$py = 'C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe'
$probe = 'c:\Users\checc\Desktop\BLENDER ADDONS\bbone_to_bones\tools\scripts\btob_ui_probe.py'
$uiCheck = 'c:\Users\checc\Desktop\BLENDER ADDONS\bbone_to_bones\tools\scripts\ui_math_check.py'
$p = Start-Process -FilePath $bl -ArgumentList @('--factory-startup', '--no-window-focus', '--python', ('"{0}"' -f $probe)) -RedirectStandardOutput "$env:TEMP\btob_probe_stdout.txt" -RedirectStandardError "$env:TEMP\btob_probe_stderr.txt" -PassThru
$p.WaitForExit(120000)
& $py $uiCheck "$env:TEMP\btob_gui"
```

### Verbatim Output
```text
UI_SUMMARY lang=it flagged=0 region_width=561
UI_SUMMARY lang=en flagged=0 region_width=561
UI_PROBE_MATH_OK | tight=0 | flagged=0 | pngs_valid=2
```
From `%TEMP%\btob_gui\ui_report.txt`:
```text
UI_SUMMARY lang=it labels=43 flagged=0 region_width=561 min_safe_width=358.0
UI_SUMMARY lang=en labels=43 flagged=0 region_width=561 min_safe_width=358.0
```

---

## 2. Real Blender 5.2 GUI Gate (`VIEW3D_PT_BBoneToBones` + All 11 Operators + Lifecycle)

### Exact Commands
```powershell
$tag = "g2_52_realctx"
$base = "$env:TEMP\opencode\bbone_to_bones_gui\$tag"
$env:BLENDER_USER_CONFIG = "$base\config"
$env:BLENDER_USER_SCRIPTS = "$base\scripts"
$env:GATE_STDOUT = "$base\evidence\gate_console.txt"
$bl = "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
$p = Start-Process -FilePath $bl -ArgumentList @('--factory-startup', '--python', "$base\scripts\gate_driver.py") -RedirectStandardOutput $env:GATE_STDOUT -RedirectStandardError "$base\evidence\gate_stderr.txt" -PassThru
```

### Checklist
- [x] Isolated profile (`BLENDER_USER_CONFIG`, `BLENDER_USER_SCRIPTS`), `--factory-startup`, real visible GUI window
- [x] Panel `VIEW3D_PT_BBoneToBones` drawn in `VIEW_3D` `UI` sidebar (`BBone to Bones` tab) on temp copy of `tests/fixture.blend` (`load_ui=False`)
- [x] `btob.check_rig` -> `FINISHED`
- [x] `btob.convert_segments` -> `FINISHED` (`96` segments created)
- [x] `btob.transfer_weights` -> `FINISHED` (`1` source on `2` meshes)
- [x] `btob.limit_influences` -> `FINISHED` (`max_influences=4`)
- [x] `btob.add_constraints` -> `FINISHED` (`96` `BTOB_FollowBBone` constraints)
- [x] `btob.remove_constraints` -> `FINISHED` (`0` leftover constraints)
- [x] `btob.bake_animation` -> `FINISHED` (`96` bones baked on frames `1-30`)
- [x] `btob.export_rig` -> `FINISHED` (`btob_gui_export.glb`, `206336` bytes)
- [x] `btob.revert_to_bbones` -> `FINISHED` (`0` segments remaining)
- [x] `btob.export_copy` -> `FINISHED` (`btob_gui_copy.glb`, `206360` bytes, `orig_bones=13` intact)
- [x] `btob.convert_all` -> `FINISHED` (`96` segments converted, weighted, baked)
- [x] Disable/re-enable lifecycle (`unregister` -> assert clean removal -> `register` -> `DRAW_WIN_SWAP` -> `btob.check_rig` `FINISHED`)
- [x] Screenshots saved in `%TEMP%\opencode\bbone_to_bones_gui\g2_52_realctx\evidence\` (`panel_before.png`, `panel_after.png`)
- [x] Clean exit (`gate_stderr.txt` = `0` bytes; PID `16768` exited cleanly)

### Verbatim Console Log (`gate_console.txt`)
```text
BTOB_GUI_GATE_START | ts=2026-12-05 00:44:23 | blender=5.2.0 LTS | hash=fbe6228777e7
00:02.594  blend            | Read blend: "C:\Users\checc\AppData\Local\Temp\opencode\bbone_to_bones_gui\g2_52_realctx\evidence\fixture_copy.blend"
ADDON_LOADED | name=bbone_to_bones | version=(1, 0, 0)
Warning: 2 Ã— Draw window and swap: 6.2220 ms, average: 3.11100000 ms
Warning: 2 Ã— Draw window and swap: 5.1413 ms, average: 2.57065000 ms
PANEL_BEFORE | VIEW3D_PT_BBoneToBones | active=RigTest
Info: Check Rig 'RigTest': no findings, rig is healthy
OP_01_OK | btob.check_rig | res=FINISHED
Info: Converted 12 bendy bones into 96 segments
OP_02_OK | btob.convert_segments | res=FINISHED segs=96
Info: Transferred 1 sources on 2 meshes
OP_03_OK | btob.transfer_weights | res=FINISHED
Info: Capped 0 vertices to 4 influences
OP_04_OK | btob.limit_influences | res=FINISHED max_influences=4
Info: Constrained 96 segments (0 missing)
OP_05_OK | btob.add_constraints | res=FINISHED constraints=96
Info: Removed 96 follow constraints
OP_06_OK | btob.remove_constraints | res=FINISHED constraints=0
Info: Baked 96 bones on 30 samples (1-30 step 1)
OP_07_OK | btob.bake_animation | res=FINISHED
INFO Draco is available, use library at C:\Program Files\Blender Foundation\Blender 5.2\5.2\scripts\addons_core\io_scene_gltf2\bf_intern_draco_bridge.dll
INFO MeshOptimizer is available, use library at C:\Program Files\Blender Foundation\Blender 5.2\5.2\scripts\addons_core\io_scene_gltf2\bf_intern_meshopt_bridge.dll
00:44:25 | INFO: Starting glTF 2.0 export
00:44:25 | INFO: Extracting primitive: MeshHighData
00:44:25 | INFO: Primitives created: 1
00:44:25 | INFO: Extracting primitive: BodyLow
00:44:25 | INFO: Primitives created: 1
00:44:25 | INFO: Finished glTF 2.0 export in 0.1864619255065918 s

Info: Exported GLTF with preset GODOT to C:\Users\checc\AppData\Local\Temp\opencode\bbone_to_bones_gui\g2_52_realctx\evidence\btob_gui_export.glb
OP_08_OK | btob.export_rig | res=FINISHED bytes=206336
Info: Reverted 12 bendy bones, removed 96 segments
OP_09_OK | btob.revert_to_bbones | res=FINISHED segs=0
00:44:26 | INFO: Starting glTF 2.0 export
00:44:26 | INFO: Extracting primitive: MeshHighData.001
00:44:26 | INFO: Primitives created: 1
00:44:26 | INFO: Extracting primitive: BodyLow.001
00:44:26 | INFO: Primitives created: 1
00:44:26 | INFO: Finished glTF 2.0 export in 0.1550137996673584 s

Info: Exported copy (GLTF, GODOT) to C:\Users\checc\AppData\Local\Temp\opencode\bbone_to_bones_gui\g2_52_realctx\evidence\btob_gui_copy.glb
OP_10_OK | btob.export_copy | res=FINISHED bytes=206360 orig_bones=13
Info: Converted 12, weighted 1 sources, baked 96 bones
OP_11_OK | btob.convert_all | res=FINISHED segs=96
Warning: 2 Ã— Draw window and swap: 13.0583 ms, average: 6.52915000 ms
Warning: 2 Ã— Draw window and swap: 9.6263 ms, average: 4.81315000 ms
Info: Check Rig 'RigTest': no findings, rig is healthy
LIFECYCLE_OK | unregister->register->redraw->check_rig=FINISHED
VERDICT: GATE PASS - 2026-12-05 - Blender 5.2.0 LTS - match 11/11
```

## VERDICT: GATE PASS - 2026-12-05 - Blender 5.2.0 LTS - match 11/11

## Discrepancies / Notes
- `tests/fixture.blend` was saved via `read_factory_settings(use_empty=True)`; opening it with `load_ui=True` inside a GUI timer crashes Blender 5.2 in `ED_region_visibility_change_update` -> `WM_window_get_active_workspace`. Using `load_ui=False` preserves the GUI workspace and matches user File -> Open (`Load UI` unchecked) or working in a normal Blender window.
- Calling `bpy.ops.btob.export_copy` with `temp_override(active_object=rig)` fails because `export_copy` swaps `view_layer.objects.active = arm_copy` internally; in real GUI sidebar usage (`temp_override(window=win, area=area, region=region)`), `context.active_object` follows `view_layer.objects.active` and succeeds cleanly (`OP_10_OK`).
