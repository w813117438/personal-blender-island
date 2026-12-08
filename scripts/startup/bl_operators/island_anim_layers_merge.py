# SPDX-License-Identifier: GPL-2.0-or-later
"""Smart sparse Bezier merge & dense bake engine for Maya-style Animation Layers."""

from __future__ import annotations

import math
import re

import bpy
from mathutils import Quaternion


_BONE_PATH_RE = re.compile(r'^pose\.bones\["((?:\\.|[^"\\])+)"\]\.')
_TIME_EPS = 1e-3
_TOL_SCALAR = 1e-3
_TOL_ANGLE_RAD = 0.0025  # ~0.14 deg


def group_name_for_path(data_path: str) -> str:
    match = _BONE_PATH_RE.match(data_path)
    if match:
        return match.group(1).replace('\\"', '"').replace('\\\\', '\\')
    if data_path in {"location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale"}:
        return "Object Transforms"
    return ""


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


def _copy_fcurve_verbatim(src_fc, dst_action, group_name: str, *, y_offset: float = 0.0, y_scale: float = 1.0):
    """Losslessly copy an F-Curve including Bezier handles, types, interpolation, and easing."""
    dst_fc = dst_action.fcurves.new(src_fc.data_path, index=src_fc.array_index, action_group=group_name)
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


def _bezier_eval(y0: float, y1: float, y2: float, y3: float, u: float) -> float:
    om = 1.0 - u
    return (om * om * om) * y0 + 3.0 * (om * om) * u * y1 + 3.0 * om * (u * u) * y2 + (u * u * u) * y3


def _fit_span_control_y(y0: float, y3: float, interior_us: list[float], interior_ys: list[float]) -> tuple[float, float]:
    """Solve optimal cubic Bezier control values (y1, y2) at x = 1/3, 2/3 by 2x2 least squares."""
    n = len(interior_us)
    if n == 0:
        return (y0 + (y3 - y0) / 3.0, y3 - (y3 - y0) / 3.0)
    if n == 1:
        u = interior_us[0]
        om = 1.0 - u
        b0 = om * om * om
        b1 = 3.0 * om * om * u
        b2 = 3.0 * om * u * u
        b3 = u * u * u
        rem = interior_ys[0] - b0 * y0 - b3 * y3
        # Preserve linear trend + symmetric shift to hit the single interior point exactly
        lin1 = y0 + (y3 - y0) / 3.0
        lin2 = y3 - (y3 - y0) / 3.0
        denom = b1 + b2
        delta = (rem - (b1 * lin1 + b2 * lin2)) / denom if denom > 1e-8 else 0.0
        return (lin1 + delta, lin2 + delta)

    a11 = a12 = a22 = b1_rhs = b2_rhs = 0.0
    for u, y in zip(interior_us, interior_ys):
        om = 1.0 - u
        b0 = om * om * om
        b1 = 3.0 * om * om * u
        b2 = 3.0 * om * u * u
        b3 = u * u * u
        r = y - b0 * y0 - b3 * y3
        a11 += b1 * b1
        a12 += b1 * b2
        a22 += b2 * b2
        b1_rhs += b1 * r
        b2_rhs += b2 * r

    det = a11 * a22 - a12 * a12
    if abs(det) <= 1e-12:
        return (y0 + (y3 - y0) / 3.0, y3 - (y3 - y0) / 3.0)
    y1 = (a22 * b1_rhs - a12 * b2_rhs) / det
    y2 = (a11 * b2_rhs - a12 * b1_rhs) / det
    return (y1, y2)


def _collect_channel_units(strips):
    """Collect atomic channel units: 4-tuples for quat/axis_angle, individual axes for everything else."""
    units = []
    seen = set()
    for strip in strips:
        if strip is None or strip.action is None:
            continue
        for fc in strip.action.fcurves:
            if not fc.data_path or len(fc.keyframe_points) == 0:
                continue
            prop = fc.data_path.rsplit('.', 1)[-1]
            if prop in {"rotation_quaternion", "rotation_axis_angle"}:
                key = (fc.data_path, (0, 1, 2, 3))
            else:
                key = (fc.data_path, (fc.array_index,))
            if key in seen:
                continue
            seen.add(key)
            grp = fc.group.name if fc.group is not None else group_name_for_path(fc.data_path)
            units.append((fc.data_path, key[1], grp or group_name_for_path(fc.data_path)))
    return units


def _strip_curves_for_unit(strip, path: str, indices: tuple[int, ...]):
    if strip is None or strip.action is None:
        return []
    found = []
    for idx in indices:
        fc = strip.action.fcurves.find(path, index=idx)
        if fc is not None and len(fc.keyframe_points) > 0:
            found.append(fc)
    return found


def _try_fast_path_unit(dst_action, strips, path: str, indices: tuple[int, ...], group_name: str) -> bool:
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
            _copy_fcurve_verbatim(fc, dst_action, group_name)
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
                _copy_fcurve_verbatim(fc, dst_action, group_name)
            return True
        return False

    # Tier 2: Symmetric constant fast-path on 2 scalar layers (0 extra keyframes!).
    if len(contributing) == 2 and len(indices) == 1:
        (s_base, fcs_base), (s_top, fcs_top) = contributing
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
                    _copy_fcurve_verbatim(fcs_base[0], dst_action, group_name, y_offset=const_top * top_inf)
                    return True
                if prop == "scale" and s_top.blend_type == 'COMBINE' and const_top > 0.0:
                    _copy_fcurve_verbatim(fcs_base[0], dst_action, group_name, y_scale=(const_top ** top_inf))
                    return True
            # 2B: Base is constant -> scale Top by weight and shift by Base constant verbatim
            const_base = _fcurve_constant_value(fcs_base[0])
            if const_base is not None and len(fcs_top[0].modifiers) == 0:
                if prop in {"location", "rotation_euler"} or s_top.blend_type == 'ADD':
                    _copy_fcurve_verbatim(
                        fcs_top[0], dst_action, group_name, y_offset=const_base, y_scale=top_inf
                    )
                    return True
                if prop == "scale" and s_top.blend_type == 'COMBINE' and abs(top_inf - 1.0) <= 1e-5:
                    _copy_fcurve_verbatim(fcs_top[0], dst_action, group_name, y_scale=const_base)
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
        for u_idx, (path, indices, _grp) in enumerate(units):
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


def _fit_sparse_unit(dst_action, path: str, indices: tuple[int, ...], group_name: str,
                     seed_times: list[float], sampled: dict[float, tuple[float, ...]]):
    """Fit sparse optimal cubic Bezier curves on `seed_times`, splitting only when error > tol."""
    keys = [t for t in seed_times if t in sampled]
    if not keys:
        return

    prop = path.rsplit('.', 1)[-1]
    is_quat = (prop == "rotation_quaternion" and len(indices) == 4)
    is_angle = (prop == "rotation_euler")
    tol = _TOL_ANGLE_RAD if (is_quat or is_angle) else _TOL_SCALAR
    dim = len(indices)

    def fit_span(ta: float, tb: float):
        dx = tb - ta
        va = sampled[ta]
        vb = sampled[tb]
        f_lo = int(math.floor(ta)) + 1
        f_hi = int(math.ceil(tb)) - 1
        int_fs = [f for f in range(f_lo, f_hi + 1) if float(f) in sampled]

        # Detect CONSTANT step spans cleanly
        if int_fs and any(abs(vb[i] - va[i]) > tol for i in range(dim)):
            if all(all(abs(sampled[float(f)][i] - va[i]) <= 1e-4 for i in range(dim)) for f in int_fs):
                return ('CONSTANT', va, vb, 0.0, None)

        us = [(float(f) - ta) / dx for f in int_fs] if dx > 1e-6 else []
        y1 = []
        y2 = []
        for i in range(dim):
            ys_i = [sampled[float(f)][i] for f in int_fs]
            c1, c2 = _fit_span_control_y(va[i], vb[i], us, ys_i)
            y1.append(c1)
            y2.append(c2)

        worst_err = 0.0
        worst_f = None
        for f, u in zip(int_fs, us):
            vf = sampled[float(f)]
            fit = tuple(_bezier_eval(va[i], y1[i], y2[i], vb[i], u) for i in range(dim))
            if is_quat:
                qf = Quaternion(fit)
                qt = Quaternion(vf)
                if qf.magnitude > 1e-8 and qt.magnitude > 1e-8:
                    qf.normalize()
                    qt.normalize()
                    err = 2.0 * math.acos(min(1.0, abs(qf.dot(qt))))
                else:
                    err = 0.0
            else:
                err = max(abs(fit[i] - vf[i]) for i in range(dim))
            if err > worst_err:
                worst_err = err
                worst_f = f

        return ('BEZIER', tuple(y1), tuple(y2), worst_err, worst_f)

    # Adaptively insert worst-error integer frame only on spans exceeding tolerance
    while True:
        spans = []
        to_add = []
        for k in range(len(keys) - 1):
            info = fit_span(keys[k], keys[k + 1])
            spans.append(info)
            if info[0] != 'CONSTANT' and info[3] > tol and info[4] is not None:
                to_add.append(float(info[4]))
        if not to_add:
            break
        keys = _dedup_sorted_times(keys + to_add)

    # Write final sparse F-Curves with optimal Bezier handles (aligned when slopes match)
    for axis_pos, array_idx in enumerate(indices):
        fc = dst_action.fcurves.new(path, index=array_idx, action_group=group_name)
        fc.keyframe_points.add(len(keys))
        for k, t in enumerate(keys):
            kp = fc.keyframe_points[k]
            y = sampled[t][axis_pos]

            if k > 0:
                dx_l = (t - keys[k - 1]) / 3.0
                hl_x = t - dx_l
                hl_y = spans[k - 1][2][axis_pos]
                sl = (y - hl_y) / dx_l if dx_l > 1e-6 else 0.0
            else:
                dx_l = 1.0
                hl_x = t - 1.0
                hl_y = y
                sl = None

            if k + 1 < len(keys):
                dx_r = (keys[k + 1] - t) / 3.0
                hr_x = t + dx_r
                hr_y = spans[k][1][axis_pos]
                sr = (hr_y - y) / dx_r if dx_r > 1e-6 else 0.0
            else:
                dx_r = 1.0
                hr_x = t + 1.0
                hr_y = y
                sr = None

            if sl is None and sr is not None:
                hl_y = y - sr * dx_l
            elif sr is None and sl is not None:
                hr_y = y + sl * dx_r

            is_step_here = (k + 1 < len(keys) and spans[k][0] == 'CONSTANT')
            is_step_prev = (k > 0 and spans[k - 1][0] == 'CONSTANT')
            is_smooth = (
                not is_step_here
                and not is_step_prev
                and (sl is None or sr is None or abs(sl - sr) <= 1e-3)
            )
            htype = 'ALIGNED' if is_smooth else 'FREE'

            kp.interpolation = 'CONSTANT' if is_step_here else 'BEZIER'
            kp.handle_left_type = htype
            kp.handle_right_type = htype
            kp.co = (t, y)
            kp.handle_left = (hl_x, hl_y)
            kp.handle_right = (hr_x, hr_y)
        fc.update()


def build_merged_action(context, ob, action_name: str, strips, f_start: int, f_end: int, *, smart: bool = True):
    """Build merged Action from currently isolated NLA stack.

    When `smart=True`:
      1. Untouched channels are copied verbatim (0 baking, original Bezier handles intact).
      2. Constant-offset/scale additive channels (in either direction) shift/scale verbatim (0 extra keys).
      3. Multi-key blended channels fit optimal sparse cubic Bezier curves by 2x2 least squares,
         adaptively inserting integer keys only where error exceeds tolerance.
    When `smart=False`:
      Dense integer-frame bake across `[f_start, f_end]`.
    """
    units = _collect_channel_units(strips)
    dst_action = bpy.data.actions.new(action_name)
    if not units:
        return dst_action

    if not smart:
        int_frames = [float(f) for f in range(f_start, f_end + 1)]
        sampled = _batch_sample_frames(context, ob, units, int_frames)
        for u_idx, (path, indices, group_name) in enumerate(units):
            u_data = sampled[u_idx]
            for axis_pos, array_idx in enumerate(indices):
                pts = [(t, u_data[t][axis_pos]) for t in int_frames if t in u_data]
                if not pts:
                    continue
                fc = dst_action.fcurves.new(path, index=array_idx, action_group=group_name)
                fc.keyframe_points.add(len(pts))
                for kp, (frame, val) in zip(fc.keyframe_points, pts):
                    kp.co = (frame, val)
                    kp.interpolation = 'LINEAR'
                fc.update()
        dst_action.update_tag()
        return dst_action

    # Smart Merge: Tier 1 & Tier 2 lossless fast-paths first
    tier3_units = []
    tier3_seeds = []
    for path, indices, group_name in units:
        if _try_fast_path_unit(dst_action, strips, path, indices, group_name):
            continue
        seeds = _seed_times_for_unit(strips, path, indices, f_start, f_end)
        tier3_units.append((path, indices, group_name))
        tier3_seeds.append(seeds)

    if not tier3_units:
        dst_action.update_tag()
        return dst_action

    # Single batched timeline pass over all integer frames + non-integer seed times
    all_times = set(float(f) for f in range(f_start, f_end + 1))
    for seeds in tier3_seeds:
        all_times.update(seeds)
    sampled = _batch_sample_frames(context, ob, tier3_units, sorted(all_times))

    for u_idx, (path, indices, group_name) in enumerate(tier3_units):
        _fit_sparse_unit(
            dst_action,
            path,
            indices,
            group_name,
            tier3_seeds[u_idx],
            sampled[u_idx],
        )

    dst_action.update_tag()
    return dst_action
