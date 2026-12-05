# SPDX-License-Identifier: GPL-3.0-or-later
"""Export of the converted rig towards the game engines (Fase 4).

Fase 4 of the plan. The chains produced by
:func:`core.segments.convert_bbones_to_segments` carry the skin weights moved
by :func:`core.weights.transfer_bbone_weights` and the baked animation written
by :func:`core.bake.bake_segments_animation`; this module caps the number of
deforming influences per vertex and hands the result to the FBX or glTF
exporter with the flags each engine expects.

Engine presets (``EXPORT_PRESETS``):

- ``UNITY``: FBX, ``-Z`` forward / ``Y`` up, scale in Blender units;
- ``UNREAL``: FBX, the same base flags plus the ``Y``/``X`` bone axes and flat
  shading, which is what the Unreal FBX importer expects;
- ``GODOT``: glTF (``.glb`` single file, ``.gltf`` + sidecar otherwise), with
  deform bones and skins only.

Contract shared with the tests: the exporter only ever sees *deform* bones
(``use_armature_deform_only`` / ``export_def_bones``), so the bbone sources
turned ``use_deform == False`` by the conversion disappear from the exported
file, and ``add_leaf_bones=False`` keeps the ``*_end`` helper bones out of the
hierarchy. Vertex groups that are not deform bones (masks, cloth, pinning) are
read and left untouched by :func:`limit_vertex_influences`.

The operator keywords are filtered against the RNA of the installed operator
(:func:`_filter_operator_kwargs`): Blender 4.2 and 5.x do not expose the same
properties, and a single missing keyword makes the whole export fail.
"""

import bpy

from .weights import find_rigged_meshes

# Presets understood by :func:`build_export_kwargs`.
EXPORT_PRESETS = ("UNITY", "UNREAL", "GODOT", "UNITY_GLTF", "UNREAL_GLTF")

# Most engines deform a vertex with at most four bones.
DEFAULT_MAX_INFLUENCES = 4


def limit_vertex_influences(
    arm_obj,
    mesh_objs=None,
    max_influences=DEFAULT_MAX_INFLUENCES,
    normalize_deform=True,
):
    """Cap the deforming influences of every vertex of the rigged meshes.

    The weights are read in one pass per mesh. For every vertex the weights on
    the *deform* groups (the group names a bone with ``use_deform``) are
    collected; groups that are not deform bones (masks, cloth, pinning) are
    never read into the ranking and never removed.

    When a vertex has more than ``max_influences`` deform groups with a weight
    above ``0.0``, the groups are sorted by decreasing weight, the first
    ``max_influences`` are kept, the exceeding ones are removed, and with
    ``normalize_deform`` the kept weights are scaled so that they sum to
    ``1.0``. Nothing is written until the end: each affected group is rewritten
    in a single pass.

    Returns a report dict with ``armature``, ``meshes``, ``max_influences`` and
    ``capped_vertices`` (vertices that had more than ``max_influences`` deform
    groups).
    """
    max_influences = int(max_influences)
    if max_influences < 1:
        raise ValueError("max_influences must be >= 1 (got {0})".format(max_influences))
    bones = arm_obj.data.bones
    meshes = find_rigged_meshes(arm_obj) if mesh_objs is None else list(mesh_objs)
    report = {
        "armature": arm_obj.name,
        "meshes": [],
        "max_influences": max_influences,
        "capped_vertices": 0,
    }

    for mesh_obj in meshes:
        names_by_index = {group.index: group.name for group in mesh_obj.vertex_groups}
        deform_kinds = {}
        writes = {}
        removals = {}

        for vertex in mesh_obj.data.vertices:
            deform = []
            for element in vertex.groups:
                name = names_by_index.get(element.group)
                if name is None:
                    continue
                is_deform = deform_kinds.get(name)
                if is_deform is None:
                    bone = bones.get(name)
                    is_deform = bone is not None and bool(bone.use_deform)
                    deform_kinds[name] = is_deform
                weight = float(element.weight)
                if not is_deform or weight <= 0.0:
                    continue
                deform.append((name, weight))

            if len(deform) <= max_influences:
                continue

            report["capped_vertices"] += 1
            deform.sort(key=lambda item: item[1], reverse=True)
            kept = deform[:max_influences]
            dropped = deform[max_influences:]
            total = sum(weight for _name, weight in kept)
            factor = 1.0
            if normalize_deform and total > 0.0:
                factor = 1.0 / total
            for name, weight in kept:
                writes.setdefault(name, {})[vertex.index] = weight * factor
            for name, _weight in dropped:
                removals.setdefault(name, []).append(vertex.index)

        for group_name, values in writes.items():
            group = mesh_obj.vertex_groups.get(group_name)
            if group is None:
                continue
            indices = sorted(values)
            group.remove(indices)
            for vertex_index in indices:
                group.add([vertex_index], values[vertex_index], "REPLACE")
        for group_name, indices in removals.items():
            group = mesh_obj.vertex_groups.get(group_name)
            if group is not None and indices:
                group.remove(sorted(indices))

        report["meshes"].append(mesh_obj.name)

    return report


def disable_preserve_volume(arm_obj, mesh_objs=None):
    """Turn off Dual Quaternion (Preserve Volume) on the armature modifiers.

    Game engines evaluate Linear Blend Skinning; leaving ``use_deform_preserve_volume``
    enabled on the Blender Armature modifier makes the viewport deformation differ
    from the exported FBX/glTF skin. Returns the names of the meshes whose modifier
    was switched from True to False.
    """
    meshes = find_rigged_meshes(arm_obj) if mesh_objs is None else list(mesh_objs)
    changed = []
    for mesh_obj in meshes:
        modified = False
        for mod in getattr(mesh_obj, "modifiers", ()):
            if getattr(mod, "type", "") == "ARMATURE" and getattr(mod, "object", None) == arm_obj:
                if bool(getattr(mod, "use_deform_preserve_volume", False)):
                    mod.use_deform_preserve_volume = False
                    modified = True
        if modified:
            changed.append(mesh_obj.name)
    return changed


def _filter_operator_kwargs(op_callable, kwargs):
    """Keep only the keyword arguments the operator actually declares.

    ``get_rna_type().properties`` lists the operator properties of the running
    Blender build; the FBX and glTF exporters do not expose the same set on 4.2
    and 5.x, so an unknown keyword is dropped instead of failing the export.
    The fallback keeps every keyword when the RNA cannot be inspected.
    """
    get_rna_type = getattr(op_callable, "get_rna_type", None)
    if get_rna_type is None:
        return dict(kwargs)
    try:
        properties = get_rna_type().properties
    except (AttributeError, TypeError, RuntimeError):
        return dict(kwargs)
    identifiers = {prop.identifier for prop in properties}
    return {key: value for key, value in kwargs.items() if key in identifiers}


def build_export_kwargs(
    preset,
    filepath,
    use_selection=True,
    add_leaf_bones=False,
    max_influences=DEFAULT_MAX_INFLUENCES,
    export_all_actions=False,
):
    """Return ``(format, kwargs)`` for the exporter of ``preset``.

    ``format`` is ``"FBX"`` or ``"GLTF"``; the keywords are already filtered
    against the operator RNA, so they can be splatted into the call. An unknown
    preset raises ``ValueError``.
    """
    preset = str(preset).upper()
    if preset not in EXPORT_PRESETS:
        raise ValueError(
            "unknown export preset '{0}' (expected one of {1})".format(
                preset, ", ".join(EXPORT_PRESETS)
            )
        )

    if preset in ("UNITY", "UNREAL"):
        kwargs = {
            "filepath": filepath,
            "use_selection": bool(use_selection),
            "object_types": {"ARMATURE", "MESH"},
            "use_armature_deform_only": True,
            "add_leaf_bones": bool(add_leaf_bones),
            "bake_anim": True,
            "bake_anim_use_nla_strips": bool(export_all_actions),
            "bake_anim_use_all_actions": bool(export_all_actions),
            "bake_anim_simplify_factor": 0.0,
            "apply_scale_options": "FBX_SCALE_UNITS",
            "axis_forward": "-Z",
            "axis_up": "Y",
        }
        if preset == "UNITY":
            kwargs.update(
                {
                    "primary_bone_axis": "Y",
                    "secondary_bone_axis": "X",
                    "bake_space_transform": False,
                }
            )
        elif preset == "UNREAL":
            kwargs.update(
                {
                    "primary_bone_axis": "Y",
                    "secondary_bone_axis": "X",
                    "mesh_smooth_type": "FACE",
                }
            )
        return "FBX", _filter_operator_kwargs(bpy.ops.export_scene.fbx, kwargs)

    kwargs = {
        "filepath": filepath,
        "export_format": "GLB" if filepath.lower().endswith(".glb") else "GLTF_SEPARATE",
        "use_selection": bool(use_selection),
        "export_def_bones": True,
        "export_skins": True,
        "export_all_influences": False,
        "export_influence_nb": int(max_influences),
        "export_animations": True,
        "export_optimize_animation_size": False,
        "export_animation_mode": "ACTIONS" if export_all_actions else "ACTIVE_ACTIONS",
        "export_yup": True,
    }
    return "GLTF", _filter_operator_kwargs(bpy.ops.export_scene.gltf, kwargs)


def export_rig(
    arm_obj,
    filepath,
    preset="UNITY",
    mesh_objs=None,
    add_leaf_bones=False,
    max_influences=DEFAULT_MAX_INFLUENCES,
    export_all_actions=False,
    disable_preserve_vol=True,
    scene=None,
):
    """Export ``arm_obj`` and its meshes with the flags of ``preset``.

    The influences are capped first (unless ``max_influences`` is ``None``),
    then the selection and the mode of the scene are saved, only the armature
    and its rigged meshes are selected (armature active), the FBX or glTF
    operator runs, and selection and mode are restored. The scene is left in
    the state it was found in, so the caller can keep working headless.

    Returns a report dict with ``armature``, ``meshes``, ``preset``, ``format``,
    ``filepath``, ``add_leaf_bones``, ``max_influences``, ``capped_vertices``,
    ``export_all_actions`` and ``preserve_volume_disabled``.
    """
    meshes = find_rigged_meshes(arm_obj, scene=scene) if mesh_objs is None else list(mesh_objs)
    if disable_preserve_vol:
        pv_disabled = disable_preserve_volume(arm_obj, mesh_objs=meshes)
    else:
        pv_disabled = []
    cap_report = None
    if max_influences is not None:
        cap_report = limit_vertex_influences(
            arm_obj, mesh_objs=meshes, max_influences=max_influences
        )
    influence_cap = DEFAULT_MAX_INFLUENCES if max_influences is None else max_influences
    fmt, kwargs = build_export_kwargs(
        preset,
        filepath,
        use_selection=True,
        add_leaf_bones=add_leaf_bones,
        max_influences=influence_cap,
        export_all_actions=export_all_actions,
    )

    view_layer = bpy.context.view_layer
    view_layer_objs = set(view_layer.objects)
    previous_active = view_layer.objects.active
    previous_mode = arm_obj.mode
    previous_selection = [obj for obj in view_layer.objects if obj is not None and obj.select_get()]
    try:
        if arm_obj.mode != "OBJECT":
            view_layer.objects.active = arm_obj
            bpy.ops.object.mode_set(mode="OBJECT")
        for obj in view_layer.objects:
            if obj is not None:
                obj.select_set(False)
        for mesh_obj in meshes:
            if mesh_obj in view_layer_objs:
                mesh_obj.select_set(True)
        arm_obj.select_set(True)
        view_layer.objects.active = arm_obj
        if fmt == "FBX":
            bpy.ops.export_scene.fbx(**kwargs)
        else:
            bpy.ops.export_scene.gltf(**kwargs)
    finally:
        for obj in view_layer.objects:
            if obj is not None:
                obj.select_set(obj in previous_selection)
        view_layer.objects.active = previous_active
        if previous_mode != "OBJECT" and previous_active is not None:
            bpy.ops.object.mode_set(mode=previous_mode)

    return {
        "armature": arm_obj.name,
        "meshes": [mesh_obj.name for mesh_obj in meshes],
        "preset": str(preset).upper(),
        "format": fmt,
        "filepath": filepath,
        "add_leaf_bones": bool(add_leaf_bones),
        "max_influences": max_influences,
        "capped_vertices": 0 if cap_report is None else cap_report["capped_vertices"],
        "export_all_actions": bool(export_all_actions),
        "preserve_volume_disabled": pv_disabled,
    }


def _action_paths(action):
    """Ordered ``(data_path, array_index)`` pairs of every F-Curve of ``action``.

    ``_action_fcurves`` (core/bake.py) already carries the explicit
    4.2 / 5.x (Slotted Actions) fallback, so it is reused instead of a copy.
    """
    from .bake import _action_fcurves

    return tuple(
        (fcurve.data_path, fcurve.array_index)
        for fcurve in _action_fcurves(action)
    )


def _iter_strip_actions(animation_data):
    """Yield every action referenced by an NLA strip, in track order.

    Muted tracks are included as well: the copy must own a duplicate of every
    action it references, even the ones the bake never touches.
    """
    for track in animation_data.nla_tracks:
        for strip in track.strips:
            action = getattr(strip, "action", None)
            if action is not None:
                yield action


def _copy_rig_animation(arm_obj, arm_copy, bake_all_actions):
    """Duplicate every action the rig uses onto ``arm_copy``.

    The active action and every NLA strip action are duplicated once, the NLA
    tracks of the copy are rebuilt on the duplicates (same order, names, mute
    flags, frame ranges and slots), and the duplicate of the active action is
    assigned. The copy therefore never references an action of the user, and
    the bake below can only write into duplicates.

    Returns ``(action_copies, bake_targets)``: every duplicate created, and the
    ordered subset to bake when ``bake_all_actions`` is set (active action
    first, then the actions of the non-muted strips, like
    ``collect_armature_actions`` without the file-wide scan).
    """
    from .bake import assign_armature_action

    animation_data = arm_obj.animation_data
    if animation_data is None:
        return [], []
    used = []
    if animation_data.action is not None:
        used.append(animation_data.action)
    for action in _iter_strip_actions(animation_data):
        if action not in used:
            used.append(action)
    if not used:
        return [], []
    copies = {action: action.copy() for action in used}

    copy_data = arm_copy.animation_data
    if copy_data is None:
        copy_data = arm_copy.animation_data_create()
    for track in list(copy_data.nla_tracks):
        copy_data.nla_tracks.remove(track)
    for track in animation_data.nla_tracks:
        if not any(getattr(strip, "action", None) is not None for strip in track.strips):
            continue
        new_track = copy_data.nla_tracks.new()
        new_track.name = track.name
        new_track.mute = track.mute
        for strip in track.strips:
            action = getattr(strip, "action", None)
            if action is None:
                continue
            action_copy = copies[action]
            new_strip = new_track.strips.new(
                strip.name, int(round(strip.frame_start)), action_copy
            )
            new_strip.frame_start = strip.frame_start
            new_strip.frame_end = strip.frame_end
            new_strip.action_frame_start = strip.action_frame_start
            new_strip.action_frame_end = strip.action_frame_end
            slot = getattr(strip, "action_slot", None)
            if slot is not None:
                # Slotted Actions (4.4+/5.x): match the copied slot by its
                # stable ``identifier``, falling back to the original index.
                original_slots = list(getattr(action, "slots", ()) or ())
                copy_slots = list(getattr(action_copy, "slots", ()) or ())
                matched = None
                for candidate in copy_slots:
                    if (
                        getattr(candidate, "identifier", None)
                        == getattr(slot, "identifier", None)
                    ):
                        matched = candidate
                        break
                if matched is None:
                    try:
                        matched = copy_slots[original_slots.index(slot)]
                    except (ValueError, IndexError):
                        matched = None
                if matched is not None:
                    try:
                        new_strip.action_slot = matched
                    except (TypeError, RuntimeError):
                        pass

    if animation_data.action is not None:
        assign_armature_action(arm_copy, copies[animation_data.action])

    bake_targets = []
    if bake_all_actions:
        if animation_data.action is not None:
            bake_targets.append(copies[animation_data.action])
        for track in animation_data.nla_tracks:
            if track.mute:
                continue
            for strip in track.strips:
                action = getattr(strip, "action", None)
                if action is None:
                    continue
                action_copy = copies[action]
                if action_copy not in bake_targets:
                    bake_targets.append(action_copy)
    return [copies[action] for action in used], bake_targets


def _verify_original_actions_intact(snapshot):
    """Raise when an original action gained, lost or changed an F-Curve path.

    The closing check of the non-destructive contract: the ``data_path`` of
    every action present in the file before the export must be identical
    after it.
    """
    for action, paths in snapshot.items():
        if _action_paths(action) != paths:
            raise RuntimeError(
                "export_copy modified the original action '{0}': the "
                "non-destructive contract is broken".format(action.name)
            )


def export_copy(
    arm_obj,
    filepath,
    preset="UNITY",
    mesh_objs=None,
    bone_names=None,
    deform_only=True,
    max_segments=0,
    normalize_deform=True,
    remove_source_weights=True,
    frame_start=None,
    frame_end=None,
    frame_step=1,
    remove_constraints=True,
    bake_all_actions=False,
    add_leaf_bones=False,
    max_influences=DEFAULT_MAX_INFLUENCES,
    disable_preserve_vol=True,
    scene=None,
):
    """Non-destructive one-click export: duplicate rig + meshes, convert, bake, export, clean up.

    Every action the rig uses (active action and NLA strip actions) is
    duplicated by :func:`_copy_rig_animation` and the duplicates alone are
    baked and exported: with ``bake_all_actions`` the bake runs once per
    duplicate with ``bake_all_actions=False``, so it can never collect and
    overwrite the actions of the user. Before returning, the ``data_path`` of
    every action present in the file is compared with the state found on
    entry, and any difference raises ``RuntimeError``. The cleanup removes
    every temporary object, mesh, armature and action, and restores the
    selection found on entry.
    """
    from .bake import _reset_pose_bones, bake_segments_animation
    from .segments import convert_bbones_to_segments
    from .weights import transfer_bbone_weights

    active_scene = bpy.context.scene if scene is None else scene
    view_layer = bpy.context.view_layer
    meshes = find_rigged_meshes(arm_obj, scene=scene) if mesh_objs is None else list(mesh_objs)
    snapshot = {_action: _action_paths(_action) for _action in bpy.data.actions}

    previous_active = view_layer.objects.active
    previous_selection = [obj for obj in view_layer.objects if obj is not None and obj.select_get()]

    arm_copy = arm_obj.copy()
    arm_copy.data = arm_obj.data.copy()
    active_scene.collection.objects.link(arm_copy)
    action_copies, bake_targets = _copy_rig_animation(
        arm_obj, arm_copy, bake_all_actions
    )

    mesh_copies = []
    for mesh_obj in meshes:
        m_copy = mesh_obj.copy()
        m_copy.data = mesh_obj.data.copy()
        active_scene.collection.objects.link(m_copy)
        for mod in m_copy.modifiers:
            if mod.type == "ARMATURE" and mod.object == arm_obj:
                mod.object = arm_copy
        if m_copy.parent == arm_obj:
            m_copy.parent = arm_copy
        mesh_copies.append(m_copy)

    f_start = active_scene.frame_start if frame_start is None else int(frame_start)
    f_end = active_scene.frame_end if frame_end is None else int(frame_end)

    try:
        view_layer.update()
        # The bake must only ever see the copies selected: deselect everything
        # else so the original rig can never receive baked keys.
        for obj in view_layer.objects:
            if obj is not None:
                obj.select_set(False)
        arm_copy.select_set(True)
        view_layer.objects.active = arm_copy

        convert_bbones_to_segments(
            arm_copy,
            bone_names=bone_names,
            deform_only=deform_only,
            max_segments=max_segments,
        )
        if mesh_copies:
            transfer_bbone_weights(
                arm_copy,
                mesh_objs=mesh_copies,
                normalize_deform=normalize_deform,
                remove_source_weights=remove_source_weights,
                bone_names=bone_names,
            )
        actions_baked = []
        if bake_targets:
            # One bake per duplicate, never the file-wide scan: the original
            # actions of the user stay out of reach.
            from .bake import assign_armature_action

            if arm_copy.animation_data is not None:
                arm_copy.animation_data.use_nla = False
            for action_copy in bake_targets:
                _reset_pose_bones(arm_copy)
                assign_armature_action(arm_copy, action_copy)
                bake_segments_animation(
                    arm_copy,
                    frame_start=f_start,
                    frame_end=f_end,
                    step=int(frame_step),
                    bone_names=bone_names,
                    remove_constraints=remove_constraints,
                    bake_all_actions=False,
                )
                actions_baked.append(action_copy.name)
            if arm_copy.animation_data is not None:
                arm_copy.animation_data.use_nla = True
        else:
            bake_segments_animation(
                arm_copy,
                frame_start=f_start,
                frame_end=f_end,
                step=int(frame_step),
                bone_names=bone_names,
                remove_constraints=remove_constraints,
                bake_all_actions=False,
            )
        report = export_rig(
            arm_copy,
            filepath,
            preset=preset,
            mesh_objs=mesh_copies,
            add_leaf_bones=add_leaf_bones,
            max_influences=max_influences,
            export_all_actions=bake_all_actions,
            disable_preserve_vol=disable_preserve_vol,
            scene=active_scene,
        )
        report["non_destructive"] = True
        report["armature"] = arm_obj.name
        report["actions_baked"] = actions_baked
        _verify_original_actions_intact(snapshot)
        return report
    finally:
        # Clear active pointer before removing arm_copy so view_layer.objects
        # never retains a dangling None slot during selection restore.
        try:
            view_layer.objects.active = previous_active
        except (ReferenceError, RuntimeError):
            view_layer.objects.active = None
        for m_copy in mesh_copies:
            m_data = m_copy.data
            bpy.data.objects.remove(m_copy, do_unlink=True)
            if m_data is not None and m_data.users == 0:
                bpy.data.meshes.remove(m_data)
        arm_data = arm_copy.data
        bpy.data.objects.remove(arm_copy, do_unlink=True)
        if arm_data is not None and arm_data.users == 0:
            bpy.data.armatures.remove(arm_data)
        for action_copy in action_copies:
            # Private duplicates of this call: removed even when a fake user
            # (copied from the source action) would keep them alive.
            try:
                bpy.data.actions.remove(action_copy)
            except (ReferenceError, RuntimeError):
                pass
        # The bake of an un-animated rig creates a fresh action on the copy
        # (nla.bake / keyframe_insert): it is not tracked by ``action_copies``,
        # so any action born during this call is purged once orphaned.
        for action in list(bpy.data.actions):
            if action in snapshot or action.users != 0:
                continue
            try:
                bpy.data.actions.remove(action)
            except (ReferenceError, RuntimeError):
                pass
        try:
            view_layer.update()
            for obj in view_layer.objects:
                if obj is not None:
                    obj.select_set(obj in previous_selection)
            view_layer.objects.active = previous_active
        except (ReferenceError, RuntimeError):
            pass
