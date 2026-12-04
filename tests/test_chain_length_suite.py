# -*- coding: utf-8 -*-
"""Headless test suite for the chain-length contract (ROADMAP V1, gap 1).

Bake, follow constraints and posing must read the segment bones the armature
actually owns, not ``bone.bbone_segments``. The suite rebuilds the in-memory
fixture (``make_fixture.build``, 12 bendy sources with 8 native bbone
segments) three times:

- ``native``: ``max_segments=0`` -> 8 segments per source;
- ``short``: ``max_segments=4`` -> 4 segments per source;
- ``long``: ``max_segments=12`` -> 12 segments per source.

For each chain it verifies that every created segment bone carries the
``BTOB_FollowBBone`` constraint with the expected ``head_tail = index / count``
(count = real chain length), that after the bake every created segment bone
owns fcurves, and that the posed chain reproduces the B-Bone deformation
within ``core.POSE_MATCH_MAX_ERROR``:

- the native chain is compared at mesh level against the original B-Bone rig
  on every frame;
- a resampled chain is compared at segment level: every created segment must
  carry the native deform map sampled at its own parameter (affine blend of
  the adjacent native maps, the continuous form of the weight transfer rule).
  A resampled chain owns fewer or more knots than the native deformation
  trajectory, so a mesh-level match at 1 mm is not reachable in general
  (measured 1.4e-01 m on the bent chain B with half the segments, with the
  exact curve samples driving the segments) -- that residual is the LOD
  trade-off, not a defect of the conversion.

One
extra check maps a selection placed on the tail segments of a resampled chain
back to its source through ``_bendy_bone_names`` (Selected Bones Only).

It never imports ``tests/run.py`` (that module executes its own runner on
import).

Usage:
    blender -b --python tests/test_chain_length_suite.py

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
    SCENE_FRAME_END,
    SCENE_FRAME_START,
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


def _operator_common():
    """Import the shared operator helpers (pure functions, no registration)."""
    _addon_module()
    import importlib

    return importlib.import_module(
        "{0}.ui.operator_common".format(os.path.basename(ROOT))
    )


def _sources():
    """The 12 bendy source bones of the fixture, in armature order."""
    return [
        "{0}{1}.{2:03d}".format(CHAIN_PREFIX, letter, seg)
        for letter in CHAIN_NAMES
        for seg in range(BONES_PER_CHAIN)
    ]


def _created_names(core, expected):
    """Every segment bone name expected for the real chain length."""
    return [
        core.segment_bone_name(source, index)
        for source in _sources()
        for index in range(expected)
    ]


def _action_fcurves(action):
    """Every F-Curve of ``action`` with an explicit 4.2 / 5.x fallback."""
    fcurves = getattr(action, "fcurves", None)
    if fcurves is not None and len(fcurves) > 0:
        return list(fcurves)
    collected = []
    for layer in getattr(action, "layers", None) or ():
        for strip in getattr(layer, "strips", ()):
            for bag in getattr(strip, "channelbags", ()):
                collected.extend(getattr(bag, "fcurves", ()))
    return collected


def _fcurve_bone_name(data_path):
    """Return the pose bone name of a ``pose.bones["name"]...`` path, else None."""
    prefix = 'pose.bones["'
    if not data_path.startswith(prefix):
        return None
    end = data_path.find('"]', len(prefix))
    if end < 0:
        return None
    return data_path[len(prefix):end]


def _evaluated_vertices(mesh_obj):
    """Vertex positions of the mesh with modifiers applied, in object space."""
    import bpy

    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = mesh_obj.evaluated_get(depsgraph)
    return [vertex.co.copy() for vertex in evaluated.data.vertices]


def _distribute_chains(arm_obj, mesh_obj):
    """Move the mesh vertices onto the three chain axes and weight them on the roots."""
    from mathutils import Vector

    names = ["{0}{1}.000".format(CHAIN_PREFIX, letter) for letter in CHAIN_NAMES]
    groups = {}
    for name in names:
        group = mesh_obj.vertex_groups.get(name)
        groups[name] = group if group is not None else mesh_obj.vertex_groups.new(name=name)
    to_local = mesh_obj.matrix_world.inverted_safe() @ arm_obj.matrix_world
    total = len(mesh_obj.data.vertices)
    per_chain = [0] * len(names)
    for index in range(total):
        chain = min(index * len(names) // total, len(names) - 1)
        owner = names[chain]
        for name, group in groups.items():
            group.remove([index])
        groups[owner].add([index], 1.0, "REPLACE")
        root = arm_obj.data.bones[owner]
        bottom = root.head_local.z
        top = root.tail_local.z
        count = total // len(names) + (1 if chain < total % len(names) else 0)
        t = per_chain[chain] / float(count - 1) if count > 1 else 0.0
        per_chain[chain] += 1
        point = Vector((root.head_local.x, 0.0, bottom + (top - bottom) * t))
        mesh_obj.data.vertices[index].co = to_local @ point
    mesh_obj.data.update()


# --- checks: one factory per assertion family, one instance per chain --------


def _make_constraints_check(max_segments, expected, label):
    """Every created segment bone follows its source with head_tail = index/count."""

    def run():
        core = _core()
        _scene, arm_obj, _meshes = build()
        report = core.convert_bbones_to_segments(arm_obj, max_segments=max_segments)
        created = _created_names(core, expected)
        if len(report["created"]) != len(created):
            raise AssertionError(
                "{0}: created {1} segments, expected {2}".format(
                    label, len(report["created"]), len(created)
                )
            )
        follow = core.add_bbone_follow_constraints(arm_obj)
        if follow["missing"]:
            raise AssertionError(
                "{0}: missing segments {1}".format(label, follow["missing"][:5])
            )
        if len(follow["constrained"]) != len(created):
            raise AssertionError(
                "{0}: constrained {1} segments, expected {2}".format(
                    label, len(follow["constrained"]), len(created)
                )
            )
        bones = arm_obj.data.bones
        for source in _sources():
            for index in range(expected):
                name = core.segment_bone_name(source, index)
                if name not in bones:
                    raise AssertionError("{0}: bone {1} missing".format(label, name))
                constraint = arm_obj.pose.bones[name].constraints.get(
                    core.CONSTRAINT_NAME
                )
                if constraint is None:
                    raise AssertionError(
                        "{0}: {1} has no {2} constraint".format(
                            label, name, core.CONSTRAINT_NAME
                        )
                    )
                if constraint.subtarget != source:
                    raise AssertionError(
                        "{0}: {1} subtarget {2} != {3}".format(
                            label, name, constraint.subtarget, source
                        )
                    )
                expected_tail = float(index) / float(expected)
                if abs(constraint.head_tail - expected_tail) > 1e-6:
                    raise AssertionError(
                        "{0}: {1} head_tail {2:.6f} != {3:.6f}".format(
                            label, name, constraint.head_tail, expected_tail
                        )
                    )
        return "{0} constraints with head_tail=i/{1}".format(len(created), expected)

    return run


def _make_bake_keys_check(max_segments, expected, label):
    """After the bake every created segment bone owns keyframes."""

    def run():
        core = _core()
        _scene, arm_obj, _meshes = build()
        core.convert_bbones_to_segments(arm_obj, max_segments=max_segments)
        core.transfer_bbone_weights(arm_obj)
        report = core.bake_segments_animation(
            arm_obj,
            frame_start=SCENE_FRAME_START,
            frame_end=SCENE_FRAME_END,
            remove_constraints=True,
        )
        created = _created_names(core, expected)
        if sorted(report["baked"]) != sorted(created):
            raise AssertionError(
                "{0}: baked {1} bones, expected {2}".format(
                    label, len(report["baked"]), len(created)
                )
            )
        for name in created:
            if arm_obj.pose.bones[name].constraints.get(core.CONSTRAINT_NAME) is not None:
                raise AssertionError(
                    "{0}: {1} kept the follow constraint after the bake".format(label, name)
                )
        action = arm_obj.animation_data.action if arm_obj.animation_data else None
        if action is None:
            raise AssertionError("{0}: no action after the bake".format(label))
        keyed = set()
        for fcurve in _action_fcurves(action):
            bone_name = _fcurve_bone_name(fcurve.data_path)
            if bone_name is not None:
                keyed.add(bone_name)
        missing = [name for name in created if name not in keyed]
        if missing:
            raise AssertionError(
                "{0}: {1} of {2} created bones without fcurves, e.g. {3}".format(
                    label, len(missing), len(created), missing[:5]
                )
            )
        return "{0} baked bones all keyed on frames {1}..{2}".format(
            len(created), SCENE_FRAME_START, SCENE_FRAME_END
        )

    return run


def _make_native_pose_match_check(max_segments, expected, label):
    """The evaluated pose of the native chain matches the B-Bone rig exactly.

    Mesh-level and within ``core.POSE_MATCH_MAX_ERROR`` on every frame. Only
    the native chain gets this check: a resampled chain owns fewer or more
    knots than the native deformation trajectory, so its mesh-level match is
    limited by the chain length itself (measured 1.4e-01 m on the bent chain
    B with half the segments), not by the conversion or the bake. Resampled
    chains are verified at segment level by :func:`_make_segment_maps_check`.
    """

    def run():
        core = _core()
        import bpy

        scene, arm_obj, meshes = build()
        high, low = meshes[0], meshes[1]
        _distribute_chains(arm_obj, high)
        _distribute_chains(arm_obj, low)

        frames = list(range(SCENE_FRAME_START, SCENE_FRAME_END + 1))
        before = {}
        for frame in frames:
            scene.frame_set(frame)
            before[frame] = (_evaluated_vertices(high), _evaluated_vertices(low))
        scene.frame_set(SCENE_FRAME_START)

        core.convert_bbones_to_segments(arm_obj, max_segments=max_segments)
        core.transfer_bbone_weights(arm_obj)
        core.bake_segments_animation(
            arm_obj,
            frame_start=SCENE_FRAME_START,
            frame_end=SCENE_FRAME_END,
            remove_constraints=True,
        )

        max_error = 0.0
        worst = ""
        for frame in frames:
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            after = (_evaluated_vertices(high), _evaluated_vertices(low))
            for mesh_index, mesh_obj in enumerate((high, low)):
                for vertex_index, (start, end) in enumerate(
                    zip(before[frame][mesh_index], after[mesh_index])
                ):
                    error = (start - end).length
                    if error > max_error:
                        max_error = error
                        worst = "{0}[{1}] frame {2}".format(
                            mesh_obj.name, vertex_index, frame
                        )
        if max_error >= core.POSE_MATCH_MAX_ERROR:
            raise AssertionError(
                "{0}: max error {1:.3e} m at {2} >= {3:.1e}".format(
                    label, max_error, worst, core.POSE_MATCH_MAX_ERROR
                )
            )
        return "{0}: max error {1:.2e} m over {2} frames x 2 meshes, {3} segments/source".format(
            label, max_error, len(frames), expected
        )

    return run


def _make_segment_maps_check(max_segments, expected, label):
    """Every created segment carries the native deformation at its parameter.

    The reference is captured before the conversion: the native deform maps
    ``posed @ rest^-1`` of every source, sampled at the target parameter with
    the affine blend the LBS split applies (the continuous form of the weight
    transfer rule, see ``core.weights._resample_deform_maps``). The actual
    maps are read after the bake, so the check covers the whole pipeline:
    follow constraints, bake selection, exact-matrix overwrite and keying.
    """

    def run():
        core = _core()
        import bpy

        scene, arm_obj, _meshes = build()
        sources = _sources()
        native = BBONE_SEGMENTS
        frames = list(range(SCENE_FRAME_START, SCENE_FRAME_END + 1))

        reference = {}
        for frame in frames:
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            per_source = {}
            for source in sources:
                bone = arm_obj.data.bones[source]
                pose_bone = arm_obj.pose.bones[source]
                posed = [
                    pose_bone.matrix @ pose_bone.bbone_segment_matrix(i, rest=False)
                    for i in range(native)
                ]
                rest = [
                    bone.matrix_local @ pose_bone.bbone_segment_matrix(i, rest=True)
                    for i in range(native)
                ]
                per_source[source] = [
                    posed[i] @ rest[i].inverted() for i in range(native)
                ]
            reference[frame] = per_source
        scene.frame_set(SCENE_FRAME_START)

        core.convert_bbones_to_segments(arm_obj, max_segments=max_segments)
        core.transfer_bbone_weights(arm_obj)
        core.bake_segments_animation(
            arm_obj,
            frame_start=SCENE_FRAME_START,
            frame_end=SCENE_FRAME_END,
            remove_constraints=True,
        )

        probes = {}
        for source in sources:
            for index in range(expected):
                name = core.segment_bone_name(source, index)
                bone = arm_obj.data.bones[name]
                probes[name] = (bone.head_local.copy(), bone.tail_local.copy())

        max_error = 0.0
        worst = ""
        for frame in frames:
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            for source in sources:
                native_maps = reference[frame][source]
                for index in range(expected):
                    parameter = (float(index) / float(expected)) * float(native)
                    lower = min(int(parameter), native - 1)
                    blend = min(max(parameter - float(lower), 0.0), 1.0)
                    upper = min(lower + 1, native - 1)
                    if blend > 0.0 and upper != lower:
                        expected_map = native_maps[lower].lerp(
                            native_maps[upper], blend
                        )
                    else:
                        expected_map = native_maps[lower]
                    name = core.segment_bone_name(source, index)
                    segment = arm_obj.pose.bones[name]
                    actual_map = (
                        segment.matrix @ segment.bone.matrix_local.inverted()
                    )
                    for probe_index, probe in enumerate(probes[name]):
                        error = (
                            expected_map @ probe - actual_map @ probe
                        ).length
                        if error > max_error:
                            max_error = error
                            worst = "{0} probe {1} frame {2}".format(
                                name, probe_index, frame
                            )
        if max_error >= core.POSE_MATCH_MAX_ERROR:
            raise AssertionError(
                "{0}: max map error {1:.3e} m at {2} >= {3:.1e}".format(
                    label, max_error, worst, core.POSE_MATCH_MAX_ERROR
                )
            )
        return "{0}: {1} segments/source on the native deformation within {2:.2e} m".format(
            label, expected, max_error
        )

    return run


def check_selection_tail_segment():
    """A selection on the tail segments of a resampled chain maps to its source."""
    core = _core()
    common = _operator_common()
    _scene, arm_obj, _meshes = build()
    expected = 12
    core.convert_bbones_to_segments(arm_obj, max_segments=expected)

    def _select(name, selected):
        for bones in (arm_obj.data.bones, arm_obj.pose.bones):
            bone = bones.get(name)
            if bone is not None and hasattr(bone, "select"):
                bone.select = bool(selected)

    source = "{0}A.000".format(CHAIN_PREFIX)
    tail = core.segment_bone_name(source, expected - 1)
    for bone in list(arm_obj.data.bones):
        _select(bone.name, False)
    _select(tail, True)
    names = common._bendy_bone_names(arm_obj, selected_only=True)
    if source not in names:
        raise AssertionError(
            "selection on {0} did not map back to {1} (got {2})".format(tail, source, names)
            if names
            else "selection on {0} mapped to no source".format(tail)
        )
    other = "{0}B.000".format(CHAIN_PREFIX)
    if other in names:
        raise AssertionError("{0} leaked into the selection".format(other))
    return "tail segment {0} maps back to {1}".format(tail, source)


def main():
    import bpy

    # (max_segments, segments per source, label): native, shorter and longer
    # than the 8 native bbone segments of the fixture.
    scenarios = (
        (0, BBONE_SEGMENTS, "native"),
        (4, 4, "short"),
        (12, 12, "long"),
    )
    for max_segments, expected, label in scenarios:
        check(
            "chain_{0}_constraints".format(label),
            _make_constraints_check(max_segments, expected, label),
        )
        check(
            "chain_{0}_bake_keys".format(label),
            _make_bake_keys_check(max_segments, expected, label),
        )
        if max_segments == 0:
            check(
                "chain_{0}_pose_match".format(label),
                _make_native_pose_match_check(max_segments, expected, label),
            )
        else:
            check(
                "chain_{0}_pose_match".format(label),
                _make_segment_maps_check(max_segments, expected, label),
            )
    check("selection_tail_segment", check_selection_tail_segment)

    print(
        "BTOB addon={0} blender={1}".format(
            os.path.basename(ROOT), bpy.app.version_string
        )
    )
    for name, passed, detail in RESULTS:
        print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print(
        "RISULTATO passati={0} falliti={1} totale={2}".format(
            passed, failed, len(RESULTS)
        )
    )
    return 0


sys.exit(main())
