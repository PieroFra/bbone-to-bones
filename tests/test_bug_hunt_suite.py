# -*- coding: utf-8 -*-
"""Regression and realistic multi-chain test suite for BBone to Bones.

Covers edge cases, bug-hunt regressions, realistic multi-chain B-Bone rigs,
all 5 engine presets (FBX & glTF) with re-import checks, existing .blend
fixtures, and all 11 ``btob.*`` operators.

Usage:
    blender -b -noaudio --python tests/test_bug_hunt_suite.py

The verdict is the LAST line of stdout:
    RISULTATO passati=X falliti=Y totale=N
"""

import math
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


def _evaluated_vertices(mesh_obj):
    import bpy

    deps = bpy.context.evaluated_depsgraph_get()
    ev = mesh_obj.evaluated_get(deps)
    return [v.co.copy() for v in ev.data.vertices]


def _build_realistic_multichain_rig():
    """Realistic multi-chain rig: spine + curved arm + tentacle/tail + MCH + NLA."""
    import bpy
    from mathutils import Euler, Vector

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 20

    arm_data = bpy.data.armatures.new("CreatureArm")
    arm_obj = bpy.data.objects.new("CreatureRig", arm_data)
    scene.collection.objects.link(arm_obj)
    arm_obj.location = (0.5, -0.3, 0.2)
    arm_obj.rotation_euler = Euler((0.05, -0.04, 0.15), "XYZ")

    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    root = eb.new("Root")
    root.head = (0.0, 0.0, 0.0)
    root.tail = (0.0, 0.0, 0.4)

    spine_bones = []
    prev = root
    for i in range(3):
        b = eb.new("Spine.{0:03d}".format(i))
        b.head = (0.0, 0.0, 0.4 + i * 0.5)
        b.tail = (0.0, 0.0, 0.9 + i * 0.5)
        b.parent = prev
        b.use_connect = i > 0
        b.roll = math.radians(5.0 * i)
        spine_bones.append(b.name)
        prev = b

    arm_bones = []
    prev = eb["Spine.002"]
    for i in range(2):
        b = eb.new("Arm_L.{0:03d}".format(i))
        b.head = (0.2 + i * 0.6, 0.0, 1.8)
        b.tail = (0.8 + i * 0.6, 0.0, 1.8)
        b.parent = prev
        b.use_connect = i > 0
        b.roll = math.radians(20.0 * (i + 1))
        arm_bones.append(b.name)
        prev = b

    tail_bones = []
    prev = root
    for i in range(4):
        b = eb.new("Tail.{0:03d}".format(i))
        b.head = (0.0, -0.2 - i * 0.5, 0.4)
        b.tail = (0.0, -0.7 - i * 0.5, 0.4)
        b.parent = prev
        b.use_connect = i > 0
        b.roll = math.radians(-10.0 * i)
        tail_bones.append(b.name)
        prev = b

    mch = eb.new("MCH_TailHandle")
    mch.head = (0.0, -2.2, 0.4)
    mch.tail = (0.0, -2.7, 0.4)
    mch.parent = eb["Tail.003"]
    mch.use_connect = False

    bpy.ops.object.mode_set(mode="OBJECT")

    for name in spine_bones:
        b = arm_data.bones[name]
        b.bbone_segments = 6
        b.bbone_easein = 1.5
        b.bbone_easeout = 0.5
        b.bbone_curveinx = 0.2
    for name in arm_bones:
        b = arm_data.bones[name]
        b.bbone_segments = 8
        b.bbone_curveinx = 0.4
        b.bbone_curveinz = -0.3
        b.bbone_scalein = (0.9, 1.0, 1.2)
        b.bbone_scaleout = (1.1, 1.0, 0.85)
        b.bbone_rollin = math.radians(15.0)
        b.bbone_rollout = math.radians(-15.0)
    for name in tail_bones:
        b = arm_data.bones[name]
        b.bbone_segments = 5
        b.bbone_easein = 0.8
        b.bbone_easeout = 1.2
    mch_b = arm_data.bones["MCH_TailHandle"]
    mch_b.bbone_segments = 4
    mch_b.use_deform = False

    verts = []
    faces = []

    def add_tube(p0, p1, r, n_len, n_rad):
        base = len(verts)
        d = Vector(p1) - Vector(p0)
        perp1 = Vector((1.0, 0.0, 0.0)) if abs(d.normalized().x) < 0.9 else Vector((0.0, 1.0, 0.0))
        perp1 = (perp1 - perp1.project(d)).normalized() * r
        perp2 = d.normalized().cross(perp1).normalized() * r
        for i in range(n_len + 1):
            t = i / float(n_len)
            c = Vector(p0) + d * t
            for j in range(n_rad):
                ang = 2.0 * math.pi * j / float(n_rad)
                v = c + perp1 * math.cos(ang) + perp2 * math.sin(ang)
                verts.append((v.x, v.y, v.z))
        for i in range(n_len):
            for j in range(n_rad):
                jn = (j + 1) % n_rad
                a = base + i * n_rad + j
                b = base + i * n_rad + jn
                c = base + (i + 1) * n_rad + jn
                d_idx = base + (i + 1) * n_rad + j
                faces.append((a, b, c, d_idx))
        return range(base, len(verts))

    spine_v = add_tube((0.0, 0.0, 0.4), (0.0, 0.0, 1.85), 0.12, 18, 6)
    arm_v = add_tube((0.2, 0.0, 1.8), (1.4, 0.0, 1.8), 0.08, 12, 6)
    tail_v = add_tube((0.0, -0.2, 0.4), (0.0, -2.2, 0.4), 0.07, 20, 6)

    mdata = bpy.data.meshes.new("CreatureMeshData")
    mdata.from_pydata(verts, [], faces)
    mdata.validate()
    mdata.update()
    mesh_obj = bpy.data.objects.new("CreatureBody", mdata)
    scene.collection.objects.link(mesh_obj)
    mesh_obj.parent = arm_obj
    mod = mesh_obj.modifiers.new("Arm", "ARMATURE")
    mod.object = arm_obj

    def assign_chain(v_range, b_names, coord_fn):
        groups = {n: mesh_obj.vertex_groups.new(name=n) for n in b_names}
        for vi in v_range:
            t = coord_fn(verts[vi])
            idx = min(int(t * len(b_names)), len(b_names) - 1)
            groups[b_names[idx]].add([vi], 1.0, "REPLACE")

    assign_chain(spine_v, spine_bones, lambda p: max(0.0, min(1.0, (p[2] - 0.4) / 1.5)))
    assign_chain(arm_v, arm_bones, lambda p: max(0.0, min(1.0, (p[0] - 0.2) / 1.2)))
    assign_chain(tail_v, tail_bones, lambda p: max(0.0, min(1.0, (-0.2 - p[1]) / 2.0)))

    pin = mesh_obj.vertex_groups.new(name="ClothPin")
    pin.add(list(tail_v), 0.4, "REPLACE")

    scene.frame_set(1)
    for bname in ("Spine.000", "Arm_L.000", "Tail.000"):
        pb = arm_obj.pose.bones[bname]
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.keyframe_insert("rotation_euler", frame=1)
    arm_obj.pose.bones["Tail.000"].bbone_curveinx = 0.0
    arm_obj.pose.bones["Tail.000"].keyframe_insert("bbone_curveinx", frame=1)

    scene.frame_set(20)
    arm_obj.pose.bones["Spine.000"].rotation_euler = (0.3, 0.1, 0.0)
    arm_obj.pose.bones["Spine.000"].keyframe_insert("rotation_euler", frame=20)
    arm_obj.pose.bones["Arm_L.000"].rotation_euler = (0.0, 0.4, 0.2)
    arm_obj.pose.bones["Arm_L.000"].keyframe_insert("rotation_euler", frame=20)
    arm_obj.pose.bones["Tail.000"].rotation_euler = (0.2, 0.0, -0.3)
    arm_obj.pose.bones["Tail.000"].keyframe_insert("rotation_euler", frame=20)
    arm_obj.pose.bones["Tail.000"].bbone_curveinx = 1.0
    arm_obj.pose.bones["Tail.000"].keyframe_insert("bbone_curveinx", frame=20)

    act1 = arm_obj.animation_data.action
    act1.name = "Act_Main"

    arm_obj.animation_data.action = None
    pb_s1 = arm_obj.pose.bones["Spine.001"]
    pb_s1.rotation_mode = "XYZ"
    pb_s1.rotation_euler = (0.0, 0.0, 0.0)
    pb_s1.keyframe_insert("rotation_euler", frame=1)
    pb_s1.rotation_euler = (0.25, 0.0, 0.0)
    pb_s1.keyframe_insert("rotation_euler", frame=20)
    act2 = arm_obj.animation_data.action
    act2.name = "Act_NLA_Secondary"

    arm_obj.animation_data.action = act1
    track = arm_obj.animation_data.nla_tracks.new()
    track.name = "SecondaryTrack"
    strip = track.strips.new("StripSec", 1, act2)
    strip.frame_end = 20

    scene.frame_set(1)
    bpy.context.view_layer.update()
    return scene, arm_obj, mesh_obj


# --- Bug-hunt regression checks ---------------------------------------------


def test_selected_bones_only_convert_all_preserves_unselected():
    """Convert All with Selected Bones Only must not corrupt unconverted chain weights."""
    import bpy

    mod = _addon_module()
    _scene, arm_obj, meshes = build()
    mod.register()
    try:
        high = meshes[0]
        vg_b = high.vertex_groups.new(name="BendyB.000")
        vg_b.add([0, 1, 2], 1.0, "REPLACE")
        high.vertex_groups["BendyA.000"].remove([0, 1, 2])

        settings = bpy.context.scene.bbone_to_bones_settings
        settings.selected_bones_only = True
        bpy.context.view_layer.objects.active = arm_obj
        for pb in arm_obj.pose.bones:
            pb.select = pb.name.startswith("BendyA.")
        res = bpy.ops.btob.convert_all()
        if res != {"FINISHED"}:
            raise AssertionError("convert_all returned {0}".format(sorted(res)))
        if "BendyB.000_seg_00" in arm_obj.data.bones:
            raise AssertionError("unselected BendyB.000 was converted")
        if any(g.name.startswith("BendyB.000_seg_") for g in high.vertex_groups):
            raise AssertionError("fake BendyB.000_seg_ vertex groups created on mesh")
        vg_b_idx = high.vertex_groups["BendyB.000"].index
        for vi in (0, 1, 2):
            w = sum(el.weight for el in high.data.vertices[vi].groups if el.group == vg_b_idx)
            if abs(w - 1.0) > 1e-5:
                raise AssertionError("BendyB.000 weight lost on v[{0}]: {1}".format(vi, w))
        return "Selected Convert All kept unconverted BendyB.000 weights intact"
    finally:
        bpy.context.scene.bbone_to_bones_settings.selected_bones_only = False
        mod.unregister()


def test_selected_bones_only_transfer_weights_preserves_unselected():
    """transfer_weights with Selected Bones Only transfers only the selected converted chains."""
    import bpy

    mod = _addon_module()
    _scene, arm_obj, meshes = build()
    mod.register()
    try:
        high = meshes[0]
        vg_b = high.vertex_groups.new(name="BendyB.000")
        vg_b.add([0, 1, 2], 1.0, "REPLACE")
        high.vertex_groups["BendyA.000"].remove([0, 1, 2])

        mod.core.convert_bbones_to_segments(arm_obj)
        settings = bpy.context.scene.bbone_to_bones_settings
        settings.selected_bones_only = True
        bpy.context.view_layer.objects.active = arm_obj
        for pb in arm_obj.pose.bones:
            pb.select = pb.name.startswith("BendyA.")
        res = bpy.ops.btob.transfer_weights()
        if res != {"FINISHED"}:
            raise AssertionError("transfer_weights returned {0}".format(sorted(res)))
        if any(g.name.startswith("BendyB.000_seg_") for g in high.vertex_groups):
            raise AssertionError("unselected BendyB.000 weights were transferred")
        vg_b_idx = high.vertex_groups["BendyB.000"].index
        for vi in (0, 1, 2):
            w = sum(el.weight for el in high.data.vertices[vi].groups if el.group == vg_b_idx)
            if abs(w - 1.0) > 1e-5:
                raise AssertionError("BendyB.000 weight altered on v[{0}]: {1}".format(vi, w))
        return "Selected transfer_weights kept BendyB.000 untouched"
    finally:
        bpy.context.scene.bbone_to_bones_settings.selected_bones_only = False
        mod.unregister()


def test_partial_revert_parent_keeps_child_chain_parented():
    """Reverting BendyA.000 while BendyA.001 stays converted must parent BendyA.001_seg_00 to BendyA.000."""
    core = _core()
    _scene, arm_obj, _meshes = build()
    core.convert_bbones_to_segments(arm_obj)
    core.revert_segments_to_bbones(arm_obj, bone_names=["BendyA.000"])
    child_seg = arm_obj.data.bones.get("BendyA.001_seg_00")
    if child_seg is None:
        raise AssertionError("BendyA.001_seg_00 missing")
    parent_name = getattr(child_seg.parent, "name", None)
    if parent_name != "BendyA.000":
        raise AssertionError("BendyA.001_seg_00.parent = {0!r}, expected 'BendyA.000'".format(parent_name))
    return "partial revert keeps child segment chain parented to BendyA.000"


def test_bake_all_actions_isolates_pose_and_nla():
    """bake_all_actions must not bleed pose transforms from Act_Main into Act_NLA_Secondary."""
    import bpy

    core = _core()
    scene, arm_obj, mesh_obj = _build_realistic_multichain_rig()
    act1 = bpy.data.actions["Act_Main"]
    act2 = bpy.data.actions["Act_NLA_Secondary"]

    # Record expected pose when Act_NLA_Secondary plays alone (NLA muted)
    arm_obj.animation_data.nla_tracks["SecondaryTrack"].mute = True
    arm_obj.animation_data.action = act2
    scene.frame_set(20)
    bpy.context.view_layer.update()
    expected_act2_v = _evaluated_vertices(mesh_obj)

    # Restore initial scene state (Act_Main active, SecondaryTrack unmuted)
    for pb in arm_obj.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)
        pb.bbone_curveinx = 0.0
    arm_obj.animation_data.action = act1
    arm_obj.animation_data.nla_tracks["SecondaryTrack"].mute = False
    scene.frame_set(1)
    bpy.context.view_layer.update()

    # Test export_copy non-destructive + isolated bake first
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "nla_copy.glb")
        rep = core.export_copy(arm_obj, out, preset="GODOT", bake_all_actions=True)
        if not os.path.isfile(out) or os.path.getsize(out) == 0:
            raise AssertionError("export_copy produced no file")
        if len(rep.get("actions_baked", ())) != 2:
            raise AssertionError("expected 2 actions baked, got {0}".format(rep.get("actions_baked")))

    # Now test in-place convert + transfer + bake_all_actions
    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj)
    core.bake_segments_animation(arm_obj, bake_all_actions=True)

    arm_obj.animation_data.nla_tracks["SecondaryTrack"].mute = True
    core.assign_armature_action(arm_obj, act2)
    scene.frame_set(20)
    bpy.context.view_layer.update()
    actual_act2_v = _evaluated_vertices(mesh_obj)
    # Check Tail & Arm_L vertices (unkeyed in Act_NLA_Secondary, keyed in Act_Main):
    # any pose bleed from Act_Main would move them by decimeters (was 0.716 m).
    tail_arm_indices = [
        v.index for v in mesh_obj.data.vertices
        if any(
            mesh_obj.vertex_groups[el.group].name.startswith(("Tail.", "Arm_L."))
            for el in v.groups
        )
    ]
    if not tail_arm_indices:
        raise AssertionError("missing Tail/Arm_L vertices for isolation check")
    max_bleed = max(
        (expected_act2_v[i] - actual_act2_v[i]).length for i in tail_arm_indices
    )
    if max_bleed >= core.POSE_MATCH_MAX_ERROR:
        raise AssertionError(
            "Act_NLA_Secondary pose bleed error {0:.3e} >= {1:.1e}".format(
                max_bleed, core.POSE_MATCH_MAX_ERROR
            )
        )
    return "Act_NLA_Secondary isolated (unkeyed chains bleed={0:.2e} m)".format(max_bleed)


def test_export_copy_empty_and_zero_bbone_armature():
    """export_copy on empty and 0-bbone armatures succeeds with zero leaked datablocks."""
    import bpy

    core = _core()
    for kind in ("empty", "plain"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        arm_data = bpy.data.armatures.new("EdgeArm")
        arm_obj = bpy.data.objects.new("EdgeArm", arm_data)
        bpy.context.scene.collection.objects.link(arm_obj)
        bpy.context.view_layer.objects.active = arm_obj
        if kind == "plain":
            bpy.ops.object.mode_set(mode="EDIT")
            b = arm_data.edit_bones.new("PlainBone")
            b.head = (0.0, 0.0, 0.0)
            b.tail = (0.0, 0.0, 1.0)
            bpy.ops.object.mode_set(mode="OBJECT")
        before = (len(bpy.data.objects), len(bpy.data.armatures), len(bpy.data.actions))
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "{0}.glb".format(kind))
            core.export_copy(arm_obj, out, preset="GODOT")
            if not os.path.isfile(out):
                raise AssertionError("{0}: export_copy produced no file".format(kind))
        after = (len(bpy.data.objects), len(bpy.data.armatures), len(bpy.data.actions))
        if after != before:
            raise AssertionError("{0}: leaked datablocks {1} -> {2}".format(kind, before, after))
    return "empty and plain armatures export_copy cleanly with zero leaks"


def test_export_rig_multi_scene_isolation():
    """Meshes in another Scene referencing the armature must not crash export_rig/export_copy."""
    import bpy

    mod = _addon_module()
    scene1, arm_obj, _meshes = build()
    mod.register()
    try:
        scene2 = bpy.data.scenes.new("Scene2")
        mdata = bpy.data.meshes.new("OtherMesh")
        mdata.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        other = bpy.data.objects.new("OtherSceneMesh", mdata)
        scene2.collection.objects.link(other)
        m = other.modifiers.new("Arm", "ARMATURE")
        m.object = arm_obj

        bpy.context.view_layer.objects.active = arm_obj
        mod.core.convert_bbones_to_segments(arm_obj)
        settings = scene1.bbone_to_bones_settings
        with tempfile.TemporaryDirectory() as td:
            settings.export_preset = "GODOT"
            settings.export_path = os.path.join(td, "ms.glb")
            r1 = bpy.ops.btob.export_rig()
            r2 = bpy.ops.btob.export_copy()
            if r1 != {"FINISHED"} or r2 != {"FINISHED"}:
                raise AssertionError("multi-scene export failed: {0}, {1}".format(r1, r2))
        return "multi-scene export_rig & export_copy finished cleanly"
    finally:
        mod.unregister()


def test_long_bone_name_and_zero_length_clean_error():
    """Overlong bone names (>63 bytes with _seg_XX) and zero-length bones fail cleanly before Edit Mode."""
    import bpy

    core = _core()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    arm_data = bpy.data.armatures.new("EdgeArm")
    arm_obj = bpy.data.objects.new("EdgeArm", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    b = arm_data.edit_bones.new("B" * 58)
    b.head = (0.0, 0.0, 0.0)
    b.tail = (0.0, 0.0, 1.0)
    b.bbone_segments = 4
    bpy.ops.object.mode_set(mode="OBJECT")

    before_count = len(arm_obj.data.bones)
    try:
        core.convert_bbones_to_segments(arm_obj)
    except ValueError as exc:
        if "63" not in str(exc) and "long" not in str(exc).lower():
            raise AssertionError("unexpected ValueError for long name: {0}".format(exc))
    else:
        raise AssertionError("long bone name should raise ValueError")
    if arm_obj.mode != "OBJECT" or len(arm_obj.data.bones) != before_count:
        raise AssertionError("long bone name left rig in dirty state")

    # Degenerate zero bbone scale check (must fail cleanly before Edit Mode)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    arm_data2 = bpy.data.armatures.new("ZeroScaleArm")
    arm_obj2 = bpy.data.objects.new("ZeroScaleArm", arm_data2)
    bpy.context.scene.collection.objects.link(arm_obj2)
    bpy.context.view_layer.objects.active = arm_obj2
    bpy.ops.object.mode_set(mode="EDIT")
    bz = arm_data2.edit_bones.new("DegenerateBone")
    bz.head = (0.0, 0.0, 0.0)
    bz.tail = (0.0, 0.0, 1.0)
    bz.bbone_segments = 4
    bpy.ops.object.mode_set(mode="OBJECT")
    arm_data2.bones["DegenerateBone"].bbone_scalein = (0.0, 1.0, 0.0)
    before2 = len(arm_obj2.data.bones)
    try:
        core.convert_bbones_to_segments(arm_obj2)
    except ValueError as exc:
        if "degenerate" not in str(exc).lower():
            raise AssertionError("unexpected ValueError for zero scale: {0}".format(exc))
    else:
        raise AssertionError("degenerate zero-scale bbone should raise ValueError")
    if arm_obj2.mode != "OBJECT" or len(arm_obj2.data.bones) != before2:
        raise AssertionError("zero-scale error left rig in dirty state")
    return "overlong bone name and degenerate zero-scale bbone raise clean ValueError"


def test_realistic_multichain_rig_full_pipeline():
    """Realistic multi-chain rig: spine + curved arm + tail + ClothPin + MCH + revert."""
    import bpy

    mod = _addon_module()
    scene, arm_obj, mesh_obj = _build_realistic_multichain_rig()
    mod.register()
    try:
        arm_obj.animation_data.nla_tracks["SecondaryTrack"].mute = True
        scene.frame_set(20)
        bpy.context.view_layer.update()
        before_20 = _evaluated_vertices(mesh_obj)

        scene.frame_set(1)
        bpy.context.view_layer.objects.active = arm_obj
        res = bpy.ops.btob.convert_all()
        if res != {"FINISHED"}:
            raise AssertionError("convert_all returned {0}".format(sorted(res)))

        if "MCH_TailHandle_seg_00" in arm_obj.data.bones:
            raise AssertionError("non-deform MCH_TailHandle converted with deform_bones_only=True")

        pin_idx = mesh_obj.vertex_groups["ClothPin"].index
        pin_weights = [
            el.weight for v in mesh_obj.data.vertices for el in v.groups if el.group == pin_idx
        ]
        if not pin_weights or any(abs(w - 0.4) > 1e-5 for w in pin_weights):
            raise AssertionError("ClothPin non-deform weights altered")

        chk = mod.core.check_rig(arm_obj, scene)
        if not chk["healthy"]:
            raise AssertionError("converted realistic rig unhealthy: {0}".format(chk["findings"]))

        scene.frame_set(20)
        bpy.context.view_layer.update()
        after_20 = _evaluated_vertices(mesh_obj)
        max_err = max((a - b).length for a, b in zip(before_20, after_20))
        if max_err >= mod.core.POSE_MATCH_MAX_ERROR:
            raise AssertionError("realistic rig pose error {0:.3e} >= 1e-3".format(max_err))

        rev = bpy.ops.btob.revert_to_bbones()
        if rev != {"FINISHED"}:
            raise AssertionError("revert_to_bbones returned {0}".format(sorted(rev)))
        if any("_seg_" in b.name for b in arm_obj.data.bones):
            raise AssertionError("segment bones left after revert")
        return "realistic multichain rig error={0:.2e} m, ClothPin & MCH preserved, clean revert".format(max_err)
    finally:
        mod.unregister()


def test_all_5_presets_export_and_reimport():
    """All 5 engine presets export valid files that reimport with deform-only bones and 0 leaf bones."""
    import bpy

    mod = _addon_module()
    for preset, ext in (
        ("UNITY", ".fbx"),
        ("UNITY_GLTF", ".glb"),
        ("UNREAL", ".fbx"),
        ("UNREAL_GLTF", ".glb"),
        ("GODOT", ".glb"),
    ):
        _scene, arm_obj, meshes = build()
        mod.register()
        try:
            # Enable preserve volume on BodyHigh to test disable_preserve_volume toggle
            arm_mod = next(m for m in meshes[0].modifiers if m.type == "ARMATURE")
            arm_mod.use_deform_preserve_volume = True
            bpy.context.view_layer.objects.active = arm_obj
            bpy.ops.btob.convert_all()
            settings = bpy.context.scene.bbone_to_bones_settings
            settings.export_preset = preset
            settings.disable_preserve_volume = True
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "preset_{0}{1}".format(preset, ext))
                settings.export_path = path
                res = bpy.ops.btob.export_rig()
                if res != {"FINISHED"}:
                    raise AssertionError("{0} export_rig returned {1}".format(preset, sorted(res)))
                if arm_mod.use_deform_preserve_volume:
                    raise AssertionError("{0}: preserve_volume not disabled".format(preset))
                if not os.path.isfile(path) or os.path.getsize(path) == 0:
                    raise AssertionError("{0}: output missing".format(preset))
                bpy.ops.wm.read_factory_settings(use_empty=True)
                if ext == ".fbx":
                    bpy.ops.import_scene.fbx(filepath=path)
                else:
                    bpy.ops.import_scene.gltf(filepath=path)
                imp_arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
                if not imp_arms:
                    raise AssertionError("{0}: no armature on reimport".format(preset))
                bones = imp_arms[0].data.bones
                if any(b.name.startswith("Bendy") and "_seg_" not in b.name for b in bones):
                    raise AssertionError("{0}: non-deform source bone leaked".format(preset))
                if any(b.name.endswith("_end") for b in bones):
                    raise AssertionError("{0}: leaf bone leaked".format(preset))
        finally:
            try:
                mod.unregister()
            except Exception:
                pass
    return "all 5 presets (UNITY, UNITY_GLTF, UNREAL, UNREAL_GLTF, GODOT) reimported clean"


def test_all_fixtures_smoke_roundtrip():
    """Existing .blend fixtures (fixture, compat_v021, compat_v030, demo_scene) pass full roundtrip."""
    import bpy

    mod = _addon_module()
    fixtures = [
        os.path.join(ROOT, "tests", "fixture.blend"),
        os.path.join(ROOT, "tests", "fixtures", "compat_v021.blend"),
        os.path.join(ROOT, "tests", "fixtures", "compat_v030.blend"),
        os.path.join(ROOT, "_esperimenti", "demo", "demo_scene.blend"),
    ]
    checked = 0
    for fpath in fixtures:
        if not os.path.isfile(fpath):
            continue
        bpy.ops.wm.open_mainfile(filepath=fpath)
        mod.register()
        try:
            arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
            if arm is None:
                continue
            bpy.context.view_layer.objects.active = arm
            arm.select_set(True)
            settings = bpy.context.scene.bbone_to_bones_settings
            with tempfile.TemporaryDirectory() as td:
                settings.export_preset = "GODOT"
                settings.export_path = os.path.join(td, "fix_copy.glb")
                if bpy.ops.btob.export_copy() != {"FINISHED"}:
                    raise AssertionError("{0}: export_copy failed".format(os.path.basename(fpath)))
            if bpy.ops.btob.convert_all() != {"FINISHED"}:
                raise AssertionError("{0}: convert_all failed".format(os.path.basename(fpath)))
            if not mod.core.check_rig(arm, bpy.context.scene)["healthy"]:
                raise AssertionError("{0}: unhealthy after convert_all".format(os.path.basename(fpath)))
            if bpy.ops.btob.revert_to_bbones() != {"FINISHED"}:
                raise AssertionError("{0}: revert_to_bbones failed".format(os.path.basename(fpath)))
            checked += 1
        finally:
            mod.unregister()
    if checked < 3:
        raise AssertionError("expected >= 3 fixtures checked, got {0}".format(checked))
    return "{0} .blend fixtures passed full convert_all -> export_copy -> revert".format(checked)


def test_empty_and_zero_bbone_all_11_operators():
    """All 11 operators behave cleanly (FINISHED or clean error) on empty and 0-bbone armatures."""
    import bpy

    mod = _addon_module()
    for kind in ("empty", "plain"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        mod.register()
        try:
            arm_data = bpy.data.armatures.new("TestArm")
            arm_obj = bpy.data.objects.new("TestArm", arm_data)
            bpy.context.scene.collection.objects.link(arm_obj)
            bpy.context.view_layer.objects.active = arm_obj
            if kind == "plain":
                bpy.ops.object.mode_set(mode="EDIT")
                b = arm_data.edit_bones.new("PlainBone")
                b.head = (0.0, 0.0, 0.0)
                b.tail = (0.0, 0.0, 1.0)
                bpy.ops.object.mode_set(mode="OBJECT")

            settings = bpy.context.scene.bbone_to_bones_settings
            for op_name in (
                "check_rig", "convert_segments", "convert_all", "revert_to_bbones",
                "transfer_weights", "limit_influences", "add_constraints",
                "remove_constraints", "bake_animation",
            ):
                try:
                    getattr(bpy.ops.btob, op_name)()
                except RuntimeError:
                    pass
            with tempfile.TemporaryDirectory() as td:
                settings.export_preset = "GODOT"
                for op_name in ("export_rig", "export_copy"):
                    settings.export_path = os.path.join(td, "{0}_{1}.glb".format(kind, op_name))
                    res = getattr(bpy.ops.btob, op_name)()
                    if res != {"FINISHED"}:
                        raise AssertionError("{0} {1} returned {2}".format(kind, op_name, sorted(res)))
        finally:
            mod.unregister()
    return "all 11 operators clean on empty and 0-bbone armatures"


def test_lod_preserve_volume_and_half_converted_check():
    """Max Segments LOD cap, Preserve Volume on/off, and half-converted check_rig."""
    import bpy

    mod = _addon_module()
    _scene, arm_obj, meshes = build()
    mod.register()
    try:
        arm_mod = next(m for m in meshes[0].modifiers if m.type == "ARMATURE")
        arm_mod.use_deform_preserve_volume = True

        settings = bpy.context.scene.bbone_to_bones_settings
        settings.max_segments = 4
        settings.selected_bones_only = True
        bpy.context.view_layer.objects.active = arm_obj
        for pb in arm_obj.pose.bones:
            pb.select = pb.name.startswith("BendyA.")
        if bpy.ops.btob.convert_segments() != {"FINISHED"}:
            raise AssertionError("convert_segments LOD failed")
        if sum(1 for b in arm_obj.data.bones if "_seg_" in b.name) != 4 * 4:
            raise AssertionError("expected 16 segments for Chain A with max_segments=4")

        chk = mod.core.check_rig(arm_obj, bpy.context.scene)
        codes = {f["code"] for f in chk["findings"]}
        if "lod_mismatch" not in codes or "mesh_missing_segment_groups" not in codes:
            raise AssertionError("half-converted LOD check_rig missing findings: {0}".format(codes))
        if bpy.ops.btob.check_rig() != {"FINISHED"}:
            raise AssertionError("btob.check_rig failed")

        # Keep Preserve Volume ON when disable_preserve_volume=False
        settings.disable_preserve_volume = False
        settings.export_preset = "GODOT"
        with tempfile.TemporaryDirectory() as td:
            settings.export_path = os.path.join(td, "pv_keep.glb")
            if bpy.ops.btob.export_rig() != {"FINISHED"}:
                raise AssertionError("export_rig failed")
            if not arm_mod.use_deform_preserve_volume:
                raise AssertionError("Preserve Volume turned off despite disable_preserve_volume=False")
            settings.disable_preserve_volume = True
            settings.export_path = os.path.join(td, "pv_off.glb")
            if bpy.ops.btob.export_rig() != {"FINISHED"}:
                raise AssertionError("export_rig failed")
            if arm_mod.use_deform_preserve_volume:
                raise AssertionError("Preserve Volume stayed on with disable_preserve_volume=True")
        return "LOD cap=4, half-converted check_rig, and Preserve Volume on/off verified"
    finally:
        settings = bpy.context.scene.bbone_to_bones_settings
        settings.max_segments = 0
        settings.selected_bones_only = False
        settings.disable_preserve_volume = True
        mod.unregister()


def main():
    import bpy

    tests = [
        test_selected_bones_only_convert_all_preserves_unselected,
        test_selected_bones_only_transfer_weights_preserves_unselected,
        test_partial_revert_parent_keeps_child_chain_parented,
        test_bake_all_actions_isolates_pose_and_nla,
        test_export_copy_empty_and_zero_bbone_armature,
        test_export_rig_multi_scene_isolation,
        test_long_bone_name_and_zero_length_clean_error,
        test_realistic_multichain_rig_full_pipeline,
        test_all_5_presets_export_and_reimport,
        test_all_fixtures_smoke_roundtrip,
        test_empty_and_zero_bbone_all_11_operators,
        test_lod_preserve_volume_and_half_converted_check,
    ]
    for test in tests:
        check(test.__name__, test)

    print("BTOB bug hunt suite addon={0} blender={1}".format(
        os.path.basename(ROOT), bpy.app.version_string
    ))
    for name, passed, detail in RESULTS:
        print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
