# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only diagnosis of a converted (or convertible) bendy-bone rig.

V4 of the roadmap. :func:`check_rig` inspects an armature and reports, chain
by chain, every state that makes a converted rig wrong or incomplete:

- ``lod_mismatch``: a chain owns a different number of segments than its
  source ``bone.bbone_segments`` (resampled by ``Max Segments``);
- ``follow_missing``: segments without the follow constraint
  (:data:`core.bake.CONSTRAINT_NAME`) on a chain that is not fully baked;
- ``source_deform_on``: a converted source bendy bone whose ``use_deform``
  is still enabled;
- ``follow_left_after_bake``: segments that already own keyframes and still
  carry the follow constraint;
- ``dead_fcurves``: actions of this armature keying segment bones that no
  longer exist;
- ``mesh_missing_segment_groups``: rigged meshes without any vertex group of
  a converted chain.

The function is pure: it only reads the armature, its actions and the rigged
meshes, and never writes a single datablock (asserted by
``tests/test_check_rig_suite.py``).

V5 adds :func:`preflight_check`, the one-pass per-vertex pre-flight of the
sidebar (convertible bendy bones, planned segments, preserve-volume and
influence-cap warnings), plus :func:`preflight_cached`, the same result
served from a lightweight cache keyed by armature, frame, selection,
settings and a cheap rig fingerprint, so ``ui/panel.py`` never scans
``obj.data.vertices`` inside ``draw()``.
"""

import bpy

from .bake import CONSTRAINT_NAME, collect_armature_actions
from .segments import (
    BONE_MAX_SEGMENTS_KEY,
    NATIVE_OR_CAP,
    estimate_chain_curvature_error,
    existing_segment_count,
    resolve_chain_segment_counts,
    segment_bone_name,
)
from .weights import find_rigged_meshes

# At most this many names are listed inline in a finding message.
MESSAGE_NAME_LIMIT = 6


def _iter_action_fcurves(action):
    """Yield every F-Curve of ``action`` (legacy 4.2 or slotted 4.4+/5.x)."""
    legacy = getattr(action, "fcurves", None)
    if legacy is not None and len(legacy) > 0:
        yield from legacy
        return
    for layer in getattr(action, "layers", ()) or ():
        for strip in getattr(layer, "strips", ()) or ():
            for channelbag in getattr(strip, "channelbags", ()) or ():
                yield from getattr(channelbag, "fcurves", ()) or ()


def _fcurve_bone_name(data_path):
    """Return the pose bone name of a ``pose.bones["name"]...`` path, else None."""
    prefix = 'pose.bones["'
    if not data_path.startswith(prefix):
        return None
    end = data_path.find('"]', len(prefix))
    if end < 0:
        return None
    return data_path[len(prefix):end]


def _join(names, limit=MESSAGE_NAME_LIMIT):
    """Format ``names`` inline, capping the list at ``limit`` entries."""
    names = list(names)
    if len(names) <= limit:
        return ", ".join(names)
    return ", ".join(names[:limit]) + " ... (+{0} more)".format(len(names) - limit)


def _has_follow(pose_bone):
    """True when ``pose_bone`` carries the follow constraint of the bake."""
    if pose_bone is None:
        return False
    constraint = pose_bone.constraints.get(CONSTRAINT_NAME)
    return constraint is not None and constraint.type == "COPY_TRANSFORMS"


def _strip_actions(arm_obj):
    """Actions referenced by the non-muted NLA strips of ``arm_obj``."""
    actions = set()
    animation_data = arm_obj.animation_data
    if animation_data is None:
        return actions
    for track in animation_data.nla_tracks:
        if track.mute:
            continue
        for strip in track.strips:
            action = getattr(strip, "action", None)
            if action is not None:
                actions.add(action)
    return actions


def check_rig(arm_obj, scene=None):
    """Diagnose ``arm_obj`` without changing anything and return a report dict.

    Keys: ``armature``, ``converted_sources`` (chain source names, in armature
    order), ``chains`` (``{source: [segment names, in order]}``), ``findings``
    (one dict per finding, see the module docstring) and ``healthy`` (``True``
    when no finding was raised). ``scene`` restricts the rigged-mesh scan the
    same way :func:`core.weights.find_rigged_meshes` does.

    A finding dict carries ``code``, ``severity`` (``"INFO"`` or
    ``"WARNING"``), a self-contained ``message``, the ``chains`` it concerns
    and the ``bones`` (segments) it names, so both the operator and the tests
    can compare findings without parsing the message.
    """
    bones = arm_obj.data.bones
    # An armature object that was never evaluated (freshly created by script,
    # still outside the depsgraph) carries ``pose is None``: the follow
    # constraint scan then simply finds no pose bone.
    pose = getattr(arm_obj, "pose", None)
    pose_bones = pose.bones if pose is not None else {}

    converted = [
        bone.name for bone in bones if segment_bone_name(bone.name, 0) in bones
    ]
    chains = {
        source: [
            segment_bone_name(source, index)
            for index in range(existing_segment_count(bones, source))
        ]
        for source in converted
    }

    # Pose bones keyed by any action of the armature (active, strips, file).
    keyed_bones = set()
    for action in collect_armature_actions(arm_obj, all_actions=True):
        for fcurve in _iter_action_fcurves(action):
            bone_name = _fcurve_bone_name(fcurve.data_path)
            if bone_name is not None:
                keyed_bones.add(bone_name)

    follows = {
        name: _has_follow(pose_bones.get(name))
        for source in converted
        for name in chains[source]
    }
    any_follow = any(follows.values())

    findings = []

    def _finding(code, severity, message, chains_named=(), bones_named=()):
        findings.append(
            {
                "code": code,
                "severity": severity,
                "message": message,
                "chains": list(chains_named),
                "bones": list(bones_named),
            }
        )

    # 1. LOD: chain length vs the native bbone_segments of the source.
    for source in converted:
        native = int(getattr(bones[source], "bbone_segments", 1))
        existing = len(chains[source])
        if existing != native:
            _finding(
                "lod_mismatch",
                "INFO",
                "Chain '{0}': {1} segments exist but bbone_segments is {2} "
                "(resampled by Max Segments)".format(source, existing, native),
                (source,),
            )

    # 2. Segments without the follow constraint on a chain that is not baked.
    for source in converted:
        missing = [name for name in chains[source] if not follows[name]]
        if not missing:
            continue
        if all(name in keyed_bones for name in chains[source]):
            continue  # fully baked chain: the constraints are gone on purpose
        severity = "WARNING" if any_follow else "INFO"
        _finding(
            "follow_missing",
            severity,
            "Chain '{0}': {1} segment(s) without follow constraint ({2}): {3}".format(
                source,
                len(missing),
                "partial" if any_follow else "static rig",
                _join(missing),
            ),
            (source,),
            missing,
        )

    # 3. Converted sources whose use_deform is still enabled.
    for source in converted:
        if bool(getattr(bones[source], "use_deform", True)):
            _finding(
                "source_deform_on",
                "WARNING",
                "Chain '{0}': source bendy bone is converted but use_deform "
                "is still enabled".format(source),
                (source,),
            )

    # 4. Follow constraints left on segments that already own keyframes.
    for source in converted:
        leftover = [
            name for name in chains[source]
            if follows[name] and name in keyed_bones
        ]
        if leftover:
            _finding(
                "follow_left_after_bake",
                "WARNING",
                "Chain '{0}': {1} baked segment(s) still carry the follow "
                "constraint: {2}".format(source, len(leftover), _join(leftover)),
                (source,),
                leftover,
            )

    # 5. Actions keying segment bones that no longer exist. Only the actions
    # of this armature are considered: the dead bone name must start with a
    # chain source or a bendy bone of this armature.
    seg_prefixes = tuple(
        "{0}_seg_".format(name)
        for name in list(chains)
        + [bone.name for bone in bones if int(getattr(bone, "bbone_segments", 1)) > 1]
    )
    if seg_prefixes:
        animation_data = arm_obj.animation_data
        active_action = (
            animation_data.action if animation_data is not None else None
        )
        strip_actions = _strip_actions(arm_obj)
        for action in bpy.data.actions:
            dead = set()
            keys_existing = False
            for fcurve in _iter_action_fcurves(action):
                bone_name = _fcurve_bone_name(fcurve.data_path)
                if bone_name is None:
                    continue
                if bone_name in bones:
                    keys_existing = True
                elif bone_name.startswith(seg_prefixes):
                    dead.add(bone_name)
            if not dead:
                continue
            if (
                action is not active_action
                and action not in strip_actions
                and not keys_existing
            ):
                continue  # unattached action of another armature
            _finding(
                "dead_fcurves",
                "WARNING",
                "Action '{0}': curves on missing segment bones: {1}".format(
                    action.name, _join(sorted(dead))
                ),
                (),
                sorted(dead),
            )

    # 6. Rigged meshes without any segment vertex group at all. Chains whose
    # source never carried weights (helper bendy bones) legitimately own no
    # groups, so the check is per mesh, not per chain: a rigged mesh with no
    # segment group after a conversion means the transfer never ran on it.
    if converted:
        all_segments = [name for source in converted for name in chains[source]]
        for mesh_obj in find_rigged_meshes(arm_obj, scene):
            groups = {group.name for group in mesh_obj.vertex_groups}
            if any(name in groups for name in all_segments):
                continue
            _finding(
                "mesh_missing_segment_groups",
                "WARNING",
                "Mesh '{0}': no segment vertex groups for the converted "
                "chains ({1})".format(mesh_obj.name, _join(converted)),
                converted,
            )

    return {
        "armature": arm_obj.name,
        "converted_sources": converted,
        "chains": chains,
        "findings": findings,
        "healthy": not findings,
    }


# ---------------------------------------------------------------------------
# V5: pre-flight diagnostics (pure check + redraw-safe cache).
# ---------------------------------------------------------------------------

# Export limit checked by the pre-flight (same cap as core.export).
PREFLIGHT_INFLUENCE_LIMIT = 4

# Statistics of the cache, for tests and probes: how many ``preflight_cached``
# calls were served without recomputing (``hits``) and how many recomputed.
PREFLIGHT_CACHE_STATS = {"hits": 0, "misses": 0}

_PREFLIGHT_CACHE = {"key": None, "report": None}


def _bone_max_segments(bone):
    """Custom per-bone segment cap of ``bone`` as an int, or ``None`` when unset."""
    getter = getattr(bone, "get", None)
    if getter is None:
        return None
    value = getter(BONE_MAX_SEGMENTS_KEY)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


def _rig_fingerprint(arm_obj, settings, scene):
    """Cheap comparable fingerprint of everything ``preflight_check`` reads.

    Covers the armature bones (bendy state, deform flag, conversion, per-bone
    segment cap), the rigged meshes (vertex/group counts, armature modifier
    flags) and the settings that change the planned conversion (segment budget
    mode, adaptive tolerance, bone budget). Vertex weights themselves are the
    expensive part and are intentionally NOT hashed here: they are protected by
    the mesh pointer plus the group/vertex counts (see the module-level notes
    on the cache).
    """
    bones = arm_obj.data.bones
    bone_state = tuple(
        (
            bone.name,
            int(getattr(bone, "bbone_segments", 1)),
            bool(getattr(bone, "use_deform", True)),
            "{0}_seg_00".format(bone.name) in bones,
            _bone_max_segments(bone),
        )
        for bone in bones
        if int(getattr(bone, "bbone_segments", 1)) > 1
        or "{0}_seg_00".format(bone.name) in bones
    )
    mesh_state = []
    for obj in find_rigged_meshes(arm_obj, scene):
        mesh = obj.data
        modifiers = tuple(
            (
                modifier.type,
                getattr(getattr(modifier, "object", None), "name", ""),
                bool(getattr(modifier, "use_deform_preserve_volume", False)),
            )
            for modifier in obj.modifiers
        )
        mesh_state.append(
            (
                obj.name,
                getattr(mesh, "as_pointer", lambda: mesh.name)(),
                len(mesh.vertices),
                len(obj.vertex_groups),
                modifiers,
            )
        )
    settings_state = (
        bool(getattr(settings, "deform_bones_only", True)),
        int(getattr(settings, "max_segments", 0)),
        int(getattr(settings, "max_influences", 4)),
        str(getattr(settings, "segment_budget_mode", NATIVE_OR_CAP)),
        round(float(getattr(settings, "adaptive_error_mm", 2.0)), 4),
        int(getattr(settings, "target_total_bones", 60)),
    ) if settings is not None else None
    return (bone_state, tuple(mesh_state), settings_state)


def _cache_key(arm_obj, settings, scene):
    """Everything the pre-flight result may depend on, in one comparable key."""
    selection = tuple(
        sorted(obj.name for obj in bpy.context.view_layer.objects if obj.select_get())
    )
    active = getattr(bpy.context.view_layer.objects.active, "name", "")
    frame = getattr(scene, "frame_current", 0) if scene is not None else 0
    pointer = getattr(arm_obj, "as_pointer", None)
    armature_id = pointer() if pointer is not None else arm_obj.name
    return (
        armature_id,
        arm_obj.name,
        frame,
        selection,
        active,
        _rig_fingerprint(arm_obj, settings, scene),
    )


def preflight_check(arm_obj, settings=None, scene=None):
    """Pure pre-flight diagnostics of ``arm_obj`` in one pass over vertices.

    Read-only companion of :func:`check_rig` for the sidebar: it counts the
    convertible bendy bones (not yet converted, filtered by the
    ``deform_bones_only`` setting), the segments the conversion would create
    (``max_segments`` override and segment budget mode included), the rigged
    meshes, whether any armature modifier keeps
    ``use_deform_preserve_volume`` enabled and how many vertices carry more
    than :data:`PREFLIGHT_INFLUENCE_LIMIT` non-zero deform influences. Every
    mesh vertex set is visited exactly once.

    The planned counts come from
    :func:`core.segments.resolve_chain_segment_counts`, the same call the
    conversion performs, so the sidebar never promises a chain length the
    operator would not build. ``est_max_curve_err_m`` is the worst curvature
    error of those chains in meters.

    Returns a dict with ``armature``, ``convertible`` (count),
    ``convertible_names``, ``planned_segments``, ``rigged_meshes`` (names),
    ``preserve_volume``, ``verts_over_influences``, ``influence_limit``,
    ``est_max_curve_err_m``, ``segment_budget_mode`` and ``healthy``.
    """
    bones = arm_obj.data.bones
    deform_only = bool(getattr(settings, "deform_bones_only", True))
    max_seg = int(getattr(settings, "max_segments", 0))
    budget_mode = str(getattr(settings, "segment_budget_mode", NATIVE_OR_CAP))
    adaptive_error_mm = float(getattr(settings, "adaptive_error_mm", 2.0))
    target_total_bones = int(getattr(settings, "target_total_bones", 60))

    convertible_names = []
    for bone in bones:
        native = int(getattr(bone, "bbone_segments", 1))
        if native <= 1:
            continue
        if "{0}_seg_00".format(bone.name) in bones:
            continue  # already converted: the chain exists, nothing planned
        if deform_only and not bool(getattr(bone, "use_deform", True)):
            continue
        convertible_names.append(bone.name)

    counts = resolve_chain_segment_counts(
        arm_obj,
        convertible_names,
        mode=budget_mode,
        max_segments=max_seg,
        max_error_m=adaptive_error_mm / 1000.0,
        total_bone_budget=target_total_bones,
    )
    planned_segments = sum(counts.values())

    pose = getattr(arm_obj, "pose", None)
    pose_bones = pose.bones if pose is not None else {}
    est_max_curve_err_m = 0.0
    for name in convertible_names:
        pose_bone = pose_bones.get(name)
        if pose_bone is None:
            continue
        error = estimate_chain_curvature_error(bones[name], pose_bone, counts[name])
        if error > est_max_curve_err_m:
            est_max_curve_err_m = error

    rigged_meshes = find_rigged_meshes(arm_obj, scene)
    deform_names = {
        bone.name for bone in bones if bool(getattr(bone, "use_deform", True))
    }

    preserve_volume = False
    verts_over_influences = 0
    limit = PREFLIGHT_INFLUENCE_LIMIT
    for obj in rigged_meshes:
        for modifier in obj.modifiers:
            if (
                modifier.type == "ARMATURE"
                and getattr(modifier, "object", None) == arm_obj
                and bool(getattr(modifier, "use_deform_preserve_volume", False))
            ):
                preserve_volume = True
                break
        # One pass over the vertices: group index -> deform flag resolved
        # once per mesh, influences counted inline with an early exit.
        deform_group_indices = {
            group.index
            for group in obj.vertex_groups
            if group.name in deform_names
        }
        for vertex in obj.data.vertices:
            count = 0
            for element in vertex.groups:
                if element.weight > 0.0 and element.group in deform_group_indices:
                    count += 1
                    if count > limit:
                        break
            if count > limit:
                verts_over_influences += 1

    return {
        "armature": arm_obj.name,
        "convertible": len(convertible_names),
        "convertible_names": convertible_names,
        "planned_segments": planned_segments,
        "rigged_meshes": [obj.name for obj in rigged_meshes],
        "preserve_volume": preserve_volume,
        "verts_over_influences": verts_over_influences,
        "influence_limit": limit,
        "est_max_curve_err_m": float(est_max_curve_err_m),
        "segment_budget_mode": budget_mode,
        "healthy": not preserve_volume and verts_over_influences == 0,
    }


def preflight_cached(arm_obj, settings=None, scene=None):
    """``preflight_check`` served from a cache so ``draw()`` never scans verts.

    The cache key covers the armature pointer, the current frame, the
    selection, the relevant settings and a cheap rig fingerprint (see
    :func:`_rig_fingerprint`). On any change the report is recomputed once
    and stored; identical redraws pay only a key comparison. Use
    :func:`preflight_cache_clear` or :data:`PREFLIGHT_CACHE_STATS` in tests.
    """
    key = _cache_key(arm_obj, settings, scene)
    if _PREFLIGHT_CACHE["key"] == key and _PREFLIGHT_CACHE["report"] is not None:
        PREFLIGHT_CACHE_STATS["hits"] += 1
        return _PREFLIGHT_CACHE["report"]
    PREFLIGHT_CACHE_STATS["misses"] += 1
    report = preflight_check(arm_obj, settings, scene)
    _PREFLIGHT_CACHE["key"] = key
    _PREFLIGHT_CACHE["report"] = report
    return report


def preflight_cache_clear():
    """Drop the cached pre-flight report and zero the hit/miss counters."""
    _PREFLIGHT_CACHE["key"] = None
    _PREFLIGHT_CACHE["report"] = None
    PREFLIGHT_CACHE_STATS["hits"] = 0
    PREFLIGHT_CACHE_STATS["misses"] = 0
