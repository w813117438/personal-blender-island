# SPDX-License-Identifier: GPL-2.0-or-later
"""Sparse rotation conversion for the legacy Actions used by Blender 4.2."""
import math
import bpy
from bpy.props import EnumProperty
from mathutils import Euler, Quaternion, Vector


MODES = ('QUATERNION', 'XYZ', 'XZY', 'YXZ', 'YZX', 'ZXY', 'ZYX', 'AXIS_ANGLE')


def rotation_path(mode):
    return {'QUATERNION': 'rotation_quaternion', 'AXIS_ANGLE': 'rotation_axis_angle'}.get(
        mode, 'rotation_euler')


def as_quaternion(values, mode):
    if mode == 'QUATERNION':
        q = Quaternion(values)
        return q.normalized() if q.magnitude > 1e-10 else Quaternion()
    if mode == 'AXIS_ANGLE':
        axis = Vector(values[1:])
        return Quaternion(axis, values[0]) if axis.length > 1e-10 else Quaternion()
    return Euler(values, mode).to_quaternion()


def converted_values(q, mode, previous):
    if mode == 'QUATERNION':
        if previous and q.dot(Quaternion(previous)) < 0:
            q = -q
        return tuple(q)
    if mode != 'AXIS_ANGLE':
        return tuple(q.to_euler(mode, Euler(previous, mode)) if previous else q.to_euler(mode))
    axis, angle = q.to_axis_angle()
    if previous:
        if abs(math.sin(angle / 2)) < 1e-6:
            axis = Vector(previous[1:])
        choices = []
        for sign in (1, -1):
            a = sign * angle
            a += round((previous[0] - a) / math.tau) * math.tau
            ax = axis * sign
            choices.append((a, *ax))
        return min(choices, key=lambda v: sum((a-b)**2 for a, b in zip(v, previous)))
    return (angle, *axis)


def angle_error(a, b):
    delta = a.rotation_difference(b).normalized()
    return 2 * math.atan2(Vector(delta[1:]).length, abs(delta.w))


def prepare(target, destination):
    source = target.rotation_mode
    if source == destination:
        return None
    owner = target.id_data
    if not owner.is_editable:
        raise ValueError('Cannot convert a linked, non-editable object')
    ad = owner.animation_data
    action = ad.action if ad else None
    paths = {target.path_from_id(rotation_path(m)) for m in MODES}
    mode_path = target.path_from_id('rotation_mode')
    if ad and any(fc.data_path in paths | {mode_path} for fc in ad.drivers):
        raise ValueError('Rotation drivers must be removed before conversion')
    if action and any(fc.data_path == mode_path for fc in action.fcurves):
        raise ValueError('Animated rotation mode cannot be converted')
    all_curves = [fc for fc in action.fcurves if fc.data_path in paths] if action else []
    for fc in all_curves:
        if fc.modifiers or fc.sampled_points or fc.extrapolation == 'LINEAR':
            raise ValueError('Rotation modifiers, samples or linear extrapolation cannot be converted')
    source_path = target.path_from_id(rotation_path(source))
    curves = {fc.array_index: fc for fc in all_curves if fc.data_path == source_path}
    base = tuple(getattr(target, rotation_path(source)))
    current_q = as_quaternion(base, source)
    original = sorted({float(k.co.x) for fc in curves.values() for k in fc.keyframe_points})
    if not original:
        return (target, current_q, None)
    times = sorted(set(original) | set(range(math.ceil(original[0]), math.floor(original[-1])+1)))
    samples, quaternions = [], []
    previous = None
    for frame in times:
        q = as_quaternion(tuple(curves[i].evaluate(frame) if i in curves else v
                                for i, v in enumerate(base)), source)
        previous = converted_values(q, destination, previous)
        samples.append(previous)
        quaternions.append(q)
    def constant_at(frame):
        for fc in curves.values():
            points = [k for k in fc.keyframe_points if k.co.x <= frame]
            if points and points[-1].interpolation != 'CONSTANT':
                return False
        return True
    lookup = {t: i for i, t in enumerate(times)}
    mandatory = [lookup[t] for t in original]
    keep = set(mandatory)
    pending = list(zip(mandatory, mandatory[1:]))
    tolerance = math.radians(0.045)
    while pending:
        left, right = pending.pop()
        if right <= left+1 or constant_at(times[left]):
            continue
        maximum, split = tolerance, None
        for i in range(left+1, right):
            factor = (times[i]-times[left])/(times[right]-times[left])
            values = tuple(a+(b-a)*factor for a, b in zip(samples[left], samples[right]))
            error = angle_error(as_quaternion(values, destination), quaternions[i])
            if error > maximum:
                maximum, split = error, i
        if split is not None:
            keep.add(split)
            pending.extend(((left, split), (split, right)))
    group = next((fc.group.name for fc in curves.values() if fc.group), '')
    result = [(times[i], samples[i], constant_at(times[i]), times[i] in original)
              for i in sorted(keep)]
    return (target, current_q, (paths, group, result))


class ANIM_OT_rotation_mode_convert(bpy.types.Operator):
    """Preserve rotation animation, adding only necessary integer-frame keys"""
    bl_idname = 'anim.rotation_mode_convert'
    bl_label = 'Convert Rotation Mode'
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(name='Rotation Mode', items=[
        (m, 'Quaternion (WXYZ)' if m == 'QUATERNION' else
         'Axis Angle' if m == 'AXIS_ANGLE' else m + ' Euler', '') for m in MODES])

    @classmethod
    def poll(cls, context):
        return context.object is not None

    def execute(self, context):
        explicit = getattr(context, 'rotation_mode_target', None)
        targets = [explicit] if explicit else (
            list(context.selected_pose_bones or []) if context.mode == 'POSE' else
            list(context.selected_editable_objects))
        try:
            plans = [plan for target in targets if (plan := prepare(target, self.mode))]
        except ValueError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        for target, q, animation in plans:
            ad = target.id_data.animation_data
            if animation and ad.action.users > 1:
                ad.action = ad.action.copy()
            target.rotation_mode = self.mode
            setattr(target, rotation_path(self.mode), converted_values(q, self.mode, None))
            if animation:
                paths, group, keys = animation
                for fc in list(ad.action.fcurves):
                    if fc.data_path in paths:
                        ad.action.fcurves.remove(fc)
                for axis in range(len(keys[0][1])):
                    fc = ad.action.fcurves.new(target.path_from_id(rotation_path(self.mode)),
                                              index=axis, action_group=group)
                    fc.keyframe_points.add(len(keys))
                    for key, (time, values, constant, original) in zip(fc.keyframe_points, keys):
                        key.co = (time, values[axis])
                        key.interpolation = 'CONSTANT' if constant else 'LINEAR'
                        key.type = 'KEYFRAME' if original else 'BREAKDOWN'
                    fc.update()
            target.id_data.update_tag()
        context.scene.frame_set(context.scene.frame_current, subframe=context.scene.frame_subframe)
        for area in context.screen.areas if context.screen else []:
            area.tag_redraw()
        return {'FINISHED'}


classes = (ANIM_OT_rotation_mode_convert,)
