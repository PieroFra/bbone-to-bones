# -*- coding: utf-8 -*-
"""Headless suite for the read-only diagnosis ``btob.check_rig`` (V4).

Companion of ``tests/run.py``: it rebuilds the same in-memory fixture
(``make_fixture.build``), registers the add-on (``add.register()``) and runs
``core.check_rig`` on synthetic rigs in every state of the pipeline:

- fresh (never converted): no findings;
- converted static: one INFO per chain (segments without follow);
- converted + follow: healthy;
- half converted: only the converted chain, meshes flagged;
- LOD resample: one INFO per chain (segment count vs ``bbone_segments``);
- baked: healthy; baked with leftover follow constraints: WARNING per chain;
- converted source with ``use_deform`` still on: WARNING;
- dead curves: actions keying a deleted segment bone.

Every scenario also asserts that ``core.check_rig`` and the operator
``btob.check_rig`` modify no datablock (signature before/after).

Usage:
    blender -b -noaudio --python tests/test_check_rig_suite.py

The verdict is the LAST line of stdout:
    RISULTATO passati=X falliti=Y totale=N
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

RESULTS = []

sys.path.insert(0, HERE)
from make_fixture import (  # noqa: E402
    BBONE_SEGMENTS,
    BONES_PER_CHAIN,
    CHAIN_NAMES,
    CHAIN_PREFIX,
    build,
)

SEG_SUFFIX = "_seg_"
FIRST_SOURCE = "{0}{1}.000".format(CHAIN_PREFIX, CHAIN_NAMES[0])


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


def _source_names():
    """The 12 bendy source bones of the fixture."""
    return [
        "{0}{1}.{2:03d}".format(CHAIN_PREFIX, letter, seg)
        for letter in CHAIN_NAMES
        for seg in range(BONES_PER_CHAIN)
    ]


def _operator_class(mod, idname):
    for cls in mod.CLASSES:
        if getattr(cls, "bl_idname", "") == idname:
            return cls
    raise AssertionError("operatore {0} non registrato".format(idname))


def _call_operator(idname):
    """Run ``idname`` via the operator registry; returns the result set."""
    import bpy

    short = idname.split(".")[1]
    return getattr(bpy.ops.btob, short)()


def _action_fcurves(action):
    """F-Curves of ``action`` (legacy 4.2 or slotted 5.x layout)."""
    legacy = getattr(action, "fcurves", None)
    if legacy is not None and len(legacy):
        return list(legacy)
    curves = []
    for layer in getattr(action, "layers", ()) or ():
        for strip in getattr(layer, "strips", ()) or ():
            for bag in getattr(strip, "channelbags", ()) or ():
                curves.extend(getattr(bag, "fcurves", ()) or ())
    return curves


def _signature():
    """Comparable snapshot of every datablock the diagnosis could touch."""
    import bpy

    parts = []
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE":
            bones = tuple(
                (b.name, tuple(b.head), tuple(b.tail), bool(b.use_deform), int(b.bbone_segments))
                for b in obj.data.bones
            )
            constraints = tuple(
                (pb.name, tuple((c.name, c.type) for c in pb.constraints))
                for pb in obj.pose.bones
            )
            parts.append(("ARMATURE", obj.name, bones, constraints))
        elif obj.type == "MESH":
            groups = tuple(g.name for g in obj.vertex_groups)
            parts.append(("MESH", obj.name, groups))
    actions = tuple(
        (act.name, tuple(fc.data_path for fc in _action_fcurves(act)))
        for act in bpy.data.actions
    )
    counts = tuple(
        (name, len(collection))
        for name, collection in (
            ("objects", bpy.data.objects),
            ("meshes", bpy.data.meshes),
            ("armatures", bpy.data.armatures),
            ("actions", bpy.data.actions),
        )
    )
    return (tuple(parts), actions, counts)


def _assert_read_only(core, arm_obj, scene=None):
    """Run ``core.check_rig`` and assert it changed no datablock."""
    before = _signature()
    report = core.check_rig(arm_obj, scene)
    if _signature() != before:
        raise AssertionError("check_rig ha modificato un datablock")
    return report


def _assert_operator_read_only(arm_obj):
    """Run ``btob.check_rig`` and assert it changed no datablock."""
    import bpy

    bpy.context.view_layer.objects.active = arm_obj
    before = _signature()
    result = _call_operator("btob.check_rig")
    if result != {"FINISHED"}:
        raise AssertionError("btob.check_rig restituito {0}".format(sorted(result)))
    if _signature() != before:
        raise AssertionError("btob.check_rig ha modificato un datablock")


def _codes(report):
    """The finding codes of ``report``, in order."""
    return [finding["code"] for finding in report["findings"]]


def _by_code(report, code):
    """Findings of ``report`` with the given code."""
    return [finding for finding in report["findings"] if finding["code"] == code]


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


def test_fresh_rig_is_healthy():
    """A fixture that was never converted produces no finding."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    report = _assert_read_only(core, arm_obj, scene)
    if not report["healthy"]:
        raise AssertionError("rig fresco con rilievi: {0}".format(_codes(report)))
    if report["converted_sources"]:
        raise AssertionError("catene convertite su rig fresco")
    return "nessun rilievo su rig fresco"


def test_converted_static_reports_missing_follow():
    """Converted + weights, no follow, no bake: one INFO per chain."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj, mesh_objs=mesh_objs)
    report = _assert_read_only(core, arm_obj, scene)
    findings = _by_code(report, "follow_missing")
    if len(findings) != len(_source_names()):
        raise AssertionError(
            "attese {0} catene senza follow, trovate {1}: {2}".format(
                len(_source_names()), len(findings), _codes(report)))
    if any(finding["severity"] != "INFO" for finding in findings):
        raise AssertionError("severity INFO attesa su rig statico: {0}".format(_codes(report)))
    if {finding["chains"][0] for finding in findings} != set(_source_names()):
        raise AssertionError("catene nominali diverse dalle sorgenti")
    if _codes(report) != ["follow_missing"] * len(_source_names()):
        raise AssertionError("rilievi inattesi: {0}".format(_codes(report)))
    return "{0} INFO follow_missing, una per catena".format(len(findings))


def test_converted_with_follow_is_healthy():
    """Converted + weights + follow constraints: no finding at all."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj, mesh_objs=mesh_objs)
    core.add_bbone_follow_constraints(arm_obj)
    report = _assert_read_only(core, arm_obj, scene)
    if not report["healthy"]:
        raise AssertionError("rig convertito+follow con rilievi: {0}".format(_codes(report)))
    return "nessun rilievo su rig convertito con follow"


def test_half_converted_flags_only_converted_chain():
    """One chain converted: that chain and the mesh groups, nothing else."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj, bone_names=[FIRST_SOURCE])
    report = _assert_read_only(core, arm_obj, scene)
    follow = _by_code(report, "follow_missing")
    if len(follow) != 1 or follow[0]["chains"] != [FIRST_SOURCE]:
        raise AssertionError(
            "atteso follow_missing su {0}, trovato: {1}".format(FIRST_SOURCE, _codes(report)))
    mesh_findings = _by_code(report, "mesh_missing_segment_groups")
    if len(mesh_findings) != len(mesh_objs):
        raise AssertionError(
            "attesi {0} rilievi mesh, trovati {1}: {2}".format(
                len(mesh_objs), len(mesh_findings), _codes(report)))
    for finding in mesh_findings:
        if finding["chains"] != [FIRST_SOURCE]:
            raise AssertionError("catena inattesa nel rilievo mesh: {0}".format(finding["chains"]))
    if len(report["findings"]) != 1 + len(mesh_objs):
        raise AssertionError("rilievi inattesi: {0}".format(_codes(report)))
    return "{0}+{1} rilievi sulla sola catena {2}".format(
        len(follow), len(mesh_findings), FIRST_SOURCE)


def test_lod_resample_reports_mismatch():
    """max_segments=4 on a native 8: one INFO per chain, nothing else."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj, max_segments=4)
    core.transfer_bbone_weights(arm_obj, mesh_objs=mesh_objs)
    core.add_bbone_follow_constraints(arm_obj)
    report = _assert_read_only(core, arm_obj, scene)
    lod = _by_code(report, "lod_mismatch")
    if len(lod) != len(_source_names()):
        raise AssertionError(
            "attesi {0} rilievi LOD, trovati {1}: {2}".format(
                len(_source_names()), len(lod), _codes(report)))
    if any(finding["severity"] != "INFO" for finding in lod):
        raise AssertionError("severity INFO attesa sul LOD: {0}".format(_codes(report)))
    for finding in lod:
        if "4 segments exist but bbone_segments is {0}".format(BBONE_SEGMENTS) not in finding["message"]:
            raise AssertionError("messaggio LOD inatteso: {0}".format(finding["message"]))
    if _codes(report) != ["lod_mismatch"] * len(_source_names()):
        raise AssertionError("rilievi inattesi oltre al LOD: {0}".format(_codes(report)))
    return "{0} INFO lod_mismatch (4 vs {1})".format(len(lod), BBONE_SEGMENTS)


def test_baked_rig_is_healthy():
    """Convert + weights + bake (constraints cleared): no finding."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj, mesh_objs=mesh_objs)
    core.bake_segments_animation(arm_obj)
    report = _assert_read_only(core, arm_obj, scene)
    if not report["healthy"]:
        raise AssertionError("rig bakeato con rilievi: {0}".format(_codes(report)))
    return "nessun rilievo su rig bakeato"


def test_baked_with_leftover_constraints_flags_each_chain():
    """Bake keeping the constraints: WARNING per chain (keys + follow)."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj, mesh_objs=mesh_objs)
    core.bake_segments_animation(arm_obj, remove_constraints=False)
    report = _assert_read_only(core, arm_obj, scene)
    leftover = _by_code(report, "follow_left_after_bake")
    if len(leftover) != len(_source_names()):
        raise AssertionError(
            "attesi {0} rilievi follow_left_after_bake, trovati {1}: {2}".format(
                len(_source_names()), len(leftover), _codes(report)))
    if any(finding["severity"] != "WARNING" for finding in leftover):
        raise AssertionError("severity WARNING attesa: {0}".format(_codes(report)))
    if _codes(report) != ["follow_left_after_bake"] * len(_source_names()):
        raise AssertionError("rilievi inattesi: {0}".format(_codes(report)))
    return "{0} WARNING follow_left_after_bake".format(len(leftover))


def test_source_deform_left_on_flags_chain():
    """A converted source with use_deform back on: one WARNING."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj, mesh_objs=mesh_objs)
    core.add_bbone_follow_constraints(arm_obj)
    arm_obj.data.bones[FIRST_SOURCE].use_deform = True
    report = _assert_read_only(core, arm_obj, scene)
    deform = _by_code(report, "source_deform_on")
    if len(deform) != 1 or deform[0]["chains"] != [FIRST_SOURCE]:
        raise AssertionError(
            "atteso source_deform_on su {0}, trovato: {1}".format(FIRST_SOURCE, _codes(report)))
    if deform[0]["severity"] != "WARNING":
        raise AssertionError("severity WARNING attesa: {0}".format(_codes(report)))
    if len(report["findings"]) != 1:
        raise AssertionError("rilievi inattesi: {0}".format(_codes(report)))
    return "WARNING source_deform_on su {0}".format(FIRST_SOURCE)


def test_dead_curves_flag_deleted_segment():
    """Deleting a baked segment leaves curves on a bone that is gone."""
    import bpy

    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj, mesh_objs=mesh_objs)
    core.bake_segments_animation(arm_obj)
    dead_bone = "{0}{1}".format(FIRST_SOURCE, "_seg_{0:02d}".format(BBONE_SEGMENTS - 1))
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    arm_obj.data.edit_bones.remove(arm_obj.data.edit_bones[dead_bone])
    bpy.ops.object.mode_set(mode="OBJECT")
    report = _assert_read_only(core, arm_obj, scene)
    dead = _by_code(report, "dead_fcurves")
    if len(dead) != 1:
        raise AssertionError("atteso 1 rilievo dead_fcurves, trovati {0}: {1}".format(len(dead), _codes(report)))
    if dead_bone not in dead[0]["bones"]:
        raise AssertionError("{0} non nominato nel rilievo: {1}".format(dead_bone, dead[0]["bones"]))
    lod = _by_code(report, "lod_mismatch")
    if len(lod) != 1 or lod[0]["chains"] != [FIRST_SOURCE]:
        raise AssertionError(
            "atteso lod_mismatch su {0} (7 segmenti rimasti), trovato: {1}".format(FIRST_SOURCE, _codes(report)))
    if sorted(_codes(report)) != ["dead_fcurves", "lod_mismatch"]:
        raise AssertionError("rilievi inattesi: {0}".format(_codes(report)))
    return "dead_fcurves su {0} + lod_mismatch".format(dead_bone)


def test_operator_registered_read_only_healthy():
    """``btob.check_rig`` is registered, FINISHED on a fresh rig, read-only."""
    mod = _addon_module()
    import bpy

    cls = _operator_class(mod, "btob.check_rig")
    options = set(getattr(cls, "bl_options", set()))
    if not {"REGISTER", "UNDO"}.issubset(options):
        raise AssertionError("bl_options {0} senza REGISTER/UNDO".format(sorted(options)))
    scene, arm_obj, mesh_objs = build()
    _assert_operator_read_only(arm_obj)
    return "btob.check_rig FINISHED e read-only su rig fresco"


def test_operator_reports_findings_read_only():
    """``btob.check_rig`` FINISHED on a mixed rig and changes no datablock."""
    mod = _addon_module()
    core = mod.core
    scene, arm_obj, mesh_objs = build()
    core.convert_bbones_to_segments(arm_obj, bone_names=[FIRST_SOURCE])
    _assert_operator_read_only(arm_obj)
    return "btob.check_rig FINISHED e read-only su rig mezzo convertito"


def main():
    import bpy

    mod = _addon_module()
    mod.register()
    try:
        tests = [
            test_fresh_rig_is_healthy,
            test_converted_static_reports_missing_follow,
            test_converted_with_follow_is_healthy,
            test_half_converted_flags_only_converted_chain,
            test_lod_resample_reports_mismatch,
            test_baked_rig_is_healthy,
            test_baked_with_leftover_constraints_flags_each_chain,
            test_source_deform_left_on_flags_chain,
            test_dead_curves_flag_deleted_segment,
            test_operator_registered_read_only_healthy,
            test_operator_reports_findings_read_only,
        ]
        for test in tests:
            check(test.__name__, test)
    finally:
        mod.unregister()

    print("BTOB check_rig suite addon={0} blender={1}".format(
        os.path.basename(ROOT), bpy.app.version_string))
    for name, passed, detail in RESULTS:
        print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
