# -*- coding: utf-8 -*-
"""Headless regression suite for the non-destructive contract of export_copy.

Companion of ``tests/run.py`` (ROADMAP module V2, gaps 2 and 3): it covers the
two defects of ``Export Copy`` measured on 0.3.0:

- with ``bake_all_actions=True`` the bake used to collect every action of the
  file keying the rig bones and write the ``_seg_`` curves into the *original*
  actions of the user; the suite requires every original action to stay
  bit-identical (same data_paths, same keys) and zero leftover datablocks;
- ``Selected Bones Only`` never reached ``btob.export_copy``; the suite runs
  the operator with the checkbox on and requires the core conversion and bake
  to receive exactly the selected chain.

Usage:
    blender -b --python tests/test_export_copy_non_destructive_suite.py

The verdict is the LAST line of stdout:
    RISULTATO passati=X falliti=Y totale=N
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

RESULTS = []

sys.path.insert(0, HERE)
from make_fixture import (  # noqa: E402
    BONES_PER_CHAIN,
    CHAIN_PREFIX,
    build,
)


def check(name, fn):
    """Record a check result without aborting the rest."""
    try:
        detail = fn()
        RESULTS.append((name, True, detail or ""))
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, "{0}: {1}".format(type(exc).__name__, exc)))


def _addon_module():
    """Load the add-on package from ROOT (never a stale copy in AppData)."""
    import importlib

    package_dir = os.path.dirname(ROOT)
    pkg_name = os.path.basename(ROOT)
    if sys.path[:1] != [package_dir]:
        if package_dir in sys.path:
            sys.path.remove(package_dir)
        sys.path.insert(0, package_dir)
    existing = sys.modules.get(pkg_name)
    if existing is not None:
        mod_file = os.path.abspath(getattr(existing, "__file__", "") or "")
        if not mod_file.startswith(os.path.abspath(ROOT)):
            for key in [k for k in list(sys.modules) if k == pkg_name or k.startswith(pkg_name + ".")]:
                del sys.modules[key]
    return importlib.import_module(pkg_name)


def _core():
    """Import the headless core package from ROOT."""
    _addon_module()
    import importlib

    return importlib.import_module("{0}.core".format(os.path.basename(ROOT)))


def _action_curves(action):
    """F-Curves of an action, legacy (<=4.3) or slotted (4.4+/5.x)."""
    curves = getattr(action, "fcurves", None)
    if curves is not None and len(curves) > 0:
        return list(curves)
    collected = []
    for layer in getattr(action, "layers", None) or ():
        for strip in getattr(layer, "strips", ()):
            for bag in getattr(strip, "channelbags", ()):
                collected.extend(getattr(bag, "fcurves", ()))
    return collected


def _action_fingerprint(action):
    """(data_path, array_index, keyframe cos) of every curve, order kept."""
    fingerprint = []
    for fcurve in _action_curves(action):
        keys = tuple(
            (round(kp.co[0], 9), round(kp.co[1], 9))
            for kp in fcurve.keyframe_points
        )
        fingerprint.append((fcurve.data_path, fcurve.array_index, keys))
    return tuple(fingerprint)


def _datablock_counts():
    """Object/mesh/armature/action counts, for the zero-residue check."""
    import bpy

    return (
        len(bpy.data.objects),
        len(bpy.data.meshes),
        len(bpy.data.armatures),
        len(bpy.data.actions),
    )


def _second_and_third_actions(arm_obj, first_action):
    """Create one NLA-strip action and one unattached action on the fixture.

    Returns ``(strip_action, loose_action)``: the strip action is referenced by
    a non-muted NLA track of the armature, the loose action only lives in
    ``bpy.data.actions`` keying bones with the same names.
    """
    import bpy

    pose_bones = arm_obj.pose.bones
    created = []
    for bone_name in ("{0}B.001".format(CHAIN_PREFIX), "{0}C.001".format(CHAIN_PREFIX)):
        arm_obj.animation_data.action = None
        pose_bone = pose_bones[bone_name]
        pose_bone.rotation_mode = "XYZ"
        pose_bone.rotation_euler = (0.0, 0.0, 0.0)
        pose_bone.keyframe_insert("rotation_euler", frame=5)
        pose_bone.rotation_euler = (0.0, 0.6, 0.0)
        pose_bone.keyframe_insert("rotation_euler", frame=25)
        created.append(arm_obj.animation_data.action)
        arm_obj.animation_data.action = first_action
    strip_action, loose_action = created
    track = arm_obj.animation_data.nla_tracks.new()
    track.name = "BTOBTestStrip"
    strip = track.strips.new("StripB", 5, strip_action)
    strip.frame_end = 25
    return strip_action, loose_action


def test_export_copy_all_actions_leaves_originals_intact():
    """bake_all_actions=True: original actions bit-identical, zero residue."""
    import bpy

    core = _core()
    _scene, arm_obj, _meshes = build()
    first_action = arm_obj.animation_data.action
    strip_action, loose_action = _second_and_third_actions(arm_obj, first_action)
    originals = (first_action, strip_action, loose_action)
    before = {act.name: _action_fingerprint(act) for act in originals}
    bones_before = len(arm_obj.data.bones)
    counts_before = _datablock_counts()

    out_path = os.path.join(tempfile.gettempdir(), "btob_copy_all_actions.glb")
    if os.path.exists(out_path):
        os.remove(out_path)
    report = core.export_copy(
        arm_obj, out_path, preset="GODOT", bake_all_actions=True
    )
    if not report.get("non_destructive"):
        raise AssertionError("export_copy report senza non_destructive")
    if not (os.path.isfile(out_path) and os.path.getsize(out_path) > 0):
        raise AssertionError("export_copy non ha scritto {0}".format(out_path))
    if len(report.get("actions_baked", ())) != 2:
        # Only the actions the rig uses are baked (active + NLA strip): the
        # unattached action of the file is out of the copy's reach.
        raise AssertionError(
            "actions_baked {0} != 2 (attiva + strip NLA)".format(
                report.get("actions_baked")
            )
        )

    for act in originals:
        if _action_fingerprint(act) != before[act.name]:
            raise AssertionError(
                "action originale {0} modificata da export_copy".format(act.name)
            )
    counts_after = _datablock_counts()
    if counts_after != counts_before:
        raise AssertionError(
            "datablock residui oggetti/mesh/armature/action: "
            "{0}->{1}".format(counts_before, counts_after)
        )
    if len(arm_obj.data.bones) != bones_before:
        raise AssertionError("l'armatura originale e' cambiata")
    if any("_seg_" in bone.name for bone in arm_obj.data.bones):
        raise AssertionError("segmenti residui sull'armatura originale")
    os.remove(out_path)
    return "3 action originali intatte, 2 bakeate sulle copie, zero residui"


def test_export_copy_without_animation_data_leaves_no_residue():
    """A rig with no animation_data: the bake action created on the copy is purged.

    Regression: the bake of an un-animated rig (``nla.bake`` /
    ``keyframe_insert`` on the copy) used to create a fresh action that the
    cleanup never tracked, leaving one orphan action datablock in the file.
    """
    import bpy

    core = _core()
    _scene, arm_obj, _meshes = build()
    arm_obj.animation_data_clear()
    counts_before = _datablock_counts()

    out_path = os.path.join(tempfile.gettempdir(), "btob_copy_no_anim.glb")
    if os.path.exists(out_path):
        os.remove(out_path)
    report = core.export_copy(arm_obj, out_path, preset="GODOT")
    if not (os.path.isfile(out_path) and os.path.getsize(out_path) > 0):
        raise AssertionError("export_copy non ha scritto {0}".format(out_path))
    if report.get("actions_baked"):
        raise AssertionError(
            "actions_baked atteso vuoto senza animation_data: {0}".format(
                report.get("actions_baked")
            )
        )
    counts_after = _datablock_counts()
    if counts_after != counts_before:
        raise AssertionError(
            "datablock residui oggetti/mesh/armature/action: "
            "{0}->{1}".format(counts_before, counts_after)
        )
    os.remove(out_path)
    return "rig non animato: zero datablock residui dopo export_copy"


def test_export_copy_selected_bones_only_touches_selected_chain():
    """selected_bones_only: the operator passes the selected chain to the core."""
    import bpy

    mod = _addon_module()
    core_pkg = mod.core
    _scene, arm_obj, _meshes = build()
    mod.register()
    settings = bpy.context.scene.bbone_to_bones_settings
    chain_a = sorted(
        "{0}A.{1:03d}".format(CHAIN_PREFIX, seg) for seg in range(BONES_PER_CHAIN)
    )

    recorded = {"convert": None, "bake": None}
    originals = {
        "convert": core_pkg.segments.convert_bbones_to_segments,
        "bake": core_pkg.bake.bake_segments_animation,
    }

    def _spy_convert(arm, **kwargs):
        recorded["convert"] = kwargs.get("bone_names")
        return originals["convert"](arm, **kwargs)

    def _spy_bake(arm, **kwargs):
        recorded["bake"] = kwargs.get("bone_names")
        return originals["bake"](arm, **kwargs)

    core_pkg.segments.convert_bbones_to_segments = _spy_convert
    core_pkg.bake.bake_segments_animation = _spy_bake
    bones_before = len(arm_obj.data.bones)
    settings.export_preset = "GODOT"
    settings.export_path = os.path.join(
        tempfile.gettempdir(), "btob_copy_selected.fbx"
    )
    try:
        settings.selected_bones_only = True
        for name in chain_a:
            arm_obj.pose.bones[name].select = True
        result = getattr(bpy.ops.btob, "export_copy")()
    finally:
        core_pkg.segments.convert_bbones_to_segments = originals["convert"]
        core_pkg.bake.bake_segments_animation = originals["bake"]
        settings.selected_bones_only = False

    if result != {"FINISHED"}:
        raise AssertionError("export_copy restituito {0}".format(sorted(result)))
    if sorted(recorded["convert"] or []) != chain_a:
        raise AssertionError(
            "convert ha ricevuto bone_names={0}, attesa catena A".format(
                recorded["convert"]
            )
        )
    if sorted(recorded["bake"] or []) != chain_a:
        raise AssertionError(
            "bake ha ricevuto bone_names={0}, attesa catena A".format(
                recorded["bake"]
            )
        )
    if len(arm_obj.data.bones) != bones_before:
        raise AssertionError("l'armatura originale e' cambiata")
    if any("_seg_" in bone.name for bone in arm_obj.data.bones):
        raise AssertionError("segmenti residui sull'armatura originale")
    return "export_copy operator: convert e bake limitati alla catena A"


def main():
    import bpy

    tests = [
        test_export_copy_all_actions_leaves_originals_intact,
        test_export_copy_without_animation_data_leaves_no_residue,
        test_export_copy_selected_bones_only_touches_selected_chain,
    ]
    for test in tests:
        check(test.__name__, test)

    print(
        "BTOB export copy suite addon={0} blender={1}".format(
            os.path.basename(ROOT), bpy.app.version_string
        )
    )
    for name, passed, detail in RESULTS:
        print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
