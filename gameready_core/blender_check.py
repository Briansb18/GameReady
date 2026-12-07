# GameReady: the checks. Runs inside Blender (3.3 and 4.2+), started by gameready.py.
#
#   blender -b --factory-startup -P blender_check.py -- MODEL OUTDIR TARGETS_JSON TARGET [FRAMES]
#
# Imports one model (.glb .gltf .fbx .obj), runs every check against the chosen target, renders a
# preview and heat maps of stretched animations, and writes OUTDIR/result.json.
# Grades: PASS, WARN, FAIL count toward the overall result; INFO and SKIP don't.
#
# The animation stretch check: for each animation it measures
# how far every edge of the skin stretches compared with the rest pose.
import bpy, bmesh, sys, os, json, math, traceback
import numpy as np

VERSION = "0.3.0"
argv = sys.argv[sys.argv.index("--") + 1:]
PATH, OUT, TARGETS, TARGET = argv[0], argv[1], argv[2], argv[3]
cfg = json.load(open(TARGETS, encoding="utf-8"))
T = cfg["targets"][TARGET]
S = cfg["stretch"]
M = cfg["mesh"]
FAIL_FACTOR = cfg.get("fail_factor", 2.0)
FRAMES = int(argv[4]) if len(argv) > 4 and argv[4] else int(S["frames_per_animation"])
os.makedirs(OUT, exist_ok=True)

R = {"gameready": VERSION, "file": os.path.abspath(PATH), "file_name": os.path.basename(PATH),
     "target": TARGET, "target_label": T.get("label", TARGET), "blender": bpy.app.version_string,
     "checks": [], "animations": [], "images": {"preview": [], "heatmaps": []}, "stats": {}, "error": None,
     "limits": {"stretch_ratio": S["ratio"], "heat_orange": S["heat_orange"]}}
RANK = {"PASS": 0, "WARN": 1, "FAIL": 2}


def add(cid, title, grade, summary, details=None, fix=None):
    R["checks"].append({"id": cid, "title": title, "grade": grade, "summary": summary,
                        "details": details or [], "fix": fix})


def worst(grades):
    g = "PASS"
    for x in grades:
        if x in RANK and RANK[x] > RANK[g]:
            g = x
    return g


def save():
    R["overall"] = worst(c["grade"] for c in R["checks"]) if not R["error"] else "ERROR"
    with open(os.path.join(OUT, "result.json"), "w", encoding="utf-8") as f:
        json.dump(R, f, indent=1)


def grade_budget(value, budget):
    if value <= budget:
        return "PASS"
    return "FAIL" if value > budget * FAIL_FACTOR else "WARN"


def fmt(n):
    return "{:,}".format(int(n))


# ---------------------------------------------------------------- import
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
# The add-on passes its scene's frame rate, so imported animation frames match the user's frames.
if os.environ.get("GAMEREADY_FPS"):
    want = float(os.environ["GAMEREADY_FPS"])
    sc.render.fps = max(1, int(round(want)))
    sc.render.fps_base = sc.render.fps / want
ext = os.path.splitext(PATH)[1].lower()
try:
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=PATH)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=PATH)
    elif ext == ".obj":
        try:
            bpy.ops.wm.obj_import(filepath=PATH)
        except Exception:
            bpy.ops.import_scene.obj(filepath=PATH)
    else:
        raise RuntimeError("GameReady reads .glb, .gltf, .fbx and .obj files, not %s" % ext)
except Exception as e:
    R["error"] = "Could not open the model: %s" % e
    save()
    sys.exit(0)

arms = [o for o in sc.objects if o.type == "ARMATURE"]
# Blender 4.x's glTF importer adds a hidden sphere it uses to draw the bones; it isn't part of the model.
bone_shapes = {pb.custom_shape for a in arms for pb in a.pose.bones if pb.custom_shape}
meshes = [o for o in sc.objects if o.type == "MESH" and o not in bone_shapes]
if not meshes:
    R["error"] = "The file has no mesh in it."
    save()
    sys.exit(0)


def arm_of(o):
    for m in o.modifiers:
        if m.type == "ARMATURE" and m.object:
            return m.object
    return None


skinned = {a.name: [o for o in meshes if arm_of(o) == a] for a in arms}
rigged = any(skinned.values())


# ---------------------------------------------------------------- animation helpers
def action_fcurves(act):
    try:
        return list(act.fcurves)           # Blender 3.3 to 4.x
    except Exception:
        pass
    out = []
    try:                                   # newer layered actions
        for layer in act.layers:
            for strip in layer.strips:
                for cb in strip.channelbags:
                    out += list(cb.fcurves)
    except Exception:
        pass
    return out


def actions_for(arm):
    ad = arm.animation_data or arm.animation_data_create()
    found = []
    for tr in ad.nla_tracks:
        for st in tr.strips:
            if st.action and st.action not in found:
                found.append(st.action)
    if ad.action and ad.action not in found:
        found.append(ad.action)
    bones = set(b.name for b in arm.data.bones)
    for act in bpy.data.actions:           # FBX takes often aren't on the NLA
        if act in found:
            continue
        for fc in action_fcurves(act):
            p = fc.data_path
            if p.startswith('pose.bones["') and p.split('"')[1] in bones:
                found.append(act)
                break
    return found


def set_action(arm, act):
    ad = arm.animation_data or arm.animation_data_create()
    ad.action = act
    if act is not None and hasattr(ad, "action_slot") and getattr(ad, "action_slot", None) is None:
        try:
            if act.slots:
                ad.action_slot = act.slots[0]
        except Exception:
            pass


def rest_pose(arm):
    ad = arm.animation_data or arm.animation_data_create()
    for tr in ad.nla_tracks:
        tr.mute = True
    set_action(arm, None)
    for pb in arm.pose.bones:
        pb.matrix_basis.identity()


def clean_name(act, arm):
    n = act.name
    for junk in ("_" + arm.name, arm.name + "|", "Armature|", "_Armature"):
        n = n.replace(junk, "")
    return n


for a in arms:
    rest_pose(a)
sc.frame_set(0)


# ---------------------------------------------------------------- geometry helpers
def world_coords(o):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    ev.to_mesh_clear()
    mw = np.array(ev.matrix_world, dtype=np.float64)
    return co.astype(np.float64).reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]


def edges_of(o):
    e = np.empty(len(o.data.edges) * 2, dtype=np.int32)
    o.data.edges.foreach_get("vertices", e)
    return e.astype(np.int64).reshape(-1, 2)


REST = {o.name: world_coords(o) for o in meshes}
EDGES = {o.name: edges_of(o) for o in meshes}
allpts = np.vstack([REST[o.name] for o in meshes if len(REST[o.name])])
lo, hi = allpts.min(axis=0), allpts.max(axis=0)
dims = hi - lo
R["stats"]["size_m"] = [round(float(x), 3) for x in dims]

# ---------------------------------------------------------------- 1. triangles
tris_total, per_mesh = 0, []
for o in meshes:
    o.data.calc_loop_triangles()
    t = len(o.data.loop_triangles)
    tris_total += t
    per_mesh.append((t, o.name))
per_mesh.sort(reverse=True)
R["stats"]["triangles"] = tris_total
g = grade_budget(tris_total, T["triangles"])
add("triangles", "Polygon budget", g,
    "%s triangles (budget %s for %s)" % (fmt(tris_total), fmt(T["triangles"]), T.get("label", TARGET)),
    ["%s: %s triangles" % (n, fmt(t)) for t, n in per_mesh[:8]],
    None if g == "PASS" else "Reduce the mesh (Blender: Decimate modifier, or remesh then bake) to about %s triangles." % fmt(T["triangles"]))

# ---------------------------------------------------------------- 2. textures
images = {}
for o in meshes:
    for slot in o.material_slots:
        mat = slot.material
        if mat and mat.use_nodes and mat.node_tree:
            for n in mat.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image:
                    images[n.image.name] = n.image
tex_details, missing, too_big, npot, mem = [], [], [], [], 0.0
for name, img in sorted(images.items()):
    w, h = img.size[0], img.size[1]
    path_ok = True
    if img.source == "FILE" and not img.packed_file and img.filepath:
        path_ok = os.path.exists(bpy.path.abspath(img.filepath))
    if w == 0 or h == 0 or not path_ok:
        missing.append(name)
        tex_details.append("%s: MISSING (file not found or unreadable)" % name)
        continue
    mem += w * h * 4 * 1.33 / (1024 * 1024)
    if max(w, h) > T["max_texture"]:
        too_big.append(name)
    if (w & (w - 1)) or (h & (h - 1)):
        npot.append(name)
    tex_details.append("%s: %d x %d" % (name, w, h))
R["stats"]["textures"] = len(images)
R["stats"]["texture_mb"] = round(mem, 1)
if not images:
    add("textures", "Textures", "INFO", "No image textures (plain material colours or vertex colours).")
else:
    g = "FAIL" if missing else ("WARN" if too_big or mem > T["texture_mb"] else "PASS")
    s = "%d texture%s, about %.0f MB in video memory (budget %d MB)" % (len(images), "" if len(images) == 1 else "s", mem, T["texture_mb"])
    if missing:
        s += "; %d missing" % len(missing)
    if too_big:
        s += "; %d larger than %d px" % (len(too_big), T["max_texture"])
    fix = []
    if missing:
        fix.append("Missing textures: re-export with textures embedded (glTF binary .glb packs them in).")
    if too_big or mem > T["texture_mb"]:
        fix.append("Shrink textures to %d px or less." % T["max_texture"])
    if npot:
        tex_details.append("Not power-of-two sizes (e.g. 1000 instead of 1024): %s. Some engines compress these less well." % ", ".join(npot[:4]))
    add("textures", "Textures", g, s, tex_details, " ".join(fix) or None)

# ---------------------------------------------------------------- 3. scale and orientation
sdet, sg = [], "PASS"
height = float(dims[2])
size = float(dims.max())
sdet.append("Size: %.2f m wide (X), %.2f m deep (Y), %.2f m tall (Z, up)" % tuple(float(x) for x in dims))
fixes = []
if size > M["max_size_m"]:
    sg = "WARN"
    fixes.append("It's %.0f m across: probably centimetres read as metres (100x too big). Scale by 0.01 or export in metres." % size)
elif size < M["min_size_m"]:
    sg = "WARN"
    fixes.append("It's only %.3f m across: probably metres read as centimetres. Check the export units." % size)
if rigged and height < M["lying_down_ratio"] * max(float(dims[0]), float(dims[1])):
    sg = "WARN"
    fixes.append("A rigged model that's much longer than it is tall may be lying down (wrong up axis). Export with +Y up for glTF, or apply rotation.")
if rigged:
    root = next(a for a in arms if skinned[a.name])
    oz = float(root.matrix_world.translation.z)
    if abs(float(lo[2]) - oz) > M["origin_tolerance"] * max(height, 1e-6):
        sg = "WARN"
        fixes.append("The feet are %.2f m from the origin. Put the origin at the feet so the character stands on the ground in the engine." % (float(lo[2]) - oz))
    else:
        sdet.append("Origin is at the feet.")
skinned_objs = set(o.name for objs in skinned.values() for o in objs)
odd, rigid_odd, unapplied = [], 0, 0
for o in meshes + arms:
    s = o.scale
    uneven = abs(s.x - s.y) > 1e-3 or abs(s.y - s.z) > 1e-3
    if uneven and (o.type == "ARMATURE" or o.name in skinned_objs):
        odd.append("%s has uneven scale %.3f / %.3f / %.3f" % (o.name, s.x, s.y, s.z))
    elif uneven:
        rigid_odd += 1
    elif abs(s.x - 1) > 1e-3:
        unapplied += 1
if odd:
    sg = "WARN"
    sdet += odd
    fixes.append("Uneven scale on a skeleton or skinned mesh distorts animation: apply scale (Ctrl+A in Blender) before export.")
if rigid_odd:
    sdet.append("%d non-bending part%s use%s uneven scale (fine for rendering)" % (rigid_odd, "" if rigid_odd == 1 else "s", "s" if rigid_odd == 1 else ""))
if unapplied:
    sdet.append("%d object%s scale not applied (most engines cope)" % (unapplied, " has its" if unapplied == 1 else "s have their"))
if sg == "PASS":
    ssum = "%.2f m tall" % height
else:
    problems = []
    if size > M["max_size_m"]:
        problems.append("probably 100x too big")
    elif size < M["min_size_m"]:
        problems.append("probably too small")
    if any("lying down" in f for f in fixes):
        problems.append("may be lying down")
    if any("origin" in f for f in fixes):
        problems.append("origin not at the feet")
    if odd:
        problems.append("uneven scale on the rig")
    ssum = "%.2f m tall; %s" % (height, ", ".join(problems))
add("scale", "Scale and orientation", sg, ssum, sdet, " ".join(fixes) or None)

# ---------------------------------------------------------------- 4. mesh health
mdet, mg = [], "PASS"
problem_kinds = {}
SINGULAR = {"loose vertices/edges": "loose vertex/edge", "edges shared by 3+ faces": "edge shared by 3+ faces",
            "zero-area faces": "zero-area face", "tiny floating bits": "tiny floating bit",
            "flipped-normal spots": "flipped-normal spot"}


def counted(n, label):
    return "%s %s" % (fmt(n), SINGULAR.get(label, label) if n == 1 else label)
tot = {"loose": 0, "nonmanifold": 0, "zero": 0, "doubles": 0, "tiny": 0, "flipped": 0, "open": 0}
for o in meshes:
    bm = bmesh.new()
    bm.from_mesh(o.data)
    # glTF (and most game formats) split vertices along UV seams and hard edges. Weld those first,
    # or every seam looks like a hole and the model looks like hundreds of separate parts.
    seams = len(bmesh.ops.find_doubles(bm, verts=bm.verts, dist=1e-6)["targetmap"])
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    loose = sum(1 for v in bm.verts if not v.link_edges) + sum(1 for e in bm.edges if not e.link_faces)
    nonman = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    zero = sum(1 for f in bm.faces if f.calc_area() < 1e-12)
    doubles = 0   # exact duplicates are seam splits (normal); welded above
    # islands (connected parts) by union-find over the welded edges
    nv = len(bm.verts)
    parent = list(range(nv))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for ed in bm.edges:
        ra, rb = find(ed.verts[0].index), find(ed.verts[1].index)
        if ra != rb:
            parent[ra] = rb
    sizes = {}
    for i in range(nv):
        r = find(i)
        sizes[r] = sizes.get(r, 0) + 1
    tiny = sum(1 for c in sizes.values() if 3 <= c < M["tiny_island_fraction"] * nv)   # 1-2 vertex bits count as loose
    # flipped normals: where two neighbouring faces wind the shared edge the same way, one of them
    # faces the opposite way to its neighbour. (A whole shell facing inward can't be told apart from
    # a deliberately one-sided shell like a cape, so only mismatches between neighbours count.)
    flipped = 0
    for ed in bm.edges:
        if len(ed.link_loops) == 2 and ed.link_loops[0].vert == ed.link_loops[1].vert:
            flipped += 1
    bm.free()
    nf = max(1, len(o.data.polygons))
    for k, v in (("loose", loose), ("nonmanifold", nonman), ("zero", zero), ("doubles", doubles),
                 ("tiny", tiny), ("flipped", flipped), ("open", open_e)):
        tot[k] += v
    bits, notes = [], []

    def problem(n, label):
        bits.append(counted(n, label))
        problem_kinds[label] = problem_kinds.get(label, 0) + n
    if loose:
        problem(loose, "loose vertices/edges")
    if nonman > M["nonmanifold_warn"]:
        problem(nonman, "edges shared by 3+ faces")
    elif nonman:
        notes.append("%d edge%s shared by 3+ faces" % (nonman, "" if nonman == 1 else "s"))
    if zero:
        problem(zero, "zero-area faces")
    if tiny:
        problem(tiny, "tiny floating bits")
    if 100.0 * flipped / nf > M["flipped_warn_pct"]:
        problem(flipped, "flipped-normal spots")
    elif flipped:
        notes.append("%d flipped-normal spot%s" % (flipped, "" if flipped == 1 else "s"))
    line = "%s: %s part%s, %s" % (o.name, fmt(len(sizes)), "" if len(sizes) == 1 else "s", ", ".join(bits) if bits else "clean")
    if notes:
        line += " (minor: %s)" % ", ".join(notes)
    if seams:
        line += "; %s vertices split at UV seams (normal for game formats)" % fmt(seams)
    mdet.append(line)
    if bits:
        mg = "WARN"
mfix = []
if tot["loose"] or tot["tiny"]:
    mfix.append("Delete loose geometry and tiny floating bits (Blender: Select > Select Loose / Select Linked, then delete).")
if tot["zero"]:
    mfix.append("Remove zero-area faces (Mesh > Clean Up > Degenerate Dissolve).")
if tot["nonmanifold"] > M["nonmanifold_warn"]:
    mfix.append("Edges shared by 3+ faces confuse engines and baking: remesh, or fix by hand.")
if "flipped-normal spots" in problem_kinds:
    mfix.append("Recalculate normals (Mesh > Normals > Recalculate Outside).")
if mg == "PASS":
    summary = "clean"
else:
    summary = ", ".join(counted(v, k) for k, v in problem_kinds.items())
if len(mdet) > 12:   # many small parts (props, scripted models): show the ones with problems first
    mdet = sorted(mdet, key=lambda d: (", clean" in d,))[:12] + ["...and %d more parts" % (len(mdet) - 12)]
if tot["open"]:
    mdet.append("Open edges (holes or open shells): %s. Fine for many game models; a problem only for 3D printing or closed-volume effects." % fmt(tot["open"]))
add("mesh", "Mesh health", mg, summary, mdet, " ".join(mfix) or None)

# ---------------------------------------------------------------- 5. rig health
if not rigged:
    add("rig", "Rig health", "SKIP", "No skeleton: a static model.")
else:
    rdet, rg, rfix = [], "PASS", []
    for a in arms:
        objs = skinned[a.name]
        if not objs:
            continue
        deform = [b for b in a.data.bones if b.use_deform]
        roots = [b for b in a.data.bones if b.parent is None]
        R["stats"]["bones"] = len(deform)
        rdet.append("%s: %d deforming bones (budget %d), %d root bone%s" % (a.name, len(deform), T["bones"], len(roots), "" if len(roots) == 1 else "s"))
        if len(deform) > T["bones"]:
            rg = worst([rg, "WARN"])
            rfix.append("Too many bones for this target: remove finger/face bones you don't animate.")
        if len(roots) > 1:
            rg = worst([rg, "WARN"])
            rfix.append("Engines expect one root bone: parent the extra roots (%s) under one root." % ", ".join(b.name for b in roots[:4]))
        names = set(b.name for b in deform)
        for o in objs:
            gname = {vg.index: vg.name for vg in o.vertex_groups}
            unw, over, maxinf = 0, 0, 0
            for v in o.data.vertices:
                n = sum(1 for gr in v.groups if gr.weight > 1e-4 and gname.get(gr.group) in names)
                maxinf = max(maxinf, n)
                if n == 0:
                    unw += 1
                elif n > T["influences"]:
                    over += 1
            nv = max(1, len(o.data.vertices))
            pct = 100.0 * unw / nv
            rdet.append("%s: %s unweighted vertices (%.2f%%), %s vertices with more than %d bones (max %d)" % (o.name, fmt(unw), pct, fmt(over), T["influences"], maxinf))
            if unw:
                rg = worst([rg, "FAIL" if pct > M["unweighted_fail_pct"] else "WARN"])
                rfix.append("Unweighted vertices stay behind when the character moves: weight them (Weight Paint, or re-run automatic weights).")
            if over:
                rg = worst([rg, "WARN"])
                rfix.append("Limit weights to %d bones per vertex (Weight Paint > Weights > Limit Total), or the engine drops the extra and the skin shifts." % T["influences"])
    rsum = []
    for f in dict.fromkeys(rfix):
        if f.startswith("Too many bones"):
            rsum.append("too many bones")
        elif f.startswith("Engines expect one root"):
            rsum.append("more than one root bone")
        elif f.startswith("Unweighted"):
            rsum.append("unweighted vertices")
        elif f.startswith("Limit weights"):
            rsum.append("vertices weighted to more than %d bones" % T["influences"])
    add("rig", "Rig health", rg, ", ".join(rsum) if rsum else "skeleton looks healthy", rdet, " ".join(dict.fromkeys(rfix)) or None)

# ---------------------------------------------------------------- 6 + 7. animations and stretch
fps = sc.render.fps / max(1e-6, sc.render.fps_base)
R["stats"]["fps"] = round(fps, 3)
stretch_rows, heat_jobs, empty = [], [], []



for a in arms:
    objs = skinned[a.name]
    if not objs:
        continue
    acts = actions_for(a)
    rest_len = {}
    valid = {}
    for o in objs:
        e = EDGES[o.name]
        r = np.linalg.norm(REST[o.name][e[:, 0]] - REST[o.name][e[:, 1]], axis=1) if len(e) else np.zeros(0)
        rest_len[o.name] = r
        med = float(np.median(r)) if len(r) else 0.0
        valid[o.name] = r >= S["min_edge_fraction"] * med   # skip sliver edges: tiny edges give huge ratios
    for act in acts:
        name = clean_name(act, a) if len(arms) == 1 else "%s / %s" % (a.name, clean_name(act, a))
        f0, f1 = act.frame_range
        nfr = int(round(f1 - f0)) + 1
        row = {"name": name, "frames": nfr, "seconds": round((f1 - f0) / fps, 2)}
        if f1 - f0 < 1:
            empty.append(name)
        set_action(a, act)
        frames = sorted(set(int(round(f0 + (f1 - f0) * i / max(1, FRAMES - 1))) for i in range(FRAMES)))
        total = bad = 0
        mx, mn = 1.0, 1.0
        wst = (1.0, None, None, None)
        for f in frames:
            sc.frame_set(f)
            for o in objs:
                co = world_coords(o)
                e = EDGES[o.name]
                if len(co) != len(REST[o.name]) or not len(e):
                    continue
                q = np.linalg.norm(co[e[:, 0]] - co[e[:, 1]], axis=1)
                v = valid[o.name]
                q = q[v] / rest_len[o.name][v]
                if not len(q):
                    continue
                total += len(q)
                bad += int((q > S["ratio"]).sum())
                i = int(q.argmax())
                if q[i] > wst[0]:
                    wst = (float(q[i]), o.name, int(np.nonzero(v)[0][i]), f)
                mx = max(mx, float(q.max()))
                mn = min(mn, float(q.min()))
        pct = 100.0 * bad / max(1, total)
        g = "PASS"
        if mx > S["warn_max"] or pct > S["warn_pct"]:
            g = "WARN"
        if mx > S["fail_max"] or mn < S["fail_min"] or pct > S["fail_pct"]:
            g = "FAIL"
        bone = "-"
        if wst[1] is not None:
            o = bpy.data.objects[wst[1]]
            vi = int(EDGES[o.name][wst[2]][0])
            grp = max(o.data.vertices[vi].groups, key=lambda gr: gr.weight, default=None)
            bone = o.vertex_groups[grp.group].name if grp else "?"
        row.update({"grade": g, "stretched_pct": round(pct, 3), "max_stretch": round(mx, 2),
                    "min_squash": round(mn, 3), "worst_bone": bone, "worst_frame": wst[3]})
        stretch_rows.append(row)
        heat_jobs.append((a, act, name, g, wst))
    rest_pose(a)
sc.frame_set(0)
R["animations"] = stretch_rows
if not rigged:
    add("animations", "Animations", "SKIP", "No skeleton, so no skinned animations.")
    add("stretch", "Animation stretch", "SKIP", "No skeleton, so nothing to stretch.")
elif not stretch_rows:
    add("animations", "Animations", "INFO", "Rigged, but the file has no animations.")
    add("stretch", "Animation stretch", "SKIP", "No animations to play.")
else:
    ag = "WARN" if empty else "PASS"
    add("animations", "Animations", ag, "%d animation%s at %g fps" % (len(stretch_rows), "" if len(stretch_rows) == 1 else "s", fps),
        ["%s: %d frames (%.2f s)" % (r["name"], r["frames"], r["seconds"]) for r in stretch_rows],
        ("Empty or one-frame animations: %s. Remove them or bake the motion." % ", ".join(empty)) if empty else None)
    sg = worst(r["grade"] for r in stretch_rows)
    nb = sum(1 for r in stretch_rows if r["grade"] != "PASS")
    wr = max(stretch_rows, key=lambda r: r["stretched_pct"])
    add("stretch", "Animation stretch", sg,
        "%d of %d animations stretch the skin; worst: %s, %.2f%% of the skin past x%g at %s" % (nb, len(stretch_rows), wr["name"], wr["stretched_pct"], S["ratio"], wr["worst_bone"])
        if nb else "no animation stretches the skin (worst %.2f%%)" % wr["stretched_pct"],
        ["%s: %s, %.2f%% past x%g, max x%.1f at %s (frame %s)" % (r["name"], r["grade"], r["stretched_pct"], S["ratio"], r["max_stretch"], r["worst_bone"], r["worst_frame"]) for r in stretch_rows],
        None if sg == "PASS" else "Stretching means the skin near the worst body part follows the wrong bones. Re-weight that part by hand (Weight Paint), add helper or twist bones there, or re-rig. The heat maps show exactly where. Smoothing the weights often makes stretching worse.")

# ---------------------------------------------------------------- 8. file size
mb = os.path.getsize(PATH) / (1024 * 1024)
R["stats"]["file_mb"] = round(mb, 2)
g = grade_budget(mb, T["file_mb"])
add("filesize", "File size", g, "%.1f MB (budget %d MB)" % (mb, T["file_mb"]), [],
    None if g == "PASS" else "Shrink textures and triangles first; for glTF, Draco or meshopt compression (gltf-transform) cuts size a lot.")

# ---------------------------------------------------------------- what the add-on's Fix buttons can repair
G = {c["id"]: c for c in R["checks"]}
fixable = {}
if G.get("triangles", {}).get("grade") in ("WARN", "FAIL"):
    fixable["triangles"] = T["triangles"]
tex = G.get("textures", {})
if tex.get("grade") == "WARN" and not missing:
    fixable["textures"] = {"max_px": T["max_texture"], "budget_mb": T["texture_mb"]}
if size > M["max_size_m"] or size < M["min_size_m"]:
    # most often a centimetre/metre mix-up (x100), so try that first, then the other powers of ten
    FX = cfg.get("fixes", {})
    steps = FX.get("size_steps_big", [0.01, 0.1, 0.001, 0.0001]) if size > M["max_size_m"] else FX.get("size_steps_small", [100, 10, 1000])
    ok = [k for k in steps if M["min_size_m"] <= size * k <= M["max_size_m"]]
    if ok:
        fixable["size"] = ok[0]
if "origin not at the feet" in G.get("scale", {}).get("summary", ""):
    fixable["origin"] = True
if tot["loose"] or tot["tiny"] or tot["zero"]:
    fixable["loose"] = {"tiny_island_fraction": M["tiny_island_fraction"]}
if "more than %d bones" % T["influences"] in G.get("rig", {}).get("summary", ""):
    fixable["influences"] = T["influences"]
R["fixable"] = fixable

save()   # results are safe even if rendering fails

# ---------------------------------------------------------------- pictures
try:
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_x, sc.render.resolution_y = 800, 600
    sc.render.film_transparent = False
    w = bpy.data.worlds.new("gr_world")
    w.color = (0.86, 0.84, 0.80)
    sc.world = w
    sh = sc.display.shading
    sh.light = "STUDIO"
    try:
        sc.display.render_aa = "FXAA"
    except Exception:
        pass
    cam = bpy.data.objects.new("gr_cam", bpy.data.cameras.new("gr_cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"

    def aim(pts, ang):
        plo, phi = pts.min(axis=0), pts.max(axis=0)
        c = (plo + phi) / 2
        sz = float((phi - plo).max()) or 1.0
        # ortho_scale spans the picture's wider side (800 px); scale up so the full model fits the 600 px height
        cam.data.ortho_scale = sz * 1.2 * sc.render.resolution_x / sc.render.resolution_y
        cam.location = (c[0] + sz * 2.2 * math.sin(ang), c[1] - sz * 2.2 * math.cos(ang), c[2] + sz * 0.5)
        d = c - np.array(cam.location)
        cam.rotation_euler = (math.atan2(math.hypot(d[0], d[1]), -d[2]), 0, math.atan2(d[1], d[0]) - math.pi / 2)
        cam.data.clip_end = sz * 10

    # preview, rest pose, textured
    try:
        sh.color_type = "TEXTURE"
    except Exception:
        sh.color_type = "MATERIAL"
    for tag, ang in (("front", -0.6), ("back", 2.5)):
        aim(allpts, ang)
        fn = "preview_%s.png" % tag
        sc.render.filepath = os.path.join(OUT, fn)
        bpy.ops.render.render(write_still=True)
        R["images"]["preview"].append(fn)

    # heat maps: every flagged animation, or the worst one if all pass
    flagged = [j for j in heat_jobs if j[3] != "PASS"]
    if not flagged and heat_jobs:
        flagged = [max(heat_jobs, key=lambda j: j[4][0])]
    sh.color_type = "VERTEX"
    for idx, (a, act, name, g, wst) in enumerate(flagged[:12]):
        set_action(a, act)
        sc.frame_set(wst[3] if wst[3] is not None else int(act.frame_range[0]))
        dg = bpy.context.evaluated_depsgraph_get()
        shown, pts = [], []
        for o in skinned[a.name]:
            ev = o.evaluated_get(dg)
            me = bpy.data.meshes.new_from_object(ev)
            me.transform(ev.matrix_world)
            co = np.empty(len(me.vertices) * 3, dtype=np.float32)
            me.vertices.foreach_get("co", co)
            co = co.astype(np.float64).reshape(-1, 3)
            e = EDGES[o.name]
            heatv = np.zeros(len(co))
            if len(co) == len(REST[o.name]) and len(e):
                rl = np.linalg.norm(REST[o.name][e[:, 0]] - REST[o.name][e[:, 1]], axis=1)
                q = np.linalg.norm(co[e[:, 0]] - co[e[:, 1]], axis=1) / np.maximum(rl, 1e-12)
                q[rl < S["min_edge_fraction"] * float(np.median(rl))] = 0
                np.maximum.at(heatv, e[:, 0], q)
                np.maximum.at(heatv, e[:, 1], q)
            col = me.color_attributes.new("gr_heat", "FLOAT_COLOR", "POINT")
            cols = np.empty((len(co), 4))
            cols[:] = (0.82, 0.82, 0.80, 1)
            cols[heatv > S["heat_orange"]] = (0.95, 0.55, 0.10, 1)
            cols[heatv > S["ratio"]] = (0.90, 0.05, 0.05, 1)
            col.data.foreach_set("color", cols.astype(np.float32).ravel())
            try:
                me.color_attributes.active_color = col
                me.color_attributes.render_color_index = me.color_attributes.active_color_index
            except Exception:
                pass
            me.materials.clear()
            ob = bpy.data.objects.new("gr_heat_" + o.name, me)
            sc.collection.objects.link(ob)
            shown.append(ob)
            pts.append(co)
        hide = [o for o in meshes]
        for o in hide:
            o.hide_render = True
        P = np.vstack(pts) if pts else allpts
        files = []
        for tag, ang in (("front", -0.6), ("back", 2.5)):
            aim(P, ang)
            fn = "heat_%02d_%s.png" % (idx, tag)
            sc.render.filepath = os.path.join(OUT, fn)
            bpy.ops.render.render(write_still=True)
            files.append(fn)
        R["images"]["heatmaps"].append({"animation": name, "grade": g, "frame": wst[3], "files": files})
        for ob in shown:
            bpy.data.objects.remove(ob)
        for o in hide:
            o.hide_render = False
        rest_pose(a)
except Exception:
    R["render_error"] = traceback.format_exc(limit=3)

save()
print("GAMEREADY_DONE", R["overall"])
