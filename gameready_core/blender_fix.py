# GameReady: applies the standard fixes to a model file. Runs inside Blender, started by gameready_fix.py.
#
#   blender -b --factory-startup -P blender_fix.py -- MODEL RESULT_JSON TARGETS_JSON OUT_GLB OUT_JSON
#
# Fixes only what the check marked fixable in RESULT_JSON, and writes a new .glb. MODEL is never changed.
import bpy, json, os, sys, traceback
from mathutils import Matrix

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fixes  # noqa: E402

PATH, RESULT, TARGETS, OUT_GLB, OUT_JSON = sys.argv[sys.argv.index("--") + 1:][:5]


def open_model(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif hasattr(bpy.ops.wm, "obj_import") and bpy.app.version >= (3, 3, 0):
        bpy.ops.wm.obj_import(filepath=path)
    else:
        bpy.ops.import_scene.obj(filepath=path)


def export(objs, path):
    for o in bpy.context.view_layer.objects:
        o.select_set(o in objs)
    bpy.context.view_layer.objects.active = objs[0]
    base = dict(filepath=path, export_format="GLB", use_selection=True, export_animations=True)
    try:                                    # 4.x: export every action; 3.x does by default
        bpy.ops.export_scene.gltf(export_animation_mode="ACTIONS", **base)
    except TypeError:
        bpy.ops.export_scene.gltf(**base)


def curve_sets(act):
    """The places an action keeps its curves (they moved in Blender 4.4, and act.fcurves went in 5.0)."""
    out = [bag.fcurves for layer in getattr(act, "layers", []) for strip in layer.strips
           for bag in getattr(strip, "channelbags", [])]
    return out or ([act.fcurves] if hasattr(act, "fcurves") else [])


def free_objects(objs):
    """FBX files repeat each object's fixed place and size as animation, which would undo a size or origin
    fix when the animation plays. Drop those curves. Returns True if some object really does move."""
    moving = False
    for act in bpy.data.actions:
        for curves in curve_sets(act):
            for fc in list(curves):
                if fc.data_path not in ("location", "scale", "rotation_euler", "rotation_quaternion", "rotation_axis_angle"):
                    continue
                vals = [k.co[1] for k in fc.keyframe_points]
                now = [getattr(o, fc.data_path)[fc.array_index] for o in objs
                       if fc.array_index < len(getattr(o, fc.data_path))]
                if vals and any(max(abs(v - n) for v in vals) <= 1e-4 * max(1.0, abs(n)) for n in now):
                    curves.remove(fc)
                else:
                    moving = True
    return moving


def main():
    with open(RESULT, encoding="utf-8") as f:
        fixable = json.load(f).get("fixable", {})
    with open(TARGETS, encoding="utf-8") as f:
        cfg = json.load(f).get("fixes", {})
    open_model(PATH)
    ctx = bpy.context
    arms = [o for o in ctx.scene.objects if o.type == "ARMATURE"]
    shapes = {pb.custom_shape for a in arms for pb in a.pose.bones if pb.custom_shape}   # importer's bone pictures
    objs = [o for o in ctx.scene.objects if o not in shapes]
    for o in objs:                          # a mesh shared by several objects can't be simplified
        if o.type == "MESH" and o.data.users > 1:
            o.data = o.data.copy()
    done = []
    if ("size" in fixable or "origin" in fixable) and free_objects(objs):
        fixable = {k: v for k, v in fixable.items() if k not in ("size", "origin")}
        done.append("Left the size and origin alone: an animation moves the whole object, so they need fixing by hand.")
    for kind in fixes.ORDER:
        if kind in fixable:
            done.append(fixes.FIXES[kind][1](ctx, objs, fixable[kind], cfg))
    if "origin" in fixable and arms:        # a file loads at 0,0,0: stand the character on the floor
        down = Matrix.Translation((0.0, 0.0, -arms[0].matrix_world.translation.z))
        for o in [o for o in objs if o.parent is None]:
            o.matrix_world = down @ o.matrix_world
        ctx.view_layer.update()
        done.append("Stood the model on the floor (feet at height 0).")
    export(objs, OUT_GLB)
    return {"done": done}


try:
    out = main()
except Exception as e:
    traceback.print_exc()
    out = {"error": str(e)}
with open(OUT_JSON, "w", encoding="utf-8") as f:
    json.dump(out, f)
