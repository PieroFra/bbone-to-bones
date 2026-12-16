# -*- coding: utf-8 -*-
"""Compatibility suite: freezes the public contract of the 1.0.

The 1.0 promises that no identifier is renamed or removed, so files and rigs
saved with 0.1.0-0.3.0 keep working. This suite reads the live code and
compares it against the frozen contract below; it fails the moment an
identifier of ``BBoneToBonesSettings``, a ``btob.*`` operator, the
PropertyGroup name, the follow-constraint name or the ``_seg_XX`` schema
changes. It also opens the two compatibility fixtures
(``tests/fixtures/compat_v021.blend`` and ``compat_v030.blend``, regenerated
by ``tests/make_compat_fixtures.py``) and runs the full
convert -> bake -> revert round trip on each.

The constraint name lives in ONE place only: ``core.CONSTRAINT_NAME``
(``core/bake.py``). The panel reads the constant; a hardcoded copy of the
literal in ``ui/panel.py`` fails this suite.

Usage:
    blender -b -noaudio --python tests/test_compat_suite.py

The verdict is the LAST line of stdout:
    RISULTATO passati=X falliti=Y totale=N
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

RESULTS = []

sys.path.insert(0, HERE)

FIXTURE_DIR = os.path.join(HERE, "fixtures")
FIXTURE_V021 = os.path.join(FIXTURE_DIR, "compat_v021.blend")
FIXTURE_V030 = os.path.join(FIXTURE_DIR, "compat_v030.blend")

# ---------------------------------------------------------------------------
# Frozen public contract of the 1.0 (nothing here may change).
# ---------------------------------------------------------------------------

# Every identifier of BBoneToBonesSettings (ui/properties.py), in definition
# order: the order is part of the contract too (UI layout and preset compat).
SETTINGS_IDENTIFIERS = (
    "selected_bones_only",
    "deform_bones_only",
    "max_segments",
    "add_live_follow",
    "normalize_deform",
    "remove_source_weights",
    "use_scene_frame_range",
    "frame_start",
    "frame_end",
    "frame_step",
    "remove_constraints",
    "bake_all_actions",
    "export_preset",
    "max_influences",
    "add_leaf_bones",
    "disable_preserve_volume",
    "export_path",
)

# Identifiers appended by the 1.1.0 (M3): they come AFTER the frozen 1.0 block
# and only these may grow the group, in this exact order.
V110_SETTINGS_IDENTIFIERS = (
    "export_clean_names",
    "flatten_deform_hierarchy",
    "segment_budget_mode",
    "adaptive_error_mm",
    "target_total_bones",
)

# Every registered ``btob.*`` operator bl_idname.
OPERATOR_IDNAMES = (
    "btob.add_constraints",
    "btob.bake_animation",
    "btob.check_rig",
    "btob.convert_all",
    "btob.convert_segments",
    "btob.export_copy",
    "btob.export_rig",
    "btob.limit_influences",
    "btob.remove_constraints",
    "btob.revert_to_bbones",
    "btob.transfer_weights",
)

# Name of the PropertyGroup registered on Scene (top-level __init__.py).
SETTINGS_NAME = "bbone_to_bones_settings"

# Name of the temporary follow constraint of the bake (core/bake.py).
CONSTRAINT_NAME = "BTOB_FollowBBone"

# Schema of a converted chain: ``<source>_seg_XX`` with a two-digit index.
SEGMENT_NAME_PATTERN = re.compile(r"^.+_seg_\d{2}$")

SEG_SUFFIX = "_seg_"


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


def _ui_module(mod):
    """The registered ``ui`` submodule of the add-on package."""
    import importlib

    return importlib.import_module(mod.__name__ + ".ui")


def _core_module(mod):
    """The ``core`` submodule of the add-on package."""
    import importlib

    return importlib.import_module(mod.__name__ + ".core")


def _fcurve_bone_names():
    """Pose bone names keyed by any action of the file (4.2 / 5.x safe)."""
    import bpy

    names = set()
    for action in bpy.data.actions:
        if action is None:
            continue
        curves = getattr(action, "fcurves", None)
        if curves is None or not len(curves):
            curves = []
            for layer in getattr(action, "layers", None) or ():
                for strip in getattr(layer, "strips", ()):
                    for bag in getattr(strip, "channelbags", ()):
                        curves.extend(getattr(bag, "fcurves", ()))
        prefix = 'pose.bones["'
        for fcurve in curves:
            path = getattr(fcurve, "data_path", "")
            if path.startswith(prefix):
                end = path.find('"]', len(prefix))
                if end > 0:
                    names.add(path[len(prefix):end])
    return names


# ---------------------------------------------------------------------------
# Frozen-contract checks
# ---------------------------------------------------------------------------


def test_settings_identifiers_frozen():
    """The frozen 1.0 block, then the 1.1.0 additions, both in order."""
    mod = _addon_module()
    settings_cls = _ui_module(mod).BBoneToBonesSettings
    actual = tuple(settings_cls.__annotations__.keys())
    frozen = actual[:len(SETTINGS_IDENTIFIERS)]
    if frozen != SETTINGS_IDENTIFIERS:
        missing = [name for name in SETTINGS_IDENTIFIERS if name not in actual]
        added = [name for name in frozen if name not in SETTINGS_IDENTIFIERS]
        raise AssertionError(
            "1.0 settings identifiers changed: missing={0} added={1} order={2}".format(
                missing, added, list(frozen)
            )
        )
    added_110 = actual[len(SETTINGS_IDENTIFIERS):]
    if added_110 != V110_SETTINGS_IDENTIFIERS:
        missing = [name for name in V110_SETTINGS_IDENTIFIERS if name not in actual]
        unexpected = [
            name for name in added_110 if name not in V110_SETTINGS_IDENTIFIERS
        ]
        raise AssertionError(
            "1.1.0 settings identifiers changed: missing={0} unexpected={1} "
            "order={2} expected={3}".format(
                missing, unexpected, list(added_110), list(V110_SETTINGS_IDENTIFIERS)
            )
        )
    return "settings contract frozen: {0} 1.0 identifiers + {1} 1.1.0 additions".format(
        len(SETTINGS_IDENTIFIERS), len(V110_SETTINGS_IDENTIFIERS)
    )


def test_operator_idnames_frozen():
    """Every registered ``btob.*`` bl_idname, no rename, no removal."""
    mod = _addon_module()
    actual = tuple(
        sorted(
            cls.bl_idname
            for cls in mod.CLASSES
            if getattr(cls, "bl_idname", "")
            and cls.bl_idname.startswith("btob.")
        )
    )
    frozen = tuple(sorted(OPERATOR_IDNAMES))
    if actual != frozen:
        missing = [name for name in frozen if name not in actual]
        added = [name for name in actual if name not in frozen]
        raise AssertionError(
            "operatori btob.* cambiati: mancanti={0} nuovi={1}".format(
                missing, added
            )
        )
    if "btob.check_rig" not in actual:
        raise AssertionError("btob.check_rig non registrato")
    return "contratto operatori congelato: {0} bl_idname".format(len(actual))


def test_property_group_name_frozen():
    """The PropertyGroup is registered on Scene as ``bbone_to_bones_settings``."""
    import bpy

    mod = _addon_module()
    if mod.SETTINGS_NAME != SETTINGS_NAME:
        raise AssertionError(
            "SETTINGS_NAME = {0!r}, atteso {1!r}".format(
                mod.SETTINGS_NAME, SETTINGS_NAME
            )
        )
    prop = bpy.types.Scene.bl_rna.properties.get(SETTINGS_NAME)
    if prop is None or prop.type != "POINTER":
        raise AssertionError(
            "Scene.{0} non e' un PointerProperty registrato".format(SETTINGS_NAME)
        )
    if prop.fixed_type.identifier != "BBoneToBonesSettings":
        raise AssertionError(
            "Scene.{0} punta a {1!r}, atteso BBoneToBonesSettings".format(
                SETTINGS_NAME, prop.fixed_type.identifier
            )
        )
    return "PropertyGroup registrato come Scene.{0}".format(SETTINGS_NAME)


def test_constraint_name_single_source():
    """core.CONSTRAINT_NAME is the constraint name and panel.py has no copy."""
    mod = _addon_module()
    core = _core_module(mod)
    if core.CONSTRAINT_NAME != CONSTRAINT_NAME:
        raise AssertionError(
            "core.CONSTRAINT_NAME = {0!r}, atteso {1!r}".format(
                core.CONSTRAINT_NAME, CONSTRAINT_NAME
            )
        )
    with open(os.path.join(ROOT, "ui", "panel.py"), encoding="utf-8") as handle:
        panel_source = handle.read()
    if CONSTRAINT_NAME in panel_source:
        raise AssertionError(
            "ui/panel.py duplica il nome del constraint: deve leggere "
            "core.CONSTRAINT_NAME"
        )
    if "core.CONSTRAINT_NAME" not in panel_source:
        raise AssertionError(
            "ui/panel.py non legge core.CONSTRAINT_NAME"
        )
    return "constraint '{0}' vive solo in core.CONSTRAINT_NAME".format(
        CONSTRAINT_NAME
    )


def test_segment_name_schema_frozen():
    """segment_bone_name keeps the ``_seg_XX`` two-digit schema."""
    mod = _addon_module()
    core = _core_module(mod)
    cases = (
        ("Spine", 0, "Spine_seg_00"),
        ("BendyA.000", 7, "BendyA.000_seg_07"),
        ("BendyC.003", 12, "BendyC.003_seg_12"),
    )
    for source, index, expected in cases:
        actual = core.segment_bone_name(source, index)
        if actual != expected:
            raise AssertionError(
                "segment_bone_name({0!r}, {1}) = {2!r}, atteso {3!r}".format(
                    source, index, actual, expected
                )
            )
        if not SEGMENT_NAME_PATTERN.match(actual):
            raise AssertionError(
                "{0!r} non rispetta lo schema _seg_XX".format(actual)
            )
    # Invalid indices raise before any rig data is touched. Note: a ``None``
    # bone NAME is not rejected by the current implementation (it would
    # produce "None_seg_00"); every caller passes ``bone.name``, so the
    # frozen contract only covers the index validation.
    for bad in (("Spine", -1), ("Spine", 1.5), ("Spine", None)):
        try:
            core.segment_bone_name(*bad)
        except ValueError:
            continue
        raise AssertionError(
            "segment_bone_name{0} accettato senza ValueError".format(bad)
        )
    return "schema _seg_XX congelato su {0} casi".format(len(cases))


# ---------------------------------------------------------------------------
# Fixture round trips (convert -> bake -> revert)
# ---------------------------------------------------------------------------


def _fixture_roundtrip(fixture_path, armature_name, source_names, expected_segments):
    """Open ``fixture_path`` and run convert -> bake -> revert on it."""
    import bpy

    if not os.path.isfile(fixture_path):
        raise AssertionError(
            "fixture mancante: {0} (generala con blender -b -noaudio "
            "--python tests/make_compat_fixtures.py)".format(fixture_path)
        )
    bpy.ops.wm.open_mainfile(filepath=fixture_path)
    arm_obj = bpy.data.objects.get(armature_name)
    if arm_obj is None or arm_obj.type != "ARMATURE":
        raise AssertionError("armatura {0} non trovata in {1}".format(
            armature_name, os.path.basename(fixture_path)))
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.context.scene.frame_start = 1
    bpy.context.scene.frame_end = 30

    result = bpy.ops.btob.convert_segments()
    if result != {"FINISHED"}:
        raise AssertionError("convert_segments restituito {0}".format(sorted(result)))
    segments = [
        bone.name for bone in arm_obj.data.bones if SEG_SUFFIX in bone.name
    ]
    if len(segments) != expected_segments:
        raise AssertionError(
            "convertiti {0} segmenti, attesi {1}".format(
                len(segments), expected_segments
            )
        )
    bad_schema = [name for name in segments if not SEGMENT_NAME_PATTERN.match(name)]
    if bad_schema:
        raise AssertionError("nomi fuori schema: {0}".format(bad_schema[:3]))
    if any(arm_obj.data.bones[name].use_deform for name in source_names):
        raise AssertionError("sorgenti bendy rimaste deform dopo la conversione")

    result = bpy.ops.btob.bake_animation()
    if result != {"FINISHED"}:
        raise AssertionError("bake_animation restituito {0}".format(sorted(result)))
    baked = _fcurve_bone_names() & set(segments)
    if not baked:
        raise AssertionError("il bake non ha keyato alcun segmento")

    result = bpy.ops.btob.revert_to_bbones()
    if result != {"FINISHED"}:
        raise AssertionError("revert_to_bbones restituito {0}".format(sorted(result)))
    leftovers = [
        bone.name for bone in arm_obj.data.bones if SEG_SUFFIX in bone.name
    ]
    if leftovers:
        raise AssertionError("segmenti residui dopo il revert: {0}".format(
            leftovers[:3]))
    if any(not arm_obj.data.bones[name].use_deform for name in source_names):
        raise AssertionError("sorgenti non tornate deform dopo il revert")
    return "{0}: convertiti {1} segmenti, bakeati {2}, revert pulito".format(
        os.path.basename(fixture_path), len(segments), len(baked)
    )


def test_fixture_v021_roundtrip():
    """compat_v021.blend: 0.2.1-era rig survives convert -> bake -> revert."""
    source_names = ["Spine021.000", "Spine021.001"]
    return _fixture_roundtrip(FIXTURE_V021, "CompatRig021", source_names, 16)


def test_fixture_v030_roundtrip():
    """compat_v030.blend: 0.3.0-era rig (LOD segments + animation) survives."""
    source_names = [
        "Spine030.000",
        "Spine030.001",
        "Tail030.000",
        "Tail030.001",
    ]
    # 2 bones x 8 segments + 2 bones x 4 segments.
    return _fixture_roundtrip(FIXTURE_V030, "CompatRig030", source_names, 24)


def main():
    import bpy

    mod = _addon_module()
    mod.register()
    try:
        tests = [
            test_settings_identifiers_frozen,
            test_operator_idnames_frozen,
            test_property_group_name_frozen,
            test_constraint_name_single_source,
            test_segment_name_schema_frozen,
            test_fixture_v021_roundtrip,
            test_fixture_v030_roundtrip,
        ]
        for test in tests:
            check(test.__name__, test)
    finally:
        mod.unregister()

    print(
        "BTOB compat suite blender={0}".format(bpy.app.version_string)
    )
    for name, passed, detail in RESULTS:
        print(
            "CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail)
        )

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print(
        "RISULTATO passati={0} falliti={1} totale={2}".format(
            passed, failed, len(RESULTS)
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
