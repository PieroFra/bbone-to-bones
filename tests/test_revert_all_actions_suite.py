# -*- coding: utf-8 -*-
"""Headless regression suite for the revert after a bake All Actions.

Companion of ``tests/run.py`` (ROADMAP module V3, gap 4): on 0.3.0 the revert
cleaned the active action only, so after a bake with ``bake_all_actions=True``
the other actions of the file kept fcurves on the deleted ``_seg_`` bones and
the saved ``.blend`` was never really back to the bendy bones.

The suite runs convert -> weight transfer -> bake All Actions on the fixture
(one active action, one NLA-strip action, one unattached action) and then
requires ``revert_segments_to_bbones`` to:

- remove every ``_seg_`` fcurve from *all* the actions of the file, keeping
  the curves of the user (rotations keyed before the conversion);
- give the skin weights back to the bendy-bone vertex groups;
- reparent the original chain children under their source bone;
- restore ``use_deform`` on the source bones;
- report how many curves were removed and from which actions, with the
  historical report fields unchanged.

A second check pins the never-baked case (zero curves removed, same report
shape) and a third pins the report of an armature with nothing converted.

It never imports ``tests/run.py`` (that module executes its own runner on
import).

Usage:
    blender -b --python tests/test_revert_all_actions_suite.py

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


def _action_curves(action):
    """F-Curves of an action, legacy (<=4.3) or slotted (4.4+/5.x)."""
    curves = getattr(action, "fcurves", None)
    if curves is not None and len(curves) > 0:
        return list(curves)
    collected = []
    for layer in getattr(action, "layers", None) or ():
        for strip in getattr(layer, "strips", ()):
            for bag in getattr(strip, "channelbags", ()):
                collected.extend(getattr(bag, "fcurves", ()))
    return collected


def _seg_paths(action):
    """data_paths of ``action`` touching a segment bone."""
    return [fcurve.data_path for fcurve in _action_curves(action) if "_seg_" in fcurve.data_path]


def _sources():
    """The 12 bendy source bones of the fixture, in armature order."""
    return [
        "{0}{1}.{2:03d}".format(CHAIN_PREFIX, letter, seg)
        for letter in CHAIN_NAMES
        for seg in range(BONES_PER_CHAIN)
    ]


def _extra_actions(arm_obj, first_action):
    """Create one NLA-strip action and one unattached action on the fixture.

    Both key the chain children ``B.001`` / ``C.001`` (curves of the user,
    never segments): the strip action is referenced by a non-muted NLA track
    of the armature, the loose action only lives in ``bpy.data.actions``.
    """
    import bpy

    pose_bones = arm_obj.pose.bones
    created = []
    for bone_name in ("{0}B.001".format(CHAIN_PREFIX), "{0}C.001".format(CHAIN_PREFIX)):
        arm_obj.animation_data.action = None
        pose_bone = pose_bones[bone_name]
        pose_bone.rotation_mode = "XYZ"
        pose_bone.rotation_euler = (0.0, 0.0, 0.0)
        pose_bone.keyframe_insert("rotation_euler", frame=5)
        pose_bone.rotation_euler = (0.0, 0.6, 0.0)
        pose_bone.keyframe_insert("rotation_euler", frame=25)
        created.append(arm_obj.animation_data.action)
        arm_obj.animation_data.action = first_action
    strip_action, loose_action = created
    track = arm_obj.animation_data.nla_tracks.new()
    track.name = "BTOBTestStrip"
    strip = track.strips.new("StripB", 5, strip_action)
    strip.frame_end = 25
    return strip_action, loose_action


def _weights_on_group(mesh_obj, group_name):
    """Sum of the weights of ``group_name`` per vertex id, empty when absent."""
    group = mesh_obj.vertex_groups.get(group_name)
    if group is None:
        return {}
    weights = {}
    for vertex in mesh_obj.data.vertices:
        total = 0.0
        for element in vertex.groups:
            if element.group == group.index:
                total += float(element.weight)
        if total > 0.0:
            weights[vertex.index] = total
    return weights


def test_revert_after_bake_all_actions_cleans_every_action():
    """convert -> bake All Actions -> revert: zero _seg_ curves anywhere."""
    import bpy

    core = _core()
    scene, arm_obj, meshes = build()
    first_action = arm_obj.animation_data.action
    strip_action, loose_action = _extra_actions(arm_obj, first_action)
    originals = (first_action, strip_action, loose_action)

    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj)
    bake = core.bake_segments_animation(
        arm_obj,
        frame_start=SCENE_FRAME_START,
        frame_end=SCENE_FRAME_END,
        remove_constraints=True,
        bake_all_actions=True,
    )

    # Precondition of the regression: the bake All Actions really wrote _seg_
    # curves into every action of the file, not only into the active one.
    contaminated = {act.name: len(_seg_paths(act)) for act in originals}
    for name, count in contaminated.items():
        if count == 0:
            raise AssertionError(
                "precondition: bake All Actions non ha scritto curve _seg_ in {0}".format(name)
            )

    revert = core.revert_segments_to_bbones(arm_obj)

    for act in bpy.data.actions:
        left = _seg_paths(act)
        if left:
            raise AssertionError(
                "residui {0} curve _seg_ in action {1}: {2}".format(
                    len(left), act.name, left[:3]
                )
            )
    user_curves = {
        act.name: [
            fcurve.data_path
            for fcurve in _action_curves(act)
            if "_seg_" not in fcurve.data_path
        ]
        for act in originals
    }
    for name, paths in user_curves.items():
        if not paths:
            raise AssertionError(
                "le curve dell'utente sono sparite da action {0}".format(name)
            )
    if "bbone_curveinx" not in " ".join(user_curves[first_action.name]):
        raise AssertionError(
            "la curva bbone_curveinx dell'utente e' sparita da {0}".format(
                first_action.name
            )
        )

    for mesh_obj in meshes:
        weights = _weights_on_group(mesh_obj, "{0}A.000".format(CHAIN_PREFIX))
        if len(weights) != len(mesh_obj.data.vertices):
            raise AssertionError(
                "{0}: {1} vertici pesati su {2} su {3}".format(
                    mesh_obj.name,
                    len(weights),
                    "{0}A.000".format(CHAIN_PREFIX),
                    len(mesh_obj.data.vertices),
                )
            )
        bad = [v for v, w in weights.items() if abs(w - 1.0) > 1e-4]
        if bad:
            raise AssertionError(
                "{0}: peso su {1} non tornato a 1.0 su {2} vertici, es. {3}".format(
                    mesh_obj.name, "{0}A.000".format(CHAIN_PREFIX), len(bad), bad[:5]
                )
            )
        if any(group.name.startswith("{0}A.000_seg_".format(CHAIN_PREFIX)) for group in mesh_obj.vertex_groups):
            raise AssertionError(
                "{0}: gruppi di segmento residui".format(mesh_obj.name)
            )

    for letter in CHAIN_NAMES:
        child = "{0}{1}.001".format(CHAIN_PREFIX, letter)
        source = "{0}{1}.000".format(CHAIN_PREFIX, letter)
        parent = arm_obj.data.bones[child].parent
        if parent is None or parent.name != source:
            raise AssertionError(
                "{0} riparentato su {1}, atteso {2}".format(
                    child, parent.name if parent else None, source
                )
            )
        if not arm_obj.data.bones[source].use_deform:
            raise AssertionError("{0}: use_deform non restaurato".format(source))

    if sorted(revert["reverted"]) != sorted(_sources()):
        raise AssertionError(
            "revert[{0}] invece delle 12 sorgenti".format(len(revert["reverted"]))
        )
    if not revert["removed_segments"]:
        raise AssertionError("revert senza removed_segments")
    if revert["removed_curves"] != sum(contaminated.values()):
        raise AssertionError(
            "removed_curves {0} != curve _seg_ scritte dal bake {1}".format(
                revert["removed_curves"], contaminated
            )
        )
    missing_actions = set(contaminated) - set(revert["removed_curve_actions"])
    if missing_actions:
        raise AssertionError(
            "removed_curve_actions non cita {0}".format(sorted(missing_actions))
        )
    return "zero curve _seg_ su {0} action, removed_curves={1} da {2}".format(
        len(contaminated), revert["removed_curves"], revert["removed_curve_actions"]
    )


def test_revert_without_bake_reports_zero_curves():
    """convert + weights + revert (mai bakeato): zero curve rimosse."""
    core = _core()
    _scene, arm_obj, _meshes = build()
    core.convert_bbones_to_segments(arm_obj)
    core.transfer_bbone_weights(arm_obj)

    revert = core.revert_segments_to_bbones(arm_obj)

    if revert["removed_curves"] != 0:
        raise AssertionError(
            "removed_curves {0} su un rig mai bakeato".format(revert["removed_curves"])
        )
    if revert["removed_curve_actions"]:
        raise AssertionError(
            "removed_curve_actions {0} su un rig mai bakeato".format(
                revert["removed_curve_actions"]
            )
        )
    # Backward compatibility of the historical report fields.
    for key in ("armature", "reverted", "removed_segments"):
        if key not in revert:
            raise AssertionError("campo {0} mancante nel report".format(key))
    if not revert["removed_segments"]:
        raise AssertionError("removed_segments vuoto dopo il revert")
    return "removed_curves=0, campi storici del report intatti"


def test_revert_without_conversion_report_shape():
    """Revert su un rig non convertito: report nuovo, shape completa."""
    core = _core()
    _scene, arm_obj, _meshes = build()

    revert = core.revert_segments_to_bbones(arm_obj)

    if revert["reverted"] or revert["removed_segments"]:
        raise AssertionError("revert ha toccato un rig non convertito")
    if revert["removed_curves"] != 0 or revert["removed_curve_actions"]:
        raise AssertionError(
            "report non vuoto su un rig non convertito: {0}".format(revert)
        )
    if revert["armature"] != arm_obj.name:
        raise AssertionError("armature {0} nel report".format(revert["armature"]))
    return "early return con removed_curves=0 e removed_curve_actions=[]"


def main():
    import bpy

    tests = [
        test_revert_after_bake_all_actions_cleans_every_action,
        test_revert_without_bake_reports_zero_curves,
        test_revert_without_conversion_report_shape,
    ]
    for test in tests:
        check(test.__name__, test)

    print(
        "BTOB revert all actions suite addon={0} blender={1}".format(
            os.path.basename(ROOT), bpy.app.version_string
        )
    )
    for name, passed, detail in RESULTS:
        print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
