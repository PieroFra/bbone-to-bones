# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only diagnostics operator of BBone to Bones."""

import bpy

from .. import core
from .operator_common import _require_armature


class BTOB_OT_check_rig(bpy.types.Operator):
    """Report what is wrong with this converted rig, changing nothing."""

    bl_idname = "btob.check_rig"
    bl_label = "Check Rig (Read-Only)"
    bl_description = (
        "Diagnose the converted rig without touching it: LOD resamples, "
        "missing or leftover follow constraints, dead curves, weight gaps"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        arm_obj = _require_armature(self, context)
        if arm_obj is None:
            return {"CANCELLED"}
        report = core.check_rig(arm_obj, scene=context.scene)
        findings = report["findings"]
        if not findings:
            self.report(
                {"INFO"},
                "Check Rig '{0}': no findings, rig is healthy".format(arm_obj.name),
            )
            return {"FINISHED"}
        warnings = sum(1 for finding in findings if finding["severity"] == "WARNING")
        self.report(
            {"WARNING"} if warnings else {"INFO"},
            "Check Rig '{0}': {1} findings ({2} warnings, {3} info)".format(
                arm_obj.name, len(findings), warnings, len(findings) - warnings
            ),
        )
        for finding in findings:
            self.report(
                {"WARNING" if finding["severity"] == "WARNING" else "INFO"},
                finding["message"],
            )
        return {"FINISHED"}
