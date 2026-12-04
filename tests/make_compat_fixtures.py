# -*- coding: utf-8 -*-
"""Generate the compatibility fixtures under ``tests/fixtures/``.

Two minimal ``.blend`` files, frozen the way a user of an older add-on release
would have saved them. ``tests/test_compat_suite.py`` opens both and runs the
full convert -> bake -> revert round trip on each:

- ``compat_v021.blend``: a 0.2.1-era rig. One static root bone, ONE bendy
  chain of two bones (8 bbone segments each), one rigged mesh, NO animation
  and the factory scene frame range: nothing that post-dates the 0.2.1
  release exists in the file.
- ``compat_v030.blend``: a 0.3.0-era rig. Two bendy chains with DIFFERENT
  native segment counts (8 and 4: the LOD era of ``Max Segments``), one rigged
  mesh and a 30-frame action keying a root rotation and an animated bbone
  bend.

Both are saved from factory settings WITHOUT the add-on registered, so the
files carry no scene settings of the current release and stay light.

Usage (headless):
    blender -b -noaudio --python tests/make_compat_fixtures.py
"""

import os

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE_DIR = os.path.join(HERE, "fixtures")

# (file name, armature name, chains, animated)
# ``chains`` items are (bone prefix, bones per chain, bbone segments per bone).
FIXTURES = (
    ("compat_v021.blend", "CompatRig021", (("Spine021", 2, 8),), False),
    (
        "compat_v030.blend",
        "CompatRig030",
        (("Spine030", 2, 8), ("Tail030", 2, 4)),
        True,
    ),
)


def _build_armature(scene, arm_name, chains):
    """Create the armature with one static root and the given bendy chains."""
    import bpy

    arm_data = bpy.data.armatures.new(arm_name + "Data")
    arm_obj = bpy.data.objects.new(arm_name, arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")

    edit_bones = arm_data.edit_bones
    root = edit_bones.new("Root")
    root.head = (0.0, 0.0, 1.0)
    root.tail = (0.0, 0.0, 1.6)

    for chain_index, (prefix, bone_count, _segments) in enumerate(chains):
        origin_x = -1.5 + chain_index * 1.5
        previous = None
        for seg in range(bone_count):
            name = "{0}.{1:03d}".format(prefix, seg)
            bone = edit_bones.new(name)
            z0 = 2.0 + seg * 0.6
            bone.head = (origin_x, 0.0, z0)
            bone.tail = (origin_x, 0.0, z0 + 0.6)
            bone.use_connect = previous is not None
            if previous is None:
                bone.parent = root
            previous = bone

    bpy.ops.object.mode_set(mode="OBJECT")

    # Bendy parameters live on the (non-pose) bone data.
    for prefix, bone_count, segments in chains:
        for seg in range(bone_count):
            arm_data.bones["{0}.{1:03d}".format(prefix, seg)].bbone_segments = segments

    return arm_obj


def _bone_count_of(chains, prefix):
    """Bones per chain of the chain called ``prefix``."""
    for chain_prefix, bone_count, _segments in chains:
        if chain_prefix == prefix:
            return bone_count
    raise ValueError("unknown chain {0}".format(prefix))


def _bendy_bone_names(arm_obj):
    """Names of the bendy bones of ``arm_obj`` (bbone_segments > 1)."""
    return [
        bone.name
        for bone in arm_obj.data.bones
        if int(getattr(bone, "bbone_segments", 1)) > 1
    ]


def _build_mesh(scene, arm_obj, obj_name):
    """Create one small mesh parented to the armature with a modifier."""
    import bpy

    mesh_data = bpy.data.meshes.new(obj_name + "Data")
    side = 4
    verts = [
        (float(u) * 0.2 - 0.3, float(v) * 0.1 - 0.1, 2.0 + float(w) * 0.2)
        for u in range(side)
        for v in range(2)
        for w in range(2)
    ]
    faces = [
        (u * 4 + 0, u * 4 + 1, (u + 1) * 4 + 1, (u + 1) * 4 + 0)
        for u in range(side - 1)
    ] + [
        (u * 4 + 2, u * 4 + 3, (u + 1) * 4 + 3, (u + 1) * 4 + 2)
        for u in range(side - 1)
    ]
    mesh_data.from_pydata(verts, [], faces)
    mesh_data.validate()
    mesh_data.update()

    mesh_obj = bpy.data.objects.new(obj_name, mesh_data)
    scene.collection.objects.link(mesh_obj)
    mesh_obj.parent = arm_obj
    modifier = mesh_obj.modifiers.new(name="ArmRig", type="ARMATURE")
    modifier.object = arm_obj

    # One vertex group per bendy bone; every vertex weighted on the first one.
    bendy = _bendy_bone_names(arm_obj)
    for name in bendy:
        mesh_obj.vertex_groups.new(name=name)
    if bendy:
        mesh_obj.vertex_groups[bendy[0]].add(list(range(len(verts))), 1.0, "REPLACE")
    return mesh_obj


def _build_animation(scene, arm_obj):
    """Key a root rotation and an animated bbone bend over the scene range."""
    import bpy
    import math

    start = int(scene.frame_start)
    end = int(scene.frame_end)
    source = "{0}.{1:03d}".format("Spine030", 0)
    pose_bone = arm_obj.pose.bones[source]
    pose_bone.rotation_mode = "XYZ"

    scene.frame_set(start)
    pose_bone.rotation_euler = (0.0, 0.0, 0.0)
    pose_bone.keyframe_insert("rotation_euler", frame=start)
    pose_bone.bbone_curveinx = 0.3
    pose_bone.keyframe_insert("bbone_curveinx", frame=start)

    scene.frame_set(end)
    pose_bone.rotation_euler = (0.0, math.radians(30.0), 0.0)
    pose_bone.keyframe_insert("rotation_euler", frame=end)
    pose_bone.bbone_curveinx = 1.2
    pose_bone.keyframe_insert("bbone_curveinx", frame=end)

    def _fcurves(action):
        """Explicit fallback: legacy fcurves (<=4.3) vs slot API (4.4+/5.x)."""
        legacy = getattr(action, "fcurves", None)
        if legacy is not None:
            return legacy
        curves = []
        for layer in action.layers:
            for strip in layer.strips:
                for channelbag in strip.channelbags:
                    curves.extend(channelbag.fcurves)
        return curves

    for action in bpy.data.actions:
        for fcurve in _fcurves(action):
            for keyframe in fcurve.keyframe_points:
                keyframe.interpolation = "LINEAR"
    scene.frame_set(start)


def main():
    import bpy

    os.makedirs(FIXTURE_DIR, exist_ok=True)
    written = []
    for file_name, arm_name, chains, animated in FIXTURES:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        if animated:
            scene.frame_start = 1
            scene.frame_end = 30
        arm_obj = _build_armature(scene, arm_name, chains)
        mesh_obj = _build_mesh(
            scene, arm_obj, "Body" + arm_name.replace("CompatRig", "")
        )
        if animated:
            _build_animation(scene, arm_obj)
        path = os.path.join(FIXTURE_DIR, file_name)
        bpy.ops.wm.save_as_mainfile(filepath=path)
        backup = path + "1"
        if os.path.exists(backup):
            os.remove(backup)
        written.append(path)
        print(
            "COMPAT FIXTURE saved -> {0} bones={1} meshes=1 animated={2}".format(
                path, len(arm_obj.data.bones), animated
            )
        )
    print("COMPAT FIXTURES written={0}".format(len(written)))


if __name__ == "__main__":
    main()
