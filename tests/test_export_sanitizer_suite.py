# -*- coding: utf-8 -*-
"""Export sanitizer suite for BBone to Bones.

Covers the three pieces of the clean-export pass:

1. ``core.sanitize_export_bone_names`` naming rules and collision handling;
2. the same function swapping bones, vertex groups, constraint subtargets and
   F-Curve data paths (real slotted ``channelbags`` plus a duck-typed legacy
   ``action.fcurves`` store);
3. ``core.flatten_non_deform_parents``;
4. ``core.export_copy`` with ``clean_export_names`` / ``flatten_deform`` on,
   checked through a real glTF and FBX re-import;
5. the same call with the two flags left at their defaults, which must keep
   the v1.0.1 output untouched.

Usage:
    blender -b -noaudio --python tests/test_export_sanitizer_suite.py

The verdict is the LAST line of stdout:
    RISULTATO passati=X falliti=Y totale=N
"""

import math
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

RESULTS = []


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


def _expect(condition, message):
    """Raise ``AssertionError(message)`` when ``condition`` is false."""
    if not condition:
        raise AssertionError(message)


def _encoded_len(name):
    return len(name.encode("utf-8"))


def _new_armature(name, specs, frame_end=None):
    """Build an armature object from ``specs`` dicts and leave Object mode.

    Every spec accepts ``name`` plus optional ``head``, ``tail``, ``parent``,
    ``deform``, ``connect`` and ``bbone`` (segment count).
    """
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    if frame_end is not None:
        scene = bpy.context.scene
        scene.frame_start = 1
        scene.frame_end = frame_end
    arm_data = bpy.data.armatures.new(name + "Data")
    arm_obj = bpy.data.objects.new(name, arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = arm_data.edit_bones
    for spec in specs:
        edit_bone = edit_bones.new(spec["name"])
        edit_bone.head = spec.get("head", (0.0, 0.0, 0.0))
        edit_bone.tail = spec.get("tail", (0.0, 0.0, 1.0))
        if spec.get("parent"):
            edit_bone.parent = edit_bones[spec["parent"]]
        edit_bone.use_deform = spec.get("deform", True)
        edit_bone.use_connect = spec.get("connect", False)
        if spec.get("bbone"):
            edit_bone.bbone_segments = spec["bbone"]
            edit_bone.bbone_x = 0.12
            edit_bone.bbone_z = 0.12
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


def _action_paths(action):
    """Return every F-Curve data path of ``action``, legacy store included."""
    paths = []
    for fcurve in getattr(action, "fcurves", None) or ():
        paths.append(fcurve.data_path)
    for layer in getattr(action, "layers", None) or ():
        for strip in getattr(layer, "strips", ()):
            for bag in getattr(strip, "channelbags", ()):
                for fcurve in getattr(bag, "fcurves", ()):
                    paths.append(fcurve.data_path)
    return sorted(paths)


def _all_action_paths():
    """Return ``{action_name: sorted data paths}`` for the whole file."""
    import bpy

    return {action.name: _action_paths(action) for action in bpy.data.actions}


class _FakeFCurve:
    """Minimal stand-in for a legacy ``action.fcurves`` entry."""

    def __init__(self, data_path):
        self.data_path = data_path


class _FakeAction:
    """Duck-typed legacy action: ``fcurves`` and no slotted ``layers``."""

    def __init__(self, data_paths):
        self.fcurves = [_FakeFCurve(path) for path in data_paths]


def test_sanitize_rules_and_collisions():
    """Sanitizer rules: prefix, invalid chars, empty fallback, dedupe, bytes."""
    core = _core()

    # Blender itself refuses a bone name longer than 63 UTF-8 bytes, so the two
    # long names are built at the cap: the second one is distinct only by the
    # trailing dot and shares the sanitized base with the first, which is the
    # case that forces the truncating ``_01`` suffix.
    long_plain = "\u00e9\u03b1" * 15
    long_dotted = long_plain + "."
    _expect(_encoded_len(long_plain) == 60, "fixture: long_plain is not 60 bytes")
    _expect(_encoded_len(long_dotted) == 61, "fixture: long_dotted is not 61 bytes")

    requested = [
        "DEF-Spine",
        "def_Chest",
        "Arm.L.001",
        "Leg Left/Upper",
        "...",
        "---",
        "Arm",
        "DEF-Arm",
        long_plain,
        long_dotted,
    ]
    arm = _new_armature("SanitizeRig", [{"name": name} for name in requested])
    order = [bone.name for bone in arm.data.bones]
    _expect(order == requested, "fixture: armature order changed: {0}".format(order))

    renames = core.sanitize_export_bone_names(arm)

    _expect(renames.get("DEF-Spine") == "Spine", "DEF- prefix not stripped: {0}".format(renames.get("DEF-Spine")))
    _expect(renames.get("def_Chest") == "Chest", "def_ prefix not stripped: {0}".format(renames.get("def_Chest")))
    _expect(
        renames.get("Arm.L.001") == "Arm_L_001",
        "dots not replaced with single underscores: {0}".format(renames.get("Arm.L.001")),
    )
    _expect(
        renames.get("Leg Left/Upper") == "Leg_Left_Upper",
        "spaces and slash not collapsed to underscores: {0}".format(renames.get("Leg Left/Upper")),
    )
    _expect(renames.get("DEF-Arm") == "Arm_01", "collision with 'Arm' not deduplicated: {0}".format(renames.get("DEF-Arm")))

    empty_names = [name for name in order if name in ("...", "---")]
    first_empty, second_empty = empty_names[0], empty_names[1]
    _expect(renames.get(first_empty) == "bone", "empty name fallback is not 'bone': {0}".format(renames.get(first_empty)))
    _expect(
        renames.get(second_empty) == "bone_01",
        "second empty name is not 'bone_01': {0}".format(renames.get(second_empty)),
    )

    final_names = [bone.name for bone in arm.data.bones]
    _expect(len(set(final_names)) == len(final_names), "duplicate bone names after sanitizing: {0}".format(final_names))
    for name in final_names:
        _expect(_encoded_len(name) <= 63, "name over 63 UTF-8 bytes: {0!r} ({1})".format(name, _encoded_len(name)))
        lowered = name.lower()
        _expect(
            not lowered.startswith("def-") and not lowered.startswith("def_"),
            "DEF prefix survived: {0!r}".format(name),
        )
    _expect("Arm" in final_names, "already-clean 'Arm' was renamed")
    _expect(long_plain in final_names, "already-clean long name was renamed: {0}".format(final_names))

    long_results = [name for name in final_names if name != long_plain and name.startswith(long_plain[:4])]
    _expect(len(long_results) == 1, "long name collision not deduplicated: {0}".format(long_results))
    long_result = long_results[0]
    _expect(long_result.endswith("_01"), "long name collision has no _01 suffix: {0!r}".format(long_result))
    _expect(
        _encoded_len(long_result) == 63,
        "truncated long name is not exactly 63 bytes: {0!r} ({1})".format(long_result, _encoded_len(long_result)),
    )

    _expect(core.sanitize_export_bone_names(arm) == {}, "sanitizing twice is not idempotent")
    return "10 bones, {0} renamed, long name cut to 63 bytes".format(len(renames))


def test_sanitize_swap_constraints_vgroups_and_fcurves():
    """Renames swap safely across bones, vertex groups, constraints and F-Curves."""
    import bpy

    core = _core()
    arm = _new_armature(
        "SwapRig",
        [
            {"name": "A.01", "tail": (0.0, 0.0, 1.0)},
            {"name": "A_01", "tail": (0.0, 0.5, 1.0)},
            {"name": "DEF-Ctrl.L", "tail": (1.0, 0.0, 1.0)},
            {"name": 'Arm"Quote', "tail": (0.0, 1.0, 1.0)},
            {"name": "Arm'Single", "tail": (1.0, 1.0, 1.0)},
            {"name": "TargetBone", "tail": (0.0, 0.0, 2.0)},
        ],
    )
    order = [bone.name for bone in arm.data.bones]

    mesh_data = bpy.data.meshes.new("SwapMesh")
    mesh_obj = bpy.data.objects.new("SwapMesh", mesh_data)
    bpy.context.scene.collection.objects.link(mesh_obj)
    for group_name in ("A.01", "A_01"):
        mesh_obj.vertex_groups.new(name=group_name)

    constraint = arm.pose.bones["TargetBone"].constraints.new("COPY_TRANSFORMS")
    constraint.target = arm
    constraint.subtarget = "DEF-Ctrl.L"

    # Real Blender 5.x store: slotted channelbags created by keyframe insertion.
    # ``Arm"Quote`` lands as an escaped name, ``Arm'Single`` as a plain one.
    for bone_name in ("DEF-Ctrl.L", 'Arm"Quote', "Arm'Single"):
        arm.pose.bones[bone_name].keyframe_insert("location", frame=1)
    real_action = arm.animation_data.action
    real_before = _action_paths(real_action)
    _expect(
        'pose.bones["DEF-Ctrl.L"].location' in real_before,
        "fixture: real channelbag paths missing: {0}".format(real_before),
    )
    _expect(
        'pose.bones["Arm\\"Quote"].location' in real_before,
        "fixture: escaped double quote not present in the real paths: {0}".format(real_before),
    )

    fake_action = _FakeAction(
        [
            'pose.bones["DEF-Ctrl.L"].location',
            'pose.bones["Arm\\"Quote"].location',
            "pose.bones['Arm\\'Single'].rotation_quaternion",
            'pose.bones["Untouched"].scale',
            "location",
        ]
    )

    renames = core.sanitize_export_bone_names(arm, mesh_copies=[mesh_obj], action_copies=[real_action, fake_action])

    expected_renames = {"A.01": "A_01", "A_01": "A_01_01", "DEF-Ctrl.L": "Ctrl_L"}
    for old, new in expected_renames.items():
        _expect(renames.get(old) == new, "{0} renamed to {1}, expected {2}".format(old, renames.get(old), new))
    _expect(renames.get('Arm"Quote') == "Arm_Quote", "double quote not sanitized: {0}".format(renames.get('Arm"Quote')))
    _expect(renames.get("Arm'Single") == "Arm_Single", "single quote not sanitized: {0}".format(renames.get("Arm'Single")))
    _expect("TargetBone" not in renames, "already-clean bone was renamed")

    bone_names = [bone.name for bone in arm.data.bones]
    _expect(bone_names == ["A_01", "A_01_01", "Ctrl_L", "Arm_Quote", "Arm_Single", "TargetBone"], "bones after swap: {0}".format(bone_names))
    _expect(not any("__btob_tmp_" in name for name in bone_names), "temporary name leaked into the armature")
    # A single-pass rename would have let Blender append '.001' here.
    _expect(not any(".001" in name for name in bone_names), "Blender auto-suffix leaked in: {0}".format(bone_names))

    group_names = [group.name for group in mesh_obj.vertex_groups]
    _expect(group_names == ["A_01", "A_01_01"], "vertex groups not swapped: {0}".format(group_names))

    _expect(constraint.subtarget == "Ctrl_L", "constraint subtarget not remapped: {0}".format(constraint.subtarget))

    real_after = _action_paths(real_action)
    expected_real = [
        'pose.bones["Arm_Quote"].location',
        'pose.bones["Arm_Single"].location',
        'pose.bones["Ctrl_L"].location',
    ]
    _expect(set(real_after) == set(expected_real), "real channelbag paths: {0}".format(real_after))
    _expect(not any("DEF-" in path for path in real_after), "old bone name survived in the real paths: {0}".format(real_after))

    fake_after = [fcurve.data_path for fcurve in fake_action.fcurves]
    expected_fake = [
        'pose.bones["Ctrl_L"].location',
        'pose.bones["Arm_Quote"].location',
        "pose.bones['Arm_Single'].rotation_quaternion",
        'pose.bones["Untouched"].scale',
        "location",
    ]
    _expect(fake_after == expected_fake, "legacy fcurve paths: {0}".format(fake_after))

    return "swap {0}, {1} real paths, {2} legacy paths".format(order[0:2], len(real_after), len(fake_after))


def test_flatten_non_deform_parents():
    """Deform bones are re-parented on their closest deforming ancestor."""
    core = _core()
    arm = _new_armature(
        "FlatRig",
        [
            {"name": "Root", "head": (0.0, 0.0, 0.0), "tail": (0.0, 0.0, 1.0)},
            {"name": "MCH_Mid1", "head": (0.0, 0.0, 1.0), "tail": (0.0, 0.0, 2.0), "parent": "Root", "deform": False},
            {"name": "MCH_Mid2", "head": (0.0, 0.0, 2.0), "tail": (0.0, 0.0, 3.0), "parent": "MCH_Mid1", "deform": False},
            {
                "name": "DEF-Child",
                "head": (0.0, 0.0, 3.0),
                "tail": (0.0, 0.0, 4.0),
                "parent": "MCH_Mid2",
                "connect": True,
            },
            {"name": "MCH_Top", "head": (0.5, 0.0, 0.0), "tail": (0.5, 0.0, 1.0), "deform": False},
            {"name": "DEF-Floating", "head": (0.5, 0.0, 1.0), "tail": (0.5, 0.0, 2.0), "parent": "MCH_Top"},
        ],
    )
    _expect(arm.mode == "OBJECT", "fixture: armature left in {0} mode".format(arm.mode))
    _expect(arm.data.bones["DEF-Child"].use_connect, "fixture: DEF-Child is not connected")

    moved = core.flatten_non_deform_parents(arm)

    _expect(moved == {"DEF-Child": "Root", "DEF-Floating": None}, "flatten report: {0}".format(moved))
    child = arm.data.bones["DEF-Child"]
    floating = arm.data.bones["DEF-Floating"]
    _expect(child.parent is not None and child.parent.name == "Root", "DEF-Child parent: {0}".format(child.parent))
    _expect(child.use_connect is False, "DEF-Child still connected after flattening")
    _expect(floating.parent is None, "DEF-Floating parent: {0}".format(floating.parent))
    _expect(floating.use_connect is False, "DEF-Floating is connected")
    _expect(arm.data.bones["MCH_Mid1"].parent.name == "Root", "non-deform MCH_Mid1 was moved")
    _expect(arm.data.bones["MCH_Mid2"].parent.name == "MCH_Mid1", "non-deform MCH_Mid2 was moved")
    _expect(arm.data.bones["Root"].parent is None, "root bone gained a parent")
    _expect(arm.mode == "OBJECT", "armature left in {0} mode after flattening".format(arm.mode))
    return "2 deform bones re-parented, mode restored"


def _build_export_rig():
    """Realistic rig: MCH parent, two 6-segment B-Bones, tube mesh, action + NLA."""
    import bpy

    arm = _new_armature(
        "TubeRig",
        [
            {"name": "Root", "head": (0.0, 0.0, 0.0), "tail": (0.0, 0.0, 0.5)},
            {"name": "MCH_Ctrl", "head": (0.0, 0.0, 0.5), "tail": (0.0, 0.0, 1.0), "parent": "Root", "deform": False},
            {
                "name": "DEF-Spine.000",
                "head": (0.0, 0.0, 1.0),
                "tail": (0.0, 0.0, 2.0),
                "parent": "MCH_Ctrl",
                "bbone": 6,
            },
            {
                "name": "DEF_Arm.L",
                "head": (0.0, 0.0, 2.0),
                "tail": (0.0, 0.0, 3.0),
                "parent": "DEF-Spine.000",
                "bbone": 6,
            },
        ],
        frame_end=10,
    )

    rings, sides = 12, 8
    verts = []
    for ring in range(rings):
        z = 0.95 + (3.0 - 0.95) * ring / (rings - 1)
        for side in range(sides):
            angle = 2.0 * math.pi * side / sides
            verts.append((0.12 * math.cos(angle), 0.12 * math.sin(angle), z))
    faces = []
    for ring in range(rings - 1):
        for side in range(sides):
            a = ring * sides + side
            b = ring * sides + (side + 1) % sides
            c = (ring + 1) * sides + (side + 1) % sides
            d = (ring + 1) * sides + side
            faces.append((a, b, c, d))

    mesh_data = bpy.data.meshes.new("TubeMesh")
    mesh_data.from_pydata(verts, [], faces)
    mesh_data.update()
    tube = bpy.data.objects.new("Tube", mesh_data)
    bpy.context.scene.collection.objects.link(tube)
    tube.parent = arm
    tube.modifiers.new("Armature", "ARMATURE").object = arm
    spine_group = tube.vertex_groups.new(name="DEF-Spine.000")
    arm_group = tube.vertex_groups.new(name="DEF_Arm.L")
    for index, vertex in enumerate(verts):
        if vertex[2] < 2.0:
            spine_group.add([index], 1.0, "REPLACE")
        else:
            arm_group.add([index], 1.0, "REPLACE")

    bpy.context.view_layer.objects.active = arm
    spine_bone = arm.pose.bones["DEF-Spine.000"]
    for frame in (1, 10):
        spine_bone.rotation_quaternion = (0.96, 0.28, 0.0, 0.0)
        spine_bone.keyframe_insert("rotation_quaternion", frame=frame)
    main_action = arm.animation_data.action
    main_action.name = "TubeAction"

    nla_action = bpy.data.actions.new("TubeNLAAction")
    arm.animation_data.action = nla_action
    arm_bone = arm.pose.bones["DEF_Arm.L"]
    for frame in (1, 10):
        arm_bone.rotation_quaternion = (0.9, 0.0, 0.3, 0.0)
        arm_bone.keyframe_insert("rotation_quaternion", frame=frame)
    nla_action = arm.animation_data.action
    arm.animation_data.action = main_action
    track = arm.animation_data.nla_tracks.new()
    track.name = "NLATrack"
    track.strips.new("NLAStrip", 1, nla_action)
    return arm, tube


def _reimport(path, importer):
    """Load ``path`` in an empty scene and return bones, parents and vgroups."""
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    importer(filepath=path)
    armatures = [obj for obj in bpy.data.objects if obj.type == "ARMATURE"]
    _expect(
        len(armatures) == 1,
        "expected one re-imported armature from {0}, got {1}".format(os.path.basename(path), [o.name for o in armatures]),
    )
    arm = armatures[0]
    bone_names = [bone.name for bone in arm.data.bones]
    parents = {bone.name: (bone.parent.name if bone.parent else None) for bone in arm.data.bones}
    groups = set()
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        groups.update(group.name for group in obj.vertex_groups)
    return arm, bone_names, parents, groups


def test_export_copy_clean_names_and_flatten_e2e():
    """export_copy cleans and flattens the export while leaving the rig intact."""
    import bpy

    core = _core()
    arm, tube = _build_export_rig()

    objects_before = {obj.name for obj in bpy.data.objects}
    armatures_before = {armature.name for armature in bpy.data.armatures}
    meshes_before = {mesh.name for mesh in bpy.data.meshes}
    actions_before = set(_all_action_paths())
    paths_before = _all_action_paths()
    bones_before = [bone.name for bone in arm.data.bones]
    groups_before = [group.name for group in tube.vertex_groups]

    out_dir = tempfile.mkdtemp(prefix="btob_sanitizer_e2e_")
    try:
        glb_path = os.path.join(out_dir, "tube_clean.glb")
        fbx_path = os.path.join(out_dir, "tube_clean.fbx")
        glb_report = core.export_copy(
            arm,
            glb_path,
            preset="GODOT",
            mesh_objs=[tube],
            bake_all_actions=True,
            clean_export_names=True,
            flatten_deform=True,
        )
        _expect(glb_report.get("format") == "GLTF", "glTF report format: {0}".format(glb_report.get("format")))
        _expect(os.path.isfile(glb_path) and os.path.getsize(glb_path) > 0, "empty .glb written")
        fbx_report = core.export_copy(
            arm,
            fbx_path,
            preset="UNITY",
            mesh_objs=[tube],
            bake_all_actions=True,
            clean_export_names=True,
            flatten_deform=True,
        )
        _expect(fbx_report.get("format") == "FBX", "FBX report format: {0}".format(fbx_report.get("format")))
        _expect(os.path.isfile(fbx_path) and os.path.getsize(fbx_path) > 0, "empty .fbx written")
        glb_size = os.path.getsize(glb_path)
        fbx_size = os.path.getsize(fbx_path)

        _expect({obj.name for obj in bpy.data.objects} == objects_before, "objects leaked: {0}".format(
            {obj.name for obj in bpy.data.objects} ^ objects_before))
        _expect({armature.name for armature in bpy.data.armatures} == armatures_before, "armatures leaked: {0}".format(
            {armature.name for armature in bpy.data.armatures} ^ armatures_before))
        _expect({mesh.name for mesh in bpy.data.meshes} == meshes_before, "meshes leaked: {0}".format(
            {mesh.name for mesh in bpy.data.meshes} ^ meshes_before))
        _expect(set(_all_action_paths()) == actions_before, "actions leaked: {0}".format(
            set(_all_action_paths()) ^ actions_before))
        orphans = [action.name for action in bpy.data.actions if action.users == 0]
        _expect(not orphans, "orphaned actions left behind: {0}".format(orphans))
        _expect([bone.name for bone in arm.data.bones] == bones_before, "original bones renamed: {0}".format(
            [bone.name for bone in arm.data.bones]))
        _expect([group.name for group in tube.vertex_groups] == groups_before, "original vertex groups renamed: {0}".format(
            [group.name for group in tube.vertex_groups]))
        _expect(_all_action_paths() == paths_before, "original action paths rewritten: {0}".format(
            _all_action_paths()))

        checks = (
            ("glb", glb_path, bpy.ops.import_scene.gltf),
            ("fbx", fbx_path, bpy.ops.import_scene.fbx),
        )
        for label, path, importer in checks:
            _arm, bone_names, parents, groups = _reimport(path, importer)
            _expect("MCH_Ctrl" not in bone_names, "{0}: non-deform MCH_Ctrl exported: {1}".format(label, bone_names))
            for name in bone_names:
                lowered = name.lower()
                _expect(
                    not lowered.startswith("def-") and not lowered.startswith("def_"),
                    "{0}: DEF prefix in the exported bone {1!r}".format(label, name),
                )
                _expect("." not in name, "{0}: engine-hostile dot in {1!r}".format(label, name))
            _expect(
                parents.get("Spine_000_seg_00") == "Root",
                "{0}: Spine_000_seg_00 parent is {1!r}, expected 'Root'".format(label, parents.get("Spine_000_seg_00")),
            )
            _expect("Root" in parents, "{0}: Root bone missing: {1}".format(label, bone_names))
            _expect(
                groups.issubset(set(bone_names)),
                "{0}: vertex groups without a bone: {1}".format(label, sorted(groups - set(bone_names))),
            )
            _expect("Spine_000_seg_00" in groups, "{0}: weights missing after the transfer: {1}".format(label, sorted(groups)))
            for group_name in groups:
                _expect("." not in group_name, "{0}: dot in the vertex group {1!r}".format(label, group_name))
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
    return "glb {0} B, fbx {1} B, originals intact".format(glb_size, fbx_size)


def test_export_copy_defaults_preserve_v101():
    """Default flags keep the v1.0.1 export byte-for-byte identical in naming."""
    import bpy

    core = _core()
    arm, tube = _build_export_rig()
    bones_before = [bone.name for bone in arm.data.bones]

    out_dir = tempfile.mkdtemp(prefix="btob_sanitizer_defaults_")
    try:
        glb_path = os.path.join(out_dir, "tube_default.glb")
        report = core.export_copy(
            arm,
            glb_path,
            preset="GODOT",
            mesh_objs=[tube],
            bake_all_actions=True,
        )
        _expect(report.get("format") == "GLTF", "glTF report format: {0}".format(report.get("format")))
        _expect(os.path.isfile(glb_path) and os.path.getsize(glb_path) > 0, "empty .glb written")
        _expect([bone.name for bone in arm.data.bones] == bones_before, "original bones renamed: {0}".format(
            [bone.name for bone in arm.data.bones]))

        _arm, bone_names, _parents, groups = _reimport(glb_path, bpy.ops.import_scene.gltf)
        _expect(
            "DEF-Spine.000_seg_00" in bone_names,
            "default export renamed the segments: {0}".format(sorted(bone_names)),
        )
        _expect(
            "DEF-Spine.000_seg_00" in groups,
            "default export left the vertex groups alone but the bone names changed: {0}".format(sorted(groups)),
        )
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
    return "v1.0.1 names preserved with default flags"


def test_sanitize_swap_collision_constraints_and_armature_targets():
    """Swap/collision bones preserve constraint subtargets and ARMATURE targets."""
    core = _core()
    arm = _new_armature(
        "SwapConstraintRig",
        [
            {"name": "A.01", "tail": (0.0, 0.0, 1.0)},
            {"name": "A_01", "tail": (0.0, 0.5, 1.0)},
            {"name": "DEF-Ctrl.L", "tail": (1.0, 0.0, 1.0)},
        ],
    )

    copy_con = arm.pose.bones["A.01"].constraints.new("COPY_TRANSFORMS")
    copy_con.target = arm
    copy_con.subtarget = "A_01"

    arm_con = arm.pose.bones["A_01"].constraints.new("ARMATURE")
    t0 = arm_con.targets.new()
    t0.target = arm
    t0.subtarget = "A.01"
    t1 = arm_con.targets.new()
    t1.target = arm
    t1.subtarget = "DEF-Ctrl.L"

    renames = core.sanitize_export_bone_names(arm)
    _expect(
        renames == {"A.01": "A_01", "A_01": "A_01_01", "DEF-Ctrl.L": "Ctrl_L"},
        "unexpected renames: {0}".format(renames),
    )

    pb_first = arm.pose.bones.get("A_01")
    pb_second = arm.pose.bones.get("A_01_01")
    _expect(pb_first is not None and pb_second is not None, "renamed pose bones missing")
    _expect(
        pb_first.constraints[0].subtarget == "A_01_01",
        "A.01 COPY_TRANSFORMS subtarget: {0!r}, expected 'A_01_01'".format(
            pb_first.constraints[0].subtarget
        ),
    )
    arm_targets = pb_second.constraints[0].targets
    _expect(
        arm_targets[0].subtarget == "A_01",
        "A_01 ARMATURE targets[0].subtarget: {0!r}, expected 'A_01'".format(
            arm_targets[0].subtarget
        ),
    )
    _expect(
        arm_targets[1].subtarget == "Ctrl_L",
        "A_01 ARMATURE targets[1].subtarget: {0!r}, expected 'Ctrl_L'".format(
            arm_targets[1].subtarget
        ),
    )
    return "swap constraint subtargets and ARMATURE targets preserved"


def test_flatten_deform_animated_mch_mid_non_bendy_child():
    """flatten_deform=True preserves non-bendy deform child driven by animated MCH_mid."""
    import bpy

    core = _core()
    arm = _new_armature(
        "MchMidRig",
        [
            {"name": "CTRL", "head": (0.0, 0.0, 0.0), "tail": (0.0, 0.0, 0.4), "deform": False},
            {"name": "MCH", "head": (0.0, 0.0, 0.4), "tail": (0.0, 0.0, 0.8), "parent": "CTRL", "deform": False},
            {"name": "DEF-parent", "head": (0.0, 0.0, 0.8), "tail": (0.0, 0.0, 1.8), "parent": "MCH", "bbone": 4},
            {"name": "MCH_mid", "head": (0.0, 0.0, 1.8), "tail": (0.0, 0.0, 2.2), "parent": "DEF-parent", "deform": False},
            {"name": "DEF-child", "head": (0.0, 0.0, 2.2), "tail": (0.0, 0.0, 3.0), "parent": "MCH_mid", "bbone": 1},
        ],
        frame_end=10,
    )

    rings, sides = 10, 6
    verts = []
    for ring in range(rings):
        if ring < 5:
            z = 0.8 + 0.75 * ring / 4.0
        else:
            z = 2.2 + 0.75 * (ring - 5) / 4.0
        for side in range(sides):
            angle = 2.0 * math.pi * side / sides
            verts.append((0.1 * math.cos(angle), 0.1 * math.sin(angle), z))
    faces = []
    for ring in range(rings - 1):
        for side in range(sides):
            a = ring * sides + side
            b = ring * sides + (side + 1) % sides
            c = (ring + 1) * sides + (side + 1) % sides
            d = (ring + 1) * sides + side
            faces.append((a, b, c, d))

    mesh_data = bpy.data.meshes.new("MchMidMesh")
    mesh_data.from_pydata(verts, [], faces)
    for poly in mesh_data.polygons:
        poly.use_smooth = True
    mesh_data.update()
    tube = bpy.data.objects.new("MchMidTube", mesh_data)
    bpy.context.scene.collection.objects.link(tube)
    tube.parent = arm
    tube.modifiers.new("Armature", "ARMATURE").object = arm
    parent_group = tube.vertex_groups.new(name="DEF-parent")
    child_group = tube.vertex_groups.new(name="DEF-child")
    for idx, v in enumerate(verts):
        if v[2] < 1.8:
            parent_group.add([idx], 1.0, "REPLACE")
        else:
            child_group.add([idx], 1.0, "REPLACE")

    bpy.context.view_layer.objects.active = arm
    ctrl_pb = arm.pose.bones["CTRL"]
    parent_pb = arm.pose.bones["DEF-parent"]
    mch_mid_pb = arm.pose.bones["MCH_mid"]

    ctrl_pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    ctrl_pb.keyframe_insert("rotation_quaternion", frame=1)
    ctrl_pb.rotation_quaternion = (0.96, 0.28, 0.0, 0.0)
    ctrl_pb.keyframe_insert("rotation_quaternion", frame=10)

    parent_pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    parent_pb.keyframe_insert("rotation_quaternion", frame=1)
    parent_pb.bbone_curveinx = 0.0
    parent_pb.keyframe_insert("bbone_curveinx", frame=1)
    parent_pb.rotation_quaternion = (0.95, 0.0, 0.31, 0.0)
    parent_pb.keyframe_insert("rotation_quaternion", frame=10)
    parent_pb.bbone_curveinx = 0.5
    parent_pb.keyframe_insert("bbone_curveinx", frame=10)

    mch_mid_pb.location = (0.0, 0.0, 0.0)
    mch_mid_pb.keyframe_insert("location", frame=1)
    mch_mid_pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    mch_mid_pb.keyframe_insert("rotation_quaternion", frame=1)
    mch_mid_pb.location = (0.15, -0.1, 0.05)
    mch_mid_pb.keyframe_insert("location", frame=10)
    mch_mid_pb.rotation_quaternion = (0.88, 0.0, 0.0, 0.47)
    mch_mid_pb.keyframe_insert("rotation_quaternion", frame=10)

    scene = bpy.context.scene
    ref_verts = {}
    ref_child_mats = {}
    sample_frames = (1, 5, 10)
    for f in sample_frames:
        scene.frame_set(f)
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = tube.evaluated_get(depsgraph)
        ref_verts[f] = [eval_obj.matrix_world @ v.co for v in eval_obj.data.vertices]
        ref_child_mats[f] = arm.matrix_world @ arm.pose.bones["DEF-child"].matrix.copy()

    travel = max((b - a).length for a, b in zip(ref_verts[1], ref_verts[10]))
    _expect(travel > 0.1, "fixture mesh barely moved: {0:.4f}".format(travel))

    out_dir = tempfile.mkdtemp(prefix="btob_flatten_mch_mid_")
    try:
        glb_path = os.path.join(out_dir, "mch_mid_flat.glb")
        report = core.export_copy(
            arm,
            glb_path,
            preset="GODOT",
            mesh_objs=[tube],
            flatten_deform=True,
            clean_export_names=False,
        )
        _expect(report.get("format") == "GLTF", "unexpected format: {0}".format(report.get("format")))

        re_arm, bone_names, parents, _groups = _reimport(glb_path, bpy.ops.import_scene.gltf)
        for hidden in ("CTRL", "MCH", "MCH_mid"):
            _expect(hidden not in bone_names, "non-deform {0} exported: {1}".format(hidden, bone_names))
        _expect(
            parents.get("DEF-child") == "DEF-parent_seg_03",
            "DEF-child parent is {0!r}, expected 'DEF-parent_seg_03'".format(parents.get("DEF-child")),
        )

        re_meshes = [
            obj for obj in bpy.data.objects
            if obj.type == "MESH" and any(m.type == "ARMATURE" for m in obj.modifiers)
        ]
        _expect(len(re_meshes) == 1, "expected 1 re-imported rigged mesh, got {0}".format([o.name for o in re_meshes]))
        re_mesh = re_meshes[0]

        if re_arm.animation_data is not None and re_arm.animation_data.action is None:
            for act in bpy.data.actions:
                re_arm.animation_data.action = act
                break

        re_scene = bpy.context.scene
        max_err = 0.0
        max_bone_err = 0.0
        for f in sample_frames:
            re_scene.frame_set(f)
            bpy.context.view_layer.update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            eval_obj = re_mesh.evaluated_get(depsgraph)
            cur = [eval_obj.matrix_world @ v.co for v in eval_obj.data.vertices]
            _expect(len(cur) == len(ref_verts[f]), "vertex count mismatch on frame {0}".format(f))
            err = max((c - r).length for c, r in zip(cur, ref_verts[f]))
            if err > max_err:
                max_err = err
            re_child_mat = re_arm.matrix_world @ re_arm.pose.bones["DEF-child"].matrix
            bone_err = (re_child_mat.translation - ref_child_mats[f].translation).length
            if bone_err > max_bone_err:
                max_bone_err = bone_err

        _expect(
            max_err <= core.POSE_MATCH_MAX_ERROR and max_bone_err <= core.POSE_MATCH_MAX_ERROR,
            "flatten_deform MCH_mid max_err={0:.6f} m, bone_err={1:.6f} m > {2:.6f} m".format(
                max_err, max_bone_err, core.POSE_MATCH_MAX_ERROR
            ),
        )
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
    return "max_err={0:.6f} m, bone_err={1:.6f} m <= {2:.6f} m".format(
        max_err, max_bone_err, core.POSE_MATCH_MAX_ERROR
    )


def main():
    """Run every check and print the expected verdict line."""
    print("BBone to Bones - export sanitizer suite")
    tests = (
        ("test_sanitize_rules_and_collisions", test_sanitize_rules_and_collisions),
        ("test_sanitize_swap_constraints_vgroups_and_fcurves", test_sanitize_swap_constraints_vgroups_and_fcurves),
        ("test_sanitize_swap_collision_constraints_and_armature_targets", test_sanitize_swap_collision_constraints_and_armature_targets),
        ("test_flatten_non_deform_parents", test_flatten_non_deform_parents),
        ("test_export_copy_clean_names_and_flatten_e2e", test_export_copy_clean_names_and_flatten_e2e),
        ("test_export_copy_defaults_preserve_v101", test_export_copy_defaults_preserve_v101),
        ("test_flatten_deform_animated_mch_mid_non_bendy_child", test_flatten_deform_animated_mch_mid_non_bendy_child),
    )
    for name, fn in tests:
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
    sys.exit(main())
