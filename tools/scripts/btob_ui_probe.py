# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI probe of the BBone to Bones Sidebar (Blender 5.2 with a window).

Registers the add-on, builds a small test rig, measures the Sidebar labels
with blf, saves cropped Sidebar screenshots for IT and EN and writes
ui_report.txt. run_ui_probe.ps1 runs ui_math_check.py on the output.
"""

import os
import shutil
import sys
from pathlib import Path

import blf
import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(os.environ.get("TEMP", "/tmp")) / "btob_gui"
SIDEBAR_WIDTH = 561
LANGS = ("it", "en")
LANG_CODES = {"it": "it_IT", "en": "en_US"}
CATEGORY = "BBone to Bones"
FONT_SIZE = 11
PANEL_PAD = 40  # px: box padding and scrollbar margin
TIGHT_RATIO = 0.92

LABELS = (
    "BBone to Bones", "RigProbe", "Deform BBones: 4 (1 skip)", "Segments: 0 (Ready)",
    "Segments: 0 (Static)", "Rigged meshes: 0", "Check Rig", "One-Click Pipeline",
    "Convert All", "Revert to BBones", "1. Segments & Weights", "Deform Bones Only",
    "Max Segments", "Segment Budget", "Max Curve Err (mm)", "Target Total Bones",
    "Max Segments changed", "Revert, then Convert", "Selected Bones Only",
    "Live Follow Preview", "Convert Segments",
    "Transfer Weights", "Normalize Deform Weights", "Clear Source Weights",
    "Limit Influences", "Max Influences", "2. Live Follow & Bake", "Add Follow",
    "Remove Follow", "Use Scene Frame Range", "Start Frame", "End Frame",
    "Frame Step", "All Actions", "Remove After Bake", "Bake Animation",
    "3. Export", "Preset", "Add Leaf Bones", "Linear Skin (LBS)",
    "Export Clean Names", "Flatten Deform", "Export Rig",
    "Export Copy (Safe)", "Pre-flight Diagnostics", "Convertible: 4 -> 16 segs",
    "Warn: Preserve Volume ON", "Warn: 12 verts > 4 infl",
)

STATE = {"lang_index": 0, "phase": "setup", "rows": [], "summary": [], "shots": []}


def _load_addon():
    """Import bbone_to_bones from ROOT, dropping any stale copy, and register it."""
    for name in list(sys.modules):
        if name == "bbone_to_bones" or name.startswith("bbone_to_bones."):
            del sys.modules[name]
    parent = str(ROOT.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    module = __import__("bbone_to_bones")
    module.register()


def _build_rig():
    """RigProbe: four deforming B-Bone bones and one non-deforming MCH helper."""
    data = bpy.data.armatures.new("RigProbe")
    obj = bpy.data.objects.new("RigProbe", data)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    window, area, region = _find_sidebar()
    with bpy.context.temp_override(window=window, area=area, region=region,
                                   object=obj, active_object=obj,
                                   selected_objects=[obj], selected_editable_objects=[obj]):
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        names = ("Bone_A", "Bone_B", "Bone_C", "Bone_D", "MCH_Helper")
        for index, name in enumerate(names):
            bone = data.edit_bones.new(name)
            bone.head = (float(index), 0.0, 0.0)
            bone.tail = (float(index), 0.0, 1.0)
        bpy.ops.object.mode_set(mode="OBJECT")
        for name in names:
            bone = data.bones[name]
            bone.bbone_segments = 4
            bone.use_deform = name != "MCH_Helper"
        bpy.context.view_layer.objects.active = obj


def _find_sidebar():
    """Return (window, area, region) of the VIEW_3D Sidebar, or None."""
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            for region in area.regions:
                if region.type == "UI":
                    return window, area, region
    return None


def _ui_scale():
    return float(bpy.context.preferences.system.ui_scale)


def _setup_lang(lang):
    found = _find_sidebar()
    if found is None:
        raise RuntimeError("Sidebar VIEW_3D non trovata")
    _window, area, region = found
    area.spaces.active.show_region_ui = True
    try:
        bpy.context.preferences.view.language = LANG_CODES[lang]
    except Exception as exc:
        print("UI_LANG_WARN | lang={0} | {1}".format(lang, exc))
    try:
        region.width = SIDEBAR_WIDTH
    except Exception as exc:
        print("UI_WIDTH_WARN | lang={0} | {1}".format(lang, exc))
    bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
    try:
        region.active_panel_category = CATEGORY
    except Exception:
        pass
    bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
    area.tag_redraw()


def _crop(raw_path, dst_path, area, region):
    """Crop the area screenshot down to the Sidebar region, keeping pixel scale."""
    img = bpy.data.images.load(str(raw_path), check_existing=False)
    width, height = img.size
    sx = width / float(area.width)
    sy = height / float(area.height)
    x0 = int(round((region.x - area.x) * sx))
    y0 = int(round((region.y - area.y) * sy))
    # Keep the 3D viewport next to the Sidebar: take the rightmost pixels of the area.
    crop_w = min(width, max(520, int(round(region.width * sx)) + 260))
    x0 = width - crop_w
    crop_h = min(int(round(region.height * sy)), height - y0)
    pixels = np.array(img.pixels[:], dtype=np.float32).reshape(height, width, 4)
    crop = pixels[y0:y0 + crop_h, x0:x0 + crop_w]
    out = bpy.data.images.new("btob_ui_crop", crop_w, crop_h, alpha=True)
    out.pixels.foreach_set(crop.ravel())
    out.filepath_raw = str(dst_path)
    out.file_format = "PNG"
    out.save()
    bpy.data.images.remove(out)
    bpy.data.images.remove(img)


def _measure_and_shoot(lang):
    found = _find_sidebar()
    if found is None:
        raise RuntimeError("Sidebar VIEW_3D non trovata")
    window, area, region = found
    scale = _ui_scale()
    blf.size(0, FONT_SIZE * scale)
    avail = region.width - PANEL_PAD * scale
    widths = []
    for label in LABELS:
        width = blf.dimensions(0, label)[0]
        widths.append(width)
        if width > avail:
            status = "TRUNC?"
        elif width > avail * TIGHT_RATIO:
            status = "TIGHT"
        else:
            status = "OK"
        STATE["rows"].append(
            "UI_TEXT {0} lang={1} text={2} width={3:.1f} avail={4:.1f}".format(
                status, lang, label, width, avail))
    flagged = sum(1 for row in STATE["rows"][-len(LABELS):] if " OK " not in row)
    min_safe = max(widths) + PANEL_PAD * scale
    STATE["summary"].append(
        "UI_SUMMARY lang={0} labels={1} flagged={2} region_width={3} min_safe_width={4:.1f}".format(
            lang, len(LABELS), flagged, region.width, min_safe))
    print("UI_SUMMARY lang={0} flagged={1} region_width={2}".format(lang, flagged, region.width))

    raw = OUT_DIR / "raw-{0}.png".format(lang)
    dst = OUT_DIR / "btob-ui-{0}.png".format(lang)
    bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.screen.screenshot_area(filepath=str(raw))
    _crop(raw, dst, area, region)
    STATE["shots"].append(dst)


def _write_report():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    lines = STATE["rows"] + STATE["summary"]
    (OUT_DIR / "ui_report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for dst in STATE["shots"]:
        shutil.copyfile(dst, OUT_DIR / dst.name.replace("btob-ui-", "actd-ui-"))


def _finish_and_quit():
    _write_report()
    bpy.ops.wm.quit_blender()


def _run_stage():
    lang = LANGS[STATE["lang_index"]]
    try:
        if STATE["phase"] == "setup":
            _setup_lang(lang)
            STATE["phase"] = "shot"
            return 0.8
        _measure_and_shoot(lang)
        STATE["lang_index"] += 1
        STATE["phase"] = "setup"
        if STATE["lang_index"] >= len(LANGS):
            _finish_and_quit()
            return None
        return 0.3
    except Exception as exc:
        print("UI_PROBE_ERROR | lang={0} | {1}: {2}".format(lang, type(exc).__name__, exc))
        STATE["rows"].append("UI_PROBE_ERROR lang={0} {1}: {2}".format(lang, type(exc).__name__, exc))
        _write_report()
        bpy.ops.wm.quit_blender()
        return None


def _bootstrap():
    """Load the add-on and build the rig; on failure write the report and quit."""
    try:
        _load_addon()
        _build_rig()
    except Exception as exc:
        print("UI_PROBE_ERROR | setup | {0}: {1}".format(type(exc).__name__, exc))
        STATE["rows"].append("UI_PROBE_ERROR setup {0}: {1}".format(type(exc).__name__, exc))
        _write_report()
        bpy.ops.wm.quit_blender()
        return
    bpy.app.timers.register(_run_stage, first_interval=1.5)


bpy.app.timers.register(_bootstrap, first_interval=0.5)
