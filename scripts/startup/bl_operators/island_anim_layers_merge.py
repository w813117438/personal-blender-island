# SPDX-License-Identifier: GPL-2.0-or-later
"""Smart sparse Bezier merge & dense bake engine for Maya-style Animation Layers."""

from __future__ import annotations

import math

import bpy
from mathutils import Quaternion


_TIME_EPS = 1e-3
_TOL_SCALAR = 1e-3
_TOL_ANGLE_RAD = 0.0025  # ~0.14 deg


def _get_influence_fcurve(strip):
    if strip is None:
        return None
    for fc in strip.fcurves:
        if fc.data_path == "influence" and fc.array_index == 0:
            return fc
    return None


def _strip_static_influence(strip):
    """Return constant float influence if static (no animated weight curve), else None."""
    if strip is None:
        return None
    if not strip.use_animated_influence:
        return 1.0
    fc = _get_influence_fcurve(strip)
    if fc is not None and len(fc.keyframe_points) > 0:
        if len(fc.keyframe_points) == 1 and len(fc.modifiers) == 0:
            return max(0.0, min(1.0, float(fc.keyframe_points[0].co.y)))
        return None
    return max(0.0, min(1.0, float(strip.influence)))


def _strip_is_plain_hold(strip) -> bool:
    return (
        strip is not None
        and strip.type == 'CLIP'
        and strip.action is not None
        and strip.extrapolation == 'HOLD'
        and len(strip.modifiers) == 0
        and abs(strip.scale - 1.0) < 1e-5
        and abs(strip.repeat - 1.0) < 1e-5
    )


def _fcurve_constant_value(fc):
    """Return constant y value if F-Curve is constant across all frames, else None."""
    if fc is None or len(fc.keyframe_points) == 0 or len(fc.modifiers) > 0:
        return None
    val0 = float(fc.keyframe_points[0].co.y)
    if len(fc.keyframe_points) == 1:
        return val0
    for kp in fc.keyframe_points:
        if abs(float(kp.co.y) - val0) > 1e-6:
            return None
        if kp.interpolation == 'BEZIER':
            if abs(float(kp.handle_left.y) - val0) > 1e-6 or abs(float(kp.handle_right.y) - val0) > 1e-6:
                return None
    return val0


def _copy_fcurve_verbatim(src_fc, dst_fc, *, y_offset: float = 0.0, y_scale: float = 1.0):
    """Losslessly copy an F-Curve including Bezier handles, types, interpolation, and easing."""
    dst_fc.extrapolation = src_fc.extrapolation
    dst_fc.auto_smoothing = src_fc.auto_smoothing
    n = len(src_fc.keyframe_points)
    if n == 0:
        return dst_fc

    dst_fc.keyframe_points.add(n)
    for src_kp, dst_kp in zip(src_fc.keyframe_points, dst_fc.keyframe_points):
        dst_kp.interpolation = src_kp.interpolation
        dst_kp.easing = src_kp.easing
        dst_kp.back = src_kp.back
        dst_kp.amplitude = src_kp.amplitude
        dst_kp.period = src_kp.period
        dst_kp.type = src_kp.type
        dst_kp.handle_left_type = src_kp.handle_left_type
        dst_kp.handle_right_type = src_kp.handle_right_type
        dst_kp.co = (float(src_kp.co.x), float(src_kp.co.y) * y_scale + y_offset)
        dst_kp.handle_left = (float(src_kp.handle_left.x), float(src_kp.handle_left.y) * y_scale + y_offset)
        dst_kp.handle_right = (float(src_kp.handle_right.x), float(src_kp.handle_right.y) * y_scale + y_offset)
    dst_fc.update()
    return dst_fc


def _dedup_sorted_times(times) -> list[float]:
    if not times:
        return []
    ordered = sorted(float(t) for t in times)
    result = [ordered[0]]
    for t in ordered[1:]:
        if t - result[-1] > _TIME_EPS:
            result.append(t)
    return result


def _read_value(ob, data_path: str, indices: tuple[int, ...]):
    try:
        resolved = ob.path_resolve(data_path)
    except Exception:
        return None
    if hasattr(resolved, "__len__") and not isinstance(resolved, (str, bytes)):
        return [float(resolved[i]) for i in indices]
    return [float(resolved)]


def _set_frame_float(scene, frame: float):
    base = math.floor(frame)
    sub = frame - base
    if sub < 1e-6:
        sub = 0.0
    elif 1.0 - sub < 1e-6:
        base += 1
        sub = 0.0
    scene.frame_set(int(base), subframe=float(sub))


def new_layer_curve(action, path, index, group_name):
    """Give new transform channels the same axis colors as normal Blender keying."""
    fc = action.fcurves.new(path, index=index, action_group=group_name)
    if bpy.context.preferences.edit.use_insertkey_xyz_to_rgb:
        prop = path.rsplit('.', 1)[-1]
        if prop == 'rotation_quaternion':
            fc.color_mode = 'AUTO_YRGB'
        elif prop in {'location', 'rotation_euler', 'scale'}:
            fc.color_mode = 'AUTO_RGB'
    return fc


def _prepare_curves(action, strips):
    """Reserve rows in source order before splitting off channels that need sampling."""
    curves = {}
    units = {}
    groups = set()
    for strip in strips:
        if strip is None or strip.action is None:
            continue
        for src in strip.action.fcurves:
            path, index = src.data_path, src.array_index
            if not path or not src.keyframe_points or (path, index) in curves:
                continue
            # The lower layer owns the layout, even when an upper layer supplies the values.
            group = src.group
            name = group.name if group else ""
            fc = action.fcurves.new(path, index=index, action_group=name)
            fc.color_mode = src.color_mode
            fc.color = src.color
            fc.hide = src.hide
            fc.select = src.select
            fc.auto_smoothing = src.auto_smoothing
            curves[path, index] = fc
            if group and name not in groups:
                groups.add(name)
                dst = fc.group
                dst.show_expanded_graph = group.show_expanded_graph
                dst.show_expanded = group.show_expanded
                dst.select = group.select
                dst.color_set = group.color_set
                if group.is_custom_color_set:
                    for attr in ('normal', 'select', 'active'):
                        setattr(dst.colors, attr, getattr(group.colors, attr))
            prop = path.rsplit('.', 1)[-1]
            indices = (0, 1, 2, 3) if prop in {'rotation_quaternion', 'rotation_axis_angle'} else (index,)
            units.setdefault((path, indices), name)

    # Only synthesize absent rotation components after reserving every existing row.
    for (path, indices), name in units.items():
        for index in indices:
            if (path, index) not in curves:
                curves[path, index] = new_layer_curve(action, path, index, name)
    return curves, list(units)


def _strip_curves_for_unit(strip, path: str, indices: tuple[int, ...]):
    if strip is None or strip.action is None:
        return []
    found = []
    for idx in indices:
        fc = strip.action.fcurves.find(path, index=idx)
        if fc is not None and len(fc.keyframe_points) > 0:
            found.append(fc)
    return found


def _try_fast_path_unit(curves, strips, path: str, indices: tuple[int, ...]) -> bool:
    """Tier 1 (untouched lossless copy) & Tier 2 (symmetric constant offset/scale shift)."""
    contributing = []
    for strip in strips:
        fcs = _strip_curves_for_unit(strip, path, indices)
        if fcs:
            contributing.append((strip, fcs))

    if not contributing:
        return True

    # Tier 1B: Topmost contributing strip is full-weight HOLD REPLACE -> overrides everything below it.
    top_strip, top_fcs = contributing[-1]
    top_inf = _strip_static_influence(top_strip)
    if (
        len(top_fcs) == len(indices)
        and top_strip.blend_type == 'REPLACE'
        and _strip_is_plain_hold(top_strip)
        and top_inf is not None
        and abs(top_inf - 1.0) <= 1e-5
    ):
        for fc in top_fcs:
            _copy_fcurve_verbatim(fc, curves[path, fc.array_index])
        return True

    # Tier 1A: Single contributing strip at constant weight 1.0 (untouched by other layers).
    if len(contributing) == 1:
        only_strip, only_fcs = contributing[0]
        only_inf = _strip_static_influence(only_strip)
        if (
            len(only_fcs) == len(indices)
            and _strip_is_plain_hold(only_strip)
            and only_inf is not None
            and abs(only_inf - 1.0) <= 1e-5
            and only_strip.blend_type in {'REPLACE', 'COMBINE'}
        ):
            for fc in only_fcs:
                _copy_fcurve_verbatim(fc, curves[path, fc.array_index])
            return True
        return False

    # Tier 2: Symmetric constant fast-path on 2 scalar layers (0 extra keyframes!).
    if len(contributing) == 2 and len(indices) == 1:
        (s_base, fcs_base), (s_top, fcs_top) = contributing
        dst = curves[path, indices[0]]
        base_inf = _strip_static_influence(s_base)
        top_inf = _strip_static_influence(s_top)
        if (
            _strip_is_plain_hold(s_base)
            and _strip_is_plain_hold(s_top)
            and base_inf is not None
            and abs(base_inf - 1.0) <= 1e-5
            and top_inf is not None
            and s_top.blend_type in {'COMBINE', 'ADD'}
        ):
            prop = path.rsplit('.', 1)[-1]
            # 2A: Top is constant -> shift/scale Base verbatim
            const_top = _fcurve_constant_value(fcs_top[0])
            if const_top is not None and len(fcs_base[0].modifiers) == 0:
                if prop in {"location", "rotation_euler"} or s_top.blend_type == 'ADD':
                    _copy_fcurve_verbatim(fcs_base[0], dst, y_offset=const_top * top_inf)
                    return True
                if prop == "scale" and s_top.blend_type == 'COMBINE' and const_top > 0.0:
                    _copy_fcurve_verbatim(fcs_base[0], dst, y_scale=(const_top ** top_inf))
                    return True
            # 2B: Base is constant -> scale Top by weight and shift by Base constant verbatim
            const_base = _fcurve_constant_value(fcs_base[0])
            if const_base is not None and len(fcs_top[0].modifiers) == 0:
                if prop in {"location", "rotation_euler"} or s_top.blend_type == 'ADD':
                    _copy_fcurve_verbatim(
                        fcs_top[0], dst, y_offset=const_base, y_scale=top_inf
                    )
                    return True
                if prop == "scale" and s_top.blend_type == 'COMBINE' and abs(top_inf - 1.0) <= 1e-5:
                    _copy_fcurve_verbatim(fcs_top[0], dst, y_scale=const_base)
                    return True

    return False


def _seed_times_for_unit(strips, path: str, indices: tuple[int, ...], f_start: int, f_end: int) -> list[float]:
    times = []
    for strip in strips:
        fcs = _strip_curves_for_unit(strip, path, indices)
        if not fcs:
            continue
        for fc in fcs:
            for kp in fc.keyframe_points:
                times.append(float(kp.co.x))
        inf_fc = _get_influence_fcurve(strip)
        if inf_fc is not None:
            for kp in inf_fc.keyframe_points:
                times.append(float(kp.co.x))
        if strip.extrapolation != 'HOLD':
            times.append(float(strip.frame_start))
            times.append(float(strip.frame_end))
    if not times:
        times = [float(f_start), float(f_end)]
    return _dedup_sorted_times(times)


def _batch_sample_frames(context, ob, units, sample_times: list[float]):
    """Sample all units at sorted `sample_times` in one pass with quaternion sign continuity."""
    scene = context.scene
    data = {u_idx: {} for u_idx in range(len(units))}
    prev_quats = {}

    for t in sample_times:
        _set_frame_float(scene, t)
        for u_idx, (path, indices) in enumerate(units):
            vals = _read_value(ob, path, indices)
            if vals is None:
                continue
            prop = path.rsplit('.', 1)[-1]
            if prop == "rotation_quaternion" and len(vals) == 4:
                q = Quaternion(vals)
                if q.magnitude > 1e-8:
                    q.normalize()
                prev_q = prev_quats.get(u_idx)
                if prev_q is not None and q.dot(prev_q) < 0.0:
                    q = -q
                prev_quats[u_idx] = q.copy()
                vals = [q.w, q.x, q.y, q.z]
            data[u_idx][t] = tuple(vals)
    return data


def _write_samples(fc, axis, times, sampled, steps, interpolation):
    points = fc.keyframe_points
    if points:
        points.clear()
    points.add(len(times))
    for key, t in zip(points, times):
        key.co = (t, sampled[t][axis])
        key.interpolation = 'CONSTANT' if t in steps else interpolation
        key.handle_left_type = key.handle_right_type = 'AUTO_CLAMPED'
    fc.update()


def _sample_error(values, target, quaternion):
    if quaternion:
        a, b = Quaternion(values), Quaternion(target)
        if a.magnitude > 1e-8 and b.magnitude > 1e-8:
            return 2.0 * math.acos(min(1.0, abs(a.normalized().dot(b.normalized()))))
    return max(abs(x - y) for x, y in zip(values, target))


def _fit_sparse_unit(channels, path, seeds, sampled):
    """Measure actual clamped curves after every edit, including cross-span smoothing."""
    seeds = [t for t in seeds if t in sampled]
    if not seeds:
        return
    prop = path.rsplit('.', 1)[-1]
    quaternion = prop == 'rotation_quaternion'
    tol = _TOL_ANGLE_RAD if quaternion or prop == 'rotation_euler' else _TOL_SCALAR
    steps = set()
    spans = []
    for left, right in zip(seeds, seeds[1:]):
        interior = range(math.floor(left + _TIME_EPS) + 1, math.ceil(right - _TIME_EPS))
        start = sampled[left]
        if (interior and any(abs(x - y) > tol for x, y in zip(start, sampled[right]))
                and all(all(abs(x - y) <= 1e-4 for x, y in zip(start, sampled[t])) for t in interior)):
            steps.add(left)
        elif interior:
            spans.append(interior)

    # Original keys remain shared. Refine only the component that contributes the
    # largest residual, but always measure rotations as a whole, not as four scalars.
    times = [set(seeds) for fc in channels]
    changed = set(range(len(channels)))
    while changed:
        for i in changed:
            _write_samples(channels[i], i, sorted(times[i]), sampled, steps, 'BEZIER')
        changed.clear()
        for span in spans:
            worst, split = tol, None
            for t in span:
                available = [i for i, keyed in enumerate(times) if t not in keyed]
                if not available:
                    continue
                values = tuple(fc.evaluate(t) for fc in channels)
                error = _sample_error(values, sampled[t], quaternion)
                if error > worst:
                    worst, split = error, t
                    axis = max(available, key=lambda i: abs(values[i] - sampled[t][i]))
            if split is not None:
                times[axis].add(split)
                changed.add(axis)


def build_merged_action(context, ob, action_name: str, strips, f_start: int, f_end: int, *, smart: bool = True):
    """Preserve source rows and exact copies, sampling only channels that need baking."""
    action = bpy.data.actions.new(action_name)
    curves, units = _prepare_curves(action, strips)
    pending = [(path, indices) for path, indices in units
               if not smart or not _try_fast_path_unit(curves, strips, path, indices)]
    if pending:
        times = [float(f) for f in range(f_start, f_end + 1)]
        if smart:
            seeds = [_seed_times_for_unit(strips, path, indices, f_start, f_end) for path, indices in pending]
            times = sorted(set(times).union(*seeds))
        sampled = _batch_sample_frames(context, ob, pending, times)
        for i, (path, indices) in enumerate(pending):
            channels = [curves[path, axis] for axis in indices]
            if not sampled[i]:
                for fc in channels:
                    action.fcurves.remove(fc)
            elif smart:
                _fit_sparse_unit(channels, path, seeds[i], sampled[i])
            else:
                for axis, fc in enumerate(channels):
                    _write_samples(fc, axis, times, sampled[i], set(), 'LINEAR')
    action.update_tag()
    return action
