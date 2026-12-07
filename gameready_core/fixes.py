# GameReady fixes: the repairs behind the add-on's Fix buttons.
#
# Every fix works on a copy of the model (make_copy): the original is hidden, never changed, and
# Ctrl+Z undoes a fix. Each fix returns one plain-language line saying what it did.
#
# Not here on purpose: smoothing weights where animations stretch. Tried on 2026-12-07, it made the
# stretch worse on 2 of 3 test models (survivor 1.02% -> 1.20%, hopper 0.15% -> 0.19%; grazer improved).
import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

COPY_TAG = "gameready_copy"
COLLECTION = "GameReady fixed"


# ---------------------------------------------------------------- helpers
def is_copy(objs):
    return all(o.get(COPY_TAG) for o in objs)


def make_copy(context, objs):
    """Duplicate the model (meshes, skeleton, materials stay shared until a fix needs its own) into the
    'GameReady fixed' collection, hide the original, and select the copy."""
    coll = bpy.data.collections.get(COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(COLLECTION)
    if coll.name not in context.scene.collection.children:
        context.scene.collection.children.link(coll)
    m = {}
    for o in objs:
        c = o.copy()
        if o.data is not None:
            c.data = o.data.copy()
        c.name = o.name + "_fixed"
        c[COPY_TAG] = o.name
        coll.objects.link(c)
        m[o] = c
    for o, c in m.items():
        if o.parent in m:
            c.parent = m[o.parent]
        for md in c.modifiers:
            if getattr(md, "object", None) in m:
                md.object = m[md.object]
        for con in c.constraints:
            if getattr(con, "target", None) in m:
                con.target = m[con.target]
    vl = context.view_layer
    for o in vl.objects:
        if o.visible_get():
            o.select_set(False)
    for o in objs:
        o.hide_set(True)
    copies = list(m.values())
    for c in copies:
        c.select_set(True)
    vl.objects.active = next((c for c in copies if c.type == "ARMATURE"), copies[0])
    vl.update()
    return copies


def meshes_of(objs):
    return [o for o in objs if o.type == "MESH"]


def arm_of(o):
    for md in o.modifiers:
        if md.type == "ARMATURE" and md.object:
            return md.object
    return o.parent if o.parent and o.parent.type == "ARMATURE" else None


def deform_names(o):
    a = arm_of(o)
    return set(b.name for b in a.data.bones if b.use_deform) if a else set()


def override(context, o):
    kw = dict(object=o, active_object=o, selected_objects=[o], selected_editable_objects=[o])
    win = context.window or (context.window_manager.windows[0] if context.window_manager.windows else None)
    if win is not None:
        kw["window"] = win
    return context.temp_override(**kw)


# ---------------------------------------------------------------- 1. loose bits
def remove_loose(context, objs, fx, F):
    frac = fx.get("tiny_island_fraction", 0.001)
    removed_bits = removed_loose = removed_zero = 0
    for o in meshes_of(objs):
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.verts.ensure_lookup_table()
        bm.verts.index_update()
        nv = len(bm.verts)
        parent = list(range(nv))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb
        tmap = bmesh.ops.find_doubles(bm, verts=bm.verts, dist=1e-6)["targetmap"]
        for v, t in tmap.items():          # seam splits belong to the same part
            union(v.index, t.index)
        for e in bm.edges:
            union(e.verts[0].index, e.verts[1].index)
        dup = set(v.index for v in tmap)
        welded = nv - len(dup)
        sizes = {}
        for i in range(nv):
            if i not in dup:
                r = find(i)
                sizes[r] = sizes.get(r, 0) + 1
        tiny_roots = set(r for r, c in sizes.items() if 3 <= c < frac * welded)
        kill = [v for v in bm.verts if find(v.index) in tiny_roots]
        removed_bits += len(tiny_roots)
        if kill:
            bmesh.ops.delete(bm, geom=kill, context="VERTS")
        wire = [e for e in bm.edges if not e.link_faces]
        removed_loose += len(wire)
        if wire:
            bmesh.ops.delete(bm, geom=wire, context="EDGES_FACES")
        lone = [v for v in bm.verts if not v.link_edges]
        removed_loose += len(lone)
        if lone:
            bmesh.ops.delete(bm, geom=lone, context="VERTS")
        zero = [f for f in bm.faces if f.calc_area() < 1e-12]
        if zero:
            removed_zero += len(zero)
            bmesh.ops.dissolve_degenerate(bm, dist=1e-6, edges=list(set(e for f in zero for e in f.edges)))
        bm.to_mesh(o.data)
        bm.free()
        o.data.update()
    bits = []
    if removed_bits:
        bits.append("%d floating bit%s" % (removed_bits, "" if removed_bits == 1 else "s"))
    if removed_loose:
        bits.append("%d loose vert%s/edge%s" % (removed_loose, "ex" if removed_loose == 1 else "ices", "" if removed_loose == 1 else "s"))
    if removed_zero:
        bits.append("%d zero-area face%s" % (removed_zero, "" if removed_zero == 1 else "s"))
    return "Removed " + (", ".join(bits) if bits else "nothing (already clean)") + "."


# ---------------------------------------------------------------- 2. bones per vertex
def count_over(objs, n):
    """Vertices weighted to more than n deforming bones, and the most found on one vertex."""
    over = mx = 0
    for o in meshes_of(objs):
        names = deform_names(o)
        if not names:
            continue
        gname = {vg.index: vg.name for vg in o.vertex_groups}
        for v in o.data.vertices:
            k = sum(1 for g in v.groups if g.weight > 1e-4 and gname.get(g.group) in names)
            if k > n:
                over += 1
            mx = max(mx, k)
    return over, mx


def limit_influences(context, objs, n, F):
    changed = 0
    for o in meshes_of(objs):
        names = deform_names(o)
        if not names:
            continue
        gname = {vg.index: vg.name for vg in o.vertex_groups}
        drop = {}
        for v in o.data.vertices:
            gs = [g for g in v.groups if gname.get(g.group) in names and g.weight > 0]
            if len(gs) <= n:
                continue
            gs.sort(key=lambda g: -g.weight)
            keep, extra = gs[:n], gs[n:]
            tot = sum(g.weight for g in keep) or 1.0
            for g in keep:
                g.weight = g.weight / tot
            for g in extra:
                drop.setdefault(g.group, []).append(v.index)
            changed += 1
        for gi, idx in drop.items():
            o.vertex_groups[gi].remove(idx)
        o.data.update()
    return "Limited %d vert%s to %d bones each (weights re-balanced)." % (changed, "ex" if changed == 1 else "ices", n)


# ---------------------------------------------------------------- 3. origin at the feet
def rest_bottom(context, arm, objs):
    skinned = [o for o in meshes_of(objs) if arm_of(o) == arm]
    old = arm.data.pose_position
    arm.data.pose_position = "REST"
    context.view_layer.update()
    dg = context.evaluated_depsgraph_get()
    lo = None
    for o in skinned:
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        co = np.empty(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        ev.to_mesh_clear()
        mw = np.array(ev.matrix_world, dtype=np.float64)
        z = (co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3])[:, 2]
        if len(z):
            lo = float(z.min()) if lo is None else min(lo, float(z.min()))
    arm.data.pose_position = old
    context.view_layer.update()
    return lo


def parents(o):
    out = []
    p = o.parent
    while p:
        out.append(p)
        p = p.parent
    return out


def move_origin(context, objs, fx, F):
    moved = []
    for arm in (o for o in objs if o.type == "ARMATURE"):
        lo = rest_bottom(context, arm, objs)
        if lo is None:
            continue
        mw = arm.matrix_world.copy()
        d = lo - mw.translation.z
        if abs(d) < 1e-6:
            continue
        W = Matrix.Translation(Vector((0.0, 0.0, d)))
        # move the skeleton object to the feet, and its bones and children back by the same amount,
        # so nothing moves in the world and the animations play exactly as before
        kids = [o for o in objs if o is not arm and arm in parents(o)]
        keep = {o: o.matrix_world.copy() for o in kids}
        arm.data.transform(mw.inverted() @ W.inverted() @ mw)
        arm.matrix_world = W @ mw
        context.view_layer.update()
        for o in kids:
            o.matrix_world = keep[o]
        context.view_layer.update()
        moved.append("%s by %.2f m" % (arm.name, d))
    return ("Moved the origin to the feet (%s). The model doesn't move." % ", ".join(moved)) if moved else "The origin was already at the feet."


# ---------------------------------------------------------------- 4. size
def fix_size(context, objs, factor, F):
    roots = [o for o in objs if o.parent not in objs]
    for o in roots:
        mw = o.matrix_world.copy()
        o.matrix_world = Matrix.Scale(factor, 4) @ mw
    context.view_layer.update()
    return "Scaled the model by %g (about the world origin)." % factor


# ---------------------------------------------------------------- 5. textures
def shrink_textures(context, objs, fx, F):
    max_px, budget = fx["max_px"], fx["budget_mb"]
    min_px = F.get("texture_min_px", 256)
    mats, imgs = {}, {}
    for o in meshes_of(objs):                 # the copy gets its own materials and images
        for slot in o.material_slots:
            m = slot.material
            if not m:
                continue
            if m.get(COPY_TAG):
                mats[m] = m
                continue
            if m not in mats:
                c = m.copy()
                c[COPY_TAG] = m.name
                mats[m] = c
            slot.material = mats[m]
    for m in set(mats.values()):
        if not (m.use_nodes and m.node_tree):
            continue
        for n in m.node_tree.nodes:
            if n.type == "TEX_IMAGE" and n.image and n.image.size[0] and n.image.size[1]:
                im = n.image
                if not im.get(COPY_TAG):
                    if im not in imgs:
                        c = im.copy()
                        c[COPY_TAG] = im.name
                        imgs[im] = c
                    n.image = imgs[im]
                else:
                    imgs[im] = im
    todo = sorted(set(imgs.values()), key=lambda i: (-(i.size[0] * i.size[1]), i.name))
    want = {}
    for im in todo:
        w, h = im.size[0], im.size[1]
        while max(w, h) > max_px:
            w, h = max(1, w // 2), max(1, h // 2)
        want[im] = [w, h]

    def mem():
        return sum(w * h * 4 * 1.33 / (1024 * 1024) for w, h in want.values())
    while mem() > budget:                      # still over the memory budget: halve the biggest
        big = min(want, key=lambda i: (-(want[i][0] * want[i][1]), i.name))
        if max(want[big]) // 2 < min_px:
            break
        want[big] = [max(1, want[big][0] // 2), max(1, want[big][1] // 2)]
    done = []
    for im, (w, h) in want.items():
        if (w, h) != (im.size[0], im.size[1]):
            done.append("%s %dx%d to %dx%d" % (im.get(COPY_TAG, im.name), im.size[0], im.size[1], w, h))
            im.scale(w, h)
            im.pack()                          # keep the smaller picture in the .blend and the export
    if not done:
        return "Textures were already within the budget."
    return "Shrank %d texture%s (%s). About %.0f MB in video memory now." % (
        len(done), "" if len(done) == 1 else "s", "; ".join(done[:3]) + ("..." if len(done) > 3 else ""), mem())


# ---------------------------------------------------------------- 6. triangles
def reduce_triangles(context, objs, budget, F):
    ms = meshes_of(objs)
    counts = {}
    for o in ms:
        o.data.calc_loop_triangles()
        counts[o] = len(o.data.loop_triangles)
    total = sum(counts.values())
    goal = int(budget * F.get("triangle_margin", 0.95))
    if total <= goal:
        return "Already within the triangle budget."
    floor = int(F.get("triangle_min_per_mesh", 200))
    skipped = [o for o in ms if o.data.shape_keys]
    # Small parts (eyes, buttons, hinges) keep at least `floor` triangles; the big meshes take the cut.
    work = [o for o in ms if o not in skipped and counts[o] > floor]
    if not work:
        return "Couldn't reduce: the meshes are already small, or have shape keys (face or body morphs). Reduce them by hand."
    fixed_at = {}                              # meshes held at the floor
    for _ in range(len(work) + 1):
        keep = total - sum(counts[o] for o in work) + sum(fixed_at.values())
        free = [o for o in work if o not in fixed_at]
        pool = sum(counts[o] for o in free)
        ratio = max(0.0, (goal - keep) / pool) if pool else 0.0
        low = [o for o in free if counts[o] * ratio < floor]
        if not low:
            break
        for o in low:
            fixed_at[o] = floor
    targets = {o: (floor / counts[o] if o in fixed_at else ratio) for o in work}
    for o in work:
        r = targets[o]
        if r >= 0.999:
            continue
        bm = bmesh.new()                       # weld seam splits first so the seams don't open up
        bm.from_mesh(o.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
        bm.to_mesh(o.data)
        bm.free()
        md = o.modifiers.new("GameReady decimate", "DECIMATE")
        md.decimate_type = "COLLAPSE"
        md.ratio = r
        md.use_collapse_triangulate = True
        with override(context, o):
            idx = list(o.modifiers).index(md)
            if idx:
                bpy.ops.object.modifier_move_to_index(modifier=md.name, index=0)
            bpy.ops.object.modifier_apply(modifier=md.name)
        o.data.validate(verbose=False)         # repair anything the collapse left broken
    after = 0
    for o in ms:
        o.data.calc_loop_triangles()
        after += len(o.data.loop_triangles)
    msg = "Reduced %s to %s triangles." % (format(total, ","), format(after, ","))
    if after > budget:
        msg += " That's still over the budget: the small parts were kept whole. Remove or merge parts by hand to go lower."
    if skipped:
        msg += " Skipped %d mesh%s with shape keys." % (len(skipped), "" if len(skipped) == 1 else "es")
    return msg + " Check the look: fine detail and hard edges can soften."


FIXES = {
    "loose": ("Remove loose bits", remove_loose,
              "Delete tiny floating bits, loose vertices and edges, and zero-area faces"),
    "influences": ("Limit bones per vertex", limit_influences,
                   "Keep only the strongest bones on each vertex and re-balance the weights, as game engines do"),
    "origin": ("Move origin to the feet", move_origin,
               "Put the skeleton's origin under the feet so the character stands on the ground in the engine. Nothing moves in the scene"),
    "size": ("Fix the size", fix_size,
             "Scale the model by a power of ten (cm/m mix-ups)"),
    "textures": ("Shrink textures", shrink_textures,
                 "Scale the copy's textures down to the target's size and video-memory budget"),
    "triangles": ("Reduce triangles", reduce_triangles,
                  "Simplify the meshes to the target's triangle budget (Decimate). Look over the result"),
}
ORDER = ["loose", "influences", "origin", "size", "textures", "triangles"]   # safest first
