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

M3 chunk 2 adds the two cleanups the engines ask for, both on the temporary
copy only:

- :func:`flatten_non_deform_parents` re-parents every deform bone on the
  closest deforming ancestor, so a ``blender_org`` / ``DEF-`` bone in the
  middle of the chain does not survive as an empty node in the exported
  hierarchy;
- :func:`sanitize_export_bone_names` turns the bone names into engine-safe
  ``[A-Za-z0-9_]`` names and follows the rename through constraints, vertex
  groups and the baked actions.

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

import re

import bpy

from .segments import NATIVE_OR_CAP
from .weights import find_rigged_meshes

# Presets understood by :func:`build_export_kwargs`.
EXPORT_PRESETS = ("UNITY", "UNREAL", "GODOT", "UNITY_GLTF", "UNREAL_GLTF")

# Most engines deform a vertex with at most four bones.
DEFAULT_MAX_INFLUENCES = 4

# Longest bone name the engines accept, counted in UTF-8 bytes.
MAX_BONE_NAME_BYTES = 63

# ``DEF-`` / ``DEF_`` prefix of the naming conventions stripped on export.
_DEF_PREFIX_RE = re.compile(r"^def[-_]", re.IGNORECASE)
# Everything that is not a word character, then the runs it leaves behind.
_NON_WORD_RE = re.compile(r"[^\w]")
_REPEATED_UNDERSCORE_RE = re.compile(r"_+")
# ``pose.bones[<quote>name<quote>]`` with Python-string escapes in the name.
_BONE_PATH_RE = re.compile(
    r'pose\.bones\[(?:"(?P<dq>(?:[^"\\]|\\.)*)"|\'(?P<sq>(?:[^\'\\]|\\.)*)\')\]'
)
# Prefix of the short names used while a rename is in flight.
_TEMP_NAME_PREFIX = "__btob_tmp_"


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


def _truncate_utf8(text, max_bytes):
    """Shorten ``text`` to ``max_bytes`` UTF-8 bytes, never splitting a character."""
    if len(text.encode("utf-8")) <= max_bytes:
        return text
    truncated = text
    while truncated and len(truncated.encode("utf-8")) > max_bytes:
        truncated = truncated[:-1]
    return truncated


def _sanitize_bone_name(name):
    """Return the engine-safe form of one bone name, before the collision pass."""
    sanitized = _DEF_PREFIX_RE.sub("", str(name), count=1)
    sanitized = _NON_WORD_RE.sub("_", sanitized)
    sanitized = _REPEATED_UNDERSCORE_RE.sub("_", sanitized).strip("_")
    if not sanitized:
        sanitized = "bone"
    return _truncate_utf8(sanitized, MAX_BONE_NAME_BYTES)


def _assign_export_names(bone_names):
    """Map ``bone_names`` (armature order) to unique, sanitized export names."""
    assigned = {}
    used = set()
    for name in bone_names:
        base = _sanitize_bone_name(name)
        candidate = base
        index = 1
        while candidate in used:
            suffix = "_{0:02d}".format(index)
            room = MAX_BONE_NAME_BYTES - len(suffix.encode("utf-8"))
            candidate = _truncate_utf8(base, room) + suffix
            index += 1
        assigned[name] = candidate
        used.add(candidate)
    return assigned


def _rename_two_pass(collection, rename_map):
    """Rename the items of ``collection`` named in ``rename_map``, collision free.

    Every item goes through a short unique temporary name first, so swaps
    (``A`` -> ``B`` together with ``B`` -> ``A``) and rotations cannot collide
    while the names are in flight. The temporary names avoid both the names
    currently in the collection and the target names.
    """
    ordered = [item.name for item in collection if item.name in rename_map]
    if not ordered:
        return
    taken = {item.name for item in collection}
    taken.update(rename_map.values())
    temp_names = {}
    counter = 0
    for old_name in ordered:
        while True:
            temp_name = "{0}{1:04d}".format(_TEMP_NAME_PREFIX, counter)
            counter += 1
            if temp_name not in taken:
                break
        taken.add(temp_name)
        temp_names[old_name] = temp_name
        collection[old_name].name = temp_name
    for old_name, temp_name in temp_names.items():
        collection[temp_name].name = rename_map[old_name]


def _unescape_path_name(text):
    """Undo the backslash escaping of a bone name taken from a data path."""
    if "\\" not in text:
        return text
    characters = []
    index = 0
    while index < len(text):
        character = text[index]
        if character == "\\" and index + 1 < len(text):
            characters.append(text[index + 1])
            index += 2
            continue
        characters.append(character)
        index += 1
    return "".join(characters)


def _escape_path_name(text, quote):
    """Escape ``text`` for a ``pose.bones[<quote>name<quote>]`` data path."""
    return text.replace("\\", "\\\\").replace(quote, "\\" + quote)


def _rewrite_bone_data_path(data_path, rename_map):
    """Return ``data_path`` with the renamed bones swapped in, quote style kept.

    Both ``pose.bones["name"]...`` and ``pose.bones['name']...`` paths are
    parsed, with the escape sequences of the name undone before the lookup and
    the new name escaped the same way.
    """
    if "pose.bones[" not in data_path:
        return data_path

    def _replace(match):
        raw_dq = match.group("dq")
        if raw_dq is not None:
            quote = '"'
            raw_name = raw_dq
        else:
            quote = "'"
            raw_name = match.group("sq")
        old_name = _unescape_path_name(raw_name)
        new_name = rename_map.get(old_name)
        if new_name is None:
            return match.group(0)
        return "pose.bones[{0}{1}{0}]".format(quote, _escape_path_name(new_name, quote))

    return _BONE_PATH_RE.sub(_replace, data_path)


def _iter_action_fcurves(action):
    """Return the legacy *and* the slotted F-Curves of ``action``.

    Blender 4.2 keeps the curves on ``action.fcurves``; Blender 4.4 / 5.x moves
    them into ``action.layers[].strips[].channelbags[].fcurves`` (Slotted
    Actions). Both stores are read, without a version check.
    """
    if action is None:
        return []
    collected = list(getattr(action, "fcurves", None) or ())
    for layer in getattr(action, "layers", None) or ():
        for strip in getattr(layer, "strips", ()):
            for bag in getattr(strip, "channelbags", ()):
                collected.extend(getattr(bag, "fcurves", ()))
    return collected


def flatten_non_deform_parents(arm_copy):
    """Re-parent every deform bone on its closest *deforming* ancestor.

    Game engines keep the whole exported skeleton, so a non-deforming bone in
    the middle of a chain (the ``blender_org`` / ``DEF-`` bone left behind by
    the conversion) survives as an empty node between every segment. This
    function flattens that away on ``arm_copy`` only: for every deform bone the
    parent chain is walked up until a bone with ``use_deform`` is found, and the
    bone is re-parented on it with ``use_connect = False`` (a connected bone
    cannot be re-parented, and the segments must accept translation keys).

    One single OBJECT -> EDIT -> OBJECT transition is used for the whole pass;
    the mode and the active object found on entry are restored in ``finally``.
    A parent cycle, which should never exist, leaves the bone untouched instead
    of re-parenting it on an already broken chain.

    Returns ``{bone_name: parent_name_or_None}`` for the bones that actually
    moved, ``None`` being the armature root.
    """
    view_layer = bpy.context.view_layer
    previous_active = view_layer.objects.active
    previous_mode = arm_copy.mode
    reparented = {}
    try:
        if arm_copy.mode != "EDIT":
            view_layer.objects.active = arm_copy
            bpy.ops.object.mode_set(mode="EDIT")
        for edit_bone in arm_copy.data.edit_bones:
            if not edit_bone.use_deform:
                continue
            seen = set()
            ancestor = edit_bone.parent
            while ancestor is not None and not ancestor.use_deform:
                if ancestor.name in seen:
                    # Cycle guard: keep the bone where it is rather than
                    # re-parenting it on a chain that is already broken.
                    ancestor = edit_bone.parent
                    break
                seen.add(ancestor.name)
                ancestor = ancestor.parent
            if ancestor is edit_bone.parent:
                continue
            edit_bone.use_connect = False
            edit_bone.parent = ancestor
            reparented[edit_bone.name] = None if ancestor is None else ancestor.name
    finally:
        if arm_copy.mode != previous_mode:
            bpy.ops.object.mode_set(mode=previous_mode)
        view_layer.objects.active = previous_active
    return reparented


def _snapshot_constraint_subtargets(arm_obj):
    """``[(pose_bone_name, index, subtarget, [(item_index, subtarget)])]``.

    Only the constraints (and the ``targets`` items) pointing inside
    ``arm_obj`` are kept; ``subtarget`` is ``None`` when the constraint targets
    another object. The names are the ones from *before* the rename.
    """
    snapshot = []
    for pose_bone in arm_obj.pose.bones:
        for index, constraint in enumerate(pose_bone.constraints):
            subtarget = None
            if getattr(constraint, "target", None) == arm_obj:
                subtarget = getattr(constraint, "subtarget", "")
            items = [
                (item_index, getattr(item, "subtarget", ""))
                for item_index, item in enumerate(
                    getattr(constraint, "targets", None) or ()
                )
                if getattr(item, "target", None) == arm_obj
            ]
            if subtarget is not None or items:
                snapshot.append((pose_bone.name, index, subtarget, items))
    return snapshot


def _restore_constraint_subtargets(arm_obj, snapshot, rename_map):
    """Re-point the snapshotted ``subtarget``s through ``rename_map``.

    The snapshot carries the pose bone names from before the rename and the
    armature now carries the new ones, so both the pose bone lookup and the
    subtarget lookup go through ``rename_map``.
    """
    for pose_name, index, subtarget, items in snapshot:
        pose_bone = arm_obj.pose.bones.get(rename_map.get(pose_name, pose_name))
        if pose_bone is None or index >= len(pose_bone.constraints):
            continue
        constraint = pose_bone.constraints[index]
        if subtarget is not None:
            constraint.subtarget = rename_map.get(subtarget, subtarget)
        targets = getattr(constraint, "targets", None)
        if targets is None:
            continue
        for item_index, item_subtarget in items:
            if item_index >= len(targets):
                continue
            targets[item_index].subtarget = rename_map.get(item_subtarget, item_subtarget)


def sanitize_export_bone_names(arm_copy, mesh_copies=(), action_copies=()):
    """Rename the bones of ``arm_copy`` to engine-safe names, everywhere.

    Rules, applied to every bone of the armature in armature order:

    1. the ``DEF-`` / ``DEF_`` prefix of the naming conventions is stripped
       (case-insensitive);
    2. everything that is not a word character (dots, spaces, dashes) becomes
       ``_``;
    3. repeated ``_`` are collapsed, leading and trailing ones are removed;
    4. an empty result falls back to ``bone``;
    5. the name is cut to :data:`MAX_BONE_NAME_BYTES` UTF-8 bytes without
       splitting a character;
    6. collisions are resolved deterministically with ``_01``, ``_02``, ...
       suffixes.

    Only the given copies are touched: the bones of ``arm_copy``, the
    ``subtarget`` of its constraints (and of their ``targets`` items) pointing
    inside ``arm_copy``, the vertex groups of ``mesh_copies`` and the
    ``data_path`` of every F-Curve of ``action_copies``, legacy and slotted.
    Bones and vertex groups are renamed in two passes through unique temporary
    names, so a swap cannot collide.

    Returns ``{old_name: new_name}`` for the bones whose name changed, and an
    empty dict (nothing renamed, nothing touched) when every name was already
    engine-safe.
    """
    bones = arm_copy.data.bones
    assigned = _assign_export_names([bone.name for bone in bones])
    rename_map = {old: new for old, new in assigned.items() if old != new}
    if not rename_map:
        return {}

    # The subtargets are snapshotted once, *before* any rename: renaming a bone
    # makes Blender hook the constraints that point at it, so reading
    # ``constraint.subtarget`` again after ``_rename_two_pass`` returns an
    # already-hooked name and a swap or a collision gets renamed twice
    # (``A.01`` -> ``A_01`` -> ``A_01_01``).
    subtarget_snapshot = _snapshot_constraint_subtargets(arm_copy)
    _rename_two_pass(bones, rename_map)
    _restore_constraint_subtargets(arm_copy, subtarget_snapshot, rename_map)

    for mesh_copy in mesh_copies or ():
        _rename_two_pass(mesh_copy.vertex_groups, rename_map)

    visited = set()
    for action in action_copies or ():
        for fcurve in _iter_action_fcurves(action):
            pointer = fcurve.as_pointer() if hasattr(fcurve, "as_pointer") else id(fcurve)
            if pointer in visited:
                continue
            visited.add(pointer)
            data_path = _rewrite_bone_data_path(fcurve.data_path, rename_map)
            if data_path != fcurve.data_path:
                fcurve.data_path = data_path

    return rename_map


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
    clean_export_names=False,
    flatten_deform=False,
    segment_budget_mode=NATIVE_OR_CAP,
    adaptive_error_mm=2.0,
    target_total_bones=60,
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

    The order of the pass is fixed, all of it on the temporary copy:
    convert, transfer the weights, ``flatten_deform`` (see
    :func:`flatten_non_deform_parents`), bake, ``clean_export_names`` (see
    :func:`sanitize_export_bone_names`, applied to the duplicate actions *and*
    to the action the bake left active), then export. The name cleanup runs
    last so the F-Curves it rewrites are the baked ones, and the export sees
    the final names.

    ``segment_budget_mode``, ``adaptive_error_mm`` and ``target_total_bones``
    are forwarded to :func:`core.segments.convert_bbones_to_segments`.
    """
    from .bake import _reset_pose_bones, bake_segments_animation
    from .segments import convert_bbones_to_segments, is_convertible_bone
    from .weights import transfer_bbone_weights

    active_scene = bpy.context.scene if scene is None else scene
    view_layer = bpy.context.view_layer
    meshes = find_rigged_meshes(arm_obj, scene=scene) if mesh_objs is None else list(mesh_objs)
    snapshot = {_action: _action_paths(_action) for _action in bpy.data.actions}

    previous_active = view_layer.objects.active
    previous_mode = (
        getattr(previous_active, "mode", "OBJECT")
        if previous_active is not None
        else "OBJECT"
    )
    arm_orig_mode = arm_obj.mode
    previous_selection = [obj for obj in view_layer.objects if obj is not None and obj.select_get()]

    f_start = active_scene.frame_start if frame_start is None else int(frame_start)
    f_end = active_scene.frame_end if frame_end is None else int(frame_end)
    step = int(frame_step)
    previous_frame = active_scene.frame_current

    arm_copy = None
    action_copies = []
    mesh_copies = []

    try:
        if arm_obj.mode != "OBJECT":
            view_layer.objects.active = arm_obj
            bpy.ops.object.mode_set(mode="OBJECT")

        arm_copy = arm_obj.copy()
        arm_copy.data = arm_obj.data.copy()
        active_scene.collection.objects.link(arm_copy)
        action_copies, bake_targets = _copy_rig_animation(
            arm_obj, arm_copy, bake_all_actions
        )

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

        view_layer.update()
        # The bake must only ever see the copies selected: deselect everything
        # else so the original rig can never receive baked keys.
        for obj in view_layer.objects:
            if obj is not None:
                obj.select_set(False)
        arm_copy.select_set(True)
        view_layer.objects.active = arm_copy

        anim_data = arm_copy.animation_data
        has_active_action = anim_data is not None and anim_data.action is not None
        actions_to_sample = (
            list(bake_targets)
            if bake_targets
            else ([anim_data.action] if has_active_action else [])
        )
        candidate_deform = []
        if flatten_deform and actions_to_sample:
            convertible_set = {
                bone.name
                for bone in arm_copy.data.bones
                if (bone_names is None or bone.name in bone_names)
                and is_convertible_bone(bone, deform_only=deform_only)
            }
            candidate_deform = [
                bone.name
                for bone in arm_copy.data.bones
                if bone.use_deform
                and bone.name not in convertible_set
                and bone.parent is not None
                and (not bone.parent.use_deform or bone.parent.name in convertible_set)
            ]

        sampled_reparented = {}
        sampled_frames = (
            list(range(f_start, f_end + 1, step))
            if (candidate_deform and step > 0 and f_end >= f_start)
            else []
        )
        if candidate_deform and sampled_frames:
            from .bake import assign_armature_action

            orig_action = anim_data.action if anim_data is not None else None
            orig_slot = getattr(anim_data, "action_slot", None) if anim_data is not None else None
            orig_use_nla = getattr(anim_data, "use_nla", True) if anim_data is not None else True
            try:
                if anim_data is not None and bake_targets:
                    anim_data.use_nla = False
                for act in actions_to_sample:
                    if bake_targets:
                        _reset_pose_bones(arm_copy)
                        assign_armature_action(arm_copy, act)
                    per_frame = {}
                    for frame in sampled_frames:
                        active_scene.frame_set(frame)
                        view_layer.update()
                        per_frame[frame] = {
                            bname: arm_copy.pose.bones[bname].matrix.copy()
                            for bname in candidate_deform
                        }
                    sampled_reparented[act] = per_frame
            finally:
                if anim_data is not None:
                    anim_data.use_nla = orig_use_nla
                    if bake_targets:
                        _reset_pose_bones(arm_copy)
                        anim_data.action = orig_action
                        if orig_slot is not None:
                            try:
                                anim_data.action_slot = orig_slot
                            except (TypeError, RuntimeError):
                                pass
                active_scene.frame_set(previous_frame)

        convert_report = convert_bbones_to_segments(
            arm_copy,
            bone_names=bone_names,
            deform_only=deform_only,
            max_segments=max_segments,
            segment_budget_mode=segment_budget_mode,
            adaptive_error_mm=adaptive_error_mm,
            target_total_bones=target_total_bones,
        )
        if mesh_copies:
            transfer_bbone_weights(
                arm_copy,
                mesh_objs=mesh_copies,
                normalize_deform=normalize_deform,
                remove_source_weights=remove_source_weights,
                bone_names=bone_names,
            )

        seg_names = set(convert_report.get("created", ()))
        reparented_deform = []
        if flatten_deform and actions_to_sample:
            reparented_deform = [
                bone.name
                for bone in arm_copy.data.bones
                if bone.use_deform
                and bone.parent is not None
                and not bone.parent.use_deform
                and bone.name not in seg_names
            ]
            if reparented_deform:
                def _bone_depth(bone_name):
                    depth = 0
                    cur = arm_copy.data.bones.get(bone_name)
                    while cur is not None and cur.parent is not None:
                        depth += 1
                        cur = cur.parent
                    return depth

                reparented_deform.sort(key=_bone_depth)

        def _write_reparented_keyframes(action_obj):
            per_frame = sampled_reparented.get(action_obj)
            if not per_frame:
                return
            for frame in sampled_frames:
                frame_mats = per_frame[frame]
                active_scene.frame_set(frame)
                view_layer.update()
                for bname in reparented_deform:
                    pb = arm_copy.pose.bones.get(bname)
                    if pb is None:
                        continue
                    target_mat = frame_mats[bname]
                    new_parent = pb.parent
                    if new_parent is None:
                        basis = pb.bone.matrix_local.inverted() @ target_mat
                    else:
                        basis = (
                            pb.bone.matrix_local.inverted()
                            @ new_parent.bone.matrix_local
                            @ new_parent.matrix.inverted()
                            @ target_mat
                        )
                    loc, quat, scale = basis.decompose()
                    pb.location = loc
                    if pb.rotation_mode == "QUATERNION":
                        pb.rotation_quaternion = quat
                        rot_path = "rotation_quaternion"
                    elif pb.rotation_mode == "AXIS_ANGLE":
                        axis, angle = quat.to_axis_angle()
                        pb.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
                        rot_path = "rotation_axis_angle"
                    else:
                        pb.rotation_euler = quat.to_euler(pb.rotation_mode)
                        rot_path = "rotation_euler"
                    pb.scale = scale
                    pb.keyframe_insert("location", frame=frame)
                    pb.keyframe_insert(rot_path, frame=frame)
                    pb.keyframe_insert("scale", frame=frame)
                    if len(reparented_deform) > 1:
                        view_layer.update()

        if flatten_deform:
            flatten_non_deform_parents(arm_copy)
        actions_baked = []
        if bake_targets:
            # One bake per duplicate, never the file-wide scan: the original
            # actions of the user stay out of reach.
            from .bake import assign_armature_action

            orig_bake_use_nla = getattr(anim_data, "use_nla", True) if anim_data is not None else True
            try:
                if arm_copy.animation_data is not None:
                    arm_copy.animation_data.use_nla = False
                for action_copy in bake_targets:
                    _reset_pose_bones(arm_copy)
                    assign_armature_action(arm_copy, action_copy)
                    bake_segments_animation(
                        arm_copy,
                        frame_start=f_start,
                        frame_end=f_end,
                        step=step,
                        bone_names=bone_names,
                        remove_constraints=remove_constraints,
                        bake_all_actions=False,
                    )
                    _write_reparented_keyframes(action_copy)
                    actions_baked.append(action_copy.name)
            finally:
                if arm_copy.animation_data is not None:
                    arm_copy.animation_data.use_nla = orig_bake_use_nla
        else:
            bake_segments_animation(
                arm_copy,
                frame_start=f_start,
                frame_end=f_end,
                step=step,
                bone_names=bone_names,
                remove_constraints=remove_constraints,
                bake_all_actions=False,
            )
            if arm_copy.animation_data is not None and arm_copy.animation_data.action is not None:
                _write_reparented_keyframes(arm_copy.animation_data.action)
        if clean_export_names:
            # The bake may have created an action of its own on an animated
            # rig: it is the one left active, so it joins the duplicates.
            all_copy_actions = list(action_copies)
            active_action = None
            if arm_copy.animation_data is not None:
                active_action = arm_copy.animation_data.action
            if active_action is not None and active_action not in all_copy_actions:
                all_copy_actions.append(active_action)
            sanitize_export_bone_names(
                arm_copy,
                mesh_copies=mesh_copies,
                action_copies=all_copy_actions,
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
        if arm_copy is not None:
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
            active_scene.frame_set(previous_frame)
        except (ReferenceError, RuntimeError):
            pass
        try:
            view_layer.update()
            for obj in view_layer.objects:
                if obj is not None:
                    obj.select_set(obj in previous_selection)
            if arm_obj != previous_active and arm_orig_mode != "OBJECT":
                try:
                    if arm_obj.mode != arm_orig_mode:
                        view_layer.objects.active = arm_obj
                        bpy.ops.object.mode_set(mode=arm_orig_mode)
                except RuntimeError:
                    pass
            view_layer.objects.active = previous_active
            if previous_active is not None and previous_mode != "OBJECT":
                try:
                    if previous_active.mode != previous_mode:
                        bpy.ops.object.mode_set(mode=previous_mode)
                except RuntimeError:
                    pass
        except (ReferenceError, RuntimeError):
            pass
