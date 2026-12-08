# SPDX-License-Identifier: GPL-2.0-or-later
"""Built-in Maya-style Animation Layers backed by standard 1:1 Blender NLA tracks."""

from __future__ import annotations

import math
import re

import bpy
from bpy.props import EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import Operator, PropertyGroup
from mathutils import Quaternion


LAYER_FLAG_PROP = "island_anim_layers_enabled"
BASE_LAYER_NAME = "BaseAnimation"
_BONE_PATH_RE = re.compile(r'^pose\.bones\["((?:\\.|[^"\\])+)"\]\.')
_KEY_EPS = 1e-3

LAYER_MODES = (
    ('COMBINE', '叠加 (Additive)', '与下层动画叠加混合（位移相加、缩放相乘、旋转复合）'),
    ('REPLACE', '覆盖 (Override)', '按层权重覆盖下层动画'),
)


class AnimLayerError(ValueError):
    pass


def _tag_redraw(context):
    wm = getattr(context, "window_manager", None)
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def _refresh_scene(context, ob):
    if ob is not None:
        ob.update_tag()
        adt = ob.animation_data
        if adt is not None and adt.action is not None:
            adt.action.update_tag()
    scene = getattr(context, "scene", None)
    if scene is not None:
        scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
    view_layer = getattr(context, "view_layer", None)
    if view_layer is not None:
        view_layer.update()
    _tag_redraw(context)


def get_primary_strip(track):
    if track is None or len(track.strips) != 1:
        return None
    strip = track.strips[0]
    if strip.type != 'CLIP' or strip.action is None:
        return None
    return strip


def is_managed_layer_object(ob) -> bool:
    return bool(ob is not None and ob.get(LAYER_FLAG_PROP))


def is_identity_nla_tweak(adt) -> bool:
    if adt is None or not adt.use_tweak_mode:
        return False
    return (
        abs(adt.nla_tweak_strip_time_to_scene(0.0, invert=False) - 0.0) < 1e-4
        and abs(adt.nla_tweak_strip_time_to_scene(100.0, invert=False) - 100.0) < 1e-4
    )


def get_layer_tracks(ob):
    adt = getattr(ob, "animation_data", None) if ob is not None else None
    if adt is None:
        return []
    return list(adt.nla_tracks)


def get_active_layer_index(ob) -> int:
    adt = getattr(ob, "animation_data", None) if ob is not None else None
    if adt is None or len(adt.nla_tracks) == 0:
        return -1
    tracks = list(adt.nla_tracks)
    active_track = adt.nla_tracks.active
    if adt.use_tweak_mode and adt.action is not None:
        if active_track is not None:
            strip = get_primary_strip(active_track)
            if strip is not None and strip.action == adt.action:
                return tracks.index(active_track)
        for idx, track in enumerate(tracks):
            strip = get_primary_strip(track)
            if strip is not None and strip.action == adt.action:
                return idx
    if active_track is not None and active_track in tracks:
        return tracks.index(active_track)
    return len(tracks) - 1


def get_active_layer_track_and_strip(ob):
    tracks = get_layer_tracks(ob)
    idx = get_active_layer_index(ob)
    if idx < 0 or idx >= len(tracks):
        return -1, None, None
    track = tracks[idx]
    return idx, track, get_primary_strip(track)


def sync_strip_identity_bounds(strip, scene=None):
    """Force 1:1 scene-frame alignment covering both Action keys and Influence keys."""
    if strip is None or strip.type != 'CLIP' or strip.action is None:
        return
    strip.scale = 1.0
    strip.repeat = 1.0
    act = strip.action
    has_act_keys = any(len(fc.keyframe_points) > 0 for fc in act.fcurves)
    if has_act_keys:
        act_start, act_end = act.frame_range
        bound_start = float(act_start)
        bound_end = float(act_end)
    else:
        bound_start = float(strip.action_frame_start)
        bound_end = float(strip.action_frame_end)

    inf_fc = get_influence_fcurve(strip, create=False)
    has_inf_keys = inf_fc is not None and len(inf_fc.keyframe_points) > 0
    if has_inf_keys:
        inf_xs = [float(kp.co.x) for kp in inf_fc.keyframe_points]
        inf_start = min(inf_xs)
        inf_end = max(inf_xs)
        if has_act_keys:
            bound_start = min(bound_start, inf_start)
            bound_end = max(bound_end, inf_end)
        else:
            bound_start = inf_start
            bound_end = inf_end
        if scene is not None:
            bound_start = min(bound_start, float(scene.frame_start))
            bound_end = max(bound_end, float(scene.frame_end))

    if bound_end <= bound_start:
        bound_end = bound_start + 1.0

    # Keep sync_length off while animated influence extends strip bounds so tweak-mode
    # evaluation never shrinks the strip back and clamps influence evaluation time.
    strip.use_sync_length = not has_inf_keys

    if bound_start >= strip.action_frame_end:
        strip.action_frame_end = bound_end
        strip.action_frame_start = bound_start
    else:
        strip.action_frame_start = bound_start
        strip.action_frame_end = bound_end

    if bound_start >= strip.frame_end:
        strip.frame_end = bound_end
        strip.frame_start = bound_start
    else:
        strip.frame_start = bound_start
        strip.frame_end = bound_end


def _ensure_influence_fcurve_empty(strip, value: float):
    """Enable user influence with a 0-key F-Curve so static strip.influence evaluates cleanly."""
    had_fc = get_influence_fcurve(strip, create=False) is not None
    strip.influence = value
    if not strip.use_animated_influence:
        strip.use_animated_influence = True
    fc = get_influence_fcurve(strip, create=False)
    if fc is not None and not had_fc:
        while len(fc.keyframe_points) > 0:
            fc.keyframe_points.remove(fc.keyframe_points[-1])
        fc.update()
    strip.influence = value
    return fc


def _configure_layer_strip(strip, blend_type: str, extrapolation: str = 'HOLD'):
    sync_strip_identity_bounds(strip)
    strip.blend_type = blend_type
    strip.extrapolation = extrapolation
    strip.use_auto_blend = False
    strip.blend_in = 0.0
    strip.blend_out = 0.0
    _ensure_influence_fcurve_empty(strip, 1.0)


def _unique_layer_name(adt, prefix: str = "AnimLayer") -> str:
    existing = {track.name for track in adt.nla_tracks}
    index = 1
    while f"{prefix}{index}" in existing:
        index += 1
    return f"{prefix}{index}"


def _create_layer_track(adt, name: str, action, blend_type: str, extrapolation: str = 'HOLD'):
    track = adt.nla_tracks.new()
    track.name = name
    has_keys = any(len(fc.keyframe_points) > 0 for fc in action.fcurves)
    start_hint = int(math.floor(action.frame_range[0])) if has_keys else 0
    strip = track.strips.new(name, start_hint, action)
    _configure_layer_strip(strip, blend_type=blend_type, extrapolation=extrapolation)
    return track, strip


def _validate_object_editable(ob):
    if ob is None:
        raise AnimLayerError("请先选择一个活动物体或骨架")
    if not ob.is_editable:
        raise AnimLayerError("当前物体为只读关联数据，无法管理动画层")


def exit_layer_tweak(ob):
    adt = getattr(ob, "animation_data", None) if ob is not None else None
    if adt is None or not adt.use_tweak_mode:
        return
    prev_idx = get_active_layer_index(ob)
    adt.use_tweak_mode = False
    if 0 <= prev_idx < len(adt.nla_tracks):
        sync_strip_identity_bounds(get_primary_strip(adt.nla_tracks[prev_idx]))


def activate_layer(ob, track_index: int, *, allow_locked: bool = False):
    _validate_object_editable(ob)
    adt = ob.animation_data
    if adt is None or not (0 <= track_index < len(adt.nla_tracks)):
        raise AnimLayerError("目标动画层不存在")

    target_track = adt.nla_tracks[track_index]
    if target_track.lock and not allow_locked:
        raise AnimLayerError(f"动画层“{target_track.name}”已锁定，请先解锁后再编辑")

    target_strip = get_primary_strip(target_track)
    if target_strip is None:
        raise AnimLayerError(f"轨道“{target_track.name}”不是单条动作动画层，无法直接切换编辑")
    if not target_strip.action.is_editable:
        raise AnimLayerError(f"动画层“{target_track.name}”引用的动作不可编辑")

    exit_layer_tweak(ob)

    # Push any loose top action down first so it cannot shadow or be lost during editing.
    if adt.action is not None:
        loose_action = adt.action
        adt.action = None
        loose_name = loose_action.name or _unique_layer_name(adt, "ActionLayer")
        _create_layer_track(adt, loose_name, loose_action, blend_type='REPLACE')

    for track in adt.nla_tracks:
        track.select = (track == target_track)
        for strip in track.strips:
            strip.select = (strip == target_strip)

    adt.nla_tracks.active = target_track
    sync_strip_identity_bounds(target_strip)
    adt.use_nla = True
    adt.use_tweak_upper_stack = True
    adt.use_tweak_mode = True
    ob[LAYER_FLAG_PROP] = True
    return target_track, target_strip


def ensure_base_layer(ob):
    _validate_object_editable(ob)
    adt = ob.animation_data or ob.animation_data_create()
    adt.use_nla = True

    if len(adt.nla_tracks) == 0:
        base_action = adt.action
        if base_action is None:
            base_action = bpy.data.actions.new(f"{ob.name}_{BASE_LAYER_NAME}")
        else:
            adt.action = None
        _create_layer_track(adt, BASE_LAYER_NAME, base_action, blend_type='REPLACE', extrapolation='HOLD')
    elif not adt.use_tweak_mode and adt.action is not None:
        loose_action = adt.action
        adt.action = None
        loose_name = loose_action.name or _unique_layer_name(adt, "ActionLayer")
        _create_layer_track(adt, loose_name, loose_action, blend_type='REPLACE', extrapolation='HOLD')

    ob[LAYER_FLAG_PROP] = True
    return adt


def get_influence_fcurve(strip, create: bool = False):
    if strip is None:
        return None
    if create:
        for fc in strip.fcurves:
            if fc.data_path == "influence" and fc.array_index == 0:
                if not strip.use_animated_influence:
                    strip.use_animated_influence = True
                return fc
        return _ensure_influence_fcurve_empty(strip, float(strip.influence) if strip.use_animated_influence else 1.0)
    for fc in strip.fcurves:
        if fc.data_path == "influence" and fc.array_index == 0:
            return fc
    return None


def find_key_at_frame(fcurve, frame: float):
    if fcurve is None:
        return None
    for key in fcurve.keyframe_points:
        if abs(key.co.x - frame) <= _KEY_EPS:
            return key
    return None


def get_strip_weight_at_frame(strip, frame: float) -> float:
    if strip is None:
        return 1.0
    if not strip.use_animated_influence:
        return 1.0
    fc = get_influence_fcurve(strip, create=False)
    if fc is not None and len(fc.keyframe_points) > 0:
        return max(0.0, min(1.0, float(fc.evaluate(frame))))
    return max(0.0, min(1.0, float(strip.influence)))


def _upsert_fcurve_key(fc, frame: float, value: float):
    existing = find_key_at_frame(fc, frame)
    if existing is None:
        kp = fc.keyframe_points.insert(frame, value, options={'FAST'})
    else:
        existing.co.x = frame
        existing.co.y = value
        kp = existing
    fc.update()
    return kp


def set_strip_weight(context, ob, strip, value: float, *, force_key: bool = False):
    if strip is None:
        return
    clamped = max(0.0, min(1.0, float(value)))
    fc = get_influence_fcurve(strip, create=True)
    strip.influence = clamped

    scene = context.scene
    frame = float(scene.frame_current) + float(scene.frame_subframe)
    has_keys = fc is not None and len(fc.keyframe_points) > 0
    auto_key = bool(scene.tool_settings.use_keyframe_insert_auto)
    if fc is not None and (force_key or has_keys or auto_key):
        _upsert_fcurve_key(fc, frame, clamped)
        sync_strip_identity_bounds(strip, scene=scene)

    _refresh_scene(context, ob)


def _group_name_for_path(data_path: str) -> str:
    match = _BONE_PATH_RE.match(data_path)
    if match:
        return match.group(1).replace('\\"', '"').replace('\\\\', '\\')
    if data_path in {"location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale"}:
        return "Object Transforms"
    return ""


def _identity_values_for_property(prop_name: str, blend_type: str):
    if prop_name == "location":
        return (0.0, 0.0, 0.0)
    if prop_name == "rotation_euler":
        return (0.0, 0.0, 0.0)
    if prop_name == "rotation_quaternion":
        return (1.0, 0.0, 0.0, 0.0)
    if prop_name == "rotation_axis_angle":
        return (0.0, 0.0, 1.0, 0.0)
    if prop_name == "scale":
        return (0.0, 0.0, 0.0) if blend_type == 'ADD' else (1.0, 1.0, 1.0)
    return None


def _rotation_prop_name(owner) -> str:
    mode = getattr(owner, "rotation_mode", 'XYZ')
    if mode == 'QUATERNION':
        return "rotation_quaternion"
    if mode == 'AXIS_ANGLE':
        return "rotation_axis_angle"
    return "rotation_euler"


def _collect_action_channels(actions):
    """Return ordered list of (data_path, indices_tuple, group_name) across actions."""
    order = []
    indices_by_path = {}
    group_by_path = {}
    for act in actions:
        if act is None:
            continue
        for fc in act.fcurves:
            path = fc.data_path
            if not path:
                continue
            if path not in indices_by_path:
                order.append(path)
                indices_by_path[path] = set()
            indices_by_path[path].add(fc.array_index)
            if path not in group_by_path:
                grp = fc.group.name if fc.group is not None else _group_name_for_path(path)
                if grp:
                    group_by_path[path] = grp

    channels = []
    for path in order:
        prop = path.rsplit('.', 1)[-1]
        if prop in {"location", "rotation_euler", "scale"}:
            indices = (0, 1, 2)
        elif prop in {"rotation_quaternion", "rotation_axis_angle"}:
            indices = (0, 1, 2, 3)
        else:
            indices = tuple(sorted(indices_by_path[path]))
        channels.append((path, indices, group_by_path.get(path, _group_name_for_path(path))))
    return channels


def _collect_frame_bounds(strips, scene):
    min_f = None
    max_f = None
    for strip in strips:
        if strip is None or strip.action is None:
            continue
        for fc in strip.action.fcurves:
            for kp in fc.keyframe_points:
                x = float(kp.co.x)
                min_f = x if min_f is None else min(min_f, x)
                max_f = x if max_f is None else max(max_f, x)
        inf_fc = get_influence_fcurve(strip, create=False)
        if inf_fc is not None:
            for kp in inf_fc.keyframe_points:
                x = float(kp.co.x)
                min_f = x if min_f is None else min(min_f, x)
                max_f = x if max_f is None else max(max_f, x)
    if min_f is None or max_f is None:
        cur = int(scene.frame_current)
        return cur, cur
    return int(math.floor(min_f)), int(math.ceil(max_f))


def _reset_transform_channels_to_identity(ob, channels, blend_type: str):
    for path, _indices, _grp in channels:
        prop = path.rsplit('.', 1)[-1]
        identity = _identity_values_for_property(prop, blend_type)
        if identity is None:
            continue
        try:
            if '.' in path:
                owner_path, attr = path.rsplit('.', 1)
                owner = ob.path_resolve(owner_path)
            else:
                owner, attr = ob, path
            setattr(owner, attr, identity)
        except Exception:
            continue


def _read_channel_values(ob, data_path: str, indices):
    try:
        resolved = ob.path_resolve(data_path)
    except Exception:
        return None
    if hasattr(resolved, "__len__") and not isinstance(resolved, (str, bytes)):
        return [float(resolved[i]) for i in indices]
    return [float(resolved)]


def _sample_channels_on_frames(context, ob, channels, frame_start: int, frame_end: int):
    scene = context.scene
    frames = list(range(frame_start, frame_end + 1))
    samples = {(path, idx): [] for path, indices, _ in channels for idx in indices}
    prev_quats = {}

    for frame in frames:
        scene.frame_set(frame)
        for path, indices, _ in channels:
            vals = _read_channel_values(ob, path, indices)
            if vals is None:
                continue
            prop = path.rsplit('.', 1)[-1]
            if prop == "rotation_quaternion" and len(vals) == 4:
                q = Quaternion(vals)
                if q.magnitude > 1e-8:
                    q.normalize()
                prev_q = prev_quats.get(path)
                if prev_q is not None and q.dot(prev_q) < 0.0:
                    q = -q
                prev_quats[path] = q.copy()
                vals = [q.w, q.x, q.y, q.z]
            for idx, val in zip(indices, vals):
                samples[(path, idx)].append((float(frame), val))
    return samples


def _write_sampled_action(action_name: str, channels, samples):
    act = bpy.data.actions.new(action_name)
    for path, indices, group_name in channels:
        for idx in indices:
            pts = samples.get((path, idx))
            if not pts:
                continue
            fc = act.fcurves.new(path, index=idx, action_group=group_name)
            fc.keyframe_points.add(len(pts))
            for kp, (frame, val) in zip(fc.keyframe_points, pts):
                kp.co = (frame, val)
                kp.interpolation = 'LINEAR'
            fc.update()
    act.update_tag()
    return act


def _strip_has_constant_full_influence(strip) -> bool:
    if strip is None:
        return False
    if not strip.use_animated_influence:
        return True
    fc = get_influence_fcurve(strip, create=False)
    if fc is not None and len(fc.keyframe_points) > 0:
        return False
    return abs(float(strip.influence) - 1.0) <= 1e-5


def _validate_merge_down(adt, idx: int):
    if idx <= 0 or idx >= len(adt.nla_tracks):
        raise AnimLayerError("底层 BaseAnimation 无法继续向下合并")
    below_track = adt.nla_tracks[idx - 1]
    top_track = adt.nla_tracks[idx]
    if below_track.lock or top_track.lock:
        raise AnimLayerError("参与合并的动画层已锁定，请先解锁")
    below_strip = get_primary_strip(below_track)
    top_strip = get_primary_strip(top_track)
    if below_strip is None or top_strip is None:
        raise AnimLayerError("参与合并的轨道不是单条动作动画层，无法合并")

    below_mode = below_strip.blend_type
    top_mode = top_strip.blend_type
    if below_mode == 'COMBINE' and top_mode == 'REPLACE':
        raise AnimLayerError("无法将「覆盖层」直接合并进下方的「叠加层」，请先调整层顺序或使用「全部烘焙」")
    if idx - 1 > 0 and below_mode == 'REPLACE' and not _strip_has_constant_full_influence(below_strip):
        raise AnimLayerError("中间覆盖层的权重不为常量 1.0，无法独立向下合并，请使用「全部烘焙」")
    if below_mode not in {'REPLACE', 'COMBINE'} or top_mode not in {'REPLACE', 'COMBINE'}:
        raise AnimLayerError("仅支持合并「叠加 (COMBINE)」或「覆盖 (REPLACE)」动画层")
    return below_track, below_strip, top_track, top_strip


def _get_active_weight_proxy(self) -> float:
    context = bpy.context
    ob = getattr(context, "object", None)
    _idx, _track, strip = get_active_layer_track_and_strip(ob)
    if strip is None or context.scene is None:
        return 1.0
    frame = float(context.scene.frame_current) + float(context.scene.frame_subframe)
    return get_strip_weight_at_frame(strip, frame)


def _set_active_weight_proxy(self, value: float):
    context = bpy.context
    ob = getattr(context, "object", None)
    _idx, track, strip = get_active_layer_track_and_strip(ob)
    if track is None or strip is None or track.lock:
        return
    set_strip_weight(context, ob, strip, value, force_key=False)


class IslandAnimLayerSettings(PropertyGroup):
    active_weight: FloatProperty(
        name="权重",
        description="当前选中动画层的混合权重（0~1），已插帧时拖动自动更新当前帧权重",
        min=0.0,
        max=1.0,
        subtype='FACTOR',
        get=_get_active_weight_proxy,
        set=_set_active_weight_proxy,
    )


class ANIM_OT_island_layer_add(Operator):
    """新建 Maya 式动画层（首次创建自动将当前动作转为 BaseAnimation）"""
    bl_idname = "anim.island_layer_add"
    bl_label = "新建动画层"
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(name="混合模式", items=LAYER_MODES, default='COMBINE')
    name: StringProperty(name="层名称", default="")

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ob.is_editable

    def execute(self, context):
        ob = context.object
        try:
            adt = ensure_base_layer(ob)
            exit_layer_tweak(ob)
            layer_name = self.name.strip() or _unique_layer_name(adt, "AnimLayer")
            action = bpy.data.actions.new(f"{ob.name}_{layer_name}")
            track, _strip = _create_layer_track(adt, layer_name, action, blend_type=self.mode, extrapolation='HOLD')
            new_idx = list(adt.nla_tracks).index(track)
            activate_layer(ob, new_idx)
        except AnimLayerError as err:
            self.report({'WARNING'}, str(err))
            return {'CANCELLED'}

        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_select(Operator):
    """切换当前编辑的动画层（实时保留上层叠加预览）"""
    bl_idname = "anim.island_layer_select"
    bl_label = "切换动画层"
    bl_options = {'REGISTER', 'UNDO'}

    index: IntProperty(name="层索引", default=0, min=0)

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ob.is_editable and ob.animation_data is not None

    def execute(self, context):
        ob = context.object
        try:
            activate_layer(ob, self.index)
        except AnimLayerError as err:
            self.report({'WARNING'}, str(err))
            return {'CANCELLED'}
        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_toggle_mode(Operator):
    """一键在叠加（Additive）与覆盖（Override）模式间切换"""
    bl_idname = "anim.island_layer_toggle_mode"
    bl_label = "切换叠加/覆盖模式"
    bl_options = {'REGISTER', 'UNDO'}

    index: IntProperty(name="层索引", default=0, min=0)

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ob.is_editable and ob.animation_data is not None

    def execute(self, context):
        ob = context.object
        adt = ob.animation_data
        if not (0 <= self.index < len(adt.nla_tracks)):
            return {'CANCELLED'}
        if self.index == 0 and adt.nla_tracks[0].name == BASE_LAYER_NAME:
            self.report({'INFO'}, "BaseAnimation 固定为底层基础动画")
            return {'CANCELLED'}
        track = adt.nla_tracks[self.index]
        if track.lock:
            self.report({'WARNING'}, f"动画层“{track.name}”已锁定")
            return {'CANCELLED'}
        strip = get_primary_strip(track)
        if strip is None:
            return {'CANCELLED'}
        strip.blend_type = 'REPLACE' if strip.blend_type == 'COMBINE' else 'COMBINE'
        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_move(Operator):
    """上下调整当前动画层的叠放顺序"""
    bl_idname = "anim.island_layer_move"
    bl_label = "移动动画层顺序"
    bl_options = {'REGISTER', 'UNDO'}

    direction: EnumProperty(
        name="方向",
        items=(('UP', '上移', '提高层优先级'), ('DOWN', '下移', '降低层优先级')),
        default='UP',
    )

    @classmethod
    def poll(cls, context):
        ob = context.object
        adt = getattr(ob, "animation_data", None) if ob is not None else None
        return ob is not None and ob.is_editable and adt is not None and len(adt.nla_tracks) >= 2

    def execute(self, context):
        ob = context.object
        adt = ob.animation_data
        idx = get_active_layer_index(ob)
        if idx < 0:
            return {'CANCELLED'}
        min_idx = 1 if adt.nla_tracks[0].name == BASE_LAYER_NAME else 0
        if idx < min_idx:
            self.report({'INFO'}, "BaseAnimation 保持在最底层")
            return {'CANCELLED'}

        target_idx = idx + 1 if self.direction == 'UP' else idx - 1
        if target_idx < min_idx or target_idx >= len(adt.nla_tracks):
            return {'CANCELLED'}

        was_tweaking = bool(adt.use_tweak_mode)
        exit_layer_tweak(ob)
        adt.nla_tracks.move(idx, target_idx)
        moved_track = adt.nla_tracks[target_idx]
        adt.nla_tracks.active = moved_track
        if was_tweaking and not moved_track.lock and get_primary_strip(moved_track) is not None:
            activate_layer(ob, target_idx)
        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_remove(Operator):
    """删除当前动画层"""
    bl_idname = "anim.island_layer_remove"
    bl_label = "删除动画层"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        adt = getattr(ob, "animation_data", None) if ob is not None else None
        return ob is not None and ob.is_editable and adt is not None and len(adt.nla_tracks) > 0

    def execute(self, context):
        ob = context.object
        adt = ob.animation_data
        idx = get_active_layer_index(ob)
        if idx < 0:
            return {'CANCELLED'}
        track = adt.nla_tracks[idx]
        if track.lock:
            self.report({'WARNING'}, f"动画层“{track.name}”已锁定，请先解锁后再删除")
            return {'CANCELLED'}

        was_tweaking = bool(adt.use_tweak_mode)
        exit_layer_tweak(ob)
        adt.nla_tracks.remove(track)

        if len(adt.nla_tracks) == 0:
            if LAYER_FLAG_PROP in ob:
                del ob[LAYER_FLAG_PROP]
        else:
            next_idx = min(idx, len(adt.nla_tracks) - 1)
            next_track = adt.nla_tracks[next_idx]
            adt.nla_tracks.active = next_track
            if was_tweaking and not next_track.lock and get_primary_strip(next_track) is not None:
                activate_layer(ob, next_idx)

        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_key_weight(Operator):
    """在当前帧插入或删除当前动画层的权重关键帧"""
    bl_idname = "anim.island_layer_key_weight"
    bl_label = "层权重插帧"
    bl_options = {'REGISTER', 'UNDO'}

    action: EnumProperty(
        name="动作",
        items=(
            ('TOGGLE', '切换', '当前帧已有关键帧则删除，否则插入'),
            ('INSERT', '插入', '在当前帧插入或更新权重关键帧'),
            ('DELETE', '删除', '删除当前帧的权重关键帧'),
        ),
        default='TOGGLE',
    )

    @classmethod
    def poll(cls, context):
        ob = context.object
        _idx, track, strip = get_active_layer_track_and_strip(ob)
        return ob is not None and ob.is_editable and track is not None and strip is not None and not track.lock

    def execute(self, context):
        ob = context.object
        _idx, _track, strip = get_active_layer_track_and_strip(ob)
        scene = context.scene
        frame = float(scene.frame_current) + float(scene.frame_subframe)
        fc = get_influence_fcurve(strip, create=True)
        if fc is None:
            return {'CANCELLED'}

        existing = find_key_at_frame(fc, frame)
        should_delete = (self.action == 'DELETE') or (self.action == 'TOGGLE' and existing is not None)
        if should_delete:
            if existing is None:
                return {'CANCELLED'}
            cur_val = get_strip_weight_at_frame(strip, frame)
            fc.keyframe_points.remove(existing)
            fc.update()
            if len(fc.keyframe_points) == 0:
                strip.influence = cur_val
        else:
            cur_val = get_strip_weight_at_frame(strip, frame)
            strip.influence = cur_val
            _upsert_fcurve_key(fc, frame, cur_val)

        sync_strip_identity_bounds(strip, scene=scene)
        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_clear_weight_keys(Operator):
    """清除当前动画层权重曲线上的全部关键帧，保留当前静态权重"""
    bl_idname = "anim.island_layer_clear_weight_keys"
    bl_label = "清除权重动画"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        _idx, track, strip = get_active_layer_track_and_strip(ob)
        if ob is None or not ob.is_editable or track is None or strip is None or track.lock:
            return False
        fc = get_influence_fcurve(strip, create=False)
        return fc is not None and len(fc.keyframe_points) > 0

    def execute(self, context):
        ob = context.object
        _idx, _track, strip = get_active_layer_track_and_strip(ob)
        frame = float(context.scene.frame_current) + float(context.scene.frame_subframe)
        cur_val = get_strip_weight_at_frame(strip, frame)
        fc = get_influence_fcurve(strip, create=False)
        if fc is not None:
            while len(fc.keyframe_points) > 0:
                fc.keyframe_points.remove(fc.keyframe_points[-1])
            fc.update()
        strip.use_animated_influence = True
        strip.influence = cur_val
        sync_strip_identity_bounds(strip, scene=context.scene)
        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_zero_key(Operator):
    """在当前叠加层的当前帧为所选骨骼或物体打归零锚点帧（防止叠加偏移影响其他帧）"""
    bl_idname = "anim.island_layer_zero_key"
    bl_label = "归零帧 (Zero Key)"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        _idx, track, strip = get_active_layer_track_and_strip(ob)
        return (
            ob is not None
            and ob.is_editable
            and track is not None
            and strip is not None
            and not track.lock
            and strip.blend_type in {'COMBINE', 'ADD'}
        )

    def execute(self, context):
        ob = context.object
        idx, track, strip = get_active_layer_track_and_strip(ob)
        if track is None or strip is None:
            return {'CANCELLED'}
        if strip.blend_type not in {'COMBINE', 'ADD'}:
            self.report({'WARNING'}, "归零帧仅适用于叠加层（Additive）")
            return {'CANCELLED'}

        try:
            if not ob.animation_data.use_tweak_mode:
                activate_layer(ob, idx)
        except AnimLayerError as err:
            self.report({'WARNING'}, str(err))
            return {'CANCELLED'}

        act = strip.action
        frame = float(context.scene.frame_current) + float(context.scene.frame_subframe)

        targets = []
        if ob.type == 'ARMATURE' and context.mode == 'POSE':
            selected = [pb for pb in (context.selected_pose_bones or ()) if pb.id_data == ob]
            if not selected and context.active_pose_bone and context.active_pose_bone.id_data == ob:
                selected = [context.active_pose_bone]
            if not selected:
                self.report({'WARNING'}, "请先在姿态模式下选中至少一根骨骼")
                return {'CANCELLED'}
            for pb in selected:
                targets.append((pb, pb.name))
        else:
            targets.append((ob, "Object Transforms"))

        inserted = 0
        for owner, group_name in targets:
            rot_prop = _rotation_prop_name(owner)
            for prop_name in ("location", rot_prop, "scale"):
                vals = _identity_values_for_property(prop_name, strip.blend_type)
                if vals is None:
                    continue
                data_path = owner.path_from_id(prop_name) if owner != ob else prop_name
                for axis, val in enumerate(vals):
                    fc = act.fcurves.find(data_path, index=axis)
                    if fc is None:
                        fc = act.fcurves.new(data_path, index=axis, action_group=group_name)
                    if fc.lock or (fc.group and fc.group.lock):
                        continue
                    _upsert_fcurve_key(fc, frame, val)
                    inserted += 1

        if inserted == 0:
            self.report({'WARNING'}, "所选通道均已锁定，未写入归零帧")
            return {'CANCELLED'}

        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_merge_down(Operator):
    """将当前动画层向下合并到紧邻的下一层（保留骨骼分组与精确混合结果）"""
    bl_idname = "anim.island_layer_merge_down"
    bl_label = "向下合并"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        adt = getattr(ob, "animation_data", None) if ob is not None else None
        if ob is None or not ob.is_editable or adt is None:
            return False
        idx = get_active_layer_index(ob)
        return idx >= 1 and idx < len(adt.nla_tracks)

    def execute(self, context):
        ob = context.object
        adt = ob.animation_data
        idx = get_active_layer_index(ob)
        try:
            below_track, below_strip, top_track, top_strip = _validate_merge_down(adt, idx)
        except AnimLayerError as err:
            self.report({'WARNING'}, str(err))
            return {'CANCELLED'}

        was_tweaking = bool(adt.use_tweak_mode)
        exit_layer_tweak(ob)

        # If top track is muted, merging simply drops it without altering below_track.
        if top_track.mute:
            adt.nla_tracks.remove(top_track)
            adt.nla_tracks.active = below_track
            if was_tweaking:
                activate_layer(ob, idx - 1)
            _refresh_scene(context, ob)
            return {'FINISHED'}

        channels = _collect_action_channels((below_strip.action, top_strip.action))
        scene = context.scene
        orig_frame = scene.frame_current
        orig_subframe = scene.frame_subframe
        saved_states = [(t, bool(t.mute), bool(t.is_solo)) for t in adt.nla_tracks]

        try:
            if channels:
                f_start, f_end = _collect_frame_bounds((below_strip, top_strip), scene)
                for t, _m, _s in saved_states:
                    if t.is_solo:
                        t.is_solo = False
                for t, _m, _s in saved_states:
                    t.mute = t not in (below_track, top_track)

                if below_strip.blend_type == 'COMBINE':
                    _reset_transform_channels_to_identity(ob, channels, 'COMBINE')

                samples = _sample_channels_on_frames(context, ob, channels, f_start, f_end)
                merged_action = _write_sampled_action(f"{below_strip.action.name}_Merged", channels, samples)
                below_strip.action = merged_action
                below_strip.use_animated_influence = True
                inf_fc = get_influence_fcurve(below_strip, create=False)
                if inf_fc is not None:
                    while len(inf_fc.keyframe_points) > 0:
                        inf_fc.keyframe_points.remove(inf_fc.keyframe_points[-1])
                    inf_fc.update()
                below_strip.influence = 1.0
                sync_strip_identity_bounds(below_strip)
        finally:
            for t, orig_mute, orig_solo in saved_states:
                t.mute = orig_mute
                if orig_solo:
                    t.is_solo = True
            scene.frame_set(orig_frame, subframe=orig_subframe)

        adt.nla_tracks.remove(top_track)
        adt.nla_tracks.active = below_track
        if was_tweaking:
            activate_layer(ob, idx - 1)
        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_bake_all(Operator):
    """将全部有效动画层烘焙合并为单个干净 Action 并退出动画层模式（方便导出）"""
    bl_idname = "anim.island_layer_bake_all"
    bl_label = "全部烘焙为单动作"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        adt = getattr(ob, "animation_data", None) if ob is not None else None
        return ob is not None and ob.is_editable and adt is not None and len(adt.nla_tracks) > 0

    def execute(self, context):
        ob = context.object
        adt = ob.animation_data
        exit_layer_tweak(ob)

        tracks = list(adt.nla_tracks)
        solo_tracks = [t for t in tracks if t.is_solo]
        eval_tracks = solo_tracks if solo_tracks else [t for t in tracks if not t.mute]
        eval_strips = []
        for t in eval_tracks:
            strip = get_primary_strip(t)
            if strip is None:
                self.report({'WARNING'}, f"轨道“{t.name}”不是单条动作动画层，请先在 NLA 中整理后再烘焙")
                return {'CANCELLED'}
            eval_strips.append(strip)

        scene = context.scene
        orig_frame = scene.frame_current
        orig_subframe = scene.frame_subframe

        # Fast-path: single active base layer at constant full weight preserves original Bezier curves losslessly.
        if (
            len(eval_strips) == 1
            and eval_strips[0].blend_type == 'REPLACE'
            and _strip_has_constant_full_influence(eval_strips[0])
        ):
            baked_action = eval_strips[0].action.copy()
            baked_action.name = f"{ob.name}_Baked"
        else:
            channels = _collect_action_channels([s.action for s in eval_strips])
            if not channels:
                baked_action = bpy.data.actions.new(f"{ob.name}_Baked")
            else:
                f_start, f_end = _collect_frame_bounds(eval_strips, scene)
                try:
                    samples = _sample_channels_on_frames(context, ob, channels, f_start, f_end)
                finally:
                    scene.frame_set(orig_frame, subframe=orig_subframe)
                baked_action = _write_sampled_action(f"{ob.name}_Baked", channels, samples)

        for t in list(adt.nla_tracks):
            adt.nla_tracks.remove(t)
        adt.action = baked_action
        if LAYER_FLAG_PROP in ob:
            del ob[LAYER_FLAG_PROP]

        scene.frame_set(orig_frame, subframe=orig_subframe)
        _refresh_scene(context, ob)
        return {'FINISHED'}


class ANIM_OT_island_layer_exit_edit(Operator):
    """退出当前层的微调编辑态（保留全部动画层，方便切去原生 NLA 查看）"""
    bl_idname = "anim.island_layer_exit_edit"
    bl_label = "退出层编辑态"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        adt = getattr(ob, "animation_data", None) if ob is not None else None
        return ob is not None and ob.is_editable and adt is not None and adt.use_tweak_mode

    def execute(self, context):
        ob = context.object
        exit_layer_tweak(ob)
        _refresh_scene(context, ob)
        return {'FINISHED'}


classes = (
    IslandAnimLayerSettings,
    ANIM_OT_island_layer_add,
    ANIM_OT_island_layer_select,
    ANIM_OT_island_layer_toggle_mode,
    ANIM_OT_island_layer_move,
    ANIM_OT_island_layer_remove,
    ANIM_OT_island_layer_key_weight,
    ANIM_OT_island_layer_clear_weight_keys,
    ANIM_OT_island_layer_zero_key,
    ANIM_OT_island_layer_merge_down,
    ANIM_OT_island_layer_bake_all,
    ANIM_OT_island_layer_exit_edit,
)


def register():
    bpy.types.Scene.island_anim_layers = PointerProperty(type=IslandAnimLayerSettings)


def unregister():
    del bpy.types.Scene.island_anim_layers
