#include "BLI_listbase.h"
#include "BLI_math_rotation.h"
#include "BLI_math_quaternion.hh"
#include "ED_anim_api.hh"
/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spview3d
 */

#include "MEM_guardedalloc.h"

#include <algorithm>
#include <array>
#include <cmath>

#include "DNA_armature_types.h"
#include "DNA_constraint_types.h"
#include "DNA_object_types.h"

#include "BLI_bounds.hh"
#include "BLI_math_matrix.h"
#include "BLI_math_matrix.hh"
#include "BLI_math_vector.h"
#include "BLI_math_vector.hh"
#include "BLI_utildefines.h"
#include "BLI_vector.hh"

#include "BKE_action.h"
#include "BKE_armature.hh"
#include "BKE_context.hh"
#include "BKE_crazyspace.hh"
#include "BKE_editmesh.hh"
#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_mball.hh"
#include "BKE_object.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"
#include "BKE_tracking.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"

#include "ED_curves.hh"
#include "ED_keyframing.hh"
#include "ED_object.hh"
#include "ED_screen.hh"
#include "ED_transverts.hh"

#include "ANIM_bone_collections.hh"
#include "ANIM_keyframing.hh"

#include "view3d_intern.hh"

using namespace blender;

static bool snap_curs_to_sel_ex(bContext *C,
                                const int pivot_point,
                                float r_cursor[3],
                                bool use_all_pose_objects = false);
static bool snap_calc_active_center(bContext *C, const bool select_only, float r_center[3]);

/* -------------------------------------------------------------------- */
/** \name Snap Selection to Grid Operator
 * \{ */

/** Snaps every individual object center to its nearest point on the grid. */
static int snap_sel_to_grid_exec(bContext *C, wmOperator *op)
{
  using namespace blender::ed;
  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
  ViewLayer *view_layer_eval = DEG_get_evaluated_view_layer(depsgraph);
  Object *obact = CTX_data_active_object(C);
  Scene *scene = CTX_data_scene(C);
  ARegion *region = CTX_wm_region(C);
  View3D *v3d = CTX_wm_view3d(C);
  TransVertStore tvs = {nullptr};
  TransVert *tv;
  float gridf, imat[3][3], bmat[3][3], vec[3];
  int a;

  gridf = ED_view3d_grid_view_scale(scene, v3d, region, nullptr);

  if (OBEDIT_FROM_OBACT(obact)) {
    ViewLayer *view_layer = CTX_data_view_layer(C);
    Vector<Object *> objects = BKE_view_layer_array_from_objects_in_edit_mode_unique_data(
        scene, view_layer, CTX_wm_view3d(C));
    for (Object *obedit : objects) {
      if (obedit->type == OB_MESH) {
        BMEditMesh *em = BKE_editmesh_from_object(obedit);

        if (em->bm->totvertsel == 0) {
          continue;
        }
      }

      if (blender::ed::object::shape_key_report_if_locked(obedit, op->reports)) {
        continue;
      }

      if (ED_transverts_check_obedit(obedit)) {
        ED_transverts_create_from_obedit(&tvs, obedit, 0);
      }

      if (tvs.transverts_tot != 0) {
        copy_m3_m4(bmat, obedit->object_to_world().ptr());
        invert_m3_m3(imat, bmat);

        tv = tvs.transverts;
        for (a = 0; a < tvs.transverts_tot; a++, tv++) {
          copy_v3_v3(vec, tv->loc);
          mul_m3_v3(bmat, vec);
          add_v3_v3(vec, obedit->object_to_world().location());
          vec[0] = gridf * floorf(0.5f + vec[0] / gridf);
          vec[1] = gridf * floorf(0.5f + vec[1] / gridf);
          vec[2] = gridf * floorf(0.5f + vec[2] / gridf);
          sub_v3_v3(vec, obedit->object_to_world().location());

          mul_m3_v3(imat, vec);
          copy_v3_v3(tv->loc, vec);
        }
        ED_transverts_update_obedit(&tvs, obedit);
      }
      ED_transverts_free(&tvs);
    }
  }
  else if (OBPOSE_FROM_OBACT(obact)) {
    KeyingSet *ks = ANIM_get_keyingset_for_autokeying(scene, ANIM_KS_LOCATION_ID);
    Vector<Object *> objects_eval = BKE_object_pose_array_get(scene, view_layer_eval, v3d);
    for (Object *ob_eval : objects_eval) {
      Object *ob = DEG_get_original_object(ob_eval);
      bArmature *arm_eval = static_cast<bArmature *>(ob_eval->data);

      invert_m4_m4(ob_eval->runtime->world_to_object.ptr(), ob_eval->object_to_world().ptr());

      LISTBASE_FOREACH (bPoseChannel *, pchan_eval, &ob_eval->pose->chanbase) {
        if (pchan_eval->bone->flag & BONE_SELECTED) {
          if (ANIM_bonecoll_is_visible_pchan(arm_eval, pchan_eval)) {
            if ((pchan_eval->bone->flag & BONE_CONNECTED) == 0) {
              float nLoc[3];

              /* get nearest grid point to snap to */
              copy_v3_v3(nLoc, pchan_eval->pose_mat[3]);
              /* We must operate in world space! */
              mul_m4_v3(ob_eval->object_to_world().ptr(), nLoc);
              vec[0] = gridf * floorf(0.5f + nLoc[0] / gridf);
              vec[1] = gridf * floorf(0.5f + nLoc[1] / gridf);
              vec[2] = gridf * floorf(0.5f + nLoc[2] / gridf);
              /* Back in object space... */
              mul_m4_v3(ob_eval->world_to_object().ptr(), vec);

              /* Get location of grid point in pose space. */
              BKE_armature_loc_pose_to_bone(pchan_eval, vec, vec);

              /* Adjust location on the original pchan. */
              bPoseChannel *pchan = BKE_pose_channel_find_name(ob->pose, pchan_eval->name);
              if ((pchan->protectflag & OB_LOCK_LOCX) == 0) {
                pchan->loc[0] = vec[0];
              }
              if ((pchan->protectflag & OB_LOCK_LOCY) == 0) {
                pchan->loc[1] = vec[1];
              }
              if ((pchan->protectflag & OB_LOCK_LOCZ) == 0) {
                pchan->loc[2] = vec[2];
              }

              /* auto-keyframing */
              blender::animrig::autokeyframe_pchan(C, scene, ob, pchan, ks);
            }
            /* if the bone has a parent and is connected to the parent,
             * don't do anything - will break chain unless we do auto-ik.
             */
          }
        }
      }
      ob->pose->flag |= (POSE_LOCKED | POSE_DO_UNLOCK);

      DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
    }
  }
  else {
    /* Object mode. */
    Main *bmain = CTX_data_main(C);

    KeyingSet *ks = ANIM_get_keyingset_for_autokeying(scene, ANIM_KS_LOCATION_ID);

    const bool use_transform_skip_children = (scene->toolsettings->transform_flag &
                                              SCE_XFORM_SKIP_CHILDREN);
    const bool use_transform_data_origin = (scene->toolsettings->transform_flag &
                                            SCE_XFORM_DATA_ORIGIN);
    object::XFormObjectSkipChild_Container *xcs = nullptr;
    object::XFormObjectData_Container *xds = nullptr;

    /* Build object array. */
    Vector<Object *> objects_eval;
    {
      FOREACH_SELECTED_EDITABLE_OBJECT_BEGIN (view_layer_eval, v3d, ob_eval) {
        objects_eval.append(ob_eval);
      }
      FOREACH_SELECTED_EDITABLE_OBJECT_END;
    }

    if (use_transform_skip_children) {
      ViewLayer *view_layer = CTX_data_view_layer(C);

      Vector<Object *> objects(objects_eval.size());
      for (Object *ob_eval : objects_eval) {
        objects.append_unchecked(DEG_get_original_object(ob_eval));
      }
      BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
      xcs = object::xform_skip_child_container_create();
      object::xform_skip_child_container_item_ensure_from_array(
          xcs, scene, view_layer, objects.data(), objects.size());
    }
    if (use_transform_data_origin) {
      BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
      xds = object::data_xform_container_create();
    }

    for (Object *ob_eval : objects_eval) {
      Object *ob = DEG_get_original_object(ob_eval);
      vec[0] = -ob_eval->object_to_world().location()[0] +
               gridf * floorf(0.5f + ob_eval->object_to_world().location()[0] / gridf);
      vec[1] = -ob_eval->object_to_world().location()[1] +
               gridf * floorf(0.5f + ob_eval->object_to_world().location()[1] / gridf);
      vec[2] = -ob_eval->object_to_world().location()[2] +
               gridf * floorf(0.5f + ob_eval->object_to_world().location()[2] / gridf);

      if (ob->parent) {
        float originmat[3][3];
        BKE_object_where_is_calc_ex(depsgraph, scene, nullptr, ob, originmat);

        invert_m3_m3(imat, originmat);
        mul_m3_v3(imat, vec);
      }
      if ((ob->protectflag & OB_LOCK_LOCX) == 0) {
        ob->loc[0] = ob_eval->loc[0] + vec[0];
      }
      if ((ob->protectflag & OB_LOCK_LOCY) == 0) {
        ob->loc[1] = ob_eval->loc[1] + vec[1];
      }
      if ((ob->protectflag & OB_LOCK_LOCZ) == 0) {
        ob->loc[2] = ob_eval->loc[2] + vec[2];
      }

      /* auto-keyframing */
      blender::animrig::autokeyframe_object(C, scene, ob, ks);

      if (use_transform_data_origin) {
        object::data_xform_container_item_ensure(xds, ob);
      }

      DEG_id_tag_update(&ob->id, ID_RECALC_TRANSFORM);
    }

    if (use_transform_skip_children) {
      object::object_xform_skip_child_container_update_all(xcs, bmain, depsgraph);
      object::object_xform_skip_child_container_destroy(xcs);
    }
    if (use_transform_data_origin) {
      object::data_xform_container_update_all(xds, bmain, depsgraph);
      object::data_xform_container_destroy(xds);
    }
  }

  WM_event_add_notifier(C, NC_OBJECT | ND_TRANSFORM, nullptr);

  return OPERATOR_FINISHED;
}

void VIEW3D_OT_snap_selected_to_grid(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Snap Selection to Grid";
  ot->description = "Snap selected item(s) to their nearest grid division";
  ot->idname = "VIEW3D_OT_snap_selected_to_grid";

  /* api callbacks */
  ot->exec = snap_sel_to_grid_exec;
  ot->poll = ED_operator_region_view3d_active;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Snap Selection to Location (Utility)
 * \{ */

static float4 BKE_pchan_rot_to_quat(const bPoseChannel &pchan)
{
  float4 quat;
  if (pchan.rotmode > 0) {
    eulO_to_quat(quat, pchan.eul, pchan.rotmode);
  }
  else if (pchan.rotmode == ROT_MODE_AXISANGLE) {
    axis_angle_to_quat(quat, pchan.rotAxis, pchan.rotAngle);
  }
  else {
    /* Normalized quaternion to stay consistent with `BKE_pchan_rot_to_mat3`.  */
    normalize_qt_qt(quat, pchan.quat);
  }
  return quat;
}

static void BKE_pchan_protected_rotation_quaternion_set(bPoseChannel *pchan, const float quat[4])
{
  if ((pchan->protectflag & OB_LOCK_ROTW) == 0) {
    pchan->quat[0] = quat[0];
  }
  if ((pchan->protectflag & OB_LOCK_ROTX) == 0) {
    pchan->quat[1] = quat[1];
  }
  if ((pchan->protectflag & OB_LOCK_ROTY) == 0) {
    pchan->quat[2] = quat[2];
  }
  if ((pchan->protectflag & OB_LOCK_ROTZ) == 0) {
    pchan->quat[3] = quat[3];
  }
}

static void BKE_pchan_protected_rotation_euler_set(bPoseChannel *pchan, const float euler[3])
{
  if ((pchan->protectflag & OB_LOCK_ROTX) == 0) {
    pchan->eul[0] = euler[0];
  }
  if ((pchan->protectflag & OB_LOCK_ROTY) == 0) {
    pchan->eul[1] = euler[1];
  }
  if ((pchan->protectflag & OB_LOCK_ROTZ) == 0) {
    pchan->eul[2] = euler[2];
  }
}

static void BKE_pchan_protected_rotation_axisangle_set(bPoseChannel *pchan,
                                                const float axis[3],
                                                float angle)
{
  if ((pchan->protectflag & OB_LOCK_ROTX) == 0) {
    pchan->rotAxis[0] = axis[0];
  }
  if ((pchan->protectflag & OB_LOCK_ROTY) == 0) {
    pchan->rotAxis[1] = axis[1];
  }
  if ((pchan->protectflag & OB_LOCK_ROTZ) == 0) {
    pchan->rotAxis[2] = axis[2];
  }
  if ((pchan->protectflag & OB_LOCK_ROTW) == 0) {
    pchan->rotAngle = angle;
  }
}

static void BKE_pchan_protected_location_set(bPoseChannel *pchan, const float location[3])
{
  if ((pchan->protectflag & OB_LOCK_LOCX) == 0) {
    pchan->loc[0] = location[0];
  }
  if ((pchan->protectflag & OB_LOCK_LOCY) == 0) {
    pchan->loc[1] = location[1];
  }
  if ((pchan->protectflag & OB_LOCK_LOCZ) == 0) {
    pchan->loc[2] = location[2];
  }
}

static void BKE_pchan_protected_rotation_set(bPoseChannel *pchan, const float mat[3][3])
{
  switch (pchan->rotmode) {
    case ROT_MODE_QUAT: {
      float quat[4];
      mat3_to_quat(quat, mat);
      BKE_pchan_protected_rotation_quaternion_set(pchan, quat);
      break;
    }
    case ROT_MODE_AXISANGLE:
      float angle, axis[3];
      mat3_to_axis_angle(axis, &angle, mat);
      BKE_pchan_protected_rotation_axisangle_set(pchan, axis, angle);
      break;

    default:
      float euler[3];
      mat3_to_compatible_eulO(euler, pchan->eul, pchan->rotmode, mat);
      BKE_pchan_protected_rotation_euler_set(pchan, euler);
      break;
  }
}

static float4 BKE_object_rot_to_quat(const Object &ob)
{
  float4 quat;
  if (ob.rotmode > 0) {
    eulO_to_quat(quat, ob.rot, ob.rotmode);
  }
  else if (ob.rotmode == ROT_MODE_AXISANGLE) {
    axis_angle_to_quat(quat, ob.rotAxis, ob.rotAngle);
  }
  else {
    /* Normalized quaternion to stay consistent with `BKE_pchan_rot_to_mat3`.  */
    normalize_qt_qt(quat, ob.quat);
  }
  return quat;
}

static void BKE_object_quat_to_rot(Object &ob, const float4 &quat)
{
  switch (ob.rotmode) {
    case ROT_MODE_QUAT:
      normalize_qt_qt(ob.quat, quat);
      break;
    case ROT_MODE_AXISANGLE:
      quat_to_axis_angle(ob.rotAxis, &ob.rotAngle, quat);
      break;
    default: /* euler */
      quat_to_eulO(ob.rot, ob.rotmode, quat);
      break;
  }
}

struct SnapLocalTransform {
  float3 location;
  float4 rotation;
};

using SnapResidual = std::array<double, 6>;

static SnapResidual snap_world_residual(const float4x4 &world, const float4x4 &target)
{
  float current[4], desired_inverse[4], delta[4];
  mat4_to_quat(current, world.ptr());
  mat4_to_quat(desired_inverse, target.ptr());
  invert_qt_normalized(desired_inverse);
  mul_qt_qtqt(delta, current, desired_inverse);
  normalize_qt(delta);
  if (delta[0] < 0.0f) {
    mul_v4_fl(delta, -1.0f);
  }
  const double sine = len_v3(delta + 1);
  const double factor = sine > 1e-8 ? 2.0 * std::atan2(sine, delta[0]) / sine : 2.0;
  const float3 offset = world.location() - target.location();
  return {offset.x, offset.y, offset.z, delta[1] * factor, delta[2] * factor, delta[3] * factor};
}

static bool snap_world_matches(const SnapResidual &residual)
{
  return residual[0] * residual[0] + residual[1] * residual[1] + residual[2] * residual[2] <
             1e-10 &&
         residual[3] * residual[3] + residual[4] * residual[4] + residual[5] * residual[5] < 1e-8;
}

static SnapLocalTransform snap_local_step(const SnapLocalTransform &base, const double step[6])
{
  SnapLocalTransform result = base;
  for (int i = 0; i < 3; i++) {
    result.location[i] += float(step[i]);
  }
  float axis[3] = {float(step[3]), float(step[4]), float(step[5])};
  const float angle = normalize_v3(axis);
  if (angle != 0.0f) {
    float delta[4];
    axis_angle_to_quat(delta, axis, angle);
    mul_qt_qtqt(result.rotation, delta, base.rotation);
    normalize_qt(result.rotation);
  }
  return result;
}

/** Refine local location/rotation against the fully evaluated world result. Scale is fixed.
 * Finite differences include constraint influence, parent transforms, and channel locks. */
template<typename GetLocal, typename SetLocal, typename Evaluate>
static bool snap_world_refine(const float4x4 &target,
                              GetLocal get_local,
                              SetLocal set_local,
                              Evaluate evaluate)
{
  const auto cost = [](const SnapResidual &residual) {
    double value = 0.0;
    for (double component : residual) {
      value += component * component;
    }
    return value;
  };
  double damping = 1e-4;
  for (int iteration = 0; iteration < 24; iteration++) {
    const SnapResidual residual = snap_world_residual(evaluate(), target);
    if (snap_world_matches(residual)) {
      return true;
    }
    const double old_cost = cost(residual);
    if (!std::isfinite(old_cost)) {
      return false;
    }
    const SnapLocalTransform base = get_local();
    double jacobian[6][6];
    for (int column = 0; column < 6; column++) {
      double step[6] = {};
      step[column] = column < 3 ? 1e-3 * std::max(1.0f, std::abs(base.location[column])) :
                                  1e-3;
      set_local(snap_local_step(base, step));
      const SnapResidual perturbed = snap_world_residual(evaluate(), target);
      for (int row = 0; row < 6; row++) {
        jacobian[row][column] = (perturbed[row] - residual[row]) / step[column];
      }
    }
    set_local(base);
    bool improved = false;
    for (int attempt = 0; attempt < 8; attempt++) {
      /* Damped least squares, solved with partial pivoting on the six local degrees of freedom. */
      double system[6][7] = {};
      for (int i = 0; i < 6; i++) {
        for (int j = 0; j < 6; j++) {
          for (int k = 0; k < 6; k++) {
            system[i][j] += jacobian[k][i] * jacobian[k][j];
          }
        }
        system[i][i] += damping * std::max(system[i][i], 1e-6);
        for (int k = 0; k < 6; k++) {
          system[i][6] -= jacobian[k][i] * residual[k];
        }
      }
      for (int column = 0; column < 6; column++) {
        int pivot = column;
        for (int row = column + 1; row < 6; row++) {
          if (std::abs(system[row][column]) > std::abs(system[pivot][column])) {
            pivot = row;
          }
        }
        for (int j = column; j < 7; j++) {
          std::swap(system[column][j], system[pivot][j]);
        }
        const double divisor = system[column][column];
        for (int j = column; j < 7; j++) {
          system[column][j] /= divisor;
        }
        for (int row = 0; row < 6; row++) {
          if (row != column) {
            const double factor = system[row][column];
            for (int j = column; j < 7; j++) {
              system[row][j] -= factor * system[column][j];
            }
          }
        }
      }
      double step[6];
      bool finite = true;
      for (int i = 0; i < 6; i++) {
        step[i] = system[i][6];
        finite &= std::isfinite(step[i]);
      }
      if (!finite) {
        set_local(base);
        return false;
      }
      const double angle = std::sqrt(step[3] * step[3] + step[4] * step[4] + step[5] * step[5]);
      if (angle > 1.0) {
        for (double &component : step) {
          component /= angle;
        }
      }
      set_local(snap_local_step(base, step));
      const SnapResidual candidate = snap_world_residual(evaluate(), target);
      if (cost(candidate) < old_cost) {
        damping = std::max(damping * 0.25, 1e-8);
        improved = true;
        break;
      }
      damping *= 10.0;
      set_local(base);
    }
    if (!improved) {
      return false;
    }
  }
  return snap_world_matches(snap_world_residual(evaluate(), target));
}

/** Snap selected pose bone heads and orientations to a world transform, preserving bone scale. */
static bool snap_pose_to_world_transform(bContext *C,
                                         wmOperator *op,
                                         const float4x4 &target_world,
                                         const bool use_toolsettings)
{
  Scene *scene = CTX_data_scene(C);
  Main *bmain = CTX_data_main(C);
  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
  Vector<Object *> objects = BKE_object_pose_array_get(
      scene, CTX_data_view_layer(C), CTX_wm_view3d(C));
  bool changed = false;
  bool incomplete = false;
  struct PoseBackup {
    Object *object;
    bPoseChannel *channel;
    float3 location, euler, axis;
    float4 quaternion;
    float angle;
  };
  Vector<PoseBackup> backups;

  for (Object *ob : objects) {
    bArmature *arm = reinterpret_cast<bArmature *>(ob->data);
    Vector<bPoseChannel *> channels;
    LISTBASE_FOREACH (bPoseChannel *, pchan, &ob->pose->chanbase) {
      if ((pchan->bone->flag & BONE_SELECTED) &&
          ANIM_bonecoll_is_visible_pchan(arm, pchan))
      {
        channels.append(pchan);
      }
    }
    const auto parent_depth = [](const bPoseChannel *pchan) {
      int depth = 0;
      for (const bPoseChannel *parent = pchan->parent; parent; parent = parent->parent) {
        depth++;
      }
      return depth;
    };
    std::stable_sort(channels.begin(), channels.end(), [&](const auto *a, const auto *b) {
      return parent_depth(a) < parent_depth(b);
    });

    for (bPoseChannel *pchan : channels) {
      backups.append({ob,
                      pchan,
                      float3(pchan->loc),
                      float3(pchan->eul),
                      float3(pchan->rotAxis),
                      float4(pchan->quat),
                      pchan->rotAngle});
      /* Refresh the pose after each parent, including unselected intermediate bones. */
      BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
      Object *ob_eval = DEG_get_evaluated_object(depsgraph, ob);
      bPoseChannel *pchan_eval = BKE_pose_channel_find_name(ob_eval->pose, pchan->name);
      bool use_constraint_inverse = false;
      LISTBASE_FOREACH (const bConstraint *, constraint, &pchan_eval->constraints) {
        if ((constraint->flag & (CONSTRAINT_OFF | CONSTRAINT_DISABLE)) || constraint->enforce == 0.0f) {
          continue;
        }
        /* Full Child Of constraints form an invertible parenting transform. Other constraints
         * can depend on the current owner transform, so their cached delta is not a general inverse. */
        if (constraint->type != CONSTRAINT_TYPE_CHILDOF || constraint->enforce != 1.0f ||
            (static_cast<const bChildOfConstraint *>(constraint->data)->flag & CHILDOF_ALL) !=
                CHILDOF_ALL)
        {
          use_constraint_inverse = false;
          break;
        }
        use_constraint_inverse = true;
      }
      float4x4 unconstrained_world = target_world;
      if (use_constraint_inverse) {
        /* constinv is in world space and includes the evaluated targets and Set Inverse matrix.
         * Remove that transform before converting the requested world matrix to bone channels. */
        mul_m4_m4m4(unconstrained_world.ptr(), pchan_eval->constinv, target_world.ptr());
      }
      float object_inverse[4][4], target_pose[4][4], target_local[4][4];
      if (!invert_m4_m4(object_inverse, ob_eval->object_to_world().ptr())) {
        incomplete = true;
        continue;
      }
      mul_m4_m4m4(target_pose, object_inverse, unconstrained_world.ptr());
      BKE_armature_mat_pose_to_bone(
          pchan_eval, target_pose, target_local);

      float location[3], rotation[3][3], scale[3];
      mat4_to_loc_rot_size(location, rotation, scale, target_local);
      /* Connected heads belong to the parent tail; keep the connection and still rotate. */
      if (!(pchan->bone->flag & BONE_CONNECTED)) {
        if (use_toolsettings) {
          BKE_pchan_protected_location_set(pchan, location);
        }
        else {
          copy_v3_v3(pchan->loc, location);
        }
      }
      if (use_toolsettings) {
        BKE_pchan_protected_rotation_set(pchan, rotation);
      }
      else {
        BKE_pchan_mat3_to_rot(pchan, rotation, true);
      }
      DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
      const auto get_local = [&]() -> SnapLocalTransform {
        return {float3(pchan->loc), BKE_pchan_rot_to_quat(*pchan)};
      };
      const auto set_local = [&](const SnapLocalTransform &state) {
        float rotation_matrix[3][3];
        quat_to_mat3(rotation_matrix, state.rotation);
        if (!(pchan->bone->flag & BONE_CONNECTED)) {
          if (use_toolsettings) {
            BKE_pchan_protected_location_set(pchan, state.location);
          }
          else {
            copy_v3_v3(pchan->loc, state.location);
          }
        }
        if (use_toolsettings) {
          BKE_pchan_protected_rotation_set(pchan, rotation_matrix);
        }
        else {
          BKE_pchan_mat3_to_rot(pchan, rotation_matrix, true);
        }
        DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
      };
      const auto evaluate = [&]() {
        BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
        const Object *evaluated_object = DEG_get_evaluated_object(depsgraph, ob);
        const bPoseChannel *evaluated_channel = BKE_pose_channel_find_name(
            evaluated_object->pose, pchan->name);
        float4x4 world;
        mul_m4_m4m4(
            world.ptr(), evaluated_object->object_to_world().ptr(), evaluated_channel->pose_mat);
        return world;
      };
      incomplete |= !snap_world_refine(target_world, get_local, set_local, evaluate);
      changed = true;
    }

    BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
    Object *ob_eval = DEG_get_evaluated_object(depsgraph, ob);
    for (const bPoseChannel *pchan : channels) {
      const bPoseChannel *pchan_eval = BKE_pose_channel_find_name(ob_eval->pose, pchan->name);
      float world[4][4];
      mul_m4_m4m4(world, ob_eval->object_to_world().ptr(), pchan_eval->pose_mat);
      incomplete |= !snap_world_matches(snap_world_residual(float4x4(world), target_world));
    }
  }
  /* Verify again after all armatures, since a constraint may target another selected rig. */
  BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
  for (const PoseBackup &backup : backups) {
    const Object *evaluated = DEG_get_evaluated_object(depsgraph, backup.object);
    const bPoseChannel *pchan = BKE_pose_channel_find_name(evaluated->pose, backup.channel->name);
    float4x4 world;
    mul_m4_m4m4(world.ptr(), evaluated->object_to_world().ptr(), pchan->pose_mat);
    incomplete |= !snap_world_matches(snap_world_residual(world, target_world));
  }
  if (incomplete) {
    for (const PoseBackup &backup : backups) {
      copy_v3_v3(backup.channel->loc, backup.location);
      copy_v3_v3(backup.channel->eul, backup.euler);
      copy_v3_v3(backup.channel->rotAxis, backup.axis);
      copy_v4_v4(backup.channel->quat, backup.quaternion);
      backup.channel->rotAngle = backup.angle;
      DEG_id_tag_update(&backup.object->id, ID_RECALC_GEOMETRY);
    }
    BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
    BKE_report(op->reports,
               RPT_ERROR,
               "Cannot reach the requested world transform; original pose restored. Check "
               "connected bones, locks, or overriding constraints");
    return false;
  }
  if (changed && use_toolsettings) {
    for (const PoseBackup &backup : backups) {
      for (const char *keying_id : {ANIM_KS_LOCATION_ID, ANIM_KS_ROTATION_ID}) {
        KeyingSet *ks = ANIM_get_keyingset_for_autokeying(scene, keying_id);
        animrig::autokeyframe_pchan(C, scene, backup.object, backup.channel, ks);
      }
    }
  }
  if (changed) {
    WM_event_add_notifier(C, NC_OBJECT | ND_POSE, nullptr);
  }
  return changed;
}

/**
 * Snaps the selection as a whole (use_offset=true) or each selected object to the given location.
 *
 * \param snap_target_global: a location in global space to snap to
 * (eg. 3D cursor or active object).
 * \param use_offset: if the selected objects should maintain their relative offsets
 * and be snapped by the selection pivot point (median, active),
 * or if every object origin should be snapped to the given location.
 */
static float4x4 snap_cursor_matrix(const View3DCursor &cursor)
{
  float4x4 matrix;
  BKE_scene_cursor_to_mat4(&cursor, matrix.ptr());
  return matrix;
}

static bool snap_selected_to_location(bContext *C,
                                      wmOperator *op,
                                      const float snap_target_global[3],
                                      const bool use_offset,
                                      const int pivot_point,
                                      const bool use_toolsettings)
{
  using namespace blender::ed;
  Scene *scene = CTX_data_scene(C);
  Object *obedit = CTX_data_edit_object(C);
  Object *obact = CTX_data_active_object(C);
  View3D *v3d = CTX_wm_view3d(C);
  TransVertStore tvs = {nullptr};
  TransVert *tv;
  float imat[3][3], bmat[3][3];
  float center_global[3];
  float offset_global[3];
  int a;

  const bool use_rotation = op && RNA_struct_find_property(op->ptr, "use_rotation") &&
                            RNA_boolean_get(op->ptr, "use_rotation");
  const View3DCursor *target_orientation_global = use_rotation ? &scene->cursor : nullptr;
  const float3 target_loc_global(snap_target_global);
  if (use_rotation && !use_offset && OBPOSE_FROM_OBACT(obact)) {
    float4x4 target_world = snap_cursor_matrix(*target_orientation_global);
    target_world.location() = target_loc_global;
    return snap_pose_to_world_transform(C, op, target_world, use_toolsettings);
  }

  if (use_offset) {
    if ((pivot_point == V3D_AROUND_ACTIVE) && snap_calc_active_center(C, true, center_global)) {
      /* pass */
    }
    else {
      snap_curs_to_sel_ex(C, pivot_point, center_global);
    }
    sub_v3_v3v3(offset_global, snap_target_global, center_global);
  }

  if (obedit) {
    float snap_target_local[3];
    ViewLayer *view_layer = CTX_data_view_layer(C);
    Vector<Object *> objects = BKE_view_layer_array_from_objects_in_edit_mode_unique_data(
        scene, view_layer, v3d);
    for (const int ob_index : objects.index_range()) {
      obedit = objects[ob_index];

      if (obedit->type == OB_MESH) {
        BMEditMesh *em = BKE_editmesh_from_object(obedit);

        if (em->bm->totvertsel == 0) {
          continue;
        }
      }

      if (blender::ed::object::shape_key_report_if_locked(obedit, op->reports)) {
        continue;
      }

      if (ED_transverts_check_obedit(obedit)) {
        ED_transverts_create_from_obedit(&tvs, obedit, 0);
      }

      if (tvs.transverts_tot != 0) {
        copy_m3_m4(bmat, obedit->object_to_world().ptr());
        invert_m3_m3(imat, bmat);

        /* get the cursor in object space */
        sub_v3_v3v3(snap_target_local, snap_target_global, obedit->object_to_world().location());
        mul_m3_v3(imat, snap_target_local);

        if (use_offset) {
          float offset_local[3];

          mul_v3_m3v3(offset_local, imat, offset_global);

          tv = tvs.transverts;
          for (a = 0; a < tvs.transverts_tot; a++, tv++) {
            add_v3_v3(tv->loc, offset_local);
          }
        }
        else {
          tv = tvs.transverts;
          for (a = 0; a < tvs.transverts_tot; a++, tv++) {
            copy_v3_v3(tv->loc, snap_target_local);
          }
        }
        ED_transverts_update_obedit(&tvs, obedit);
      }
      ED_transverts_free(&tvs);
    }
  }
  else if (OBPOSE_FROM_OBACT(obact)) {
    KeyingSet *ks = ANIM_get_keyingset_for_autokeying(scene, ANIM_KS_LOCATION_ID);
    ViewLayer *view_layer = CTX_data_view_layer(C);
    Vector<Object *> objects = BKE_object_pose_array_get(scene, view_layer, v3d);

    for (Object *ob : objects) {
      bArmature *arm = static_cast<bArmature *>(ob->data);
      float snap_target_local[3];

      invert_m4_m4(ob->runtime->world_to_object.ptr(), ob->object_to_world().ptr());
      mul_v3_m4v3(snap_target_local, ob->world_to_object().ptr(), snap_target_global);

      LISTBASE_FOREACH (bPoseChannel *, pchan, &ob->pose->chanbase) {
        if ((pchan->bone->flag & BONE_SELECTED) && PBONE_VISIBLE(arm, pchan->bone) &&
            /* if the bone has a parent and is connected to the parent,
             * don't do anything - will break chain unless we do auto-ik.
             */
            (pchan->bone->flag & BONE_CONNECTED) == 0)
        {
          pchan->bone->flag |= BONE_TRANSFORM;
        }
        else {
          pchan->bone->flag &= ~BONE_TRANSFORM;
        }
      }

      LISTBASE_FOREACH (bPoseChannel *, pchan, &ob->pose->chanbase) {
        if ((pchan->bone->flag & BONE_TRANSFORM) &&
            /* check that our parents not transformed (if we have one) */
            ((pchan->bone->parent &&
              BKE_armature_bone_flag_test_recursive(pchan->bone->parent, BONE_TRANSFORM)) == 0))
        {
          /* Get position in pchan (pose) space. */
          float cursor_pose[3];

          if (use_offset) {
            mul_v3_m4v3(cursor_pose, ob->object_to_world().ptr(), pchan->pose_mat[3]);
            add_v3_v3(cursor_pose, offset_global);

            mul_m4_v3(ob->world_to_object().ptr(), cursor_pose);
            BKE_armature_loc_pose_to_bone(pchan, cursor_pose, cursor_pose);
          }
          else {
            BKE_armature_loc_pose_to_bone(pchan, snap_target_local, cursor_pose);
          }

          /* copy new position */
          if (use_toolsettings) {
            if ((pchan->protectflag & OB_LOCK_LOCX) == 0) {
              pchan->loc[0] = cursor_pose[0];
            }
            if ((pchan->protectflag & OB_LOCK_LOCY) == 0) {
              pchan->loc[1] = cursor_pose[1];
            }
            if ((pchan->protectflag & OB_LOCK_LOCZ) == 0) {
              pchan->loc[2] = cursor_pose[2];
            }

            /* auto-keyframing */
            blender::animrig::autokeyframe_pchan(C, scene, ob, pchan, ks);
          }
          else {
            copy_v3_v3(pchan->loc, cursor_pose);
          }
        }
      }

      LISTBASE_FOREACH (bPoseChannel *, pchan, &ob->pose->chanbase) {
        pchan->bone->flag &= ~BONE_TRANSFORM;
      }

      ob->pose->flag |= (POSE_LOCKED | POSE_DO_UNLOCK);

      DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
    }
  }
  else {
    KeyingSet *ks = ANIM_get_keyingset_for_autokeying(scene, ANIM_KS_LOCATION_ID);
    Main *bmain = CTX_data_main(C);
    Depsgraph *depsgraph = CTX_data_depsgraph_pointer(C);

    /* Reset flags. */
    for (Object *ob = static_cast<Object *>(bmain->objects.first); ob;
         ob = static_cast<Object *>(ob->id.next))
    {
      ob->flag &= ~OB_DONE;
    }

    /* Build object array, tag objects we're transforming. */
    ViewLayer *view_layer = CTX_data_view_layer(C);
    Vector<Object *> objects;
    {
      FOREACH_SELECTED_EDITABLE_OBJECT_BEGIN (view_layer, v3d, ob) {
        objects.append(ob);
        ob->flag |= OB_DONE;
      }
      FOREACH_SELECTED_EDITABLE_OBJECT_END;
    }

    if (use_rotation && !use_offset) {
      /* Parents must reach their target before converting a child's world target to local space. */
      const auto parent_depth = [](const Object *ob) {
        int depth = 0;
        for (const Object *parent = ob->parent; parent; parent = parent->parent) {
          depth++;
        }
        return depth;
      };
      std::stable_sort(objects.begin(), objects.end(), [&](const Object *a, const Object *b) {
        return parent_depth(a) < parent_depth(b);
      });
    }

    Vector<ObjectTfmProtectedChannels> snap_backups;
    bool world_snap_failed = false;
    if (use_rotation && !use_offset) {
      for (Object *ob : objects) {
        ObjectTfmProtectedChannels backup;
        BKE_object_tfm_protected_backup(ob, &backup);
        snap_backups.append(backup);
      }
    }

    const bool use_transform_skip_children = use_toolsettings &&
                                             (scene->toolsettings->transform_flag &
                                              SCE_XFORM_SKIP_CHILDREN);
    const bool use_transform_data_origin = use_toolsettings &&
                                           (scene->toolsettings->transform_flag &
                                            SCE_XFORM_DATA_ORIGIN);
    object::XFormObjectSkipChild_Container *xcs = nullptr;
    object::XFormObjectData_Container *xds = nullptr;

    if (use_transform_skip_children) {
      BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
      xcs = object::xform_skip_child_container_create();
      object::xform_skip_child_container_item_ensure_from_array(
          xcs, scene, view_layer, objects.data(), objects.size());
    }
    if (use_transform_data_origin) {
      BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
      xds = object::data_xform_container_create();

      /* Initialize the transform data in a separate loop because the depsgraph
       * may be evaluated while setting the locations. */
      for (Object *ob : objects) {
        object::data_xform_container_item_ensure(xds, ob);
      }
    }

    for (Object *ob : objects) {
      if (!(use_rotation && !use_offset) && ob->parent && BKE_object_flag_test_recursive(ob->parent, OB_DONE)) {
        continue;
      }

      if (use_rotation && !use_offset) {
        BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
        Object *ob_eval = DEG_get_evaluated_object(depsgraph, ob);
        const float3 scale_original = float3(ob->scale);
        ObjectTfmProtectedChannels protected_channels;
        BKE_object_tfm_protected_backup(ob, &protected_channels);

        const float4x4 target = snap_cursor_matrix(*target_orientation_global);
        /* Convert world position and rotation together, including parent inverse and deltas. */
        BKE_object_apply_mat4_ex(ob, target.ptr(), ob_eval->parent, ob->parentinv, true);
        copy_v3_v3(ob->scale, scale_original);
        if (use_toolsettings) {
          BKE_object_tfm_protected_restore(ob, &protected_channels, ob->protectflag);
        }
        DEG_id_tag_update(&ob->id, ID_RECALC_TRANSFORM);
        const auto get_local = [&]() -> SnapLocalTransform {
          return {float3(ob->loc), BKE_object_rot_to_quat(*ob)};
        };
        const auto set_local = [&](const SnapLocalTransform &state) {
          ObjectTfmProtectedChannels locked;
          BKE_object_tfm_protected_backup(ob, &locked);
          copy_v3_v3(ob->loc, state.location);
          BKE_object_quat_to_rot(*ob, state.rotation);
          if (use_toolsettings) {
            BKE_object_tfm_protected_restore(ob, &locked, ob->protectflag);
          }
          DEG_id_tag_update(&ob->id, ID_RECALC_TRANSFORM);
        };
        const auto evaluate = [&]() {
          BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
          return DEG_get_evaluated_object(depsgraph, ob)->object_to_world();
        };
        world_snap_failed |= !snap_world_refine(target, get_local, set_local, evaluate);
        continue;
      }

      float cursor_parent[3]; /* parent-relative */

      if (use_offset) {
        add_v3_v3v3(cursor_parent, ob->object_to_world().location(), offset_global);
      }
      else {
        copy_v3_v3(cursor_parent, snap_target_global);
      }

      sub_v3_v3(cursor_parent, ob->object_to_world().location());

      if (ob->parent) {
        float originmat[3][3], parentmat[4][4];
        /* Use the evaluated object here because sometimes
         * `ob->parent->runtime->curve_cache` is required. */
        BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
        Object *ob_eval = DEG_get_evaluated_object(depsgraph, ob);

        BKE_object_get_parent_matrix(ob_eval, ob_eval->parent, parentmat);
        mul_m3_m4m4(originmat, parentmat, ob->parentinv);
        invert_m3_m3(imat, originmat);
        mul_m3_v3(imat, cursor_parent);
      }
      if (use_toolsettings) {
        if ((ob->protectflag & OB_LOCK_LOCX) == 0) {
          ob->loc[0] += cursor_parent[0];
        }
        if ((ob->protectflag & OB_LOCK_LOCY) == 0) {
          ob->loc[1] += cursor_parent[1];
        }
        if ((ob->protectflag & OB_LOCK_LOCZ) == 0) {
          ob->loc[2] += cursor_parent[2];
        }

        /* auto-keyframing */
        blender::animrig::autokeyframe_object(C, scene, ob, ks);
      }
      else {
        add_v3_v3(ob->loc, cursor_parent);
      }

      DEG_id_tag_update(&ob->id, ID_RECALC_TRANSFORM);
    }

    if (use_rotation && !use_offset) {
      BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
      const float4x4 target = snap_cursor_matrix(*target_orientation_global);
      for (Object *ob : objects) {
        world_snap_failed |= !snap_world_matches(
            snap_world_residual(DEG_get_evaluated_object(depsgraph, ob)->object_to_world(), target));
      }
      if (world_snap_failed) {
        for (const int index : objects.index_range()) {
          BKE_object_tfm_protected_restore(objects[index],
                                          &snap_backups[index],
                                          OB_LOCK_LOC | OB_LOCK_ROT | OB_LOCK_SCALE |
                                              OB_LOCK_ROT4D | OB_LOCK_ROTW);
          DEG_id_tag_update(&objects[index]->id, ID_RECALC_TRANSFORM);
        }
        BKE_scene_graph_evaluated_ensure(depsgraph, bmain);
      }
      else if (use_toolsettings) {
        for (Object *ob : objects) {
          for (const char *keying_id : {ANIM_KS_LOCATION_ID, ANIM_KS_ROTATION_ID}) {
            KeyingSet *snap_ks = ANIM_get_keyingset_for_autokeying(scene, keying_id);
            animrig::autokeyframe_object(C, scene, ob, snap_ks);
          }
        }
      }
    }

    if (use_transform_skip_children) {
      object::object_xform_skip_child_container_update_all(xcs, bmain, depsgraph);
      object::object_xform_skip_child_container_destroy(xcs);
    }
    if (use_transform_data_origin) {
      object::data_xform_container_update_all(xds, bmain, depsgraph);
      object::data_xform_container_destroy(xds);
    }
    if (world_snap_failed) {
      BKE_report(op->reports,
                 RPT_ERROR,
                 "Cannot reach the requested world transform; original objects restored. Check "
                 "locks or overriding constraints");
      return false;
    }
  }

  WM_event_add_notifier(C, NC_OBJECT | ND_TRANSFORM, nullptr);

  return true;
}

bool ED_view3d_snap_selected_to_location(bContext *C,
                                         wmOperator *op,
                                         const float snap_target_global[3],
                                         const int pivot_point)
{
  /* These could be passed as arguments if needed. */
  /* Always use pivot point. */
  const bool use_offset = true;
  /* Disable object protected flags & auto-keyframing,
   * so this can be used as a low level function. */
  const bool use_toolsettings = false;
  return snap_selected_to_location(
      C, op, snap_target_global, use_offset, pivot_point, use_toolsettings);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Snap Selection to Cursor Operator
 * \{ */

static int snap_selected_to_cursor_exec(bContext *C, wmOperator *op)
{
  const bool use_offset = RNA_boolean_get(op->ptr, "use_offset");

  Scene *scene = CTX_data_scene(C);

  const float *snap_target_global = scene->cursor.location;
  const int pivot_point = scene->toolsettings->transform_pivot_point;

  if (snap_selected_to_location(C, op, snap_target_global, use_offset, pivot_point, true)) {
    return OPERATOR_FINISHED;
  }
  return OPERATOR_CANCELLED;
}

void VIEW3D_OT_snap_selected_to_cursor(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Snap Selection to Cursor";
  ot->description = "Snap selected item(s) to the 3D cursor";
  ot->idname = "VIEW3D_OT_snap_selected_to_cursor";

  /* api callbacks */
  ot->exec = snap_selected_to_cursor_exec;
  ot->poll = ED_operator_view3d_active;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  /* rna */
  RNA_def_boolean(ot->srna,
                  "use_offset",
                  true,
                  "Offset",
                  "If the selection should be snapped as a whole or by each object center");
  RNA_def_boolean(ot->srna, "use_rotation", false, "World Rotation",
                  "Snap evaluated world location and rotation");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Snap Selection to Active Operator
 * \{ */

/** Snaps each selected object to the location of the active selected object. */
static int snap_selected_to_active_exec(bContext *C, wmOperator *op)
{
  float snap_target_global[3];

  if (snap_calc_active_center(C, false, snap_target_global) == false) {
    BKE_report(op->reports, RPT_ERROR, "No active element found!");
    return OPERATOR_CANCELLED;
  }

  if (!snap_selected_to_location(C, op, snap_target_global, false, -1, true)) {
    return OPERATOR_CANCELLED;
  }
  return OPERATOR_FINISHED;
}

void VIEW3D_OT_snap_selected_to_active(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Snap Selection to Active";
  ot->description = "Snap selected item(s) to the active item";
  ot->idname = "VIEW3D_OT_snap_selected_to_active";

  /* api callbacks */
  ot->exec = snap_selected_to_active_exec;
  ot->poll = ED_operator_view3d_active;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Snap Cursor to Grid Operator
 * \{ */

/** Snaps the 3D cursor location to its nearest point on the grid. */
static int snap_curs_to_grid_exec(bContext *C, wmOperator * /*op*/)
{
  Scene *scene = CTX_data_scene(C);
  ARegion *region = CTX_wm_region(C);
  View3D *v3d = CTX_wm_view3d(C);
  float gridf, *curs;

  gridf = ED_view3d_grid_view_scale(scene, v3d, region, nullptr);
  curs = scene->cursor.location;

  curs[0] = gridf * floorf(0.5f + curs[0] / gridf);
  curs[1] = gridf * floorf(0.5f + curs[1] / gridf);
  curs[2] = gridf * floorf(0.5f + curs[2] / gridf);

  WM_event_add_notifier(C, NC_SPACE | ND_SPACE_VIEW3D, nullptr); /* hrm */
  DEG_id_tag_update(&scene->id, ID_RECALC_SYNC_TO_EVAL);

  return OPERATOR_FINISHED;
}

void VIEW3D_OT_snap_cursor_to_grid(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Snap Cursor to Grid";
  ot->description = "Snap 3D cursor to the nearest grid division";
  ot->idname = "VIEW3D_OT_snap_cursor_to_grid";

  /* api callbacks */
  ot->exec = snap_curs_to_grid_exec;
  ot->poll = ED_operator_region_view3d_active;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Snap Cursor to Selection Operator
 * \{ */

/**
 * Returns the center position of a tracking marker visible on the viewport
 * (useful to snap to).
 */
static void bundle_midpoint(Scene *scene, Object *ob, float r_vec[3])
{
  MovieClip *clip = BKE_object_movieclip_get(scene, ob, false);
  bool ok = false;
  float min[3], max[3], mat[4][4], pos[3], cammat[4][4];

  if (!clip) {
    return;
  }

  MovieTracking *tracking = &clip->tracking;

  copy_m4_m4(cammat, ob->object_to_world().ptr());

  BKE_tracking_get_camera_object_matrix(ob, mat);

  INIT_MINMAX(min, max);

  LISTBASE_FOREACH (MovieTrackingObject *, tracking_object, &tracking->objects) {
    float obmat[4][4];

    if (tracking_object->flag & TRACKING_OBJECT_CAMERA) {
      copy_m4_m4(obmat, mat);
    }
    else {
      float imat[4][4];

      BKE_tracking_camera_get_reconstructed_interpolate(
          tracking, tracking_object, scene->r.cfra, imat);
      invert_m4(imat);

      mul_m4_m4m4(obmat, cammat, imat);
    }

    LISTBASE_FOREACH (const MovieTrackingTrack *, track, &tracking_object->tracks) {
      if ((track->flag & TRACK_HAS_BUNDLE) && TRACK_SELECTED(track)) {
        ok = true;
        mul_v3_m4v3(pos, obmat, track->bundle_pos);
        minmax_v3v3_v3(min, max, pos);
      }
    }
  }

  if (ok) {
    mid_v3_v3v3(r_vec, min, max);
  }
}

/** Snaps the 3D cursor location to the median point of the selection. */
static bool snap_curs_to_sel_ex(bContext *C,
                                const int pivot_point,
                                float r_cursor[3],
                                const bool use_all_pose_objects)
{
  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
  ViewLayer *view_layer_eval = DEG_get_evaluated_view_layer(depsgraph);
  Object *obedit = CTX_data_edit_object(C);
  Scene *scene = CTX_data_scene(C);
  View3D *v3d = CTX_wm_view3d(C);
  TransVertStore tvs = {nullptr};
  TransVert *tv;
  float bmat[3][3], vec[3], min[3], max[3], centroid[3];
  int count = 0;

  INIT_MINMAX(min, max);
  zero_v3(centroid);

  if (obedit) {
    ViewLayer *view_layer = CTX_data_view_layer(C);
    Vector<Object *> objects = BKE_view_layer_array_from_objects_in_edit_mode_unique_data(
        scene, view_layer, CTX_wm_view3d(C));
    for (const int ob_index : objects.index_range()) {
      obedit = objects[ob_index];

      /* We can do that quick check for meshes only... */
      if (obedit->type == OB_MESH) {
        BMEditMesh *em = BKE_editmesh_from_object(obedit);

        if (em->bm->totvertsel == 0) {
          continue;
        }
      }

      if (ED_transverts_check_obedit(obedit)) {
        ED_transverts_create_from_obedit(&tvs, obedit, TM_ALL_JOINTS | TM_SKIP_HANDLES);
      }

      count += tvs.transverts_tot;
      if (tvs.transverts_tot != 0) {
        Object *obedit_eval = DEG_get_evaluated_object(depsgraph, obedit);
        copy_m3_m4(bmat, obedit_eval->object_to_world().ptr());

        tv = tvs.transverts;
        for (int i = 0; i < tvs.transverts_tot; i++, tv++) {
          copy_v3_v3(vec, tv->loc);
          mul_m3_v3(bmat, vec);
          add_v3_v3(vec, obedit_eval->object_to_world().location());
          add_v3_v3(centroid, vec);
          minmax_v3v3_v3(min, max, vec);
        }
      }
      ED_transverts_free(&tvs);
    }
  }
  else {
    Object *obact = CTX_data_active_object(C);

    if (obact && (obact->mode & OB_MODE_POSE)) {
      Vector<Object *> objects;
      if (use_all_pose_objects) {
        objects = BKE_object_pose_array_get(scene, CTX_data_view_layer(C), v3d);
      }
      else { objects.append(obact); }
      for (Object *ob : objects) {
        Object *ob_eval = DEG_get_evaluated_object(depsgraph, ob);
        bArmature *arm = static_cast<bArmature *>(ob_eval->data);
        LISTBASE_FOREACH (bPoseChannel *, pchan, &ob_eval->pose->chanbase) {
          if ((pchan->bone->flag & BONE_SELECTED) && ANIM_bonecoll_is_visible_pchan(arm, pchan)) {
            copy_v3_v3(vec, pchan->pose_head);
            mul_m4_v3(ob_eval->object_to_world().ptr(), vec);
            add_v3_v3(centroid, vec); minmax_v3v3_v3(min, max, vec); count++;
          }
        }
      }
    }
    else {
      FOREACH_SELECTED_OBJECT_BEGIN (view_layer_eval, v3d, ob_eval) {
        copy_v3_v3(vec, ob_eval->object_to_world().location());

        /* special case for camera -- snap to bundles */
        if (ob_eval->type == OB_CAMERA) {
          /* snap to bundles should happen only when bundles are visible */
          if (v3d->flag2 & V3D_SHOW_RECONSTRUCTION) {
            bundle_midpoint(scene, DEG_get_original_object(ob_eval), vec);
          }
        }

        add_v3_v3(centroid, vec);
        minmax_v3v3_v3(min, max, vec);
        count++;
      }
      FOREACH_SELECTED_OBJECT_END;
    }
  }

  if (count == 0) {
    return false;
  }

  if (pivot_point == V3D_AROUND_CENTER_BOUNDS) {
    mid_v3_v3v3(r_cursor, min, max);
  }
  else {
    mul_v3_fl(centroid, 1.0f / float(count));
    copy_v3_v3(r_cursor, centroid);
  }
  return true;
}

static int snap_curs_to_sel_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);
  const bool use_rotation = RNA_boolean_get(op->ptr, "use_rotation");
  Object *ob = CTX_data_active_object(C);
  const Base *base = CTX_data_active_base(C);
  const bool is_pose = CTX_data_mode_enum(C) == CTX_MODE_POSE;
  const bPoseChannel *pchan = is_pose ? CTX_data_active_pose_bone(C) : nullptr;
  const bool active_selected = is_pose ? (pchan && (pchan->bone->flag & BONE_SELECTED)) :
                                        (CTX_data_mode_enum(C) == CTX_MODE_OBJECT && base &&
                                         (base->flag & BASE_SELECTED));
  if (use_rotation && (ob == nullptr || !active_selected)) {
    BKE_report(op->reports,
               RPT_ERROR,
               "Select an active object or pose bone to copy world rotation");
    return OPERATOR_CANCELLED;
  }

  const int pivot_point = scene->toolsettings->transform_pivot_point;
  if (snap_curs_to_sel_ex(C, pivot_point, scene->cursor.location, use_rotation && is_pose)) {
    if (use_rotation) {
      Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
      const Object *ob_eval = DEG_get_evaluated_object(depsgraph, ob);
      float4x4 world = ob_eval->object_to_world();
      if (is_pose) {
        const bPoseChannel *pchan_eval = BKE_pose_channel_find_name(ob_eval->pose, pchan->name);
        mul_m4_m4m4(world.ptr(), ob_eval->object_to_world().ptr(), pchan_eval->pose_mat);
      }
      math::Quaternion rotation;
      mat4_to_quat(&rotation.w, world.ptr());
      BKE_scene_cursor_quat_to_rot(&scene->cursor, &rotation.w, false);
    }
    WM_event_add_notifier(C, NC_SPACE | ND_SPACE_VIEW3D, nullptr);
    DEG_id_tag_update(&scene->id, ID_RECALC_SYNC_TO_EVAL);

    return OPERATOR_FINISHED;
  }
  return OPERATOR_CANCELLED;
}

void VIEW3D_OT_snap_cursor_to_selected(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Snap Cursor to Selected";
  ot->description = "Snap 3D cursor to the middle of the selected item(s)";
  ot->idname = "VIEW3D_OT_snap_cursor_to_selected";

  /* api callbacks */
  ot->exec = snap_curs_to_sel_exec;
  ot->poll = ED_operator_view3d_active;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
  RNA_def_boolean(ot->srna, "use_rotation", false, "World Rotation",
                  "Snap evaluated world location and rotation");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Snap Cursor to Active Operator
 * \{ */

/**
 * Calculates the center position of the active object in global space.
 *
 * NOTE: this could be exported to be a generic function.
 * see: #calculateCenterActive
 */
static bool snap_calc_active_center(bContext *C, const bool select_only, float r_center[3])
{
  Object *ob = CTX_data_active_object(C);
  if (ob == nullptr) {
    return false;
  }
  return blender::ed::object::calc_active_center(ob, select_only, r_center);
}

static int snap_curs_to_active_exec(bContext *C, wmOperator * /*op*/)
{
  Scene *scene = CTX_data_scene(C);

  if (snap_calc_active_center(C, false, scene->cursor.location)) {
    WM_event_add_notifier(C, NC_SPACE | ND_SPACE_VIEW3D, nullptr);
    DEG_id_tag_update(&scene->id, ID_RECALC_SYNC_TO_EVAL);

    return OPERATOR_FINISHED;
  }
  return OPERATOR_CANCELLED;
}

void VIEW3D_OT_snap_cursor_to_active(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Snap Cursor to Active";
  ot->description = "Snap 3D cursor to the active item";
  ot->idname = "VIEW3D_OT_snap_cursor_to_active";

  /* api callbacks */
  ot->exec = snap_curs_to_active_exec;
  ot->poll = ED_operator_view3d_active;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Snap Cursor to Center Operator
 * \{ */

/** Snaps the 3D cursor location to the origin and clears cursor rotation. */
static int snap_curs_to_center_exec(bContext *C, wmOperator * /*op*/)
{
  Scene *scene = CTX_data_scene(C);
  float mat3[3][3];
  unit_m3(mat3);

  zero_v3(scene->cursor.location);
  BKE_scene_cursor_mat3_to_rot(&scene->cursor, mat3, false);

  DEG_id_tag_update(&scene->id, ID_RECALC_SYNC_TO_EVAL);

  WM_event_add_notifier(C, NC_SPACE | ND_SPACE_VIEW3D, nullptr);
  return OPERATOR_FINISHED;
}

void VIEW3D_OT_snap_cursor_to_center(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Snap Cursor to World Origin";
  ot->description = "Snap 3D cursor to the world origin";
  ot->idname = "VIEW3D_OT_snap_cursor_to_center";

  /* api callbacks */
  ot->exec = snap_curs_to_center_exec;
  ot->poll = ED_operator_view3d_active;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Min/Max Object Vertices Utility
 * \{ */

static std::optional<blender::Bounds<blender::float3>> bounds_min_max_with_transform(
    const blender::float4x4 &transform,
    const blender::Span<blender::float3> positions,
    const blender::IndexMask &mask)
{
  using namespace blender;
  if (mask.is_empty()) {
    return std::nullopt;
  }
  return threading::parallel_reduce(
      mask.index_range(),
      1024,
      Bounds<float3>(math::transform_point(transform, positions.first())),
      [&](const IndexRange range, Bounds<float3> init) {
        mask.slice(range).foreach_index([&](const int i) {
          math::min_max(math::transform_point(transform, positions[i]), init.min, init.max);
        });
        return init;
      },
      [](const Bounds<float3> &a, const Bounds<float3> &b) { return bounds::merge(a, b); });
}

bool ED_view3d_minmax_verts(Object *obedit, float r_min[3], float r_max[3])
{
  using namespace blender;
  using namespace blender::ed;
  TransVertStore tvs = {nullptr};
  TransVert *tv;
  float centroid[3], vec[3], bmat[3][3];

  /* Metaballs are an exception. */
  if (obedit->type == OB_MBALL) {
    float ob_min[3], ob_max[3];
    bool changed;

    changed = BKE_mball_minmax_ex(static_cast<const MetaBall *>(obedit->data),
                                  ob_min,
                                  ob_max,
                                  obedit->object_to_world().ptr(),
                                  SELECT);
    if (changed) {
      minmax_v3v3_v3(r_min, r_max, ob_min);
      minmax_v3v3_v3(r_min, r_max, ob_max);
    }
    return changed;
  }
  if (obedit->type == OB_CURVES) {
    const Object &ob_orig = *DEG_get_original_object(obedit);
    const Curves &curves_id = *static_cast<const Curves *>(ob_orig.data);
    const bke::CurvesGeometry &curves = curves_id.geometry.wrap();

    IndexMaskMemory memory;
    const IndexMask mask = curves::retrieve_selected_points(curves, memory);

    const bke::crazyspace::GeometryDeformation deformation =
        bke::crazyspace::get_evaluated_curves_deformation(obedit, ob_orig);

    const std::optional<Bounds<float3>> curves_bounds = bounds_min_max_with_transform(
        obedit->object_to_world(), deformation.positions, mask);

    if (curves_bounds) {
      minmax_v3v3_v3(r_min, r_max, curves_bounds->min);
      minmax_v3v3_v3(r_min, r_max, curves_bounds->max);
      return true;
    }
    return false;
  }

  if (ED_transverts_check_obedit(obedit)) {
    ED_transverts_create_from_obedit(&tvs, obedit, TM_ALL_JOINTS | TM_CALC_MAPLOC);
  }

  if (tvs.transverts_tot == 0) {
    return false;
  }

  copy_m3_m4(bmat, obedit->object_to_world().ptr());

  tv = tvs.transverts;
  for (int a = 0; a < tvs.transverts_tot; a++, tv++) {
    copy_v3_v3(vec, (tv->flag & TX_VERT_USE_MAPLOC) ? tv->maploc : tv->loc);
    mul_m3_v3(bmat, vec);
    add_v3_v3(vec, obedit->object_to_world().location());
    add_v3_v3(centroid, vec);
    minmax_v3v3_v3(r_min, r_max, vec);
  }

  ED_transverts_free(&tvs);

  return true;
}

/** \} */
