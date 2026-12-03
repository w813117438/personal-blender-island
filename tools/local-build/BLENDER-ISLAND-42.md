# blender-island v0.1 — Blender 4.2 LTS

Source base: Blender 4.2.23 LTS. Internal Blender and Python API versions remain 4.2.

Ported functionality (synced up to remote `personal-blender-island` v0.1.6):

- Graph Editor keyframe handles shown only when selected by default (`v0.1.6`): newly created
  Graph Editors, factory default workspaces, and first-opened legacy `.blend` files enable
  `use_only_selected_keyframe_handles` via internal migration flag `SIPO_SELVHANDLESONLY_INIT`
  (preserving explicit user disables on save/reload). Deselecting a keyframe center via
  Shift+Click or Ctrl+Box also clears its handles. Header quick-toggle icons for `show_handles`
  and `use_only_selected_keyframe_handles` are added.
- Built-in Child Of Space Switch and native Influence slider compensation (`v0.1.5`): one-click
  Follow (1), Release (0), Exclusive Takeover, Release All, custom target weight, guard-key
  protection, and frame-range baking in Properties > Constraints > Child Of and N > 动画工具 >
  子级约束空间切换. Direct drags/edits on the native Child Of Influence slider and the native
  Disable and Keep Transform (`×`) button automatically solve local transforms to preserve
  world space. Supports Library Override rigs and box-selected pose bones. See
  `CHILDOF-SPACE-SWITCH.md`.
- Complete `zh_HANS` `Operator` context translations for 3D cursor world snap menu items
  (`选中项 -> 游标 (世界位置和旋转)` and `游标 -> 选中项 (世界位置和旋转)`).
- Built-in Insert / Remove Inbetween (`v0.1.3` / `v0.1.4`): Timeline, Dope Sheet, and Graph
  Editor header `中间帧` popover plus N > 动画工具 panel, defaulting to `选中物体 / 骨骼`
  (retiming all unlocked channels of selected objects or pose bones regardless of Graph Editor
  channel focus/hiding), with opt-in `按编辑器筛选` and `整个场景` scopes, current-frame and
  between-selected-keys modes, and full undo/redo support using 4.2 legacy Action F-Curves.
- Built-in finger Picker in the 3D View sidebar (N > 手指选择), with per-armature manual
  left/right finger bindings, individual/finger/hand selection, Shift/add and Ctrl/subtract,
  visibility/selection-lock protection, and bindings saved in the blend file.
  See `FINGER-PICKER.md`. This selects controls without changing poses or inserting keys.
- World location and rotation cursor snapping, including pose bones, parents, constraints,
  protected channels, numerical refinement, and rollback when the target cannot be reached.
- Dope Sheet transform summary rows with collapsible component channels. The Graph Editor
  retains its original hierarchy. Only selection operations in the left channel list update
  the displayed curves. Selecting keys/curves in the canvas does not change display focus.
  Clearing selection in the channel list restores all normally visible curves.
- Transform handle mouse sensitivity (0.1–1) and display/hit-area size (1–2), available by
  right-clicking the transform tools in the left toolbar and saved in preferences.
  Right-clicking a gizmo in the viewport does not open the custom settings menu.
- Smart rotation mode conversion through the UI. Existing key times are retained; adaptive
  samples and additional keys use integer frames only. The 4.2 implementation is a built-in
  startup operator using legacy Action F-Curves. Direct RNA rotation_mode assignment remains
  compatible with Blender scripts. Modifiers, drivers, sampled curves, animated mode and
  linear extrapolation are rejected before modifying animation.
- Native Smart Constraint for objects and pose bones, with persistent binding snapshots and
  animated switch selectors. Editing past target animation does not automatically recapture
  an existing binding. When retiming, move Influence and Smart Binding keys together.

## Building

Use Visual Studio 2022 C++ Build Tools, CMake, Blender's `lib/windows_x64` dependencies from
the `blender-v4.2-release` branch, and resolved Git LFS source assets. The build also uses the
official NVIDIA `optix-dev` v7.3.0 headers in `.local-build/optix-dev`.

Run `tools/local-build/Build-Island-42.ps1`. Its default output is
`D:/blender-island-4.2-v0.1`. The script only builds and stages; it does not modify Steam.
CUDA/HIP kernels may be copied from the matching Steam 4.2.23 installation because Cycles
kernel sources are unchanged. Do not use kernels from another Blender release. oneAPI AOT
is not rebuilt; retain the matching original DLL when deploying over Steam. HIP RT is off.

Regression scripts are in `tests/python`: `animation_inbetween.py`, `childof_space_switch.py`,
`finger_picker.py`, `graph_selected_channels.py`, `smart_constraint.py`,
`smart_rotation_conversion.py`, `transform_handle_preferences.py`, and
`view3d_cursor_world_snap.py`. Run with the new executable using
`--background --factory-startup --python-exit-code 1 --python SCRIPT`.

The actual program is `blender-island.exe`. `blender.exe` and `blender-launcher.exe` launch
it while retaining Steam's expected entry points. User preferences use the existing 4.2
configuration directory. Do not copy the 5.3 fork's configuration into this build.

Steam updates or file verification can replace this local custom build. Keep the staged
release and backup so it can be redeployed or rolled back.
