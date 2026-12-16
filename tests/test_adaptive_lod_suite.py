# -*- coding: utf-8 -*-
"""Adaptive level-of-detail suite for the segment budget modes of BBone to Bones.

Covers the curvature estimator (``core.estimate_chain_curvature_error``), the
three segment budget modes (``NATIVE_OR_CAP``, ``ADAPTIVE_ERROR``,
``TARGET_TOTAL_BONES``), a before/after conversion benchmark on a two-chain rig
and the pre-flight curve estimate with its redraw cache.

Usage:
    blender -b -noaudio --python tests/test_adaptive_lod_suite.py

The verdict is the LAST line of stdout:
    RISULTATO passati=X falliti=Y totale=N
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

RESULTS = []

# Segment budget modes, spelled exactly as ``core.SEGMENT_BUDGET_MODES`` so a
# rename in core shows up here as a ValueError instead of a silent pass.
NATIVE_OR_CAP = "NATIVE_OR_CAP"
ADAPTIVE_ERROR = "ADAPTIVE_ERROR"
TARGET_TOTAL_BONES = "TARGET_TOTAL_BONES"

BONE_MAX_SEGMENTS_KEY = "btob_max_segments"

NATIVE_SEGMENTS = 8
ADAPTIVE_ERROR_M = 0.002  # curvature tolerance of the adaptive mode in meters
ADAPTIVE_ERROR_MM = 1.0  # tolerance used by the conversion benchmark
TOTAL_BONE_BUDGET = 10
CURVED_PROPS = {
    "bbone_segments": NATIVE_SEGMENTS,
    "bbone_curveinx": 0.6,
    "bbone_curveoutx": -0.4,
    "bbone_easein": 1.5,
}
STRAIGHT_PROPS = {"bbone_segments": NATIVE_SEGMENTS}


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
            for key in [
                k
                for k in list(sys.modules)
                if k == pkg_name or k.startswith(pkg_name + ".")
            ]:
                del sys.modules[key]
    return importlib.import_module(pkg_name)


def _core():
    """Import the headless core package from ROOT."""
    _addon_module()
    import importlib

    return importlib.import_module("{0}.core".format(os.path.basename(ROOT)))


def _reset_scene():
    """Start from an empty factory scene with the 1..10 frame range."""
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 10
    return scene


def _build_armature(name, bone_specs):
    """Create ``name`` with one bone per spec dict (head/tail/props/deform)."""
    import bpy

    arm_data = bpy.data.armatures.new("{0}Data".format(name))
    arm_obj = bpy.data.objects.new(name, arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        for spec in bone_specs:
            edit_bone = arm_data.edit_bones.new(spec["name"])
            edit_bone.head = spec.get("head", (0.0, 0.0, 0.0))
            edit_bone.tail = spec.get("tail", (0.0, 0.0, 1.0))
            edit_bone.use_deform = bool(spec.get("deform", True))
            for key, value in spec.get("props", {}).items():
                setattr(edit_bone, key, value)
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    return arm_obj


def _make_tube(mesh_name, arm_obj, bone_name, radius=0.05, rings=9, sides=6):
    """Build a tube around ``bone_name``, fully skinned to that bone."""
    import bpy
    from mathutils import Vector

    bone = arm_obj.data.bones[bone_name]
    head = bone.head_local.copy()
    tail = bone.tail_local.copy()
    axis = tail - head
    length = axis.length
    direction = axis.normalized()
    reference = Vector((0.0, 0.0, 1.0))
    if abs(direction.dot(reference)) > 0.9:
        reference = Vector((1.0, 0.0, 0.0))
    side_a = direction.cross(reference).normalized()
    side_b = direction.cross(side_a).normalized()

    vertices = []
    for ring in range(rings):
        center = head + direction * (length * ring / float(rings - 1))
        for index in range(sides):
            angle = 2.0 * math.pi * index / float(sides)
            offset = side_a * (math.cos(angle) * radius) + side_b * (
                math.sin(angle) * radius
            )
            vertices.append(center + offset)
    faces = []
    for ring in range(rings - 1):
        for index in range(sides):
            next_index = (index + 1) % sides
            faces.append(
                (
                    ring * sides + index,
                    ring * sides + next_index,
                    (ring + 1) * sides + next_index,
                    (ring + 1) * sides + index,
                )
            )

    mesh = bpy.data.meshes.new("{0}Mesh".format(mesh_name))
    mesh.from_pydata([tuple(vertex) for vertex in vertices], [], faces)
    mesh.update()
    mesh_obj = bpy.data.objects.new(mesh_name, mesh)
    bpy.context.scene.collection.objects.link(mesh_obj)
    group = mesh_obj.vertex_groups.new(name=bone_name)
    group.add(list(range(len(vertices))), 1.0, "REPLACE")
    modifier = mesh_obj.modifiers.new("Armature", "ARMATURE")
    modifier.object = arm_obj
    return mesh_obj


def _animate_chains(arm_obj, bone_names, frames=10, sweep=0.6):
    """Key one swing per chain on frames 1..``frames`` (opposite phases)."""
    for order, bone_name in enumerate(bone_names):
        pose_bone = arm_obj.pose.bones[bone_name]
        pose_bone.rotation_mode = "XYZ"
        sign = 1.0 if order % 2 == 0 else -1.0
        for frame in range(1, frames + 1):
            phase = (frame - 1) / float(frames - 1)
            angle = sign * sweep * math.sin(phase * math.pi * 0.5)
            pose_bone.rotation_euler = (angle, 0.0, 0.0)
            pose_bone.keyframe_insert(data_path="rotation_euler", frame=frame)


def _evaluated_vertices(mesh_obj):
    """Deformed vertex coordinates of ``mesh_obj`` in object space."""
    import bpy

    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = mesh_obj.evaluated_get(depsgraph)
    return [vertex.co.copy() for vertex in evaluated.data.vertices]


def _max_vertex_error(reference, mesh_obj):
    """Largest distance between ``reference`` and the posed ``mesh_obj``."""
    current = _evaluated_vertices(mesh_obj)
    if len(current) != len(reference):
        raise RuntimeError(
            "vertex count changed on {0}: {1} != {2}".format(
                mesh_obj.name, len(current), len(reference)
            )
        )
    if not current:
        return 0.0
    return max((now - ref).length for now, ref in zip(current, reference))


def _max_error(references, meshes):
    """Worst vertex error across every mesh of the benchmark."""
    return max(_max_vertex_error(references[name], obj) for name, obj in meshes.items())


def _pose_spread(scene, meshes, first_frame=1, last_frame=10):
    """Largest vertex travel between two frames of ``scene``.

    Guards the benchmark against a bake that freezes the rig: a static pose
    would still match the frame-10 reference, so the travel is asserted apart.
    """
    import bpy

    captured = {}
    for frame in (first_frame, last_frame):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        captured[frame] = {name: _evaluated_vertices(obj) for name, obj in meshes.items()}
    return max(
        max(
            (now - start).length
            for now, start in zip(captured[last_frame][name], captured[first_frame][name])
        )
        for name in meshes
    )


class _Settings(object):
    """Stand-in for the scene settings group that ``preflight_check`` reads."""

    def __init__(self):
        self.deform_bones_only = True
        self.max_segments = 0
        self.max_influences = 4
        self.segment_budget_mode = NATIVE_OR_CAP
        self.adaptive_error_mm = 2.0
        self.target_total_bones = 60


def test_curvature_error_straight_vs_curved():
    """A straight chain costs nothing to collapse, a curved one needs segments."""
    core = _core()
    _reset_scene()
    arm_obj = _build_armature(
        "CurveRig",
        [
            {
                "name": "straight",
                "head": (0.0, 0.0, 0.0),
                "tail": (0.0, 0.0, 1.0),
                "props": dict(STRAIGHT_PROPS),
            },
            {
                "name": "curved",
                "head": (1.0, 0.0, 0.0),
                "tail": (1.0, 0.0, 1.0),
                "props": dict(CURVED_PROPS),
            },
        ],
    )
    bones = arm_obj.data.bones
    pose_bones = arm_obj.pose.bones

    straight_err = core.estimate_chain_curvature_error(
        bones["straight"], pose_bones["straight"], 2
    )
    if straight_err > 1e-9:
        raise RuntimeError(
            "straight chain should be exact at 2 chords, got {0:.12f}".format(straight_err)
        )

    errs = {}
    for count in (2, 4, 8):
        errs[count] = core.estimate_chain_curvature_error(
            bones["curved"], pose_bones["curved"], count
        )
    detail = "straight={0:.3e} curved2={1:.6f} curved4={2:.6f} curved8={3:.6f}".format(
        straight_err, errs[2], errs[4], errs[8]
    )
    if not errs[2] > errs[4]:
        raise RuntimeError("error must shrink from 2 to 4 chords ({0})".format(detail))
    if not errs[4] >= errs[8]:
        raise RuntimeError("error must not grow from 4 to 8 chords ({0})".format(detail))
    if errs[8] != 0.0:
        raise RuntimeError("native count must be exact ({0})".format(detail))
    if not errs[2] > 0.005:
        raise RuntimeError("curved chain should drift > 5 mm at 2 chords ({0})".format(detail))
    return detail


def test_resolve_native_or_cap_and_per_bone_override():
    """Cap resolution: native count, the manual cap, then the per-bone override."""
    core = _core()
    _reset_scene()
    arm_obj = _build_armature(
        "CapRig",
        [
            {
                "name": "chain",
                "head": (0.0, 0.0, 0.0),
                "tail": (0.0, 0.0, 1.0),
                "props": dict(STRAIGHT_PROPS),
            }
        ],
    )
    sources = ["chain"]

    native = core.resolve_chain_segment_counts(arm_obj, sources)
    if native.get("chain") != NATIVE_SEGMENTS:
        raise RuntimeError(
            "NATIVE_OR_CAP default should keep {0} segments, got {1}".format(
                NATIVE_SEGMENTS, native
            )
        )

    capped = core.resolve_chain_segment_counts(
        arm_obj, sources, mode=NATIVE_OR_CAP, max_segments=4
    )
    if capped.get("chain") != 4:
        raise RuntimeError("max_segments=4 was not applied, got {0}".format(capped))

    arm_obj.data.bones["chain"][BONE_MAX_SEGMENTS_KEY] = 3
    overridden = core.resolve_chain_segment_counts(
        arm_obj, sources, mode=NATIVE_OR_CAP, max_segments=4
    )
    if overridden.get("chain") != 3:
        raise RuntimeError(
            "per-bone {0}=3 should win over max_segments and the native count, got {1}".format(
                BONE_MAX_SEGMENTS_KEY, overridden
            )
        )
    return "native={0} capped=4 override=3".format(NATIVE_SEGMENTS)


def test_resolve_adaptive_error_and_target_total_bones():
    """ADAPTIVE_ERROR and TARGET_TOTAL_BONES on a straight + curved chain rig."""
    core = _core()
    _reset_scene()
    arm_obj = _build_armature(
        "BudgetRig",
        [
            {
                "name": "root_plain",
                "head": (0.0, 0.0, 0.0),
                "tail": (0.0, 0.0, 0.5),
                "props": {"bbone_segments": 1},
            },
            {
                "name": "hip_plain",
                "head": (0.0, 0.0, 0.5),
                "tail": (0.0, 0.0, 1.0),
                "props": {"bbone_segments": 1},
            },
            {
                "name": "spine_straight",
                "head": (1.0, 0.0, 0.0),
                "tail": (1.0, 0.0, 1.0),
                "props": dict(STRAIGHT_PROPS),
            },
            {
                "name": "arm_curved",
                "head": (2.0, 0.0, 0.0),
                "tail": (2.0, 0.0, 1.0),
                "props": dict(CURVED_PROPS),
            },
        ],
    )
    bones = arm_obj.data.bones
    pose_bones = arm_obj.pose.bones
    sources = ["spine_straight", "arm_curved"]

    adaptive = core.resolve_chain_segment_counts(
        arm_obj, sources, mode=ADAPTIVE_ERROR, max_error_m=ADAPTIVE_ERROR_M
    )
    if adaptive.get("spine_straight") != 2:
        raise RuntimeError(
            "straight chain should need 2 segments at {0} m, got {1}".format(
                ADAPTIVE_ERROR_M, adaptive
            )
        )
    if not adaptive.get("arm_curved", 0) > 2:
        raise RuntimeError(
            "curved chain should need more than 2 segments, got {0}".format(adaptive)
        )
    for name in sources:
        error = core.estimate_chain_curvature_error(
            bones[name], pose_bones[name], adaptive[name]
        )
        if not error <= ADAPTIVE_ERROR_M:
            raise RuntimeError(
                "adaptive count {0} for {1} drifts {2:.6f} m (> {3} m)".format(
                    adaptive[name], name, error, ADAPTIVE_ERROR_M
                )
            )

    budgeted = core.resolve_chain_segment_counts(
        arm_obj,
        sources,
        mode=TARGET_TOTAL_BONES,
        total_bone_budget=TOTAL_BONE_BUDGET,
    )
    for name in sources:
        if budgeted.get(name, 0) < 2:
            raise RuntimeError(
                "budgeted chain {0} fell below 2 segments: {1}".format(name, budgeted)
            )
    non_bendy = sum(
        1
        for bone in bones
        if bool(getattr(bone, "use_deform", True)) and bone.name not in sources
    )
    if non_bendy != 2:
        raise RuntimeError("fixture should carry 2 non-bendy deform bones, got {0}".format(non_bendy))
    total = non_bendy + sum(budgeted[name] for name in sources)
    if total > TOTAL_BONE_BUDGET:
        raise RuntimeError(
            "budget of {0} deform bones blown: {1} ({2})".format(
                TOTAL_BONE_BUDGET, total, budgeted
            )
        )
    if not budgeted["arm_curved"] > budgeted["spine_straight"]:
        raise RuntimeError(
            "curved chain should get more segments than the straight one: {0}".format(budgeted)
        )
    return "adaptive={0} budgeted={1} deform_total={2}".format(adaptive, budgeted, total)


def test_before_after_adaptive_lod_benchmark():
    """Full round trip: native conversion, revert, then the adaptive budget."""
    import bpy

    core = _core()
    scene = _reset_scene()
    arm_obj = _build_armature(
        "LodRig",
        [
            {
                "name": "spine",
                "head": (0.0, 0.0, 0.0),
                "tail": (0.0, 0.0, 1.0),
                "props": dict(STRAIGHT_PROPS),
            },
            {
                "name": "arm",
                "head": (0.8, 0.0, 0.0),
                "tail": (0.8, 0.0, 1.0),
                "props": dict(CURVED_PROPS),
            },
        ],
    )
    meshes = {
        "spine": _make_tube("spine_tube", arm_obj, "spine"),
        "arm": _make_tube("arm_tube", arm_obj, "arm"),
    }
    _animate_chains(arm_obj, ["spine", "arm"])

    scene.frame_set(10)
    bpy.context.view_layer.update()
    reference = {name: _evaluated_vertices(obj) for name, obj in meshes.items()}

    before_report = core.convert_bbones_to_segments(
        arm_obj, segment_budget_mode=NATIVE_OR_CAP
    )
    before_segs = len(before_report["created"])
    core.transfer_bbone_weights(arm_obj)
    core.bake_segments_animation(arm_obj, frame_start=1, frame_end=10)
    before_motion = _pose_spread(scene, meshes)
    scene.frame_set(10)
    before_err = _max_error(reference, meshes)

    core.revert_segments_to_bbones(arm_obj)
    after_report = core.convert_bbones_to_segments(
        arm_obj,
        segment_budget_mode=ADAPTIVE_ERROR,
        adaptive_error_mm=ADAPTIVE_ERROR_MM,
    )
    after_segs = len(after_report["created"])
    core.transfer_bbone_weights(arm_obj)
    core.bake_segments_animation(arm_obj, frame_start=1, frame_end=10)
    after_motion = _pose_spread(scene, meshes)
    scene.frame_set(10)
    after_err = _max_error(reference, meshes)

    detail = (
        "before_segs={0} after_segs={1} before_err={2:.6f} after_err={3:.6f}"
        " before_motion={4:.4f} after_motion={5:.4f}".format(
            before_segs, after_segs, before_err, after_err, before_motion, after_motion
        )
    )
    if before_segs != 16:
        raise RuntimeError("NATIVE_OR_CAP should build 16 segments ({0})".format(detail))
    if before_motion <= 0.01:
        raise RuntimeError("baked rig stopped moving before conversion ({0})".format(detail))
    if before_err > core.POSE_MATCH_MAX_ERROR:
        raise RuntimeError("native conversion drifted too far ({0})".format(detail))
    if after_segs >= before_segs:
        raise RuntimeError("adaptive budget did not shrink the rig ({0})".format(detail))
    if after_motion <= 0.01:
        raise RuntimeError("baked rig stopped moving after conversion ({0})".format(detail))
    if after_err > core.POSE_MATCH_MAX_ERROR:
        raise RuntimeError("adaptive conversion drifted too far ({0})".format(detail))
    return detail


def test_preflight_curve_err_and_cache_invalidation():
    """Pre-flight reports the curve error and every relevant change busts the cache."""
    core = _core()
    mod = _addon_module()
    scene = _reset_scene()
    arm_obj = _build_armature(
        "PreflightRig",
        [
            {
                "name": "chain",
                "head": (0.0, 0.0, 0.0),
                "tail": (0.0, 0.0, 1.0),
                "props": dict(CURVED_PROPS),
            },
            {
                "name": "anchor",
                "head": (1.0, 0.0, 0.0),
                "tail": (1.0, 0.0, 1.0),
                "props": {"bbone_segments": 1},
            },
        ],
    )
    settings = _Settings()

    mod.register()
    try:
        report = core.preflight_check(arm_obj, settings, scene)
        if "est_max_curve_err_m" not in report:
            raise RuntimeError("pre-flight report lost est_max_curve_err_m: {0}".format(sorted(report)))
        curve_err = report["est_max_curve_err_m"]
        if not isinstance(curve_err, float):
            raise RuntimeError(
                "est_max_curve_err_m should be a float, got {0}".format(type(curve_err).__name__)
            )
        if not curve_err >= 0.0:
            raise RuntimeError("est_max_curve_err_m must be >= 0, got {0}".format(curve_err))
        if "segment_budget_mode" not in report:
            raise RuntimeError("pre-flight report lost segment_budget_mode: {0}".format(sorted(report)))

        core.preflight_cache_clear()
        core.preflight_cached(arm_obj, settings, scene)
        if core.PREFLIGHT_CACHE_STATS["misses"] != 1:
            raise RuntimeError(
                "cold pre-flight should miss once, got {0}".format(dict(core.PREFLIGHT_CACHE_STATS))
            )
        hits = core.PREFLIGHT_CACHE_STATS["hits"]
        core.preflight_cached(arm_obj, settings, scene)
        if core.PREFLIGHT_CACHE_STATS["hits"] != hits + 1:
            raise RuntimeError(
                "unchanged redraw should hit the cache, got {0}".format(dict(core.PREFLIGHT_CACHE_STATS))
            )
        if core.PREFLIGHT_CACHE_STATS["misses"] != 1:
            raise RuntimeError(
                "unchanged redraw missed the cache, got {0}".format(dict(core.PREFLIGHT_CACHE_STATS))
            )

        changes = (
            (
                "segment_budget_mode",
                lambda: setattr(settings, "segment_budget_mode", ADAPTIVE_ERROR),
            ),
            ("adaptive_error_mm", lambda: setattr(settings, "adaptive_error_mm", 5.0)),
            ("target_total_bones", lambda: setattr(settings, "target_total_bones", 24)),
            (
                BONE_MAX_SEGMENTS_KEY,
                lambda: arm_obj.data.bones["chain"].__setitem__(BONE_MAX_SEGMENTS_KEY, 4),
            ),
        )
        for label, mutate in changes:
            misses = core.PREFLIGHT_CACHE_STATS["misses"]
            mutate()
            core.preflight_cached(arm_obj, settings, scene)
            now = core.PREFLIGHT_CACHE_STATS["misses"]
            if now != misses + 1:
                raise RuntimeError(
                    "changing {0} did not invalidate the cache (misses {1} -> {2})".format(
                        label, misses, now
                    )
                )
        return "curve_err={0:.6f} misses={1} hits={2}".format(
            curve_err,
            core.PREFLIGHT_CACHE_STATS["misses"],
            core.PREFLIGHT_CACHE_STATS["hits"],
        )
    finally:
        try:
            mod.unregister()
        except Exception:  # noqa: BLE001  (never mask a failing check)
            pass


def test_invalid_bone_max_segments_ignored():
    """Invalid btob_max_segments values (99, -3, 1, 'bad', True) never crash preflight."""
    core = _core()
    mod = _addon_module()
    scene = _reset_scene()
    arm_obj = _build_armature(
        "BadCapRig",
        [
            {
                "name": "chain",
                "head": (0.0, 0.0, 0.0),
                "tail": (0.0, 0.0, 1.0),
                "props": {"bbone_segments": 6, "bbone_curveinx": 0.4},
            }
        ],
    )
    settings = _Settings()
    mod.register()
    try:
        for invalid in (99, -3, 1, "bad", True):
            arm_obj.data.bones["chain"][BONE_MAX_SEGMENTS_KEY] = invalid
            report = core.preflight_check(arm_obj, settings, scene)
            if report["planned_segments"] != 6:
                raise RuntimeError(
                    "invalid {0!r} yielded planned_segments={1}, expected 6".format(
                        invalid, report["planned_segments"]
                    )
                )
            counts = core.resolve_chain_segment_counts(
                arm_obj, ["chain"], max_segments=4
            )
            if counts.get("chain") != 4:
                raise RuntimeError(
                    "invalid {0!r} did not fall back to max_segments=4: {1}".format(
                        invalid, counts
                    )
                )
        return "5 invalid btob_max_segments values ignored cleanly"
    finally:
        try:
            mod.unregister()
        except Exception:  # noqa: BLE001
            pass


def test_operators_from_edit_and_pose_modes():
    """btob.convert_all and btob.export_copy work from EDIT and POSE modes and restore mode."""
    import shutil
    import tempfile
    import bpy

    mod = _addon_module()
    mod.register()
    out_dir = tempfile.mkdtemp(prefix="btob_mode_restore_")
    try:
        for start_mode in ("EDIT", "POSE"):
            scene = _reset_scene()
            arm_obj = _build_armature(
                "ModeRig_{0}".format(start_mode),
                [
                    {
                        "name": "Bendy",
                        "head": (0.0, 0.0, 0.0),
                        "tail": (0.0, 0.0, 1.0),
                        "props": {"bbone_segments": 4, "bbone_curveinx": 0.4},
                    }
                ],
            )
            tube = _make_tube("ModeTube_{0}".format(start_mode), arm_obj, "Bendy")
            _animate_chains(arm_obj, ["Bendy"])

            settings = scene.bbone_to_bones_settings
            settings.export_preset = "GODOT"
            glb_path = os.path.join(out_dir, "mode_{0}.glb".format(start_mode.lower()))
            settings.export_path = glb_path

            bpy.context.view_layer.objects.active = arm_obj
            arm_obj.select_set(True)
            bpy.ops.object.mode_set(mode=start_mode)

            exp_result = bpy.ops.btob.export_copy()
            if exp_result != {"FINISHED"}:
                raise RuntimeError(
                    "export_copy from {0} returned {1}".format(start_mode, sorted(exp_result))
                )
            if arm_obj.mode != start_mode:
                raise RuntimeError(
                    "export_copy did not restore {0} mode (got {1})".format(
                        start_mode, arm_obj.mode
                    )
                )
            if not (os.path.isfile(glb_path) and os.path.getsize(glb_path) > 0):
                raise RuntimeError("export_copy from {0} wrote empty glb".format(start_mode))

            conv_result = bpy.ops.btob.convert_all()
            if conv_result != {"FINISHED"}:
                raise RuntimeError(
                    "convert_all from {0} returned {1}".format(start_mode, sorted(conv_result))
                )
            if arm_obj.mode != start_mode:
                raise RuntimeError(
                    "convert_all did not restore {0} mode (got {1})".format(
                        start_mode, arm_obj.mode
                    )
                )

            bpy.ops.object.mode_set(mode="OBJECT")
            seg_names = ["Bendy_seg_{0:02d}".format(i) for i in range(4)]
            for seg in seg_names:
                if seg not in arm_obj.data.bones:
                    raise RuntimeError(
                        "convert_all from {0} missing bone {1}".format(start_mode, seg)
                    )
            if not any(seg in tube.vertex_groups for seg in seg_names):
                raise RuntimeError(
                    "convert_all from {0} did not transfer segment weights".format(start_mode)
                )
            total_w = sum(
                element.weight
                for v in tube.data.vertices
                for element in v.groups
                if tube.vertex_groups[element.group].name in seg_names
            )
            if total_w <= 0.0:
                raise RuntimeError(
                    "convert_all from {0} left zero segment weight".format(start_mode)
                )
        return "EDIT and POSE modes restored and weights transferred"
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
        try:
            mod.unregister()
        except Exception:  # noqa: BLE001
            pass


def main():
    """Run every check, print the verbose report and the verdict line."""
    checks = (
        ("curvature_error_straight_vs_curved", test_curvature_error_straight_vs_curved),
        (
            "resolve_native_or_cap_and_per_bone_override",
            test_resolve_native_or_cap_and_per_bone_override,
        ),
        (
            "resolve_adaptive_error_and_target_total_bones",
            test_resolve_adaptive_error_and_target_total_bones,
        ),
        ("before_after_adaptive_lod_benchmark", test_before_after_adaptive_lod_benchmark),
        (
            "preflight_curve_err_and_cache_invalidation",
            test_preflight_curve_err_and_cache_invalidation,
        ),
        (
            "invalid_bone_max_segments_ignored",
            test_invalid_bone_max_segments_ignored,
        ),
        (
            "operators_from_edit_and_pose_modes",
            test_operators_from_edit_and_pose_modes,
        ),
    )
    for name, fn in checks:
        check(name, fn)

    failed = 0
    for name, passed, detail in RESULTS:
        print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))
        if not passed:
            failed += 1
    print(
        "RISULTATO passati={0} falliti={1} totale={2}".format(
            len(RESULTS) - failed, failed, len(RESULTS)
        )
    )
    return 0


if __name__ == "__main__":
    main()
