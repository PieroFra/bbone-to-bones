# SPDX-License-Identifier: GPL-3.0-or-later
"""Conversion of bendy bones (B-Bones) into chains of regular bones.

Fase 1 of the plan. Every bone with ``bbone_segments > 1`` is replaced by
``bbone_segments`` plain bones placed on the rest bbone curve:

- the segment data is collected first, in object mode, by the pure function
  :func:`collect_segment_specs` (no data is modified, no mode is changed);
- :func:`convert_bbones_to_segments` then writes everything in one single
  OBJECT -> EDIT -> OBJECT transition, never one ``mode_set`` per bone.

Space contract (verified by ``tests/run.py::fase1_spazio_bbone``):
``PoseBone.bbone_segment_matrix(index, rest=True)`` is expressed in the bone
local space, so the armature space matrix of a segment is
``bone.matrix_local @ pose_bone.bbone_segment_matrix(index, rest=True)``.
The head of the segment is that matrix translation; the segment roll is fixed
with ``EditBone.align_roll`` on the matrix Z axis, so the Z axis of the new
bone matches the Z axis of the bbone segment.

M3 adds the segment budget: :func:`estimate_chain_curvature_error` measures how
far a resampled chain drifts from the native bbone curve and
:func:`resolve_chain_segment_counts` turns that measurement into one segment
count per chain, using one of :data:`SEGMENT_BUDGET_MODES`.
"""

import math

import bpy
from mathutils import Matrix

# Upper bound of the manual segment count override (LOD resampling).
MAX_SEGMENTS_LIMIT = 32

# Segment budget policies of :func:`resolve_chain_segment_counts`.
NATIVE_OR_CAP = "NATIVE_OR_CAP"  # native bbone_segments, or the manual cap
ADAPTIVE_ERROR = "ADAPTIVE_ERROR"  # smallest count under the error tolerance
TARGET_TOTAL_BONES = "TARGET_TOTAL_BONES"  # greedy split of a bone budget
SEGMENT_BUDGET_MODES = (NATIVE_OR_CAP, ADAPTIVE_ERROR, TARGET_TOTAL_BONES)

# Custom armature-bone property holding a per-bone segment cap.
BONE_MAX_SEGMENTS_KEY = "btob_max_segments"


def resolve_max_segments(max_segments):
    """Validate ``max_segments`` and return it as an int (0 = keep the rig value).

    ``0`` means "use ``bone.bbone_segments``"; ``2..MAX_SEGMENTS_LIMIT`` resamples
    every chain uniformly along the bbone curve. Anything else raises
    ``ValueError`` before any rig data is touched.
    """
    value = int(max_segments or 0)
    if value == 0:
        return 0
    if value < 2 or value > MAX_SEGMENTS_LIMIT:
        raise ValueError(
            "max_segments must be 0 or in 2..{0} (got {1})".format(
                MAX_SEGMENTS_LIMIT, value
            )
        )
    return value


def segment_bone_name(bone_name, index):
    """Return the deterministic name of segment ``index`` of ``bone_name``.

    Two-digit index (``BendyA.000_seg_07``) so names sort and stay stable
    across sessions; a segment never collides with an original bone name.
    """
    if index is None:
        raise ValueError("segment index must not be None")
    if float(index) != int(float(index)):
        raise ValueError(
            "segment index must be an integer (got {0})".format(index)
        )
    index = int(index)
    if index < 0:
        raise ValueError("segment index must be >= 0 (got {0})".format(index))
    return "{0}_seg_{1:02d}".format(bone_name, index)


def is_convertible_bone(bone, deform_only=True):
    """True when ``bone`` is a bendy bone with more than one segment."""
    if int(getattr(bone, "bbone_segments", 1)) <= 1:
        return False
    if deform_only and not bool(getattr(bone, "use_deform", True)):
        return False
    return True


def existing_segment_count(bones, source_name):
    """Number of consecutive ``<source>_seg_XX`` bones present in ``bones``.

    The truth about a converted chain is the armature, not
    ``bone.bbone_segments``: a chain resampled with ``max_segments`` owns a
    different number of segments than its source bendy bone. Returns ``0``
    when the source was never converted.
    """
    count = 0
    while segment_bone_name(source_name, count) in bones:
        count += 1
    return count


def resample_frames(frames, count, tail_translation=None):
    """Resample the native bbone segment frames to ``count`` frames.

    ``frames`` are the native segment matrices in armature space (frame ``i``
    sits on the bbone curve at parameter ``i / len(frames)``); the result holds
    ``count`` frames at parameters ``j / count``, obtained by linear
    interpolation of the translations and scales and spherical interpolation of
    the rotations between consecutive native frames. ``tail_translation`` is
    the frame translation at parameter ``1.0`` (the bone tail); when ``None``
    the last native translation is reused.

    ``count == len(frames)`` returns the input frames unchanged, so the
    ``max_segments == 0`` path keeps the exact native behaviour.
    """
    native = len(frames)
    if native == 0:
        raise ValueError("resample_frames needs at least one frame")
    count = int(count)
    if count < 1:
        raise ValueError("count must be >= 1 (got {0})".format(count))
    if count == native:
        return list(frames)
    positions = [frame.to_translation() for frame in frames]
    rotations = [frame.to_3x3().to_quaternion() for frame in frames]
    scales = [frame.to_scale() for frame in frames]
    if tail_translation is not None:
        positions.append(tail_translation.copy())
    else:
        positions.append(positions[-1].copy())
    resampled = []
    for index in range(count):
        parameter = (float(index) / float(count)) * float(native)
        lower = min(int(parameter), native - 1)
        fraction = min(max(parameter - float(lower), 0.0), 1.0)
        position = positions[lower].lerp(positions[lower + 1], fraction)
        rotation = rotations[lower].slerp(rotations[min(lower + 1, native - 1)], fraction)
        scale = scales[lower].lerp(scales[min(lower + 1, native - 1)], fraction)
        resampled.append(Matrix.LocRotScale(position, rotation, scale))
    return resampled


def _segment_matrices(bone, pose_bone, count):
    """Armature-space matrices of the ``count`` rest segments of ``bone``."""
    return [
        bone.matrix_local @ pose_bone.bbone_segment_matrix(index, rest=True)
        for index in range(count)
    ]


def _point_segment_distance(point, start, end):
    """Distance between ``point`` and the 3D segment ``start``-``end``.

    A degenerate segment (zero length) falls back to the distance from the
    ``start`` point, so a chain with coincident heads never divides by zero.
    """
    direction = end - start
    length_sq = direction.length_squared
    if length_sq <= 1e-18:
        return (point - start).length
    factor = (point - start).dot(direction) / length_sq
    factor = min(max(factor, 0.0), 1.0)
    closest = start + direction * factor
    return (point - closest).length


def estimate_chain_curvature_error(bone, pose_bone, count):
    """Worst-case drift, in meters, of ``count`` chords from the bbone curve.

    The native bbone curve is sampled at ``bone.bbone_segments`` rest segment
    heads plus the bone tail; the chain the conversion would build with
    ``count`` segments is the polyline through the same number of resampled
    heads (:func:`resample_frames`) plus the same tail. The returned value is
    the largest distance between a native curve point and the closest point of
    that polyline, so ``0.0`` means the resampled chain lies on the curve.

    ``count`` below ``1`` raises ``ValueError``. A chain that is not bendy
    (``bbone_segments <= 1``) or that keeps its native count returns ``0.0``
    without touching the bbone segment data.
    """
    count = int(count)
    if count < 1:
        raise ValueError("count must be >= 1 (got {0})".format(count))
    native = int(getattr(bone, "bbone_segments", 1))
    if native <= 1 or count == native:
        return 0.0
    try:
        native_matrices = _segment_matrices(bone, pose_bone, native)
    except RuntimeError:
        # Freshly edited ``bbone_segments`` need a depsgraph update before
        # ``bbone_segment_matrix`` can be queried, otherwise Blender raises
        # "out of date B-Bone segment data". One retry, then let it propagate.
        bpy.context.view_layer.update()
        native_matrices = _segment_matrices(bone, pose_bone, native)
    tail = bone.tail_local
    native_pts = [matrix.to_translation() for matrix in native_matrices]
    native_pts.append(tail.copy())
    resampled = resample_frames(native_matrices, count, tail_translation=tail)
    chord_pts = [matrix.to_translation() for matrix in resampled]
    chord_pts.append(tail.copy())
    max_err = 0.0
    for point in native_pts:
        best = None
        for start, end in zip(chord_pts[:-1], chord_pts[1:]):
            distance = _point_segment_distance(point, start, end)
            if best is None or distance < best:
                best = distance
        if best is not None and best > max_err:
            max_err = best
    if not math.isfinite(max_err):
        return 0.0
    return float(max_err)


def resolve_chain_segment_counts(
    arm_obj,
    sources,
    mode=NATIVE_OR_CAP,
    max_segments=0,
    max_error_m=0.002,
    total_bone_budget=60,
):
    """Return ``{source: segment count}`` for the chains ``sources``.

    ``mode`` is one of :data:`SEGMENT_BUDGET_MODES` (case-insensitive, ``None``
    means ``NATIVE_OR_CAP``); anything else raises ``ValueError``. ``sources``
    are bendy bone names of ``arm_obj``; the per-chain cap is the custom bone
    property :data:`BONE_MAX_SEGMENTS_KEY` when set, else ``max_segments``
    (0 = keep the rig value), else ``max(2, bone.bbone_segments)``.

    - ``NATIVE_OR_CAP``: the cap itself, i.e. the native count unless a cap or
      an override is set;
    - ``ADAPTIVE_ERROR``: the smallest count whose
      :func:`estimate_chain_curvature_error` stays within ``max_error_m``,
      falling back to the cap;
    - ``TARGET_TOTAL_BONES``: every chain starts at 2 segments and the budget
      left over after the non-bendy deform bones is handed out one segment at a
      time to the chain that bends most, so the bone total stays bounded.
    """
    mode = str(mode or NATIVE_OR_CAP).upper()
    if mode not in SEGMENT_BUDGET_MODES:
        raise ValueError(
            "segment budget mode must be one of {0} (got {1})".format(
                ", ".join(SEGMENT_BUDGET_MODES), mode
            )
        )
    override = resolve_max_segments(max_segments)
    sources = list(sources)
    bones = arm_obj.data.bones
    pose = getattr(arm_obj, "pose", None)
    pose_bones = pose.bones if pose is not None else {}

    def _bone_cap(bone):
        stored = bone.get(BONE_MAX_SEGMENTS_KEY)
        if stored is not None and not isinstance(stored, bool):
            try:
                value = resolve_max_segments(stored)
                if value >= 2:
                    return value
            except (TypeError, ValueError):
                pass
        if override:
            return override
        return max(2, int(getattr(bone, "bbone_segments", 1)))

    caps = {source: _bone_cap(bones[source]) for source in sources}

    if mode == NATIVE_OR_CAP:
        return caps

    if mode == ADAPTIVE_ERROR:
        tolerance = max(0.0, float(max_error_m))
        counts = {}
        for source in sources:
            cap = caps[source]
            pose_bone = pose_bones.get(source)
            if pose_bone is None:
                counts[source] = cap
                continue
            counts[source] = cap
            for candidate in range(2, cap + 1):
                error = estimate_chain_curvature_error(
                    bones[source], pose_bone, candidate
                )
                if error <= tolerance:
                    counts[source] = candidate
                    break
        return counts

    # TARGET_TOTAL_BONES: greedy split of the budget, the chain that bends
    # most inside its current count gets the next segment.
    counts = {source: min(2, caps[source]) for source in sources}
    already = set(sources)
    non_bendy = sum(
        1
        for bone in bones
        if bool(getattr(bone, "use_deform", True)) and bone.name not in already
    )
    remaining = int(total_bone_budget) - non_bendy - sum(counts.values())
    while remaining > 0:
        best_source = None
        best_error = 0.0
        for source in sources:
            if counts[source] >= caps[source]:
                continue
            pose_bone = pose_bones.get(source)
            if pose_bone is None:
                continue
            error = estimate_chain_curvature_error(
                bones[source], pose_bone, counts[source]
            )
            if best_source is None or error > best_error:
                best_source = source
                best_error = error
        if best_source is None or best_error <= 1e-9:
            break
        counts[best_source] += 1
        remaining -= 1
    return counts


def collect_segment_specs(
    arm_obj,
    bone_names=None,
    deform_only=True,
    max_segments=0,
    segment_budget_mode=NATIVE_OR_CAP,
    adaptive_error_mm=2.0,
    target_total_bones=60,
):
    """Collect, in object mode, the bones that will replace the bbone chains.

    Pure: it reads the armature and returns plain data, it never changes the
    object mode nor the armature. Each spec is a dict with:

    - ``name``: segment bone name (see :func:`segment_bone_name`);
    - ``source``: original bendy bone name;
    - ``index``: segment index inside the source bone;
    - ``head``/``tail``: armature-space endpoints (Vector);
    - ``roll_axis``: normalized armature-space Z axis of the segment;
    - ``parent``: name of the parent bone (``None`` for a root);
    - ``use_connect``: ``False`` for every segment, they only share the head.

    ``bone_names`` restricts the conversion to the given bones; unknown names
    raise ``ValueError``, names that are not bendy bones are skipped.
    ``deform_only`` skips bones whose ``use_deform`` is off. ``max_segments``
    (0 = keep ``bone.bbone_segments``, 2..32 = uniform resample along the bbone
    curve) caps the number of segments of every converted chain; the resampled
    frames come from :func:`resample_frames` over the native
    ``bbone_segment_matrix(rest=True)`` samples, so the chain still starts on
    the bone head and ends on the bone tail. ``segment_budget_mode``,
    ``adaptive_error_mm`` and ``target_total_bones`` are forwarded to
    :func:`resolve_chain_segment_counts`, which returns the count of every
    chain (the default ``NATIVE_OR_CAP`` keeps one segment per native
    ``bbone_segments`` unless a cap or override is set).
    """
    bones = arm_obj.data.bones
    if bone_names is None:
        sources = [
            bone.name for bone in bones if is_convertible_bone(bone, deform_only=deform_only)
        ]
    else:
        sources = []
        for name in bone_names:
            if name not in bones:
                raise ValueError("bone '{0}' not found in armature '{1}'".format(name, arm_obj.name))
            if is_convertible_bone(bones[name], deform_only=deform_only):
                sources.append(name)

    if sources:
        # Freshly edited ``bbone_segments`` need a depsgraph update before
        # ``bbone_segment_matrix`` can be queried, otherwise Blender raises
        # "out of date B-Bone segment data".
        bpy.context.view_layer.update()

    counts = resolve_chain_segment_counts(
        arm_obj,
        sources,
        mode=segment_budget_mode,
        max_segments=max_segments,
        max_error_m=float(adaptive_error_mm) / 1000.0,
        total_bone_budget=int(target_total_bones),
    )

    for source in sources:
        bone = bones[source]
        if bone.length <= 1e-9:
            raise ValueError("bone '{0}' has zero length".format(source))
        last_seg_name = segment_bone_name(source, counts[source] - 1)
        if len(last_seg_name.encode("utf-8")) > 63:
            raise ValueError(
                "bone '{0}' name is too long for segment suffix (exceeds 63 bytes)".format(
                    source
                )
            )

    last_segment_of = {
        src: segment_bone_name(src, counts[src] - 1) for src in sources
    }

    specs = []
    for source in sources:
        bone = bones[source]
        pose_bone = arm_obj.pose.bones[source]
        native = int(bone.bbone_segments)
        count = counts[source]
        matrices = _segment_matrices(bone, pose_bone, native)
        if count != native:
            matrices = resample_frames(
                matrices, count, tail_translation=bone.tail_local
            )
        heads = [matrix.to_translation().copy() for matrix in matrices]
        seg_len = bone.length / float(count)
        for index, matrix in enumerate(matrices):
            roll_axis = matrix.col[2].to_3d()
            if roll_axis.length <= 1e-9:
                raise ValueError(
                    "bone '{0}' segment {1}: degenerate Z axis (bbone scale is zero)".format(source, index)
                )
            tangent = matrix.col[1].to_3d()
            if tangent.length <= 1e-9:
                raise ValueError(
                    "bone '{0}' segment {1}: degenerate Y axis (bbone scale is zero)".format(source, index)
                )
            head = heads[index]
            tail = head + tangent.normalized() * seg_len
            if index == 0:
                if bone.parent is None:
                    parent = None
                elif bone.parent.name in last_segment_of:
                    parent = last_segment_of[bone.parent.name]
                else:
                    parent = bone.parent.name
            else:
                parent = segment_bone_name(source, index - 1)
            specs.append(
                {
                    "name": segment_bone_name(source, index),
                    "source": source,
                    "index": index,
                    "head": head,
                    "tail": tail,
                    "roll_axis": roll_axis.normalized(),
                    "parent": parent,
                    "use_connect": False,
                }
            )
    return specs


def _has_local_transform_constraint(arm_obj, bone_name):
    """True when ``bone_name`` inherits a transform in its own local space.

    Rigs such as GeorgeRIG (or the ones generated by A.C.T.D.) drive deforming
    children like ``DEF_Forearm.L`` with a ``COPY_TRANSFORMS`` constraint in
    ``LOCAL`` space towards a mechanism bone. Reparenting such a child to the
    last segment rotates the basis of its ``LOCAL`` space and the constraint
    applies the rotation twice, so the child must keep its parent.
    """
    types = ("COPY_TRANSFORMS", "COPY_ROTATION", "COPY_LOCATION", "COPY_SCALE", "CHILD_OF")
    spaces = ("LOCAL", "LOCAL_WITH_PARENT")
    pose_bone = arm_obj.pose.bones.get(bone_name)
    if pose_bone is None:
        return False
    for constraint in pose_bone.constraints:
        if getattr(constraint, "mute", False):
            continue
        if constraint.type not in types:
            continue
        if getattr(constraint, "owner_space", "") in spaces:
            return True
    return False


def convert_bbones_to_segments(
    arm_obj,
    bone_names=None,
    deform_only=True,
    reparent_children=True,
    max_segments=0,
    segment_budget_mode=NATIVE_OR_CAP,
    adaptive_error_mm=2.0,
    target_total_bones=60,
):
    """Replace every bendy bone of ``arm_obj`` with a chain of plain bones.

    One single OBJECT -> EDIT -> OBJECT transition for the whole conversion.
    Returns a report dict:

    - ``converted``: source bone names (their ``use_deform`` is now ``False``);
    - ``segments``: ``{source: [segment names, in order]}``;
    - ``created``: every created segment bone name;
    - ``reparented_children``: ``{child_name: first segment name}`` for the
      non-converted children moved under the first segment of their source;
    - ``mode_changes``: number of ``mode_set`` calls performed (0, 1 or 2).

    Bones that are not bendy (``bbone_segments <= 1``) are left untouched.
    ``deform_only`` skips bones whose ``use_deform`` is off; the original
    ``use_deform`` of every source is copied on its segments.
    ``reparent_children`` moves the children of each source under its first
    segment (the head, which does not bend), except the ones driven by a
    local transform constraint (see :func:`_has_local_transform_constraint`).
    ``max_segments`` resamples every chain uniformly along the bbone curve
    (0 = one segment per ``bone.bbone_segments``); :func:`core.revert.revert_segments_to_bbones`
    stays exact because it counts the segment bones that actually exist.
    ``segment_budget_mode``, ``adaptive_error_mm`` and ``target_total_bones``
    pick the segment count per chain through
    :func:`resolve_chain_segment_counts` (see :func:`collect_segment_specs`).
    """
    specs = collect_segment_specs(
        arm_obj,
        bone_names,
        deform_only=deform_only,
        max_segments=max_segments,
        segment_budget_mode=segment_budget_mode,
        adaptive_error_mm=adaptive_error_mm,
        target_total_bones=target_total_bones,
    )
    report = {
        "armature": arm_obj.name,
        "converted": [],
        "segments": {},
        "created": [],
        "reparented_children": {},
        "mode_changes": 0,
    }
    for spec in specs:
        if spec["source"] not in report["segments"]:
            report["segments"][spec["source"]] = []
            report["converted"].append(spec["source"])
        report["segments"][spec["source"]].append(spec["name"])
        report["created"].append(spec["name"])
    if not specs:
        return report

    source_was_deform = {
        s: bool(getattr(arm_obj.data.bones[s], "use_deform", True))
        for s in report["converted"]
    }
    skip_reparent = {
        bone.name
        for bone in arm_obj.data.bones
        if _has_local_transform_constraint(arm_obj, bone.name)
    }

    view_layer = bpy.context.view_layer
    previous_active = view_layer.objects.active
    if arm_obj.mode != "EDIT":
        view_layer.objects.active = arm_obj
        arm_obj.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        report["mode_changes"] = 1

    try:
        edit_bones = arm_obj.data.edit_bones
        for name in report["created"]:
            if name in edit_bones:
                raise ValueError("segment bone '{0}' already exists".format(name))
        for spec in specs:
            parent_name = spec["parent"]
            if parent_name is not None and parent_name not in edit_bones:
                raise ValueError(
                    "segment '{0}': parent '{1}' not found".format(spec["name"], parent_name)
                )
            segment = edit_bones.new(spec["name"])
            segment.head = spec["head"]
            segment.tail = spec["tail"]
            segment.align_roll(spec["roll_axis"])
            if parent_name is not None:
                segment.parent = edit_bones[parent_name]
            segment.use_connect = spec["use_connect"]
            segment.use_deform = source_was_deform.get(spec["source"], True)
            segment.inherit_scale = "NONE"
            source_ebone = edit_bones[spec["source"]]
            for coll in getattr(source_ebone, "collections", ()):
                try:
                    coll.assign(segment)
                except Exception:
                    pass
        for source in report["converted"]:
            edit_bones[source].use_deform = False
        last_segment_of = {
            source: report["segments"][source][-1] for source in report["converted"]
        }
        if reparent_children:
            for source, last_segment in last_segment_of.items():
                for edit_bone in edit_bones:
                    if edit_bone.parent is None or edit_bone.parent.name != source:
                        continue
                    if edit_bone.name in report["converted"] or edit_bone.name in report["created"]:
                        continue
                    if edit_bone.name in skip_reparent:
                        continue
                    edit_bone.use_connect = False
                    edit_bone.parent = edit_bones[last_segment]
                    report["reparented_children"][edit_bone.name] = last_segment
    finally:
        if arm_obj.mode == "EDIT":
            if view_layer.objects.active != arm_obj:
                view_layer.objects.active = arm_obj
            bpy.ops.object.mode_set(mode="OBJECT")
            report["mode_changes"] += 1
            if previous_active is not None and previous_active != arm_obj:
                view_layer.objects.active = previous_active

    # BoneCollection.assign() only accepts a Bone, not an EditBone: the
    # collections are inherited again once the armature is back in OBJECT mode.
    for spec in specs:
        source_bone = arm_obj.data.bones.get(spec["source"])
        segment_bone = arm_obj.data.bones.get(spec["name"])
        if source_bone is None or segment_bone is None:
            continue
        for coll in getattr(source_bone, "collections", ()):
            try:
                coll.assign(segment_bone)
            except Exception:
                pass

    return report
