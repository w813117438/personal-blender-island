# SPDX-License-Identifier: GPL-2.0-or-later
"""Maya-style Animation Layers panel in the N -> 动画工具 sidebar."""

from bpy.types import Panel

from bl_operators.island_anim_layers import (
    BASE_LAYER_NAME,
    find_key_at_frame,
    get_active_layer_track_and_strip,
    get_influence_fcurve,
    get_layer_tracks,
    get_primary_strip,
    get_strip_weight_at_frame,
)


def draw_anim_layers_ui(layout, context):
    ob = context.object
    if ob is None:
        layout.label(text="请先选择一个物体或骨架", icon='INFO')
        return
    if not ob.is_editable:
        layout.label(text="当前物体为只读关联数据", icon='ERROR')
        return

    settings = context.scene.island_anim_layers
    adt = ob.animation_data
    tracks = get_layer_tracks(ob)
    active_idx, active_track, active_strip = get_active_layer_track_and_strip(ob)
    in_tweak = bool(adt is not None and adt.use_tweak_mode)

    # Top create toolbar
    row = layout.row(align=True)
    row.scale_y = 1.15
    op_add = row.operator("anim.island_layer_add", text="叠加层", icon='ADD')
    op_add.mode = 'COMBINE'
    op_ovr = row.operator("anim.island_layer_add", text="覆盖层", icon='ADD')
    op_ovr.mode = 'REPLACE'

    if not tracks:
        box = layout.box()
        col = box.column(align=True)
        col.label(text=f"目标：{ob.name}", icon='ARMATURE_DATA' if ob.type == 'ARMATURE' else 'OBJECT_DATA')
        if adt and adt.action:
            col.label(text=f"当前动作：{adt.action.name}", icon='ACTION')
            col.label(text="点击上方按钮将自动转为 BaseAnimation")
        else:
            col.label(text="尚无动画层，点击上方新建即可开始")
        return

    # Maya-style top-to-bottom stack (higher index = higher priority)
    stack_box = layout.box()
    header = stack_box.row(align=True)
    header.label(text=f"层列表（{ob.name}）", icon='RENDERLAYERS')
    if in_tweak:
        header.operator("anim.island_layer_exit_edit", text="", icon='CHECKMARK')

    for idx in range(len(tracks) - 1, -1, -1):
        track = tracks[idx]
        strip = get_primary_strip(track)
        is_active = (idx == active_idx)
        is_editing = is_active and in_tweak

        row = stack_box.row(align=True)
        # Main select/edit button
        select_icon = 'REC' if is_editing else ('LAYER_ACTIVE' if is_active else 'LAYER_USED')
        op_sel = row.operator(
            "anim.island_layer_select",
            text=track.name,
            icon=select_icon,
            depress=is_editing,
        )
        op_sel.index = idx

        # Compact blend mode badge
        if strip is not None:
            is_base = (idx == 0 and track.name == BASE_LAYER_NAME)
            mode_label = "基础" if is_base else ("叠加" if strip.blend_type == 'COMBINE' else "覆盖")
            sub = row.row(align=True)
            sub.scale_x = 0.65
            sub.enabled = not is_base and not track.lock
            op_mode = sub.operator("anim.island_layer_toggle_mode", text=mode_label, translate=False)
            op_mode.index = idx

        # Mute / Solo / Lock toggles directly bound to NLA track (SSOT)
        row.prop(track, "mute", text="", icon='HIDE_ON' if track.mute else 'HIDE_OFF', emboss=False)
        row.prop(track, "is_solo", text="", icon='SOLO_ON' if track.is_solo else 'SOLO_OFF', emboss=False)
        row.prop(track, "lock", text="", icon='LOCKED' if track.lock else 'UNLOCKED', emboss=False)

    # Order & Delete row
    ctrl = layout.row(align=True)
    op_up = ctrl.operator("anim.island_layer_move", text="上移", icon='TRIA_UP')
    op_up.direction = 'UP'
    op_dn = ctrl.operator("anim.island_layer_move", text="下移", icon='TRIA_DOWN')
    op_dn.direction = 'DOWN'
    ctrl.operator("anim.island_layer_remove", text="删除", icon='TRASH')

    # Active layer inspector (Weight + Keyframe + Name + Mode + Extrapolation)
    if active_track is not None and active_strip is not None:
        insp = layout.box()
        col = insp.column(align=True)

        name_row = col.row(align=True)
        name_row.enabled = not active_track.lock
        name_row.prop(active_track, "name", text="名称")

        frame = float(context.scene.frame_current) + float(context.scene.frame_subframe)
        inf_fc = get_influence_fcurve(active_strip, create=False)
        has_weight_keys = inf_fc is not None and len(inf_fc.keyframe_points) > 0
        key_on_frame = find_key_at_frame(inf_fc, frame) is not None

        w_row = col.row(align=True)
        w_row.enabled = not active_track.lock
        w_row.prop(settings, "active_weight", text="权重", slider=True)
        key_icon = 'KEYFRAME_HLT' if key_on_frame else ('KEYFRAME' if has_weight_keys else 'DECORATE_KEYFRAME')
        w_row.operator("anim.island_layer_key_weight", text="", icon=key_icon)
        if has_weight_keys:
            w_row.operator("anim.island_layer_clear_weight_keys", text="", icon='X')

        is_base = (active_idx == 0 and active_track.name == BASE_LAYER_NAME)
        if not is_base:
            m_row = col.row(align=True)
            m_row.enabled = not active_track.lock
            m_row.prop(active_strip, "blend_type", text="混合")
            e_row = col.row(align=True)
            e_row.enabled = not active_track.lock
            e_row.prop(active_strip, "extrapolation", text="外推")

        # Helpful live warnings
        cur_weight = get_strip_weight_at_frame(active_strip, frame)
        if active_track.mute:
            col.label(text="当前层已静音，视口插帧不会生效", icon='ERROR')
        elif cur_weight <= 1e-4:
            col.label(text="当前层权重为 0，视口插帧不会生效", icon='ERROR')
        elif in_tweak:
            col.label(text=f"正在编辑：{active_track.name}（全层实时预览）", icon='INFO')

    # Animator action tools: Zero Key, Smart/Bake Merge mode, Merge Down, Bake All
    layout.separator()
    tools = layout.column(align=True)
    tools.operator("anim.island_layer_zero_key", text="归零帧 (Zero Key)", icon='KEYTYPE_BREAKDOWN_VEC')
    mode_row = tools.row(align=True)
    mode_row.prop(settings, "merge_mode", expand=True)
    is_smart = (settings.merge_mode == 'SMART')
    row_merge = tools.row(align=True)
    op_down = row_merge.operator(
        "anim.island_layer_merge_down",
        text="智能向下合并" if is_smart else "向下烘焙",
        icon='TRIA_DOWN_BAR',
    )
    op_down.merge_mode = settings.merge_mode
    op_all = row_merge.operator(
        "anim.island_layer_bake_all",
        text="智能全部合并" if is_smart else "全部烘焙",
        icon='ACTION',
    )
    op_all.merge_mode = settings.merge_mode


class _IslandAnimLayersPanel:
    bl_label = "动画层"
    bl_region_type = 'UI'
    bl_category = "动画工具"

    def draw(self, context):
        draw_anim_layers_ui(self.layout, context)


class VIEW3D_PT_island_anim_layers(_IslandAnimLayersPanel, Panel):
    bl_space_type = 'VIEW_3D'


class DOPESHEET_PT_island_anim_layers(_IslandAnimLayersPanel, Panel):
    bl_space_type = 'DOPESHEET_EDITOR'

    @classmethod
    def poll(cls, context):
        return context.space_data.mode in {'DOPESHEET', 'ACTION', 'TIMELINE'}


class GRAPH_PT_island_anim_layers(_IslandAnimLayersPanel, Panel):
    bl_space_type = 'GRAPH_EDITOR'

    @classmethod
    def poll(cls, context):
        return context.space_data.mode == 'FCURVES'


classes = (
    VIEW3D_PT_island_anim_layers,
    DOPESHEET_PT_island_anim_layers,
    GRAPH_PT_island_anim_layers,
)
