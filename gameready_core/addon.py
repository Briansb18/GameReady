# GameReady Blender add-on: View3D > Sidebar (N) > GameReady.
#
# "Check model" exports the selected model (with its skeleton and animations) to a temporary .glb and
# checks it in a background copy of Blender, running the same blender_check.py as the command line.
# So the add-on and the command line give identical results, the open scene is never changed, and
# Blender stays usable while the check runs.
import json, os, re, shutil, subprocess, sys, tempfile, textwrap, time

import bpy
import bpy.utils.previews
from bpy.props import BoolProperty, EnumProperty, IntProperty, PointerProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from . import fixes, report

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK_PY = os.path.join(HERE, "blender_check.py")
DEFAULT_TARGETS = os.path.join(HERE, "targets.json")
ICONS = {"PASS": "CHECKMARK", "WARN": "ERROR", "FAIL": "CANCEL", "INFO": "INFO", "SKIP": "RADIOBUT_OFF", "ERROR": "CANCEL"}
VERDICT = {"PASS": "Game-ready", "WARN": "Usable, worth fixing", "FAIL": "Not game-ready yet", "ERROR": "Could not check"}

FROM_FIX = [False]           # True while a Fix button re-runs the check
JOB = {}                     # the running check: proc, start, outdir, name, mode, scene, tmp, log
_cache = {"key": None, "data": None}
_previews = None
_target_items = []           # Blender needs a lasting reference to dynamic enum items


# ---------------------------------------------------------------- settings
def prefs(context=None):
    a = (context or bpy.context).preferences.addons.get(__package__)
    return a.preferences if a else None


def targets_path(context=None):
    p = prefs(context)
    if p and p.settings_file:
        path = bpy.path.abspath(p.settings_file)
        if os.path.isfile(path):
            return path
    return DEFAULT_TARGETS


def load_cfg(context=None):
    with open(targets_path(context), encoding="utf-8") as f:
        return json.load(f)


def target_items(self, context):
    global _target_items
    try:
        cfg = load_cfg(context)
    except Exception:
        cfg = {"targets": {"pc": {"label": "PC / console"}}}
    _target_items = [(k, v.get("label", k), "Grade against the %s budgets in the settings file" % v.get("label", k))
                     for k, v in cfg["targets"].items()]
    return _target_items


def default_target_index():
    try:
        with open(DEFAULT_TARGETS, encoding="utf-8") as f:
            cfg = json.load(f)
        return list(cfg["targets"]).index(cfg.get("default_target", "pc"))
    except Exception:
        return 0


def reports_root(context):
    p = prefs(context)
    root = bpy.path.abspath(p.reports_dir) if p and p.reports_dir else os.path.join(tempfile.gettempdir(), "GameReady")
    os.makedirs(root, exist_ok=True)
    open(os.path.join(root, ".gdignore"), "w").close()   # keep Godot from importing report pictures
    return root


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_") or "model"


def redraw():
    wm = bpy.context.window_manager
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# ---------------------------------------------------------------- export the model from the scene
def gather_objects(context, selected_only):
    visible = [o for o in context.view_layer.objects if o.visible_get()]
    if selected_only and context.selected_objects:
        base = list(context.selected_objects)
    else:
        base = [o for o in visible if o.type in {"MESH", "ARMATURE"}]
    out = set(o for o in base if o.type in {"MESH", "ARMATURE"})
    for o in list(out):                   # add the skeleton of a selected mesh
        if o.type == "MESH":
            for m in o.modifiers:
                if m.type == "ARMATURE" and m.object:
                    out.add(m.object)
        p = o.parent
        while p:
            if p.type == "ARMATURE":
                out.add(p)
            p = p.parent
    arms = set(o for o in out if o.type == "ARMATURE")
    for o in visible:                     # and every mesh skinned to a selected skeleton
        if o.type == "MESH" and (o.parent in arms or any(m.type == "ARMATURE" and m.object in arms for m in o.modifiers)):
            out.add(o)
    return [o for o in out if o.visible_get()]


def export_glb(context, objs, path):
    vl = context.view_layer
    prev_sel = list(context.selected_objects)
    prev_active = vl.objects.active
    prev_mode = context.mode
    if prev_mode != "OBJECT" and prev_active:
        bpy.ops.object.mode_set(mode="OBJECT")
    try:
        for o in vl.objects:
            if o.visible_get():
                o.select_set(o in objs)
        vl.objects.active = next((o for o in objs if o.type == "ARMATURE"), objs[0])
        base = dict(filepath=path, export_format="GLB", use_selection=True, export_animations=True)
        last = None
        for extra in ({"export_animation_mode": "ACTIONS"}, {}):   # 4.x: export every action; 3.x does by default
            try:
                bpy.ops.export_scene.gltf(**base, **extra)
                return
            except TypeError as e:          # option not known in this Blender
                last = e
        raise last
    finally:
        for o in vl.objects:
            if o.visible_get():
                o.select_set(o in prev_sel)
        vl.objects.active = prev_active
        if prev_mode == "POSE" and prev_active and prev_active.type == "ARMATURE":
            bpy.ops.object.mode_set(mode="POSE")


# ---------------------------------------------------------------- run a check in the background
def start_job(context, model_path, name, mode, tmp=None):
    s = context.scene.gameready
    root = reports_root(context)
    outdir = os.path.join(root, safe_name(name))
    if os.path.isdir(outdir):
        for f in os.listdir(outdir):
            if f.endswith(".png") or f in ("result.json", "report.html", "check.log"):
                try:
                    os.remove(os.path.join(outdir, f))
                except OSError:                # another Blender is checking a model with the same name
                    outdir = "%s_%d" % (outdir, os.getpid())
                    break
    os.makedirs(outdir, exist_ok=True)
    p = prefs(context)
    frames = str(p.frames) if p and p.frames else ""
    cmd = [bpy.app.binary_path, "-b", "--factory-startup", "-P", CHECK_PY, "--",
           model_path, outdir, targets_path(context), s.target, frames]
    env = dict(os.environ)
    env["GAMEREADY_FPS"] = "%g" % (context.scene.render.fps / max(1e-6, context.scene.render.fps_base))
    log = open(os.path.join(outdir, "check.log"), "w", encoding="utf-8", errors="replace")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, creationflags=flags)
    JOB.clear()
    JOB.update(proc=proc, start=time.time(), outdir=outdir, name=name, mode=mode,
               scene=context.scene.name, tmp=tmp, log=log)
    s.message = ""
    if not bpy.app.timers.is_registered(poll_job):
        bpy.app.timers.register(poll_job, first_interval=0.5)


def poll_job():
    proc = JOB.get("proc")
    if proc is None:
        return None
    redraw()
    if proc.poll() is None:
        return 0.5
    finish_job()
    return None


def finish_job():
    JOB["log"].close()
    scene = bpy.data.scenes.get(JOB["scene"])
    result = os.path.join(JOB["outdir"], "result.json")
    if scene is not None:
        s = scene.gameready
        if JOB.get("cancelled"):
            s.message = "Check cancelled."
        elif os.path.exists(result):
            if JOB.get("objs"):
                add_scene_influences(result, JOB["objs"])
            path, r = report.write_report(JOB["outdir"])
            s.report = path
            s.source = JOB["mode"]
            s.message = ""
        else:
            s.message = "The check stopped before finishing. Details: %s" % os.path.join(JOB["outdir"], "check.log")
    if JOB.get("tmp"):
        shutil.rmtree(JOB["tmp"], ignore_errors=True)
    JOB.clear()
    _cache["key"] = None
    redraw()


def add_scene_influences(result, names):
    """The .glb export keeps only the 4 strongest bones per vertex, so the check can't see more.
    Count them in the scene itself, and flag them as the command line does for FBX files."""
    try:
        with open(result, encoding="utf-8") as f:
            r = json.load(f)
        n = load_cfg()["targets"][r["target"]]["influences"]
        objs = [bpy.data.objects[x] for x in names if x in bpy.data.objects]
        over, mx = fixes.count_over(objs, n)
        if not over:
            return
        rig = next((c for c in r["checks"] if c["id"] == "rig"), None)
        if rig is None or rig["grade"] == "SKIP":
            return
        what = "vertices weighted to more than %d bones" % n
        if what not in rig["summary"]:
            rig["summary"] = what if rig["summary"] == "skeleton looks healthy" else rig["summary"] + ", " + what
            rig["details"].append("In the scene: %s vertices with more than %d bones (max %d). A .glb export keeps the strongest %d; FBX keeps them all." % (format(over, ","), n, mx, n))
            tip = "Limit weights to %d bones per vertex (Weight Paint > Weights > Limit Total), or the engine drops the extra and the skin shifts." % n
            rig["fix"] = ((rig.get("fix") or "") + " " + tip).strip()
            if rig["grade"] == "PASS":
                rig["grade"] = "WARN"
        r.setdefault("fixable", {})["influences"] = n
        rank = {"PASS": 0, "WARN": 1, "FAIL": 2}
        if r.get("overall") in rank and rank[rig["grade"]] > rank[r["overall"]]:
            r["overall"] = rig["grade"]
        with open(result, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=1)
    except Exception as e:
        print("GameReady: couldn't count bone weights in the scene:", e)


def load_result(s):
    if not s.report:
        return None
    path = os.path.join(os.path.dirname(bpy.path.abspath(s.report)), "result.json")
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return None
    if _cache["key"] != key:
        with open(path, encoding="utf-8") as f:
            _cache["data"] = json.load(f)
        _cache["key"] = key
    return _cache["data"]


def heat_preview(r, outdir):
    """The heat map of the worst animation, loaded as a panel picture."""
    heat = r.get("images", {}).get("heatmaps", [])
    if not heat or _previews is None:
        return None
    flagged = [h for h in heat if h["grade"] != "PASS"] or heat
    path = os.path.join(outdir, flagged[0]["files"][0])
    if not os.path.exists(path):
        return None
    key = "%s|%s" % (path, os.path.getmtime(path))
    if key not in _previews:
        _previews.load(key, path, "IMAGE")
    return _previews[key].icon_id


# ---------------------------------------------------------------- operators
class GAMEREADY_OT_check(bpy.types.Operator):
    bl_idname = "gameready.check"
    bl_label = "Check model"
    bl_description = "Check the selected model (with its skeleton and animations), or the whole scene if nothing is selected"

    def execute(self, context):
        if JOB:
            self.report({"WARNING"}, "A check is already running")
            return {"CANCELLED"}
        s = context.scene.gameready
        if not FROM_FIX[0]:
            s.last_fix = ""
        objs = gather_objects(context, s.selected_only)
        if not any(o.type == "MESH" for o in objs):
            self.report({"ERROR"}, "Nothing to check: select a mesh or a skeleton")
            return {"CANCELLED"}
        if bpy.data.filepath:
            name = os.path.splitext(os.path.basename(bpy.data.filepath))[0]
        else:
            name = "untitled"
        main = next((o for o in objs if o.type == "ARMATURE"), next(o for o in objs if o.type == "MESH"))
        name = "%s_%s" % (name, main.name)
        tmp = tempfile.mkdtemp(prefix="gameready_")
        glb = os.path.join(tmp, safe_name(name) + ".glb")
        try:
            export_glb(context, objs, glb)
        except Exception as e:
            shutil.rmtree(tmp, ignore_errors=True)
            self.report({"ERROR"}, "Could not export the model: %s" % e)
            return {"CANCELLED"}
        start_job(context, glb, name, "scene", tmp)
        JOB["objs"] = [o.name for o in objs]
        return {"FINISHED"}


class GAMEREADY_OT_check_file(bpy.types.Operator, ImportHelper):
    bl_idname = "gameready.check_file"
    bl_label = "Check a file"
    bl_description = "Check a .glb, .gltf, .fbx or .obj file without opening it"
    filter_glob: StringProperty(default="*.glb;*.gltf;*.fbx;*.obj", options={"HIDDEN"})

    def execute(self, context):
        if JOB:
            self.report({"WARNING"}, "A check is already running")
            return {"CANCELLED"}
        if not os.path.isfile(self.filepath):
            self.report({"ERROR"}, "Pick a model file")
            return {"CANCELLED"}
        name = os.path.splitext(os.path.basename(self.filepath))[0]
        start_job(context, self.filepath, name, "file")
        return {"FINISHED"}


class GAMEREADY_OT_cancel(bpy.types.Operator):
    bl_idname = "gameready.cancel"
    bl_label = "Cancel"
    bl_description = "Stop the running check"

    def execute(self, context):
        if JOB.get("proc"):
            JOB["cancelled"] = True
            JOB["proc"].terminate()
        return {"FINISHED"}


class GAMEREADY_OT_open_report(bpy.types.Operator):
    bl_idname = "gameready.open_report"
    bl_label = "Open full report"
    bl_description = "Open the full report, with heat maps and every detail, in your web browser"

    def execute(self, context):
        path = bpy.path.abspath(context.scene.gameready.report)
        if not os.path.exists(path):
            self.report({"ERROR"}, "The report file is gone. Run the check again")
            return {"CANCELLED"}
        bpy.ops.wm.url_open(url="file:///" + path.replace("\\", "/"))
        return {"FINISHED"}


def action_fcurves(act):
    try:
        return list(act.fcurves)
    except Exception:
        out = []
        try:
            for layer in act.layers:
                for strip in layer.strips:
                    for cb in strip.channelbags:
                        out += list(cb.fcurves)
        except Exception:
            pass
        return out


class GAMEREADY_OT_show_frame(bpy.types.Operator):
    bl_idname = "gameready.show_frame"
    bl_label = "Show this frame"
    bl_description = "Play this animation on the model and jump to its worst frame, so you can see the stretch in the viewport"
    animation: StringProperty()
    frame: IntProperty()

    def execute(self, context):
        want = self.animation.split(" / ")[-1]
        for arm in (o for o in context.scene.objects if o.type == "ARMATURE"):
            bones = set(b.name for b in arm.data.bones)
            for act in bpy.data.actions:
                n = act.name
                if n != want and n.replace("_" + arm.name, "") != want and n.replace(arm.name + "|", "") != want:
                    continue
                if not any(fc.data_path.startswith('pose.bones["') and fc.data_path.split('"')[1] in bones for fc in action_fcurves(act)):
                    continue
                ad = arm.animation_data or arm.animation_data_create()
                ad.action = act
                if hasattr(ad, "action_slot") and getattr(ad, "action_slot", None) is None:
                    try:
                        if act.slots:
                            ad.action_slot = act.slots[0]
                    except Exception:
                        pass
                context.scene.frame_set(self.frame)
                self.report({"INFO"}, "Showing %s at frame %d (worst stretch)" % (want, self.frame))
                return {"FINISHED"}
        self.report({"WARNING"}, "Couldn't find the animation '%s' on a skeleton in this scene" % want)
        return {"CANCELLED"}


# ---------------------------------------------------------------- fixes
class GAMEREADY_OT_fix(bpy.types.Operator):
    bl_idname = "gameready.fix"
    bl_label = "Fix"
    bl_options = {"REGISTER", "UNDO"}
    kind: StringProperty()

    @classmethod
    def description(cls, context, props):
        f = fixes.FIXES.get(props.kind)
        return (f[2] + ". Works on a copy: your original is hidden, not changed") if f else "Fix"

    def execute(self, context):
        if JOB:
            self.report({"WARNING"}, "Wait for the check to finish")
            return {"CANCELLED"}
        s = context.scene.gameready
        r = load_result(s)
        fx = (r or {}).get("fixable", {}).get(self.kind)
        if fx is None or self.kind not in fixes.FIXES:
            self.report({"ERROR"}, "Nothing to fix: check the model first")
            return {"CANCELLED"}
        objs = gather_objects(context, s.selected_only)
        if not any(o.type == "MESH" for o in objs):
            self.report({"ERROR"}, "Select the model you checked")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        made = ""
        if not fixes.is_copy(objs):
            objs = fixes.make_copy(context, objs)
            made = "Made a copy in the \"%s\" collection (your original is hidden). " % fixes.COLLECTION
        try:
            msg = fixes.FIXES[self.kind][1](context, objs, fx, load_cfg(context).get("fixes", {}))
        except Exception as e:
            self.report({"ERROR"}, "The fix failed: %s" % e)
            s.last_fix = "The fix failed: %s" % e
            return {"CANCELLED"}
        s.last_fix = made + msg + " Checking again..."
        self.report({"INFO"}, msg)
        FROM_FIX[0] = True
        try:
            bpy.ops.gameready.check()        # re-check the copy so the panel shows the new state
        finally:
            FROM_FIX[0] = False
        return {"FINISHED"}


class GAMEREADY_PT_fixes(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GameReady"
    bl_label = "Fix it"
    bl_parent_id = "GAMEREADY_PT_results"

    @classmethod
    def poll(cls, context):
        s = context.scene.gameready
        r = load_result(s)
        return bool(r and (r.get("fixable") or s.last_fix) and s.source == "scene")

    def draw(self, context):
        L = self.layout
        s = context.scene.gameready
        r = load_result(s)
        fx = r.get("fixable", {})
        if s.last_fix:
            wrapped(L.box(), s.last_fix.replace(" Checking again...", "") if not JOB else s.last_fix, context, icon="MODIFIER", boxed=True)
        if not fx:
            L.label(text="Nothing left that a button can fix.", icon="CHECKMARK")
            return
        wrapped(L, "Each fix works on a copy of your model. Ctrl+Z undoes it.", context, icon="INFO")
        col = L.column(align=True)
        col.scale_y = 1.2
        for k in fixes.ORDER:
            if k not in fx:
                continue
            v = fx[k]
            text = fixes.FIXES[k][0]
            if k == "influences":
                text = "Limit to %d bones per vertex" % v
            elif k == "size":
                text = "Scale by %g" % v
            elif k == "textures":
                text = "Shrink textures to %d px" % v["max_px"]
            elif k == "triangles":
                text = "Reduce to about %s triangles" % format(int(v * load_cfg(context).get("fixes", {}).get("triangle_margin", 0.95)), ",")
            col.operator("gameready.fix", text=text, icon="TOOL_SETTINGS").kind = k
        hand = [c["title"] for c in r.get("checks", []) if c["grade"] in ("WARN", "FAIL") and c["id"] in ("stretch", "rig", "scale", "mesh", "animations")
                and not any(k in fx for k in {"stretch": (), "rig": ("influences",), "scale": ("origin", "size"), "mesh": ("loose",), "animations": ()}[c["id"]])]
        if hand:
            wrapped(L, "Fix by hand (see Results): %s." % ", ".join(hand), context)


# ---------------------------------------------------------------- panels
def wrapped(layout, text, context, indent="", icon="NONE", boxed=False):
    # Blender labels don't wrap: split by hand. About 7.5 px per character at UI scale 1, less the
    # panel margins (and a box's padding, plus an icon's width on the first line).
    scale = context.preferences.system.ui_scale
    usable = context.region.width - (60 if boxed else 40) * scale - (20 * scale if icon != "NONE" else 0)
    chars = int(usable / (7.5 * scale)) - len(indent)
    lines = textwrap.wrap(text, max(14, chars)) or [""]
    col = layout.column(align=True)
    col.scale_y = 0.8
    for i, line in enumerate(lines):
        col.label(text=indent + line, icon=icon if i == 0 else "NONE")


class GAMEREADY_PT_main(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GameReady"
    bl_label = "GameReady"

    def draw(self, context):
        L = self.layout
        s = context.scene.gameready
        L.prop(s, "target", text="Target")
        L.prop(s, "selected_only")
        if JOB:
            box = L.box()
            box.label(text="Checking... %d s" % (time.time() - JOB["start"]), icon="TIME")
            wrapped(box, JOB["name"], context, boxed=True)
            box.operator("gameready.cancel", icon="X")
        else:
            col = L.column(align=True)
            col.scale_y = 1.5
            col.operator("gameready.check", text="Check model", icon="VIEWZOOM")
            L.operator("gameready.check_file", text="Check a file...", icon="FILEBROWSER")
        if s.message:
            wrapped(L.box(), s.message, context, icon="INFO", boxed=True)


class GAMEREADY_PT_results(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GameReady"
    bl_label = "Results"
    bl_parent_id = "GAMEREADY_PT_main"

    @classmethod
    def poll(cls, context):
        return load_result(context.scene.gameready) is not None

    def draw(self, context):
        L = self.layout
        r = load_result(context.scene.gameready)
        overall = r.get("overall", "ERROR")
        box = L.box()
        row = box.row()
        row.scale_y = 1.3
        row.label(text=overall, icon=ICONS.get(overall, "QUESTION"))
        wrapped(box, VERDICT.get(overall, ""), context, boxed=True)
        wrapped(box, "%s, for %s" % (r.get("file_name", ""), r.get("target_label", "")), context, boxed=True)
        if r.get("error"):
            wrapped(L, r["error"], context)
        for c in r.get("checks", []):
            col = L.column(align=True)
            col.label(text=c["title"], icon=ICONS.get(c["grade"], "QUESTION"))
            wrapped(col, c["summary"], context, indent="      ")
            if c["grade"] in ("WARN", "FAIL") and c.get("fix"):
                wrapped(col.box(), "Fix: " + c["fix"], context, boxed=True)
        L.separator()
        L.operator("gameready.open_report", icon="URL")


class GAMEREADY_PT_stretch(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GameReady"
    bl_label = "Stretched animations"
    bl_parent_id = "GAMEREADY_PT_results"

    @classmethod
    def poll(cls, context):
        r = load_result(context.scene.gameready)
        return bool(r and r.get("animations"))

    def draw(self, context):
        L = self.layout
        s = context.scene.gameready
        r = load_result(s)
        icon = heat_preview(r, os.path.dirname(bpy.path.abspath(s.report)))
        if icon:
            L.template_icon(icon_value=icon, scale=9)
            L.label(text="Red: skin stretched past x%g" % r.get("limits", {}).get("stretch_ratio", 1.6))
        bad = sorted((a for a in r["animations"] if a["grade"] != "PASS"), key=lambda a: -a["stretched_pct"])
        if not bad:
            L.label(text="No animation stretches the skin.", icon="CHECKMARK")
            return
        col = L.column(align=True)
        for a in bad[:10]:
            text = "%s  %.2f%%" % (a["name"], a["stretched_pct"])
            if s.source == "scene" and a.get("worst_frame") is not None:
                op = col.operator("gameready.show_frame", text=text, icon=ICONS[a["grade"]])
                op.animation = a["name"]
                op.frame = int(a["worst_frame"])
            else:
                col.label(text=text, icon=ICONS[a["grade"]])
        if len(bad) > 10:
            L.label(text="...and %d more in the full report" % (len(bad) - 10))
        if s.source == "scene":
            wrapped(L, "Click an animation to play it on your model at its worst frame.", context, icon="INFO")


# ---------------------------------------------------------------- settings and registration
class GameReadySettings(bpy.types.PropertyGroup):
    target: EnumProperty(name="Target", description="Which platform's budgets to grade against",
                         items=target_items, default=default_target_index())
    selected_only: BoolProperty(name="Selected only", default=True,
                                description="Check only the selected model (with its skeleton). Off: check every visible mesh in the scene")
    report: StringProperty(subtype="FILE_PATH")
    source: StringProperty()
    message: StringProperty()
    last_fix: StringProperty()


class GameReadyPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    reports_dir: StringProperty(name="Reports folder", subtype="DIR_PATH",
                                description="Where reports and pictures go. Empty: your temp folder")
    settings_file: StringProperty(name="Settings file", subtype="FILE_PATH",
                                  description="Your own copy of targets.json with different budgets. Empty: the built-in one")
    frames: IntProperty(name="Frames per animation", min=0, max=120, default=0,
                        description="Frames sampled per animation. 0: from the settings file")

    def draw(self, context):
        L = self.layout
        L.prop(self, "reports_dir")
        L.prop(self, "settings_file")
        L.prop(self, "frames")
        L.label(text="GameReady is free and open source. Made by the team behind arcadeai.io")
        L.operator("wm.url_open", text="arcadeai.io", icon="URL").url = "https://arcadeai.io"


CLASSES = (GameReadySettings, GameReadyPreferences, GAMEREADY_OT_check, GAMEREADY_OT_check_file,
           GAMEREADY_OT_cancel, GAMEREADY_OT_open_report, GAMEREADY_OT_show_frame, GAMEREADY_OT_fix,
           GAMEREADY_PT_main, GAMEREADY_PT_results, GAMEREADY_PT_fixes, GAMEREADY_PT_stretch)


def register():
    global _previews
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.gameready = PointerProperty(type=GameReadySettings)
    _previews = bpy.utils.previews.new()


def unregister():
    global _previews
    if JOB.get("proc"):
        JOB["cancelled"] = True
        JOB["proc"].terminate()
    if bpy.app.timers.is_registered(poll_job):
        bpy.app.timers.unregister(poll_job)
    if _previews is not None:
        bpy.utils.previews.remove(_previews)
        _previews = None
    del bpy.types.Scene.gameready
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
