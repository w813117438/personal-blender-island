# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with Blender --background --factory-startup --python this_file.py."""
import os
import tempfile
import unittest

import bpy


FINGERS = ('thumb', 'index', 'middle', 'ring', 'pinky')


def bone_name(side, finger, segment):
    return f'{side}_{finger}_{segment}'


class FingerPickerTest(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        data = bpy.data.armatures.new('PickerRig')
        self.rig = bpy.data.objects.new('PickerRig', data)
        bpy.context.scene.collection.objects.link(self.rig)
        self.rig.select_set(True)
        bpy.context.view_layer.objects.active = self.rig
        bpy.ops.object.mode_set(mode='EDIT')
        names = ['Control'] + [bone_name(side, finger, segment)
                               for side in ('L', 'R') for finger in FINGERS
                               for segment in range(1, 4)]
        for index, name in enumerate(names):
            bone = data.edit_bones.new(name)
            bone.head = (index, 0, 0)
            bone.tail = (index, 1, 0)
        bpy.ops.object.mode_set(mode='POSE')
        # Most selection tests start with an already configured picker. Binding
        # operators themselves are exercised separately below.
        for side in ('L', 'R'):
            for finger in FINGERS:
                for segment in range(1, 4):
                    item = self.rig.island_finger_bindings.add()
                    item.name = f'{side}:{finger}:{segment}'
                    item.bone_name = bone_name(side, finger, segment)
        self.set_selection({'Control'}, 'Control')

    def set_selection(self, names, active=None, rig=None):
        rig = rig or self.rig
        for bone in rig.data.bones:
            bone.select = bone.name in names
        rig.data.bones.active = rig.data.bones.get(active) if active else None

    def selected(self, rig=None):
        return {bone.name for bone in (rig or self.rig).data.bones if bone.select}

    def bindings(self, rig=None):
        return {item.name: item.bone_name for item in (rig or self.rig).island_finger_bindings
                if item.bone_name}

    def pick(self, side='L', finger='index', segment=1, mode='REPLACE'):
        return bpy.ops.pose.island_finger_select(side=side, finger=finger,
                                                segment=segment, mode=mode)

    def assert_cancelled(self, operation):
        # Blender raises RuntimeError when an operator also reports ERROR.
        try:
            result = operation()
        except RuntimeError:
            return
        self.assertEqual(result, {'CANCELLED'})

    def assert_cancelled_preserves_selection(self, operation):
        before = self.selected()
        active = self.rig.data.bones.active
        self.assert_cancelled(operation)
        self.assertEqual(self.selected(), before)
        self.assertEqual(self.rig.data.bones.active, active)

    def test_bind_replace_and_clear_one_slot(self):
        original = self.bindings()
        self.assertEqual(bpy.ops.pose.island_finger_bind(
            side='L', finger='index', segment=1, bone_name='Control'), {'FINISHED'})
        expected = dict(original, **{'L:index:1': 'Control'})
        self.assertEqual(self.bindings(), expected)
        self.assertEqual(bpy.ops.pose.island_finger_bind(
            side='L', finger='index', segment=1, bone_name=''), {'FINISHED'})
        del expected['L:index:1']
        self.assertEqual(self.bindings(), expected)
        self.assertEqual(self.selected(), {'Control'})

    def test_invalid_bind_is_atomic(self):
        before = self.bindings()
        self.assert_cancelled(lambda: bpy.ops.pose.island_finger_bind(
            side='L', finger='index', segment=1, bone_name='MissingBone'))
        self.assertEqual(self.bindings(), before)
        self.assertEqual(self.selected(), {'Control'})

    def test_replace_sets_only_target_and_active(self):
        self.assertEqual(self.pick(), {'FINISHED'})
        self.assertEqual(self.selected(), {'L_index_1'})
        self.assertEqual(self.rig.data.bones.active.name, 'L_index_1')

    def test_add_and_subtract_preserve_unrelated_selection(self):
        self.assertEqual(self.pick(mode='ADD'), {'FINISHED'})
        self.assertEqual(self.selected(), {'Control', 'L_index_1'})
        self.assertEqual(self.rig.data.bones.active.name, 'L_index_1')
        self.assertEqual(self.pick(mode='SUBTRACT'), {'FINISHED'})
        self.assertEqual(self.selected(), {'Control'})
        self.assertEqual(self.rig.data.bones.active.name, 'Control')

    def test_subtract_last_selected_bone_clears_active(self):
        self.pick()
        self.assertEqual(self.pick(mode='SUBTRACT'), {'FINISHED'})
        self.assertEqual(self.selected(), set())
        self.assertIsNone(self.rig.data.bones.active)

    def test_whole_finger_selects_three_segments(self):
        self.assertEqual(self.pick(finger='ring', segment=0), {'FINISHED'})
        self.assertEqual(self.selected(), {'L_ring_1', 'L_ring_2', 'L_ring_3'})
        self.assertEqual(self.rig.data.bones.active.name, 'L_ring_1')

    def test_whole_hand_and_sides_are_isolated(self):
        for side in ('L', 'R'):
            self.assertEqual(self.pick(side=side, finger='ALL', segment=0), {'FINISHED'})
            self.assertEqual(self.selected(), {bone_name(side, finger, segment)
                                              for finger in FINGERS for segment in range(1, 4)})
            self.assertIn(self.rig.data.bones.active.name, self.selected())

    def test_empty_and_stale_slots_keep_previous_selection(self):
        self.rig.island_finger_bindings['L:index:1'].bone_name = ''
        self.assert_cancelled_preserves_selection(lambda: self.pick())
        self.rig.island_finger_bindings['L:index:1'].bone_name = 'DeletedBone'
        self.assert_cancelled_preserves_selection(lambda: self.pick())
        self.rig.island_finger_bindings.clear()
        self.assert_cancelled_preserves_selection(lambda: self.pick(finger='ALL', segment=0))

    def test_hidden_bone_keeps_previous_selection(self):
        self.rig.data.bones['L_index_1'].hide = True
        self.assert_cancelled_preserves_selection(lambda: self.pick())

    def test_selection_locked_bone_keeps_previous_selection(self):
        self.rig.data.bones['L_index_1'].hide_select = True
        self.assert_cancelled_preserves_selection(lambda: self.pick())

    def test_hidden_collection_is_respected(self):
        collection = self.rig.data.collections.new('Hidden fingers')
        collection.assign(self.rig.data.bones['L_index_1'])
        collection.is_visible = False
        bpy.context.view_layer.update()
        self.assertNotIn('L_index_1', {bone.name for bone in bpy.context.visible_pose_bones})
        self.assert_cancelled_preserves_selection(lambda: self.pick())

    def test_collection_solo_is_respected(self):
        target = self.rig.data.collections.new('Fingers')
        target.assign(self.rig.data.bones['L_index_1'])
        solo = self.rig.data.collections.new('Solo controls')
        solo.assign(self.rig.data.bones['Control'])
        solo.is_solo = True
        bpy.context.view_layer.update()
        self.assertNotIn('L_index_1', {bone.name for bone in bpy.context.visible_pose_bones})
        self.assert_cancelled_preserves_selection(lambda: self.pick())

    def test_partial_finger_ignores_missing_hidden_and_locked_targets(self):
        self.rig.data.bones['L_index_2'].hide = True
        self.rig.data.bones['L_index_3'].hide_select = True
        self.assertEqual(self.pick(segment=0), {'FINISHED'})
        self.assertEqual(self.selected(), {'L_index_1'})
        self.rig.island_finger_bindings['L:index:2'].bone_name = 'MissingBone'
        self.assertEqual(self.pick(segment=0), {'FINISHED'})
        self.assertEqual(self.selected(), {'L_index_1'})

    def test_multiple_pose_rigs_do_not_cross_select_or_clear(self):
        bpy.ops.object.mode_set(mode='OBJECT')
        other = self.rig.copy()
        other.data = self.rig.data.copy()
        other.name = 'OtherRig'
        bpy.context.scene.collection.objects.link(other)
        other.select_set(True)
        self.rig.select_set(True)
        bpy.context.view_layer.objects.active = self.rig
        bpy.ops.object.mode_set(mode='POSE')
        self.assertEqual(other.mode, 'POSE')
        self.set_selection({'R_pinky_3'}, 'R_pinky_3', rig=other)
        self.assertEqual(self.pick(), {'FINISHED'})
        self.assertEqual(self.selected(), {'L_index_1'})
        self.assertEqual(self.selected(other), {'R_pinky_3'})
        self.assertEqual(other.data.bones.active.name, 'R_pinky_3')

    def test_object_copy_has_independent_bindings(self):
        other = self.rig.copy()
        bpy.context.scene.collection.objects.link(other)
        other.island_finger_bindings['L:index:1'].bone_name = 'Control'
        self.assertEqual(self.bindings()['L:index:1'], 'L_index_1')
        self.assertEqual(self.bindings(other)['L:index:1'], 'Control')
        other.island_finger_bindings.clear()
        self.assertEqual(len(self.bindings()), 30)

    def test_save_reload_preserves_bindings_and_picker_settings(self):
        self.rig.island_finger_picker_bind_mode = True
        self.rig.island_finger_picker_extend = True
        expected = self.bindings()
        with tempfile.TemporaryDirectory(prefix='island-finger-picker-') as directory:
            path = os.path.join(directory, 'picker.blend')
            bpy.ops.wm.save_as_mainfile(filepath=path)
            bpy.ops.wm.open_mainfile(filepath=path)
            self.rig = bpy.data.objects['PickerRig']
            self.assertEqual(self.bindings(), expected)
            self.assertTrue(self.rig.island_finger_picker_bind_mode)
            self.assertTrue(self.rig.island_finger_picker_extend)
            self.assertEqual(self.pick(side='R', finger='thumb', segment=2), {'FINISHED'})
            self.assertEqual(self.selected(), {'R_thumb_2'})

    def test_selection_never_changes_transforms_or_inserts_keys(self):
        self.rig.pose.bones['L_index_1'].location = (0.2, 0.3, 0.4)
        self.rig.pose.bones['L_index_1'].rotation_euler = (0.1, 0.2, 0.3)
        self.rig.pose.bones['L_index_1'].scale = (1.1, 1.2, 1.3)
        before = {bone.name: tuple(value for row in bone.matrix_basis for value in row)
                  for bone in self.rig.pose.bones}
        bpy.context.scene.tool_settings.use_keyframe_insert_auto = True
        self.pick(finger='ALL', segment=0)
        self.pick(side='R', finger='ALL', segment=0, mode='ADD')
        self.pick(finger='index', segment=0, mode='SUBTRACT')
        after = {bone.name: tuple(value for row in bone.matrix_basis for value in row)
                 for bone in self.rig.pose.bones}
        self.assertEqual(after, before)
        self.assertIsNone(self.rig.animation_data)

    def test_operators_are_unavailable_outside_pose_mode(self):
        bpy.ops.object.mode_set(mode='OBJECT')
        self.assertFalse(bpy.ops.pose.island_finger_bind.poll())
        self.assertFalse(bpy.ops.pose.island_finger_auto_bind.poll())
        self.assertFalse(bpy.ops.pose.island_finger_clear_bindings.poll())
        self.assertFalse(bpy.ops.pose.island_finger_select.poll())

    def test_sidebar_category_and_pose_children(self):
        parent = bpy.types.VIEW3D_PT_island_finger_picker
        children = (bpy.types.VIEW3D_PT_island_finger_left,
                    bpy.types.VIEW3D_PT_island_finger_right)
        self.assertEqual(parent.bl_category, '手指选择')
        self.assertTrue(parent.poll(bpy.context))
        for child in children:
            self.assertEqual(child.bl_category, '手指选择')
            self.assertTrue(child.poll(bpy.context))

    def test_sidebar_is_discoverable_without_active_object(self):
        bpy.ops.object.mode_set(mode='OBJECT')
        self.rig.select_set(False)
        bpy.context.view_layer.objects.active = None
        self.assertIsNone(bpy.context.object)
        self.assertTrue(bpy.types.VIEW3D_PT_island_finger_picker.poll(bpy.context))
        self.assertFalse(bpy.types.VIEW3D_PT_island_finger_left.poll(bpy.context))
        self.assertFalse(bpy.types.VIEW3D_PT_island_finger_right.poll(bpy.context))

    def test_sidebar_is_discoverable_with_mesh_and_object_mode(self):
        bpy.ops.object.mode_set(mode='OBJECT')
        for use_mesh in (False, True):
            if use_mesh:
                bpy.ops.mesh.primitive_cube_add()
                self.assertEqual(bpy.context.object.type, 'MESH')
            self.assertTrue(bpy.types.VIEW3D_PT_island_finger_picker.poll(bpy.context))
            self.assertFalse(bpy.types.VIEW3D_PT_island_finger_left.poll(bpy.context))
            self.assertFalse(bpy.types.VIEW3D_PT_island_finger_right.poll(bpy.context))


class FingerPickerAutoDetectTest(unittest.TestCase):
    def make_rig(self, bone_specs):
        """Create a pose-mode rig from iterable of (name, parent_name, head_x, use_deform)."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        data = bpy.data.armatures.new('AutoRig')
        rig = bpy.data.objects.new('AutoRig', data)
        bpy.context.scene.collection.objects.link(rig)
        rig.select_set(True)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode='EDIT')
        created = {}
        for idx, spec in enumerate(bone_specs):
            if isinstance(spec, str):
                name, parent_name, head_x, use_deform = spec, None, float(idx), True
            else:
                name = spec[0]
                parent_name = spec[1] if len(spec) > 1 else None
                head_x = spec[2] if len(spec) > 2 else float(idx)
                use_deform = spec[3] if len(spec) > 3 else True
            eb = data.edit_bones.new(name)
            eb.head = (head_x, 0.0, 0.0)
            eb.tail = (head_x, 0.2, 0.0)
            eb.use_deform = use_deform
            created[name] = (eb, parent_name)
        for eb, parent_name in created.values():
            if parent_name:
                eb.parent = created[parent_name][0]
        bpy.ops.object.mode_set(mode='POSE')
        return rig

    def bindings(self, rig):
        return {item.name: item.bone_name for item in rig.island_finger_bindings if item.bone_name}

    def test_auto_detect_rigify_prefers_fk_detail_over_master_def_org_mch_and_palm(self):
        specs = [('hand.L', None, 1.0, False), ('hand.R', None, -1.0, False)]
        for side, hx in (('L', 1.0), ('R', -1.0)):
            specs.extend([
                (f'palm.01.{side}', f'hand.{side}', hx, False),
                (f'palm.02.{side}', f'hand.{side}', hx, False),
            ])
            for finger in FINGERS:
                stem = 'thumb' if finger == 'thumb' else f'f_{finger}'
                parent = f'hand.{side}'
                specs.append((f'{stem}.01_master.{side}', parent, hx, False))
                for seg in range(1, 4):
                    fk_name = f'{stem}.0{seg}.{side}'
                    specs.append((fk_name, parent, hx, False))
                    specs.append((f'DEF-{fk_name}', f'hand.{side}', hx, True))
                    specs.append((f'ORG-{fk_name}', f'hand.{side}', hx, False))
                    specs.append((f'MCH-{fk_name}', f'hand.{side}', hx, False))
                    specs.append((f'MCH-{stem}.0{seg}_drv.{side}', f'hand.{side}', hx, False))
                    parent = fk_name
                specs.append((f'{stem}.01.{side}.001', f'hand.{side}', hx, False))

        rig = self.make_rig(specs)
        # Match Rigify default: Fingers (master) visible, Fingers (Detail) and DEF/ORG/MCH hidden.
        col_master = rig.data.collections.new('Fingers')
        col_detail = rig.data.collections.new('Fingers (Detail)')
        col_internal = rig.data.collections.new('DEF')
        for b in rig.data.bones:
            if '_master.' in b.name:
                col_master.assign(b)
            elif b.name.startswith(('DEF-', 'ORG-', 'MCH-')):
                col_internal.assign(b)
            elif '.0' in b.name and not b.name.startswith('palm.'):
                col_detail.assign(b)
        col_detail.is_visible = False
        col_internal.is_visible = False
        bpy.context.view_layer.update()

        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        for side in ('L', 'R'):
            for finger in FINGERS:
                stem = 'thumb' if finger == 'thumb' else f'f_{finger}'
                for seg in range(1, 4):
                    self.assertEqual(got[f'{side}:{finger}:{seg}'], f'{stem}.0{seg}.{side}')

        # With include_hidden=False while Fingers (Detail) is hidden, master bones are still excluded.
        self.assertEqual(bpy.ops.pose.island_finger_clear_bindings(), {'FINISHED'})
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(include_hidden=False), {'CANCELLED'})
        self.assertEqual(self.bindings(rig), {})

    def test_auto_detect_autorig_pro_skips_base_and_ref(self):
        specs = []
        for side_upper, side_low in (('L', 'l'), ('R', 'r')):
            for finger in FINGERS:
                specs.append((f'c_{finger}1_base.{side_low}', None, 1.0, False))
                parent = None
                for seg in range(1, 4):
                    cname = f'c_{finger}{seg}.{side_low}'
                    specs.append((cname, parent, 1.0, False))
                    specs.append((f'{finger}{seg}_ref.{side_low}', None, 1.0, False))
                    specs.append((f'{finger}{seg}.{side_low}', None, 1.0, True))
                    parent = cname
        rig = self.make_rig(specs)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        for side_upper, side_low in (('L', 'l'), ('R', 'r')):
            for finger in FINGERS:
                for seg in range(1, 4):
                    self.assertEqual(got[f'{side_upper}:{finger}:{seg}'], f'c_{finger}{seg}.{side_low}')

    def test_auto_detect_ue_mannequin_skips_metacarpals(self):
        specs = ['hand_l', 'hand_r']
        for side_upper, side_low in (('L', 'l'), ('R', 'r')):
            for finger in FINGERS:
                if finger != 'thumb':
                    specs.append((f'{finger}_metacarpal_{side_low}', f'hand_{side_low}', 1.0, True))
                parent = f'hand_{side_low}'
                for seg in range(1, 4):
                    bname = f'{finger}_0{seg}_{side_low}'
                    specs.append((bname, parent, 1.0, True))
                    parent = bname
        rig = self.make_rig(specs)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        for side_upper, side_low in (('L', 'l'), ('R', 'r')):
            for finger in FINGERS:
                for seg in range(1, 4):
                    self.assertEqual(got[f'{side_upper}:{finger}:{seg}'], f'{finger}_0{seg}_{side_low}')

    def test_auto_detect_mixamo_drops_fourth_tip_and_handles_prefix_digits(self):
        specs = []
        for side, prefix in (('L', 'mixamorig:LeftHand'), ('R', 'mixamorig1:RightHand')):
            for finger in FINGERS:
                cap = finger.capitalize()
                parent = None
                for seg in range(1, 5):
                    bname = f'{prefix}{cap}{seg}'
                    specs.append((bname, parent, 1.0, True))
                    parent = bname
        rig = self.make_rig(specs)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        for side, prefix in (('L', 'mixamorig:LeftHand'), ('R', 'mixamorig1:RightHand')):
            for finger in FINGERS:
                cap = finger.capitalize()
                for seg in range(1, 4):
                    self.assertEqual(got[f'{side}:{finger}:{seg}'], f'{prefix}{cap}{seg}')

    def test_auto_detect_unity_vrm_anatomical_and_little(self):
        specs = []
        unity_names = ('Thumb', 'Index', 'Middle', 'Ring', 'Little')
        for finger, u_name in zip(FINGERS, unity_names):
            parent = None
            for seg_word in ('Proximal', 'Intermediate', 'Distal'):
                bname = f'Left{u_name}{seg_word}'
                specs.append((bname, parent, 1.0, True))
                parent = bname
            parent = None
            for seg in range(1, 4):
                bname = f'J_Bip_R_{u_name}{seg}'
                specs.append((bname, parent, -1.0, True))
                parent = bname
        rig = self.make_rig(specs)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        for finger, u_name in zip(FINGERS, unity_names):
            self.assertEqual(got[f'L:{finger}:1'], f'Left{u_name}Proximal')
            self.assertEqual(got[f'L:{finger}:2'], f'Left{u_name}Intermediate')
            self.assertEqual(got[f'L:{finger}:3'], f'Left{u_name}Distal')
            for seg in range(1, 4):
                self.assertEqual(got[f'R:{finger}:{seg}'], f'J_Bip_R_{u_name}{seg}')

    def test_auto_detect_biped_valve_numbering(self):
        specs = []
        for idx, _finger in enumerate(FINGERS):
            # Left hand: ValveBiped dot/underscore format + Nub leaf.
            n1 = f'ValveBiped.Bip01_L_Finger{idx}'
            n2 = f'ValveBiped.Bip01_L_Finger{idx}1'
            n3 = f'ValveBiped.Bip01_L_Finger{idx}2'
            nub = f'ValveBiped.Bip01_L_Finger{idx}Nub'
            specs.extend([(n1, None, 1.0, True), (n2, n1, 1.0, True), (n3, n2, 1.0, True), (nub, n3, 1.0, True)])
            # Right hand: 3ds Max space-separated Biped format.
            r1 = f'Bip01 R Finger{idx}'
            r2 = f'Bip01 R Finger{idx}1'
            r3 = f'Bip01 R Finger{idx}2'
            specs.extend([(r1, None, -1.0, True), (r2, r1, -1.0, True), (r3, r2, -1.0, True)])
        rig = self.make_rig(specs)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        for idx, finger in enumerate(FINGERS):
            self.assertEqual(got[f'L:{finger}:1'], f'ValveBiped.Bip01_L_Finger{idx}')
            self.assertEqual(got[f'L:{finger}:2'], f'ValveBiped.Bip01_L_Finger{idx}1')
            self.assertEqual(got[f'L:{finger}:3'], f'ValveBiped.Bip01_L_Finger{idx}2')
            self.assertEqual(got[f'R:{finger}:1'], f'Bip01 R Finger{idx}')
            self.assertEqual(got[f'R:{finger}:2'], f'Bip01 R Finger{idx}1')
            self.assertEqual(got[f'R:{finger}:3'], f'Bip01 R Finger{idx}2')

    def test_auto_detect_cod_fps_and_mixed_segment_styles(self):
        specs = []
        # Left hand: COD/MW style with le + mid abbreviation.
        cod_map = {'thumb': 'thumb', 'index': 'index', 'middle': 'mid', 'ring': 'ring', 'pinky': 'pinky'}
        for finger, stem in cod_map.items():
            parent = None
            for seg in range(1, 4):
                bname = f'j_{stem}_le_{seg}'
                specs.append((bname, parent, 1.0, True))
                parent = bname
        # Right hand: A/B/C, Base/Mid/Tip, 0/1/2, unnumbered root, and 1/2/3/Tip.
        specs.extend([
            ('R_Thumb_A', None, -1.0, True), ('R_Thumb_B', 'R_Thumb_A', -1.0, True), ('R_Thumb_C', 'R_Thumb_B', -1.0, True),
            ('R_Index_Base', None, -1.0, True), ('R_Index_Mid', 'R_Index_Base', -1.0, True), ('R_Index_Tip', 'R_Index_Mid', -1.0, True),
            ('R_Middle_0', None, -1.0, True), ('R_Middle_1', 'R_Middle_0', -1.0, True), ('R_Middle_2', 'R_Middle_1', -1.0, True),
            ('R_Ring', None, -1.0, True), ('R_Ring_2', 'R_Ring', -1.0, True), ('R_Ring_3', 'R_Ring_2', -1.0, True),
            ('R_Pinky_1', None, -1.0, True), ('R_Pinky_2', 'R_Pinky_1', -1.0, True), ('R_Pinky_3', 'R_Pinky_2', -1.0, True), ('R_Pinky_Tip', 'R_Pinky_3', -1.0, True),
        ])
        rig = self.make_rig(specs)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        for finger, stem in cod_map.items():
            for seg in range(1, 4):
                self.assertEqual(got[f'L:{finger}:{seg}'], f'j_{stem}_le_{seg}')
        self.assertEqual((got['R:thumb:1'], got['R:thumb:2'], got['R:thumb:3']), ('R_Thumb_A', 'R_Thumb_B', 'R_Thumb_C'))
        self.assertEqual((got['R:index:1'], got['R:index:2'], got['R:index:3']), ('R_Index_Base', 'R_Index_Mid', 'R_Index_Tip'))
        self.assertEqual((got['R:middle:1'], got['R:middle:2'], got['R:middle:3']), ('R_Middle_0', 'R_Middle_1', 'R_Middle_2'))
        self.assertEqual((got['R:ring:1'], got['R:ring:2'], got['R:ring:3']), ('R_Ring', 'R_Ring_2', 'R_Ring_3'))
        self.assertEqual((got['R:pinky:1'], got['R:pinky:2'], got['R:pinky:3']), ('R_Pinky_1', 'R_Pinky_2', 'R_Pinky_3'))

    def test_auto_detect_numbered_finger_variants(self):
        # Variant A: Explicit Thumb + Finger1..4.
        specs_a = []
        for seg in range(1, 4):
            specs_a.append(f'L_Thumb_{seg}')
        for fnum in range(1, 5):
            for seg in range(1, 4):
                specs_a.append(f'L_Finger{fnum}_{seg}')
        rig_a = self.make_rig(specs_a)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got_a = self.bindings(rig_a)
        self.assertEqual(len(got_a), 15)
        self.assertEqual(got_a['L:thumb:1'], 'L_Thumb_1')
        self.assertEqual(got_a['L:index:2'], 'L_Finger1_2')
        self.assertEqual(got_a['L:pinky:3'], 'L_Finger4_3')

        # Variant B: Finger1..5 (1-indexed across all 5 fingers).
        specs_b = [f'R_Finger_{fnum}_{seg}' for fnum in range(1, 6) for seg in range(1, 4)]
        rig_b = self.make_rig(specs_b)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got_b = self.bindings(rig_b)
        self.assertEqual(len(got_b), 15)
        self.assertEqual(got_b['R:thumb:1'], 'R_Finger_1_1')
        self.assertEqual(got_b['R:pinky:3'], 'R_Finger_5_3')

    def test_auto_detect_mmd_japanese_and_chinese(self):
        specs = [
            ('左親指０', None, 1.0, True), ('左親指１', '左親指０', 1.0, True), ('左親指２', '左親指１', 1.0, True), ('左親指先', '左親指２', 1.0, True),
            ('左人指１', None, 1.0, True), ('左人指２', '左人指１', 1.0, True), ('左人指３', '左人指２', 1.0, True),
            ('左中指１', None, 1.0, True), ('左中指２', '左中指１', 1.0, True), ('左中指３', '左中指２', 1.0, True),
            ('左薬指１', None, 1.0, True), ('左薬指２', '左薬指１', 1.0, True), ('左薬指３', '左薬指２', 1.0, True),
            ('左小指１', None, 1.0, True), ('左小指２', '左小指１', 1.0, True), ('左小指３', '左小指２', 1.0, True),
            ('右大拇指1', None, -1.0, True), ('右大拇指2', '右大拇指1', -1.0, True), ('右大拇指3', '右大拇指2', -1.0, True),
            ('右手食指根节', None, -1.0, True), ('右手食指中节', '右手食指根节', -1.0, True), ('右手食指末节', '右手食指中节', -1.0, True),
            ('右中指_01', None, -1.0, True), ('右中指_02', '右中指_01', -1.0, True), ('右中指_03', '右中指_02', -1.0, True),
            ('右无名指1', None, -1.0, True), ('右无名指2', '右无名指1', -1.0, True), ('右无名指3', '右无名指2', -1.0, True),
            ('右小拇指1', None, -1.0, True), ('右小拇指2', '右小拇指1', -1.0, True), ('右小拇指3', '右小拇指2', -1.0, True),
        ]
        rig = self.make_rig(specs)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        self.assertEqual((got['L:thumb:1'], got['L:thumb:2'], got['L:thumb:3']), ('左親指０', '左親指１', '左親指２'))
        self.assertEqual((got['L:index:1'], got['L:ring:2'], got['L:pinky:3']), ('左人指１', '左薬指２', '左小指３'))
        self.assertEqual((got['R:index:1'], got['R:index:2'], got['R:index:3']), ('右手食指根节', '右手食指中节', '右手食指末节'))
        self.assertEqual((got['R:thumb:1'], got['R:ring:2'], got['R:pinky:3']), ('右大拇指1', '右无名指2', '右小拇指3'))

    def test_auto_detect_parent_side_inheritance_hierarchy_order_and_symmetric_x(self):
        # Parent Hand.L provides side; reversed numbers 3 -> 2 -> 1 are ordered by real hierarchy!
        specs = [
            ('Hand.L', None, 1.0, True),
            ('Thumb_3', 'Hand.L', 1.0, True),
            ('Thumb_2', 'Thumb_3', 1.0, True),
            ('Thumb_1', 'Thumb_2', 1.0, True),
            # Symmetric X fallback when no bone or parent has side marker.
            ('Index_1', None, 0.5, True),
            ('Index_2', 'Index_1', 0.6, True),
            ('Index_3', 'Index_2', 0.7, True),
            ('Index_1.001', None, -0.5, True),
            ('Index_2.001', 'Index_1.001', -0.6, True),
            ('Index_3.001', 'Index_2.001', -0.7, True),
        ]
        rig = self.make_rig(specs)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual((got['L:thumb:1'], got['L:thumb:2'], got['L:thumb:3']), ('Thumb_3', 'Thumb_2', 'Thumb_1'))
        self.assertEqual((got['L:index:1'], got['L:index:2'], got['L:index:3']), ('Index_1', 'Index_2', 'Index_3'))
        self.assertEqual((got['R:index:1'], got['R:index:2'], got['R:index:3']), ('Index_1.001', 'Index_2.001', 'Index_3.001'))

    def test_auto_detect_rejects_non_hand_false_positives(self):
        decoy_bones = [
            'Control', 'hand_l', 'hand_r', 'wrist_l', 'forearm_l',
            'pinky_toe_l', 'index_toe_01.L', 'middle_toe_2.R', 'thumb_toe_1.L',
            'brow_mid_l', 'lip_mid_r', 'arm_mid_l', 'spine_mid', 'hand_mid_l',
            'ear_ring_l', 'belt_ring_r', 'little_cloth_l', 'small_bag_r',
            'index_metacarpal_l', 'palm.01.L', 'ORG-f_index.01.L', 'MCH-thumb.01.L',
        ]
        rig = self.make_rig(decoy_bones)
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'CANCELLED'})
        self.assertEqual(self.bindings(rig), {})

        # Stray unnumbered 'L_Mid' must not falsely match numbered siblings like L_Index_01..03.
        rig_mixed = self.make_rig(['L_Index_01', 'L_Index_02', 'L_Index_03', 'L_Mid'])
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got_mixed = self.bindings(rig_mixed)
        self.assertEqual(len(got_mixed), 3)
        self.assertNotIn('L:middle:1', got_mixed)

    def test_auto_detect_prefers_visible_selectable_controls_over_hidden(self):
        specs = [
            ('FK_index_01.L', None, 1.0, False),
            ('FK_index_02.L', 'FK_index_01.L', 1.0, False),
            ('FK_index_03.L', 'FK_index_02.L', 1.0, False),
            ('index_01.L', None, 1.0, True),
            ('index_02.L', 'index_01.L', 1.0, True),
            ('index_03.L', 'index_02.L', 1.0, True),
        ]
        rig = self.make_rig(specs)
        # Hide FK controls -> visible plain bones win.
        for seg in range(1, 4):
            rig.data.bones[f'FK_index_0{seg}.L'].hide = True
        bpy.context.view_layer.update()
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual((got['L:index:1'], got['L:index:2'], got['L:index:3']), ('index_01.L', 'index_02.L', 'index_03.L'))

        # Unhide FK controls and overwrite -> FK controls win.
        for seg in range(1, 4):
            rig.data.bones[f'FK_index_0{seg}.L'].hide = False
        bpy.context.view_layer.update()
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(overwrite=True), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual((got['L:index:1'], got['L:index:2'], got['L:index:3']), ('FK_index_01.L', 'FK_index_02.L', 'FK_index_03.L'))

    def test_auto_bind_non_destructive_stale_repair_side_clear_and_reload(self):
        specs = ['Control'] + [
            bone_name(side, finger, seg)
            for side in ('L', 'R') for finger in FINGERS for seg in range(1, 4)
        ]
        rig = self.make_rig(specs)
        rig.data.bones['Control'].select = True
        rig.data.bones.active = rig.data.bones['Control']

        # Pre-bind one valid manual slot and one stale slot.
        self.assertEqual(bpy.ops.pose.island_finger_bind(
            side='L', finger='index', segment=1, bone_name='Control'), {'FINISHED'})
        stale = rig.island_finger_bindings.add()
        stale.name = 'L:index:2'
        stale.bone_name = 'DeletedBone'

        # Auto-bind left side only without overwrite: keeps manual Control, repairs stale L:index:2, leaves R empty.
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(side='L', overwrite=False), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 15)
        self.assertEqual(got['L:index:1'], 'Control')
        self.assertEqual(got['L:index:2'], 'L_index_2')
        self.assertNotIn('R:index:1', got)
        # Selection and animation data remain untouched.
        self.assertEqual({b.name for b in rig.data.bones if b.select}, {'Control'})
        self.assertIsNone(rig.animation_data)

        # Overwrite replaces manual Control too and fills both hands.
        self.assertEqual(bpy.ops.pose.island_finger_auto_bind(side='BOTH', overwrite=True), {'FINISHED'})
        got = self.bindings(rig)
        self.assertEqual(len(got), 30)
        self.assertEqual(got['L:index:1'], 'L_index_1')
        self.assertEqual(got['R:pinky:3'], 'R_pinky_3')

        # Auto-bound slots work immediately with selection and survive save/reload.
        self.assertEqual(bpy.ops.pose.island_finger_select(side='L', finger='ALL', segment=0), {'FINISHED'})
        self.assertEqual(len({b.name for b in rig.data.bones if b.select}), 15)

        with tempfile.TemporaryDirectory(prefix='island-finger-auto-') as directory:
            path = os.path.join(directory, 'auto_picker.blend')
            bpy.ops.wm.save_as_mainfile(filepath=path)
            bpy.ops.wm.open_mainfile(filepath=path)
            rig = bpy.data.objects['AutoRig']
            self.assertEqual(len(self.bindings(rig)), 30)
            # Clear right hand only, then clear all.
            self.assertEqual(bpy.ops.pose.island_finger_clear_bindings(side='R'), {'FINISHED'})
            self.assertEqual(len(self.bindings(rig)), 15)
            self.assertEqual(bpy.ops.pose.island_finger_clear_bindings(side='BOTH'), {'FINISHED'})
            self.assertEqual(self.bindings(rig), {})
            self.assertEqual(bpy.ops.pose.island_finger_clear_bindings(side='BOTH'), {'CANCELLED'})


if __name__ == '__main__':
    unittest.main(argv=[__file__])
