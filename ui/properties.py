# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings of BBone to Bones: the PropertyGroup stored on the Scene.

Every value here is drawn by ui/panel.py and read by ui/operators.py; nothing
in this module touches the rig itself.
"""

import os

import bpy

# Extension of the file written by each engine preset: Godot imports glTF,
# Unity and Unreal import FBX. The panel and the export operator share it.
PRESET_EXTENSIONS = {
    "UNITY": ".fbx",
    "UNITY_GLTF": ".glb",
    "UNREAL": ".fbx",
    "UNREAL_GLTF": ".glb",
    "GODOT": ".glb",
}
KNOWN_EXTENSIONS = (".fbx", ".glb")


def with_preset_extension(path, preset):
    """Return ``path`` with the extension of ``preset``.

    Only ``.fbx`` and ``.glb`` are swapped, so a path the user wrote by hand
    with any other extension is left untouched. An empty path stays empty.
    """
    extension = PRESET_EXTENSIONS.get(preset)
    if not path or extension is None:
        return path
    root, current = os.path.splitext(path)
    if current.lower() not in KNOWN_EXTENSIONS:
        return path
    return root + extension


def _on_preset_update(settings, context):
    """Keep the export extension in sync with the chosen engine preset."""
    settings.export_path = with_preset_extension(settings.export_path, settings.export_preset)


class BBoneToBonesSettings(bpy.types.PropertyGroup):
    """Options of the conversion pipeline, one instance per scene."""

    selected_bones_only: bpy.props.BoolProperty(
        name="Selected Bones Only",
        description="Operate only on the bendy bones currently selected in Pose or Object mode",
        default=False,
    )
    deform_bones_only: bpy.props.BoolProperty(
        name="Deform Bones Only",
        description="Convert only bendy bones with Deform enabled (skips MCH/helper bendy bones)",
        default=True,
    )
    max_segments: bpy.props.IntProperty(
        name="Max Segments",
        description="Cap/resample segment count per B-Bone (0 = use bone's bbone_segments, 2..32 = uniform resample)",
        default=0,
        min=0,
        max=32,
    )
    add_live_follow: bpy.props.BoolProperty(
        name="Add Live Follow Constraints",
        description="Attach BTOB_FollowBBone constraints right after conversion for live viewport preview",
        default=True,
    )
    normalize_deform: bpy.props.BoolProperty(
        name="Normalize Deform Weights",
        description="Scale the deform weights of every vertex back to 1.0",
        default=True,
    )
    remove_source_weights: bpy.props.BoolProperty(
        name="Clear Source Weights",
        description="Clear the weights left on the bendy bones after the transfer",
        default=True,
    )
    use_scene_frame_range: bpy.props.BoolProperty(
        name="Use Scene Frame Range",
        description="Bake the scene frame range instead of the custom one",
        default=True,
    )
    def _update_frame_start(self, context):
        if self.frame_end < self.frame_start:
            self.frame_end = self.frame_start

    def _update_frame_end(self, context):
        if self.frame_start > self.frame_end:
            self.frame_start = self.frame_end

    frame_start: bpy.props.IntProperty(
        name="Start Frame",
        description="First frame of the custom bake range",
        default=1,
        min=0,
        update=_update_frame_start,
    )
    frame_end: bpy.props.IntProperty(
        name="End Frame",
        description="Last frame of the custom bake range",
        default=30,
        min=0,
        update=_update_frame_end,
    )
    frame_step: bpy.props.IntProperty(
        name="Frame Step",
        description="Sample every N frames while baking",
        default=1,
        min=1,
        max=100,
    )
    remove_constraints: bpy.props.BoolProperty(
        name="Remove Constraints After Bake",
        description="Delete the follow constraints once the bake is keyed",
        default=True,
    )
    bake_all_actions: bpy.props.BoolProperty(
        name="All Actions",
        description="Bake and export every action of the armature instead of only the active one",
        default=False,
    )
    export_preset: bpy.props.EnumProperty(
        name="Engine Preset",
        description="Export flags of the target engine",
        items=(
            ("UNITY", "Unity (FBX)", "FBX preset for Unity"),
            ("UNITY_GLTF", "Unity (glTF)", "glTF preset for Unity"),
            ("UNREAL", "Unreal (FBX)", "FBX preset for Unreal Engine"),
            ("UNREAL_GLTF", "Unreal (glTF)", "glTF preset for Unreal Engine 5"),
            ("GODOT", "Godot (glTF)", "glTF preset for Godot"),
        ),
        default="UNITY",
        update=_on_preset_update,
    )
    max_influences: bpy.props.IntProperty(
        name="Max Influences",
        description="Maximum number of deforming groups per vertex",
        default=4,
        min=1,
        max=8,
    )
    add_leaf_bones: bpy.props.BoolProperty(
        name="Add Leaf Bones",
        description="Add the leaf bones of the FBX exporter (usually unwanted)",
        default=False,
    )
    disable_preserve_volume: bpy.props.BoolProperty(
        name="Linear Skin (LBS)",
        description="Turn off Preserve Volume on the Armature modifier before export to match game engines",
        default=True,
    )
    export_path: bpy.props.StringProperty(
        name="Export Path",
        description="File written by the export operator",
        subtype="FILE_PATH",
        default="rig_export.fbx",
    )
    export_clean_names: bpy.props.BoolProperty(
        name="Export Clean Names",
        description="Strip DEF-/DEF_ prefixes and engine-unsafe characters on the exported copy",
        default=False,
    )
    flatten_deform_hierarchy: bpy.props.BoolProperty(
        name="Flatten Deform",
        description="Bypass non-deforming parents on the exported copy so deform bones chain directly",
        default=False,
    )
    segment_budget_mode: bpy.props.EnumProperty(
        name="Segment Budget",
        description="Policy for choosing segment counts per B-Bone chain",
        items=(
            (
                "NATIVE_OR_CAP",
                "Native / Max",
                "Use bone bbone_segments, btob_max_segments, or Max Segments cap",
            ),
            (
                "ADAPTIVE_ERROR",
                "Adaptive Error",
                "Minimize segments per chain within Max Curve Err (mm)",
            ),
            (
                "TARGET_TOTAL_BONES",
                "Target Total Bones",
                "Distribute a total deform bone budget by chain curvature",
            ),
        ),
        default="NATIVE_OR_CAP",
    )
    adaptive_error_mm: bpy.props.FloatProperty(
        name="Max Curve Err (mm)",
        description="Maximum allowed rest curve drift in millimeters for Adaptive Error mode",
        default=2.0,
        min=0.1,
        max=50.0,
    )
    target_total_bones: bpy.props.IntProperty(
        name="Target Total Bones",
        description="Target total deform bones for Target Total Bones budget mode",
        default=60,
        min=4,
        max=512,
    )
