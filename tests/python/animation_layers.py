# SPDX-License-Identifier: GPL-2.0-or-later
"""End-to-end tests for Maya-style Animation Layers (C++ RNA + Python operators + UI)."""

import math
import unittest

import bpy
from mathutils import Euler, Quaternion, Vector


class AnimationLayersTest(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=False)
        bpy.ops.object.select_all(action='SELECT')
        bpy.ops.object.delete()

        arm_data = bpy.data.armatures.new("TestArm")
        self.arm = bpy.data.objects.new("TestArm", arm_data)
        bpy.context.collection.objects.link(self.arm)
        bpy.context.view_layer.objects.active = self.arm
        self.arm.select_set(True)

        bpy.ops.object.mode_set(mode='EDIT')
        for idx, name in enumerate(("Arm.L", "Hand.L")):
            eb = arm_data.edit_bones.new(name)
            eb.head = (idx * 0.5, 0.0, 0.0)
            eb.tail = (idx * 0.5, 0.0, 1.0)
        bpy.ops.object.mode_set(mode='POSE')

        self.bone_arm = self.arm.pose.bones["Arm.L"]
        self.bone_hand = self.arm.pose.bones["Hand.L"]
        self.bone_arm.rotation_mode = 'QUATERNION'
        self.bone_hand.rotation_mode = 'XYZ'

        # Seed BaseAnimation on frames 10..30 (deliberately non-1 start to test 1:1 alignment!)
        bpy.context.scene.frame_set(10)
        self.bone_arm.location = Vector((0.0, 0.0, 0.0))
        self.bone_arm.rotation_quaternion = Quaternion((1.0, 0.0, 0.0, 0.0))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")
        self.bone_arm.keyframe_insert(data_path="rotation_quaternion", group="Arm.L")

        bpy.context.scene.frame_set(30)
        self.bone_arm.location = Vector((2.0, 0.0, 0.0))
        self.bone_arm.rotation_quaternion = Quaternion((0.0, 0.0, 1.0), math.radians(90.0))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")
        self.bone_arm.keyframe_insert(data_path="rotation_quaternion", group="Arm.L")

        for fc in self.arm.animation_data.action.fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = 'LINEAR'
            fc.update()

        self.arm.data.bones["Arm.L"].select = True
        self.arm.data.bones.active = self.arm.data.bones["Arm.L"]
        bpy.context.scene.frame_set(20)

    def _eval_bone_loc(self, frame, bone_name="Arm.L"):
        bpy.context.scene.frame_set(frame)
        return self.arm.pose.bones[bone_name].location.copy()

    def _eval_bone_quat(self, frame, bone_name="Arm.L"):
        bpy.context.scene.frame_set(frame)
        return self.arm.pose.bones[bone_name].rotation_quaternion.copy()

    def _assert_clamped(self, fc):
        self.assertGreater(len(fc.keyframe_points), 0)
        for kp in fc.keyframe_points:
            self.assertEqual((kp.handle_left_type, kp.handle_right_type), ('AUTO_CLAMPED', 'AUTO_CLAMPED'))

    def test_panels_and_operators_registered(self):
        self.assertTrue(hasattr(bpy.types, "VIEW3D_PT_island_anim_layers"))
        self.assertTrue(hasattr(bpy.types, "DOPESHEET_PT_island_anim_layers"))
        self.assertTrue(hasattr(bpy.types, "GRAPH_PT_island_anim_layers"))
        self.assertTrue(hasattr(bpy.types, "ANIM_OT_island_layer_add"))
        self.assertTrue(hasattr(bpy.types, "ANIM_OT_island_layer_zero_key"))
        self.assertTrue(hasattr(bpy.types, "ANIM_OT_island_layer_merge_down"))
        self.assertTrue(hasattr(bpy.types, "ANIM_OT_island_layer_bake_all"))

    def test_first_layer_auto_creates_1to1_base_without_frame_shift(self):
        # Verify frame 10 -> 0.0, frame 20 -> 1.0, frame 30 -> 2.0 before creating layers
        self.assertAlmostEqual(self._eval_bone_loc(10).x, 0.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(20).x, 1.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(30).x, 2.0, places=4)

        res = bpy.ops.anim.island_layer_add(mode='COMBINE')
        self.assertEqual(res, {'FINISHED'})

        adt = self.arm.animation_data
        self.assertEqual(len(adt.nla_tracks), 2)
        self.assertEqual(adt.nla_tracks[0].name, "BaseAnimation")
        self.assertEqual(adt.nla_tracks[1].name, "AnimLayer1")
        self.assertTrue(adt.use_tweak_mode)
        self.assertTrue(adt.use_tweak_upper_stack)

        # BaseAnimation strip must stay strictly 1:1 with scene frames 10..30
        base_strip = adt.nla_tracks[0].strips[0]
        self.assertAlmostEqual(base_strip.frame_start, 10.0, places=4)
        self.assertAlmostEqual(base_strip.action_frame_start, 10.0, places=4)
        self.assertAlmostEqual(base_strip.frame_end, 30.0, places=4)
        self.assertAlmostEqual(base_strip.scale, 1.0, places=4)

        # Animation values unchanged after wrapping into BaseAnimation
        self.assertAlmostEqual(self._eval_bone_loc(10).x, 0.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(20).x, 1.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(30).x, 2.0, places=4)

    def test_additive_layer_and_upper_stack_base_editing(self):
        bpy.ops.anim.island_layer_add(mode='COMBINE')
        adt = self.arm.animation_data

        # Add +0.5 Z offset on AnimLayer1 at frame 20 using real keyframing pipeline
        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((1.0, 0.0, 0.5))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")

        # Verify NLA remapping wrote delta (0, 0, 0.5) into AnimLayer1
        layer1_act = adt.nla_tracks[1].strips[0].action
        fc_x = layer1_act.fcurves.find('pose.bones["Arm.L"].location', index=0)
        fc_z = layer1_act.fcurves.find('pose.bones["Arm.L"].location', index=2)
        self.assertAlmostEqual(fc_x.evaluate(20), 0.0, places=4)
        self.assertAlmostEqual(fc_z.evaluate(20), 0.5, places=4)

        # Verify evaluated pose across frames (HOLD extrapolation carries +0.5 Z)
        self.assertAlmostEqual(self._eval_bone_loc(10).z, 0.5, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(30).x, 2.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(30).z, 0.5, places=4)

        # Switch back to BaseAnimation -> must keep upper stack live preview!
        res = bpy.ops.anim.island_layer_select(index=0)
        self.assertEqual(res, {'FINISHED'})
        self.assertTrue(adt.use_tweak_mode)
        self.assertTrue(adt.use_tweak_upper_stack)
        self.assertEqual(adt.action, adt.nla_tracks[0].strips[0].action)

        # While editing BaseAnimation, viewport still sees AnimLayer1's +0.5 Z!
        loc30 = self._eval_bone_loc(30)
        self.assertAlmostEqual(loc30.x, 2.0, places=4)
        self.assertAlmostEqual(loc30.z, 0.5, places=4)

        # Edit BaseAnimation at frame 30 to final world pose (4.0, 0.0, 0.5) -> Base stores (4.0, 0.0, 0.0)!
        self.bone_arm.location = Vector((4.0, 0.0, 0.5))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")
        base_act = adt.nla_tracks[0].strips[0].action
        self.assertAlmostEqual(base_act.fcurves.find('pose.bones["Arm.L"].location', index=0).evaluate(30), 4.0, places=4)
        self.assertAlmostEqual(base_act.fcurves.find('pose.bones["Arm.L"].location', index=2).evaluate(30), 0.0, places=4)

    def test_weight_slider_static_and_animated(self):
        bpy.ops.anim.island_layer_add(mode='COMBINE')
        settings = bpy.context.scene.island_anim_layers

        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((1.0, 0.0, 2.0))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")
        self.assertAlmostEqual(self._eval_bone_loc(20).z, 2.0, places=4)

        # Static weight 0.25 -> live Z = 0.5
        settings.active_weight = 0.25
        self.assertAlmostEqual(settings.active_weight, 0.25, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(20).z, 0.5, places=4)

        # Key weight: frame 10 -> 0.0; then dragging weight on an animated curve auto-keys frame 30 -> 1.0
        bpy.context.scene.frame_set(10)
        settings.active_weight = 0.0
        self.assertEqual(bpy.ops.anim.island_layer_key_weight(), {'FINISHED'})
        inf_fc = self.arm.animation_data.nla_tracks[1].strips[0].fcurves.find("influence", index=0)
        self.assertEqual(len(inf_fc.keyframe_points), 1)

        bpy.context.scene.frame_set(30)
        settings.active_weight = 1.0
        self.assertEqual(len(inf_fc.keyframe_points), 2)
        for kp in inf_fc.keyframe_points:
            kp.interpolation = 'LINEAR'
        inf_fc.update()

        self.assertAlmostEqual(self._eval_bone_loc(10).z, 0.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(20).z, 1.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(30).z, 2.0, places=4)

        # Toggle button on keyed frame 30 deletes that key, then explicit INSERT restores it
        bpy.context.scene.frame_set(30)
        self.assertEqual(bpy.ops.anim.island_layer_key_weight(action='TOGGLE'), {'FINISHED'})
        self.assertEqual(len(inf_fc.keyframe_points), 1)
        settings.active_weight = 1.0
        self.assertEqual(len(inf_fc.keyframe_points), 2)
        for kp in inf_fc.keyframe_points:
            kp.interpolation = 'LINEAR'
        inf_fc.update()

        # Clear weight keys at frame 20 keeps 0.5 static
        bpy.context.scene.frame_set(20)
        self.assertEqual(bpy.ops.anim.island_layer_clear_weight_keys(), {'FINISHED'})
        self.assertEqual(len(inf_fc.keyframe_points), 0)
        self.assertAlmostEqual(self._eval_bone_loc(10).z, 1.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(30).z, 1.0, places=4)

    def test_zero_key_localizes_additive_edit_and_preserves_bone_groups(self):
        bpy.ops.anim.island_layer_add(mode='COMBINE')
        adt = self.arm.animation_data

        # Put Zero Keys at frames 10 and 30 on selected Arm.L
        bpy.context.scene.frame_set(10)
        self.assertEqual(bpy.ops.anim.island_layer_zero_key(), {'FINISHED'})
        bpy.context.scene.frame_set(30)
        self.assertEqual(bpy.ops.anim.island_layer_zero_key(), {'FINISHED'})

        # Offset frame 20 by +1.0 Z
        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((1.0, 0.0, 1.0))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")

        self.assertAlmostEqual(self._eval_bone_loc(10).z, 0.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(20).z, 1.0, places=4)
        self.assertAlmostEqual(self._eval_bone_loc(30).z, 0.0, places=4)

        # Every curve inserted by Zero Key must belong to bone ActionGroup "Arm.L"
        layer_act = adt.nla_tracks[1].strips[0].action
        self.assertIn("Arm.L", layer_act.groups)
        for fc in layer_act.fcurves:
            self.assertIsNotNone(fc.group)
            self.assertEqual(fc.group.name, "Arm.L")
            self.assertEqual(fc.color_mode, 'AUTO_YRGB' if fc.data_path.endswith('rotation_quaternion') else 'AUTO_RGB')
            self._assert_clamped(fc)

        # Zero Key refuses on Override layer
        bpy.ops.anim.island_layer_add(mode='REPLACE')
        self.assertFalse(bpy.ops.anim.island_layer_zero_key.poll())

    def test_move_up_down_and_lock_guards(self):
        bpy.ops.anim.island_layer_add(mode='COMBINE', name="LayerA")
        bpy.ops.anim.island_layer_add(mode='REPLACE', name="LayerB")
        adt = self.arm.animation_data
        self.assertEqual([t.name for t in adt.nla_tracks], ["BaseAnimation", "LayerA", "LayerB"])

        # Move LayerB down -> [BaseAnimation, LayerB, LayerA]
        self.assertEqual(bpy.ops.anim.island_layer_move(direction='DOWN'), {'FINISHED'})
        self.assertEqual([t.name for t in adt.nla_tracks], ["BaseAnimation", "LayerB", "LayerA"])
        self.assertTrue(adt.use_tweak_mode)
        self.assertEqual(adt.nla_tracks.active.name, "LayerB")

        # Cannot move LayerB below BaseAnimation
        self.assertEqual(bpy.ops.anim.island_layer_move(direction='DOWN'), {'CANCELLED'})
        self.assertEqual([t.name for t in adt.nla_tracks], ["BaseAnimation", "LayerB", "LayerA"])

        # Move LayerB back up -> [BaseAnimation, LayerA, LayerB]
        self.assertEqual(bpy.ops.anim.island_layer_move(direction='UP'), {'FINISHED'})
        self.assertEqual([t.name for t in adt.nla_tracks], ["BaseAnimation", "LayerA", "LayerB"])

        # Lock LayerA -> switching to it or deleting it must cancel cleanly
        adt.nla_tracks[1].lock = True
        self.assertEqual(bpy.ops.anim.island_layer_select(index=1), {'CANCELLED'})
        adt.nla_tracks[1].lock = False

    def test_merge_down_exact_math_and_invalid_override_over_additive_guard(self):
        # Layer 1: Additive +1.0 Z and +30 deg X rotation, weight 0.5
        bpy.ops.anim.island_layer_add(mode='COMBINE', name="Add1")
        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((1.0, 0.0, 1.0))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")
        bpy.context.scene.island_anim_layers.active_weight = 0.5

        # Layer 2: Additive +0.4 Z at weight 1.0
        bpy.ops.anim.island_layer_add(mode='COMBINE', name="Add2")
        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((1.0, 0.0, 0.9))  # 0.5 from Add1 + 0.4 from Add2
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")

        # Record full-stack reference poses across frames 10..30 before merging
        ref_locs = {f: self._eval_bone_loc(f) for f in (10, 15, 20, 25, 30)}
        ref_quats = {f: self._eval_bone_quat(f) for f in (10, 15, 20, 25, 30)}

        # Merge Add2 down into Add1 (COMBINE + COMBINE!)
        self.assertEqual(bpy.ops.anim.island_layer_merge_down(), {'FINISHED'})
        self.assertEqual([t.name for t in self.arm.animation_data.nla_tracks], ["BaseAnimation", "Add1"])
        for f in (10, 15, 20, 25, 30):
            self.assertLess((self._eval_bone_loc(f) - ref_locs[f]).length, 1e-3)

        # Merge Add1 down into BaseAnimation (COMBINE -> REPLACE, default SMART mode)
        self.assertEqual(bpy.ops.anim.island_layer_merge_down(), {'FINISHED'})
        self.assertEqual([t.name for t in self.arm.animation_data.nla_tracks], ["BaseAnimation"])
        for f in (10, 15, 20, 25, 30):
            self.assertLess((self._eval_bone_loc(f) - ref_locs[f]).length, 1e-3)
            q_now = self._eval_bone_quat(f)
            self.assertGreater(abs(q_now.normalized().dot(ref_quats[f].normalized())), 0.9999)
        # Untouched quaternion channel must stay at original 2 sparse keys (not baked to 21!)
        base_act = self.arm.animation_data.nla_tracks[0].strips[0].action
        self.assertEqual(len(base_act.fcurves.find('pose.bones["Arm.L"].rotation_quaternion', index=0).keyframe_points), 2)

        # Guard: Override layer directly above an Additive layer refuses unsafe Merge Down
        bpy.ops.anim.island_layer_add(mode='COMBINE', name="AddBottom")
        bpy.ops.anim.island_layer_add(mode='REPLACE', name="OvrTop")
        self.assertEqual(bpy.ops.anim.island_layer_merge_down(), {'CANCELLED'})
        self.assertEqual(len(self.arm.animation_data.nla_tracks), 3)

    def test_bake_all_preserves_motion_and_bone_groups(self):
        bpy.ops.anim.island_layer_add(mode='COMBINE', name="Lift")
        bpy.context.scene.frame_set(10)
        bpy.ops.anim.island_layer_zero_key()
        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((1.0, 0.5, 1.2))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")
        bpy.context.scene.frame_set(30)
        bpy.ops.anim.island_layer_zero_key()

        ref_locs = {f: self._eval_bone_loc(f) for f in range(10, 31, 5)}
        ref_quats = {f: self._eval_bone_quat(f) for f in range(10, 31, 5)}

        self.assertEqual(bpy.ops.anim.island_layer_bake_all(merge_mode='BAKE'), {'FINISHED'})
        adt = self.arm.animation_data
        self.assertEqual(len(adt.nla_tracks), 0)
        self.assertFalse(adt.use_tweak_mode)
        self.assertIsNotNone(adt.action)
        self.assertNotIn("island_anim_layers_enabled", self.arm)

        # Verify bone group preserved, dense bake produced 21 unit-quat keys, and pose matches
        self.assertIn("Arm.L", adt.action.groups)
        self.assertEqual(len(adt.action.fcurves.find('pose.bones["Arm.L"].location', index=2).keyframe_points), 21)
        for fc in adt.action.fcurves:
            self.assertIsNotNone(fc.group)
            self.assertEqual(fc.group.name, "Arm.L")
            self._assert_clamped(fc)
        for f in range(10, 31, 5):
            self.assertLess((self._eval_bone_loc(f) - ref_locs[f]).length, 1e-3)
            q_now = self._eval_bone_quat(f)
            self.assertAlmostEqual(q_now.magnitude, 1.0, places=3)
            self.assertGreater(abs(q_now.normalized().dot(ref_quats[f].normalized())), 0.9999)

    def _check_merged_channels(self, *, down, mode):
        def layout(action):
            return [(fc.data_path, fc.array_index, fc.group.name if fc.group else None,
                     fc.color_mode, tuple(fc.color), fc.hide) for fc in action.fcurves]

        adt = self.arm.animation_data
        base = adt.action
        self.bone_hand.keyframe_insert(data_path="location", group="Hand.L")
        base.fcurves.new("scale", index=2).keyframe_points.insert(20, 1.0)
        base.fcurves[1].hide = True
        for i in (0, 1):
            base.fcurves[i].color_mode = 'CUSTOM'
            base.fcurves[i].color = (0.2, 0.4 + i * 0.2, 0.9)
        group = base.groups["Arm.L"]
        group.show_expanded_graph = True
        group.color_set = 'CUSTOM'
        group.colors.normal = (0.25, 0.5, 0.75)
        expected_color = tuple(group.colors.normal)
        expected = layout(base)

        # Force a resample on the first row while later rows take the lossless path.
        self.assertEqual(bpy.ops.anim.island_layer_add(mode='COMBINE'), {'FINISHED'})
        top = adt.nla_tracks[1].strips[0].action
        fc = top.fcurves.new('pose.bones["Arm.L"].location', index=0, action_group="Other")
        for frame, x in ((10, 0.0), (20, 1.2), (30, 0.0)):
            fc.keyframe_points.insert(frame, x)
        fc.update()
        reference = [self._eval_bone_loc(f).x for f in range(10, 31)]
        self.assertAlmostEqual(reference[10], 2.2, places=4)
        if down:
            self.assertEqual(bpy.ops.anim.island_layer_merge_down(merge_mode=mode), {'FINISHED'})
            merged = adt.nla_tracks[0].strips[0].action
        else:
            self.assertEqual(bpy.ops.anim.island_layer_bake_all(merge_mode=mode), {'FINISHED'})
            merged = adt.action
        self.assertEqual(layout(merged), expected)
        self.assertTrue(merged.groups["Arm.L"].show_expanded_graph)
        self.assertEqual(merged.groups["Arm.L"].color_set, 'CUSTOM')
        self.assertEqual(tuple(merged.groups["Arm.L"].colors.normal), expected_color)
        self._assert_clamped(merged.fcurves[0])
        for f, x in enumerate(reference, 10):
            self.assertAlmostEqual(self._eval_bone_loc(f).x, x, delta=1.01e-3)

    def test_smart_merge_down_preserves_channel_layout(self):
        self._check_merged_channels(down=True, mode='SMART')

    def test_smart_merge_all_preserves_channel_layout(self):
        self._check_merged_channels(down=False, mode='SMART')

    def test_dense_bake_preserves_channel_layout(self):
        self._check_merged_channels(down=False, mode='BAKE')

    def test_smart_merge_appends_upper_channels_and_keeps_steps(self):
        base = self.arm.animation_data.action
        source = base.fcurves[0]
        source.keyframe_points[0].interpolation = 'CONSTANT'
        source.update()
        self.assertEqual(bpy.ops.anim.island_layer_add(mode='COMBINE'), {'FINISHED'})
        adt = self.arm.animation_data
        top = adt.nla_tracks[1].strips[0].action
        step = top.fcurves.new(source.data_path, index=0, action_group="Arm.L")
        for frame, value in ((10, 0.0), (20, 1.0), (30, 0.0)):
            step.keyframe_points.insert(frame, value).interpolation = 'CONSTANT'
        step.update()
        for axis in (2, 0):
            fc = top.fcurves.new('pose.bones["Hand.L"].location', index=axis, action_group="Hand.L")
            fc.color_mode = 'CUSTOM'
            fc.color = (0.7, 0.4, 0.2 * axis)
            fc.keyframe_points.insert(20, 1.0)
        expected = [(fc.data_path, fc.array_index, fc.color_mode, tuple(fc.color))
                    for fc in (*base.fcurves, *list(top.fcurves)[1:])]
        reference = [self._eval_bone_loc(f).x for f in range(10, 31)]
        self.assertEqual(bpy.ops.anim.island_layer_bake_all(merge_mode='SMART'), {'FINISHED'})
        merged = adt.action
        self.assertEqual([(fc.data_path, fc.array_index, fc.color_mode, tuple(fc.color))
                          for fc in merged.fcurves], expected)
        self.assertEqual([g.name for g in merged.groups], ["Arm.L", "Hand.L"])
        self._assert_clamped(merged.fcurves[0])
        self.assertEqual([kp.interpolation for kp in merged.fcurves[0].keyframe_points],
                         ['CONSTANT', 'CONSTANT', 'BEZIER'])
        self.assertEqual([self._eval_bone_loc(f).x for f in range(10, 31)], reference)

    def test_smart_merge_preserves_untouched_and_constant_offset_bezier(self):
        # Put custom curved Bezier animation (3 keys at 1, 20, 40) on BOTH Arm.L and Hand.L
        act = self.arm.animation_data.action
        for fc in list(act.fcurves):
            act.fcurves.remove(fc)

        for bone_name, peak in (("Arm.L", 2.0), ("Hand.L", 3.0)):
            fc = act.fcurves.new(f'pose.bones["{bone_name}"].location', index=2, action_group=bone_name)
            fc.keyframe_points.add(3)
            for kp, (x, y) in zip(fc.keyframe_points, ((1.0, 0.0), (20.0, peak), (40.0, 0.5))):
                kp.interpolation = 'BEZIER'
                kp.handle_left_type = 'FREE'
                kp.handle_right_type = 'FREE'
                kp.co = (x, y)
                kp.handle_left = (x - 6.0, y - 0.3)
                kp.handle_right = (x + 6.0, y + 0.4)
            fc.update()

        orig_hand_handles = [
            (kp.co.copy(), kp.handle_left.copy(), kp.handle_right.copy())
            for kp in act.fcurves.find('pose.bones["Hand.L"].location', index=2).keyframe_points
        ]

        # Add a single constant +0.75 Z offset ONLY on Arm.L.location.z (Hand.L untouched!)
        bpy.ops.anim.island_layer_add(mode='COMBINE', name="ConstLift")
        layer_act = self.arm.animation_data.nla_tracks[1].strips[0].action
        fc_off = layer_act.fcurves.new('pose.bones["Arm.L"].location', index=2, action_group="Arm.L")
        fc_off.keyframe_points.insert(15.0, 0.75)
        fc_off.update()

        sample_frames = (1.0, 7.5, 15.0, 20.0, 28.5, 40.0)
        ref_arm = {}
        ref_hand = {}
        for f in sample_frames:
            bpy.context.scene.frame_set(int(f), subframe=f - int(f))
            ref_arm[f] = self.arm.pose.bones["Arm.L"].location.z
            ref_hand[f] = self.arm.pose.bones["Hand.L"].location.z

        self.assertEqual(bpy.ops.anim.island_layer_merge_down(merge_mode='SMART'), {'FINISHED'})
        merged_act = self.arm.animation_data.nla_tracks[0].strips[0].action
        fc_arm = merged_act.fcurves.find('pose.bones["Arm.L"].location', index=2)
        fc_hand = merged_act.fcurves.find('pose.bones["Hand.L"].location', index=2)

        # ZERO extra keys on BOTH untouched Hand.L and constant-offset Arm.L!
        self.assertEqual(len(fc_hand.keyframe_points), 3)
        self.assertEqual(len(fc_arm.keyframe_points), 3)
        for kp, (co, hl, hr) in zip(fc_hand.keyframe_points, orig_hand_handles):
            self.assertLess((kp.co - co).length, 1e-5)
            self.assertLess((kp.handle_left - hl).length, 1e-5)
            self.assertLess((kp.handle_right - hr).length, 1e-5)
        for f in sample_frames:
            bpy.context.scene.frame_set(int(f), subframe=f - int(f))
            self.assertAlmostEqual(self.arm.pose.bones["Arm.L"].location.z, ref_arm[f], places=4)
            self.assertAlmostEqual(self.arm.pose.bones["Hand.L"].location.z, ref_hand[f], places=4)

    def test_smart_merge_sparse_multi_key_and_animated_weight(self):
        # BaseAnimation has 2 sparse keys (10, 30); AnimLayer1 adds localized Bezier bump at 15, 20, 25
        bpy.ops.anim.island_layer_add(mode='COMBINE', name="SparseBump")
        bpy.context.scene.frame_set(15)
        bpy.ops.anim.island_layer_zero_key()
        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((1.0, 0.0, 1.5))
        self.bone_arm.rotation_quaternion = (
            self.bone_arm.rotation_quaternion @ Quaternion((1.0, 0.0, 0.0), math.radians(30.0))
        )
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")
        self.bone_arm.keyframe_insert(data_path="rotation_quaternion", group="Arm.L")
        bpy.context.scene.frame_set(25)
        bpy.ops.anim.island_layer_zero_key()

        ref_locs = {f: self._eval_bone_loc(f) for f in range(10, 31)}
        ref_quats = {f: self._eval_bone_quat(f) for f in range(10, 31)}

        self.assertEqual(bpy.ops.anim.island_layer_bake_all(merge_mode='SMART'), {'FINISHED'})
        act = self.arm.animation_data.action
        fc_z = act.fcurves.find('pose.bones["Arm.L"].location', index=2)
        fc_qw = act.fcurves.find('pose.bones["Arm.L"].rotation_quaternion', index=0)

        # Much sparser than dense 21-frame bake!
        self.assertLess(len(fc_z.keyframe_points), 10)
        self.assertLess(len(fc_qw.keyframe_points), 12)
        for fc in act.fcurves:
            if fc.data_path.endswith('rotation_quaternion'):
                self._assert_clamped(fc)

        # Matches full-stack evaluation across EVERY integer frame 10..30 within tolerance
        for f in range(10, 31):
            self.assertLess((self._eval_bone_loc(f) - ref_locs[f]).length, 2e-3)
            q_now = self._eval_bone_quat(f).normalized()
            q_ref = ref_quats[f].normalized()
            angle_err = 2.0 * math.acos(min(1.0, abs(q_now.dot(q_ref))))
            self.assertLess(angle_err, 0.005)

    def test_override_mute_solo_toggle_mode_and_remove(self):
        bpy.ops.anim.island_layer_add(mode='REPLACE', name="Ovr1")
        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((5.0, 0.0, 0.0))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")

        # Full override -> X == 5.0; half weight -> lerp(1.0, 5.0, 0.5) == 3.0
        self.assertAlmostEqual(self._eval_bone_loc(20).x, 5.0, places=4)
        bpy.context.scene.island_anim_layers.active_weight = 0.5
        self.assertAlmostEqual(self._eval_bone_loc(20).x, 3.0, places=4)

        # Mute layer -> falls back to BaseAnimation (X == 1.0)
        adt = self.arm.animation_data
        adt.nla_tracks[1].mute = True
        self.assertAlmostEqual(self._eval_bone_loc(20).x, 1.0, places=4)
        adt.nla_tracks[1].mute = False

        # Solo BaseAnimation -> ignores Ovr1 (X == 1.0)
        adt.nla_tracks[0].is_solo = True
        self.assertAlmostEqual(self._eval_bone_loc(20).x, 1.0, places=4)
        adt.nla_tracks[0].is_solo = False

        # Toggle Ovr1 -> Add (COMBINE), BaseAnimation refuses toggle
        self.assertEqual(bpy.ops.anim.island_layer_toggle_mode(index=0), {'CANCELLED'})
        self.assertEqual(bpy.ops.anim.island_layer_toggle_mode(index=1), {'FINISHED'})
        self.assertEqual(adt.nla_tracks[1].strips[0].blend_type, 'COMBINE')
        # X = 1.0 + 0.5 * 5.0 = 3.5
        self.assertAlmostEqual(self._eval_bone_loc(20).x, 3.5, places=4)

        # Remove Ovr1 -> returns to BaseAnimation cleanly
        self.assertEqual(bpy.ops.anim.island_layer_remove(), {'FINISHED'})
        self.assertEqual(len(adt.nla_tracks), 1)
        self.assertAlmostEqual(self._eval_bone_loc(20).x, 1.0, places=4)
        self.assertEqual(bpy.ops.anim.island_layer_exit_edit(), {'FINISHED'})
        self.assertFalse(adt.use_tweak_mode)

    def test_inbetween_compatible_with_managed_animation_layer(self):
        bpy.ops.anim.island_layer_add(mode='COMBINE', name="AddTiming")
        bpy.context.scene.frame_set(10)
        bpy.ops.anim.island_layer_zero_key()
        bpy.context.scene.frame_set(20)
        self.bone_arm.location = Vector((1.0, 0.0, 1.0))
        self.bone_arm.keyframe_insert(data_path="location", group="Arm.L")

        # Insert 5 inbetween frames at frame 15 while editing the managed layer!
        bpy.context.scene.frame_set(15)
        res = bpy.ops.anim.island_inbetween(operation='INSERT', frames=5, mode='CURRENT', scope='CONTEXT')
        self.assertEqual(res, {'FINISHED'})
        fc_z = self.arm.animation_data.action.fcurves.find('pose.bones["Arm.L"].location', index=2)
        times = [round(kp.co.x, 3) for kp in fc_z.keyframe_points]
        self.assertEqual(times, [10.0, 25.0])


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(AnimationLayersTest)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
