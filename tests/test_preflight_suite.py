# -*- coding: utf-8 -*-
"""Headless suite for the V5 pre-flight diagnostics (``core.preflight_check``).

Covers the roadmap V5 module (gap 6): the pre-flight moved out of
``ui/panel.py`` into a pure one-pass core function plus a redraw-safe cache.

Checks:
- correctness: ``core.preflight_check`` matches the reference computation
  (the algorithm the panel used to run inline in ``draw()``) on the fixture;
- benchmark: on a synthetic rig with a mesh of >= ``MIN_VERTICES`` vertices
  the first pass stays under ``COLD_MAX_SECONDS`` and a cache hit in
  ``preflight_cached`` stays under ``CACHE_MAX_SECONDS``;
- purity: the check changes no datablock;
- cache invalidation: armature change, frame change, selection change,
  settings change (``max_segments``, ``deform_bones_only``) and rig state
  change (``bbone_segments``, vertex groups) each force a recompute;
- panel: ``ui/panel.py`` draws the cached result only (no
  ``obj.data.vertices`` access left in the panel source).

Usage:
    blender -b -noaudio --python tests/test_preflight_suite.py

The verdict is the LAST line of stdout:
    RISULTATO passati=X falliti=Y totale=N
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

RESULTS = []

sys.path.insert(0, HERE)
from make_fixture import build  # noqa: E402

# Explicit thresholds declared by the roadmap: "soglia dichiarata, non
# veloce a occhio".
MIN_VERTICES = 50000
COLD_MAX_SECONDS = 2.0  # first pass on the >=50k mesh
CACHE_MAX_SECONDS = 0.005  # cache hit served to draw()
CACHE_SPEEDUP_MIN = 10.0  # hit must be at least this much faster than cold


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


def _fixture():
    """Build the fixture scene, then register the add-on.

    ``make_fixture.build`` calls ``read_factory_settings``, which clears the
    add-on RNA (including the Scene pointer property), so the registration
    has to follow the build, as in the other UI suites. The registered
    module is returned because ``core`` is exposed on it only after
    ``register()``.
    """
    mod = _addon_module()
    scene, arm_obj, mesh_objs = build()
    mod.register()
    settings = getattr(scene, "bbone_to_bones_settings", None)
    if settings is None:
        raise AssertionError("bbone_to_bones_settings assente dopo register")
    return mod, scene, arm_obj, mesh_objs, settings


# ---------------------------------------------------------------------------
# Reference computation: the algorithm ui/panel.py ran inline in draw() up to
# V4 (gap 6). Kept verbatim as the correctness oracle of preflight_check.
# ---------------------------------------------------------------------------

def reference_preflight(arm_obj, settings, scene):
    """The old per-vertex panel computation, for comparison only."""
    bones = arm_obj.data.bones
    deform_only = bool(getattr(settings, "deform_bones_only", True))
    max_seg = int(getattr(settings, "max_segments", 0))
    conv_bones = [
        b for b in bones
        if int(getattr(b, "bbone_segments", 1)) > 1
        and (not deform_only or bool(getattr(b, "use_deform", True)))
        and "{0}_seg_00".format(b.name) not in bones
    ]
    planned_segs = sum(
        (max_seg if max_seg >= 2 else int(b.bbone_segments))
        for b in conv_bones
    )
    rigged_meshes = [
        obj for obj in scene.objects
        if obj.type == "MESH"
        and (
            any(m.type == "ARMATURE" and m.object == arm_obj for m in obj.modifiers)
            or (obj.parent == arm_obj and obj.parent_type == "ARMATURE")
        )
    ]
    has_pv = any(
        getattr(m, "type", "") == "ARMATURE"
        and getattr(m, "object", None) == arm_obj
        and bool(getattr(m, "use_deform_preserve_volume", False))
        for obj in rigged_meshes
        for m in obj.modifiers
    )
    deform_names = {b.name for b in bones if bool(getattr(b, "use_deform", True))}
    over4_verts = 0
    for obj in rigged_meshes:
        names_by_idx = {g.index: g.name for g in obj.vertex_groups}
        for v in obj.data.vertices:
            cnt = sum(
                1 for el in v.groups
                if el.weight > 0.0 and names_by_idx.get(el.group) in deform_names
            )
            if cnt > 4:
                over4_verts += 1
    return {
        "convertible": len(conv_bones),
        "planned_segments": planned_segs,
        "rigged_meshes": sorted(obj.name for obj in rigged_meshes),
        "preserve_volume": has_pv,
        "verts_over_influences": over4_verts,
    }


def _report_of(report):
    """Comparable projection of a preflight_check result."""
    return {
        "convertible": report["convertible"],
        "planned_segments": report["planned_segments"],
        "rigged_meshes": sorted(report["rigged_meshes"]),
        "preserve_volume": report["preserve_volume"],
        "verts_over_influences": report["verts_over_influences"],
    }


def _signature():
    """Comparable snapshot of the data the pre-flight must not touch."""
    import bpy

    parts = []
    for obj in bpy.data.objects:
        parts.append((obj.name, obj.type))
        if obj.type == "ARMATURE":
            for bone in obj.data.bones:
                parts.append(
                    (bone.name, bone.bbone_segments, bone.use_deform)
                )
        if obj.type == "MESH":
            for group in obj.vertex_groups:
                total = 0.0
                for vertex in obj.data.vertices:
                    for element in vertex.groups:
                        if element.group == group.index:
                            total += element.weight
                parts.append((group.name, round(total, 6)))
    return tuple(parts)


# ---------------------------------------------------------------------------
# Big benchmark rig: 8 deform bendy bones + one >=50k mesh, weights from up
# to 6 groups per vertex so the >4-influences warning fires on real data.
# ---------------------------------------------------------------------------

def build_benchmark_rig():
    """Return (scene, arm_obj, mesh_obj) with a mesh of >= MIN_VERTICES verts."""
    import bpy

    side = 256  # (side + 1)^2 = 66049 vertices
    scene = bpy.context.scene
    arm_data = bpy.data.armatures.new("BenchRig")
    arm_obj = bpy.data.objects.new("BenchRig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    for index in range(8):
        bone = arm_data.edit_bones.new("BenchBone_{0:02d}".format(index))
        bone.head = (float(index) * 0.5, 0.0, 0.0)
        bone.tail = (float(index) * 0.5, 0.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    for index in range(8):
        bone = arm_data.bones["BenchBone_{0:02d}".format(index)]
        bone.bbone_segments = 3
        bone.use_deform = True

    vertices = []
    for iy in range(side + 1):
        for ix in range(side + 1):
            vertices.append((float(ix) * 0.05, float(iy) * 0.05, 0.0))
    faces = []
    for iy in range(side):
        for ix in range(side):
            a = iy * (side + 1) + ix
            faces.append((a, a + 1, a + side + 2, a + side + 1))
    mesh_data = bpy.data.meshes.new("BenchMeshData")
    mesh_data.from_pydata(vertices, [], faces)
    mesh_obj = bpy.data.objects.new("BenchMesh", mesh_data)
    scene.collection.objects.link(mesh_obj)
    modifier = mesh_obj.modifiers.new("Armature", "ARMATURE")
    modifier.object = arm_obj

    total = len(mesh_data.vertices)
    groups = []
    for index in range(8):
        name = "BenchBone_{0:02d}".format(index)
        groups.append(mesh_obj.vertex_groups.new(name=name))
    # Vertex i gets 1 + (i % 6) group assignments, all with weight > 0:
    # vertices with 5 or 6 influences legitimately trigger the >4 warning.
    for index, group in enumerate(groups):
        affected = [i for i in range(total) if (i % 6) >= index]
        if affected:
            group.add(affected, 0.1, "REPLACE")
    return scene, arm_obj, mesh_obj


def _cleanup_benchmark(scene, arm_obj, mesh_obj):
    import bpy

    for obj in (mesh_obj, arm_obj):
        if obj is not None and obj.name in scene.objects:
            bpy.data.objects.remove(obj, do_unlink=True)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_matches_reference_on_fixture():
    """preflight_check equals the old panel computation on the fixture."""
    mod, scene, arm_obj, _mesh_objs, settings = _fixture()
    core = mod.core
    report = core.preflight_check(arm_obj, settings, scene)
    expected = reference_preflight(arm_obj, settings, scene)
    if _report_of(report) != expected:
        raise AssertionError(
            "preflight_check {0} != reference {1}".format(
                _report_of(report), expected
            )
        )
    return "fixture: convertible={0} planned={1} over4={2}".format(
        report["convertible"],
        report["planned_segments"],
        report["verts_over_influences"],
    )


def test_matches_reference_on_benchmark_rig():
    """Same equality on the >=50k benchmark rig (over-4 path exercised)."""
    import bpy

    mod = _addon_module()
    mod.register()
    core = mod.core
    scene, arm_obj, mesh_obj = build_benchmark_rig()
    settings = bpy.context.scene.bbone_to_bones_settings
    try:
        if len(mesh_obj.data.vertices) < MIN_VERTICES:
            raise AssertionError(
                "mesh da {0} vertici, attese >= {1}".format(
                    len(mesh_obj.data.vertices), MIN_VERTICES
                )
            )
        report = core.preflight_check(arm_obj, settings, scene)
        expected = reference_preflight(arm_obj, settings, scene)
        if _report_of(report) != expected:
            raise AssertionError(
                "preflight_check {0} != reference {1}".format(
                    _report_of(report), expected
                )
            )
        if report["verts_over_influences"] <= 0:
            raise AssertionError(
                "nessun vertice >4 influenze: il ramo di warning non e' coperto"
            )
        return "benchmark: {0} vertici, over4={1}".format(
            len(mesh_obj.data.vertices), report["verts_over_influences"]
        )
    finally:
        _cleanup_benchmark(scene, arm_obj, mesh_obj)


def test_benchmark_cold_and_cache_hit():
    """Explicit timing thresholds on the >=50k mesh: cold pass and cache hit."""
    import bpy

    mod = _addon_module()
    mod.register()
    core = mod.core
    scene, arm_obj, mesh_obj = build_benchmark_rig()
    settings = bpy.context.scene.bbone_to_bones_settings
    try:
        count = len(mesh_obj.data.vertices)
        if count < MIN_VERTICES:
            raise AssertionError("mesh da {0} vertici < {1}".format(count, MIN_VERTICES))
        core.preflight_cache_clear()

        start = time.perf_counter()
        report = core.preflight_check(arm_obj, settings, scene)
        cold = time.perf_counter() - start
        if cold > COLD_MAX_SECONDS:
            raise AssertionError(
                "prima passata {0:.3f}s > soglia {1:.3f}s".format(cold, COLD_MAX_SECONDS)
            )

        core.preflight_cache_clear()
        core.preflight_cached(arm_obj, settings, scene)  # warm
        misses = core.PREFLIGHT_CACHE_STATS["misses"]
        if misses != 1:
            raise AssertionError("warm call: miss={0} atteso 1".format(misses))

        start = time.perf_counter()
        for _ in range(10):
            hit_report = core.preflight_cached(arm_obj, settings, scene)
        hit_avg = (time.perf_counter() - start) / 10.0
        if hit_avg > CACHE_MAX_SECONDS:
            raise AssertionError(
                "cache hit {0:.5f}s > soglia {1:.5f}s".format(hit_avg, CACHE_MAX_SECONDS)
            )
        speedup = cold / hit_avg if hit_avg > 0 else float("inf")
        if speedup < CACHE_SPEEDUP_MIN:
            raise AssertionError(
                "speedup {0:.1f}x < {1}x (cold {2:.3f}s, hit {3:.5f}s)".format(
                    speedup, CACHE_SPEEDUP_MIN, cold, hit_avg
                )
            )
        if _report_of(hit_report) != _report_of(report):
            raise AssertionError("il risultato in cache differisce dalla prima passata")
        return (
            "{0} vertici: prima passata {1:.3f}s (soglia {2}s), "
            "cache hit {3:.5f}s (soglia {4}s, {5:.0f}x)".format(
                count, cold, COLD_MAX_SECONDS, hit_avg, CACHE_MAX_SECONDS, speedup
            )
        )
    finally:
        core.preflight_cache_clear()
        _cleanup_benchmark(scene, arm_obj, mesh_obj)


def test_check_is_read_only():
    """preflight_check leaves every datablock untouched."""
    mod, scene, arm_obj, _mesh_objs, settings = _fixture()
    core = mod.core
    before = _signature()
    core.preflight_check(arm_obj, settings, scene)
    after = _signature()
    if before != after:
        raise AssertionError("preflight_check ha modificato datablock")
    return "read-only su rig fixture ({0} firme)".format(len(before))


def test_cache_hit_on_identical_state():
    """Repeated cached calls on an unchanged rig never recompute."""
    mod, scene, arm_obj, _mesh_objs, settings = _fixture()
    core = mod.core
    core.preflight_cache_clear()
    core.preflight_cached(arm_obj, settings, scene)
    for _ in range(3):
        core.preflight_cached(arm_obj, settings, scene)
    stats = dict(core.PREFLIGHT_CACHE_STATS)
    if stats["misses"] != 1 or stats["hits"] != 3:
        raise AssertionError("statistiche {0}, attese miss=1 hits=3".format(stats))
    core.preflight_cache_clear()
    return "miss=1 hits=3 su stato invariato"


def test_cache_invalidated_by_armature():
    """A different armature object forces a recompute."""
    import bpy

    mod, scene, arm_obj, _mesh_objs, settings = _fixture()
    core = mod.core
    other = bpy.data.armatures.new("OtherRig")
    other_obj = bpy.data.objects.new("OtherRig", other)
    scene.collection.objects.link(other_obj)
    try:
        core.preflight_cache_clear()
        core.preflight_cached(arm_obj, settings, scene)
        core.preflight_cached(other_obj, settings, scene)
        stats = dict(core.PREFLIGHT_CACHE_STATS)
        if stats["misses"] != 2:
            raise AssertionError("miss={0}, attese 2 (armatura diversa)".format(stats))
        if core.preflight_cached(other_obj, settings, scene)["armature"] != "OtherRig":
            raise AssertionError("report in cache dell'armatura sbagliata")
        return "armatura diversa -> recompute"
    finally:
        core.preflight_cache_clear()
        bpy.data.objects.remove(other_obj, do_unlink=True)


def test_cache_invalidated_by_frame():
    """A frame change forces a recompute (frame in the cache key)."""
    mod, scene, arm_obj, _mesh_objs, settings = _fixture()
    core = mod.core
    try:
        core.preflight_cache_clear()
        scene.frame_set(1)
        core.preflight_cached(arm_obj, settings, scene)
        scene.frame_set(12)
        core.preflight_cached(arm_obj, settings, scene)
        scene.frame_set(1)
        core.preflight_cached(arm_obj, settings, scene)
        stats = dict(core.PREFLIGHT_CACHE_STATS)
        if stats["misses"] != 3:
            raise AssertionError("miss={0}, attese 3 (cambi di frame)".format(stats))
        return "frame 1 -> 12 -> 1: 3 miss"
    finally:
        scene.frame_set(1)
        core.preflight_cache_clear()


def test_cache_invalidated_by_selection():
    """A selection change forces a recompute (selection in the cache key)."""
    mod, scene, arm_obj, mesh_objs, settings = _fixture()
    core = mod.core
    try:
        core.preflight_cache_clear()
        for obj in scene.objects:
            obj.select_set(False)
        arm_obj.select_set(True)
        core.preflight_cached(arm_obj, settings, scene)
        mesh_objs[0].select_set(True)
        core.preflight_cached(arm_obj, settings, scene)
        mesh_objs[0].select_set(False)
        core.preflight_cached(arm_obj, settings, scene)
        stats = dict(core.PREFLIGHT_CACHE_STATS)
        if stats["misses"] != 3:
            raise AssertionError("miss={0}, attese 3 (cambi di selezione)".format(stats))
        return "selezione on/off: 3 miss"
    finally:
        for obj in scene.objects:
            obj.select_set(False)
        core.preflight_cache_clear()


def test_cache_invalidated_by_settings():
    """Settings changes (max_segments, deform_bones_only) force a recompute."""
    mod, scene, arm_obj, _mesh_objs, settings = _fixture()
    core = mod.core
    try:
        core.preflight_cache_clear()
        original_max = int(settings.max_segments)
        original_deform_only = bool(settings.deform_bones_only)
        core.preflight_cached(arm_obj, settings, scene)
        first = core.preflight_cached(arm_obj, settings, scene)

        settings.max_segments = 4
        second = core.preflight_cached(arm_obj, settings, scene)
        if second["planned_segments"] == first["planned_segments"]:
            raise AssertionError("max_segments non ha cambiato il risultato")
        stats = dict(core.PREFLIGHT_CACHE_STATS)
        if stats["misses"] != 2:
            raise AssertionError("miss={0}, attese 2 dopo max_segments".format(stats))

        settings.deform_bones_only = not original_deform_only
        third = core.preflight_cached(arm_obj, settings, scene)
        # The fixture has no non-deform bendy bones, so the values do not
        # move, but the report must be recomputed from the changed settings.
        if _report_of(third) != _report_of(second):
            raise AssertionError("deform_bones_only ha cambiato i valori")
        stats = dict(core.PREFLIGHT_CACHE_STATS)
        if stats["misses"] != 3:
            raise AssertionError("miss={0}, attese 3 dopo deform_bones_only".format(stats))

        settings.max_segments = original_max
        settings.deform_bones_only = original_deform_only
        return "max_segments e deform_bones_only invalidano la cache"
    finally:
        core.preflight_cache_clear()


def test_cache_invalidated_by_rig_state():
    """Rig state changes (bbone_segments, vertex groups) force a recompute."""
    mod, scene, arm_obj, mesh_objs, settings = _fixture()
    core = mod.core
    try:
        core.preflight_cache_clear()
        source = [b for b in arm_obj.data.bones if b.bbone_segments > 1][0]
        original = int(source.bbone_segments)
        core.preflight_cached(arm_obj, settings, scene)
        source.bbone_segments = original + 2
        core.preflight_cached(arm_obj, settings, scene)
        stats = dict(core.PREFLIGHT_CACHE_STATS)
        if stats["misses"] != 2:
            raise AssertionError("miss={0}, attese 2 dopo bbone_segments".format(stats))
        source.bbone_segments = original

        mesh_obj = mesh_objs[0]
        core.preflight_cache_clear()
        core.preflight_cached(arm_obj, settings, scene)
        mesh_obj.vertex_groups.new(name="BTOB_CacheProbe")
        core.preflight_cached(arm_obj, settings, scene)
        stats = dict(core.PREFLIGHT_CACHE_STATS)
        if stats["misses"] != 2:
            raise AssertionError("miss={0}, attese 2 dopo vertex_groups".format(stats))
        return "bbone_segments e vertex_groups invalidano la cache"
    finally:
        core.preflight_cache_clear()


def _build_influence_rig(scene):
    """Six deform bones + one vertex weighted on all of them (6 influences)."""
    import bpy

    arm_data = bpy.data.armatures.new("InflRig")
    arm_obj = bpy.data.objects.new("InflRig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    previous = None
    for index in range(6):
        bone = arm_data.edit_bones.new("IRB{0}".format(index))
        bone.head = (float(index) * 0.2, 0.0, 0.0)
        bone.tail = (float(index) * 0.2 + 0.15, 0.0, 0.0)
        if previous is not None:
            bone.parent = previous
            bone.use_connect = True
        previous = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh_data = bpy.data.meshes.new("InflMeshData")
    mesh_obj = bpy.data.objects.new("InflMesh", mesh_data)
    scene.collection.objects.link(mesh_obj)
    mesh_data.from_pydata([(0.1, 0.0, 0.0)], [], [])
    mesh_data.update()
    mesh_obj.parent = arm_obj
    modifier = mesh_obj.modifiers.new(name="InflRig", type="ARMATURE")
    modifier.object = arm_obj
    for index, weight in enumerate((1.0, 0.8, 0.6, 0.4, 0.2, 0.1)):
        group = mesh_obj.vertex_groups.new(name="IRB{0}".format(index))
        group.add([0], weight, "ADD")
    return arm_obj, mesh_obj


def test_limit_influences_refreshes_cache():
    """After btob.limit_influences the >4 warning is fresh, never stale.

    The cache key does not hash the vertex weights, so only an explicit
    invalidation in the operator can keep the sidebar warning in sync.
    """
    import bpy

    mod, scene, _arm_obj, _mesh_objs, settings = _fixture()
    core = mod.core
    inf_arm, inf_mesh = _build_influence_rig(scene)
    try:
        core.preflight_cache_clear()
        before = core.preflight_cached(inf_arm, settings, scene)
        if before["verts_over_influences"] != 1:
            raise AssertionError(
                "atteso 1 vertice >4 influenze, trovati {0}".format(
                    before["verts_over_influences"]
                )
            )

        result = getattr(bpy.ops.btob, "limit_influences")()
        if result != {"FINISHED"}:
            raise AssertionError(
                "limit_influences restituito {0}".format(sorted(result))
            )

        after = core.preflight_cached(inf_arm, settings, scene)
        stats = dict(core.PREFLIGHT_CACHE_STATS)
        # The operator cleared the cache (counters zeroed) and the next
        # cached call recomputed exactly once. A stale cache would instead
        # serve the old report as a hit (hits=1) with the old warning.
        if stats != {"hits": 0, "misses": 1}:
            raise AssertionError(
                "cache non invalidata dall'operatore: stats={0}".format(stats)
            )
        if after["verts_over_influences"] != 0:
            raise AssertionError(
                "warning stantio dopo limit_influences: {0} vertici >4".format(
                    after["verts_over_influences"]
                )
            )
        return "warning >4 -> 0 subito dopo limit_influences (cache invalidata)"
    finally:
        core.preflight_cache_clear()
        bpy.data.objects.remove(inf_mesh, do_unlink=True)
        bpy.data.objects.remove(inf_arm, do_unlink=True)


def test_check_rig_and_preflight_edge_scenarios():
    """check_rig and preflight_cached run clean on empty, no-mesh and reverted rigs."""
    import bpy

    mod, scene, arm_obj, mesh_objs, settings = _fixture()
    core = mod.core

    # (a) Scene without an armature: the operator fails cleanly, no traceback.
    for obj in scene.objects:
        obj.select_set(False)
    bpy.context.view_layer.objects.active = None
    try:
        result = getattr(bpy.ops.btob, "check_rig")()
        if result != {"CANCELLED"}:
            raise AssertionError(
                "check_rig senza armatura: {0}".format(sorted(result))
            )
    except RuntimeError as exc:
        if "Select an Armature object first" not in str(exc):
            raise AssertionError("check_rig errore inatteso: {0}".format(exc))

    # (b) Empty armature (no bones, no rigged mesh): both run without errors.
    empty_obj = bpy.data.objects.new(
        "EmptyRig", bpy.data.armatures.new("EmptyRig")
    )
    scene.collection.objects.link(empty_obj)
    bpy.context.view_layer.objects.active = empty_obj
    core.preflight_cache_clear()
    empty_report = core.check_rig(empty_obj)
    if not empty_report["healthy"] or empty_report["converted_sources"]:
        raise AssertionError(
            "rig vuoto non sano: {0}".format(empty_report["findings"])
        )
    empty_preflight = core.preflight_cached(empty_obj, settings, scene)
    if empty_preflight["convertible"] != 0 or empty_preflight["rigged_meshes"]:
        raise AssertionError(
            "preflight su rig vuoto: {0}".format(empty_preflight)
        )
    bpy.data.objects.remove(empty_obj, do_unlink=True)

    # (c) Converted + LOD + baked + reverted: both run clean end to end.
    core.preflight_cache_clear()
    core.convert_bbones_to_segments(arm_obj, max_segments=4)
    core.transfer_bbone_weights(arm_obj, mesh_objs=mesh_objs)
    core.add_bbone_follow_constraints(arm_obj)
    core.bake_segments_animation(arm_obj)
    core.revert_segments_to_bbones(arm_obj)
    cycle_report = core.check_rig(arm_obj)
    cycle_preflight = core.preflight_cached(arm_obj, settings, scene)
    if cycle_preflight["convertible"] <= 0:
        raise AssertionError(
            "rig revertito: nessun bendy bone tornato convertibile"
        )
    return (
        "check_rig findings={0}, preflight convertible={1} su rig "
        "convertito+LOD+bake+revert".format(
            len(cycle_report["findings"]), cycle_preflight["convertible"]
        )
    )


def test_panel_draws_cached_result_only():
    """The panel pre-flight section draws the cached report, never vertices."""
    mod, scene, arm_obj, _mesh_objs, settings = _fixture()
    core = mod.core
    report = core.preflight_cached(arm_obj, settings, scene)

    calls = {"count": 0}

    def counting_cached(arm, sett, scn):
        calls["count"] += 1
        return core.preflight_check(arm, sett, scn)

    panel_cls = None
    for cls in mod.CLASSES:
        if getattr(cls, "bl_idname", "") == "VIEW3D_PT_BBoneToBones":
            panel_cls = cls
    if panel_cls is None:
        raise AssertionError("pannello VIEW3D_PT_BBoneToBones non registrato")

    drawn = []

    class FakeBox(object):
        def label(self, text="", icon="NONE"):
            drawn.append(text)

    class FakeLayout(object):
        def box(self):
            return FakeBox()

    class FakePanel(object):
        """Stand-in ``self``: draw_preflight reads no instance attribute."""

    original = core.preflight_cached
    core.preflight_cached = counting_cached
    try:
        panel_cls.draw_preflight(FakePanel(), FakeLayout(), arm_obj, settings)
    finally:
        core.preflight_cached = original

    if calls["count"] != 1:
        raise AssertionError(
            "draw_preflight non passa dalla cache: {0} chiamate".format(calls["count"])
        )
    expected_first = "Convertible: {0} -> {1} segs".format(
        report["convertible"], report["planned_segments"]
    )
    if expected_first not in drawn:
        raise AssertionError("etichetta {0!r} mancante in {1!r}".format(expected_first, drawn))

    panel_path = os.path.join(ROOT, "ui", "panel.py")
    with open(panel_path, "r", encoding="utf-8") as handle:
        panel_source = handle.read()
    if "data.vertices" in panel_source:
        raise AssertionError("ui/panel.py scorre ancora obj.data.vertices")
    return "draw_preflight usa preflight_cached; panel.py senza data.vertices"


def main():
    import bpy

    mod = _addon_module()
    try:
        tests = [
            test_matches_reference_on_fixture,
            test_matches_reference_on_benchmark_rig,
            test_benchmark_cold_and_cache_hit,
            test_check_is_read_only,
            test_cache_hit_on_identical_state,
            test_cache_invalidated_by_armature,
            test_cache_invalidated_by_frame,
            test_cache_invalidated_by_selection,
            test_cache_invalidated_by_settings,
            test_cache_invalidated_by_rig_state,
            test_limit_influences_refreshes_cache,
            test_check_rig_and_preflight_edge_scenarios,
            test_panel_draws_cached_result_only,
        ]
        for test in tests:
            check(test.__name__, test)
    finally:
        try:
            mod.unregister()
        except Exception:  # noqa: BLE001 (RNA may already be factory-reset)
            pass

    print("BTOB preflight suite addon={0} blender={1}".format(
        os.path.basename(ROOT), bpy.app.version_string))
    for name, passed, detail in RESULTS:
        print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
