# blender-island 4.2 LTS (v0.1.6) — 同步中间帧、子级约束空间切换与曲线控制杆防误触

基于 **Blender 4.2.23 LTS**，将 `personal-blender-island` 5.3 主线自 v0.1.3 至 v0.1.6 的全部自定义动画工作流功能完整适配并同步至 4.2 LTS 分支（`personal-4.2`）。内部 Blender 与 Python API 版本保持 4.2 LTS 兼容，程序内部品牌名称显示 `blender-island v0.1`。

## 本次 4.2 LTS 同步新增内容

- **曲线编辑器默认仅选中关键帧显示控制杆（v0.1.6）**：
  - 新建曲线编辑器、出厂默认工作区及首次打开旧 `.blend` 工程自动启用 **仅所选关键帧的控制柄**（`use_only_selected_keyframe_handles`），未选中的关键帧不显示贝塞尔控制杆，也不会响应误点击或误框选。
  - 通过内部一次性迁移位 `SIPO_SELVHANDLESONLY_INIT` 保留用户手动关闭后的保存持久化，不改动 `.blend` 文件格式版本号。
  - 修复 `Shift+点击` 与 `Ctrl+框选` 取消选中关键帧中心点后残留已选左右控制柄的问题；曲线编辑器顶栏新增 **显示控制柄** 与 **仅所选关键帧的控制柄** 快捷图标开关。
- **子级约束空间切换与原生「影响」滑条自动补偿（v0.1.5）**：
  - 在 **属性 → 约束 → 子级（Child Of）** 面板以及 3D 视口、摄影表、曲线编辑器的 **N → 动画工具 → 子级约束空间切换** 提供 **跟随 (1)**、**松开 (0)**、多父级 **接管跟随**、**全部归 0**、自定义目标权重切换、前一帧边界保护与帧范围逐帧反解烘焙。
  - 直接拖动/输入原生 **影响（Influence）** 滑条或点击原生 `×`（停用并保持变换）按钮时自动反解局部变换以保持当前世界空间；支持关联覆盖（Library Override）骨架及姿态模式框选多骨骼。
- **游标世界位置与旋转吸附简体中文菜单修复（v0.1.5）**：
  - 补齐 `zh_HANS` 中 `Operator` 翻译上下文，3D 视口 `Shift+S` 饼菜单及 **物体／姿态 → 吸附** 菜单完整显示 **选中项 -> 游标 (世界位置和旋转)** 与 **游标 -> 选中项 (世界位置和旋转)**。
- **内置插入 / 移除中间帧工具（v0.1.3 / v0.1.4）**：
  - 在时间轴、摄影表、曲线编辑器顶栏新增 **中间帧** 入口，并在 **N → 动画工具** 提供侧栏面板，默认采用 **选中物体 / 骨骼** 范围同步全部未锁定通道（不受曲线编辑器左侧单轴筛选或曲线隐藏影响），支持 **当前帧** 与 **所选关键帧之间** 逐段调整及撤销重做。

同时完整保留 4.2 LTS 原有定制功能：3D 视口 **手指 Picker（N → 手指选择）**、游标双向世界位置/旋转吸附、智能约束（Smart Constraint）、智能旋转模式转换（整数帧补点）、摄影表变换汇总分组、曲线编辑器左侧通道单选独显，以及变换控制柄速度/大小倍率偏好设置。

## 下载使用

下载 `blender-island-4.2-v0.1.6-windows-x64.zip`，完整解压后运行 `blender-island.exe`。
程序、内置脚本、简体中文语言包以及匹配的 4.2.23 Cycles GPU 内核（CUDA / OptiX / oneAPI）均已包含在包内，无需额外安装插件。

使用 Blender 默认操作方案和干净的出厂偏好，独立配置保存在 `portable/config`。
附带 `.sha256` 校验文件，包内 `version.json` 记录完整源码提交、编译标识和程序 SHA256。
详细用法见包内 `docs/` 目录下的 `BLENDER-ISLAND-42.md`、`CHILDOF-SPACE-SWITCH.md`、`INBETWEEN.md`、`FINGER-PICKER.md`、`CURSOR-WORLD-SNAP.md` 与 `TRANSFORM-CHANNELS-AND-HANDLES.md`。

## 验证摘要

发布前在 Blender 4.2.23 LTS 产物上通过全部 8 套个人定制功能回归测试（共 **152** 项，0 失败）：
- `animation_inbetween.py`（40 项）
- `childof_space_switch.py`（15 项）
- `graph_selected_channels.py`（19 项）
- `view3d_cursor_world_snap.py`（28 项，含 `zh_HANS` 翻译校验）
- `finger_picker.py`（21 项）
- `smart_constraint.py`（13 项）
- `smart_rotation_conversion.py`（13 项）
- `transform_handle_preferences.py`（3 项）

同时校验便携包独立启动、内置脚本与源码 SHA256 一致性、`zh_HANS` 菜单翻译、曲线编辑器默认控制杆状态与 ZIP 逐文件 CRC 完整性。
