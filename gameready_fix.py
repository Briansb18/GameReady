#!/usr/bin/env python3
"""GameReady fix: check a model, fix what can be fixed, check again, and pack the result.

  python gameready_fix.py model.glb --target web
  python gameready_fix.py a.glb b.fbx c.glb          several models at once
  python gameready_fix.py path/to/folder

Each model gets a folder in ./gameready-fixed with the fixed .glb and the reports from before and
after. A zip is made only when nothing fails any more. Your original file is never changed.
Look at the "after" pictures before you use the model: only a person can judge that.

Exit code: 0 = every model is ready or was already fine, 1 = something needs work by hand, 2 = could not run.
"""
import argparse, json, os, re, subprocess, sys, tempfile, zipfile

from gameready import CORE, EXTS, HERE, TARGETS, collect, find_blender
from gameready_core.report import write_report

FIXER = os.path.join(HERE, "gameready_core", "blender_fix.py")
RANK = {"SKIP": 0, "INFO": 0, "PASS": 0, "WARN": 1, "FAIL": 2}


def run(blender, script, args):
    cmd = [blender, "-b", "--factory-startup", "-P", script, "--"] + [str(a) for a in args]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800)
    return "\n".join(p.stdout.decode("utf-8", "replace").strip().splitlines()[-6:])


def check(blender, model, outdir, target):
    tail = run(blender, CORE, [os.path.abspath(model), outdir, TARGETS, target, ""])
    path = os.path.join(outdir, "result.json")
    if not os.path.exists(path):
        raise RuntimeError("Blender stopped before finishing the check:\n" + tail)
    with open(path, encoding="utf-8") as f:
        r = json.load(f)
    r["file"] = r["file_name"]              # reports get sent to other people: leave out this computer's folders
    with open(path, "w", encoding="utf-8") as f:
        json.dump(r, f, indent=1)
    write_report(outdir)
    if r.get("error"):
        raise RuntimeError(r["error"])
    return r


def problems(r):
    return [c for c in r["checks"] if c["grade"] in ("WARN", "FAIL")]


def side_effects(before, after):
    """Anything the fixes made worse."""
    out = []
    if len(after["animations"]) != len(before["animations"]):
        out.append("There were %d animations and now there are %d." % (len(before["animations"]), len(after["animations"])))
    old = {c["id"]: c["grade"] for c in before["checks"]}
    for c in after["checks"]:
        if RANK.get(c["grade"], 0) > RANK.get(old.get(c["id"]), 0):
            out.append("%s got worse: %s" % (c["title"], c["summary"]))
    return out


def handle(blender, model, outdir, target):
    """Returns (status, before, after, lines for the summary)."""
    name = os.path.basename(outdir)
    before = check(blender, model, os.path.join(outdir, "report-before"), target)
    if not before.get("fixable"):
        left = problems(before)
        status = "BY HAND" if left else "ALREADY FINE"
        return status, before, before, ["No automatic fix was needed." if not left else "None of these problems has an automatic fix."]
    glb = os.path.join(outdir, name + "_fixed.glb")
    fd, note = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        tail = run(blender, FIXER, [os.path.abspath(model), os.path.join(outdir, "report-before", "result.json"), TARGETS, glb, note])
        with open(note, encoding="utf-8") as f:
            text = f.read()
    finally:
        os.remove(note)
    if not text:
        raise RuntimeError("Blender stopped before finishing the fixes:\n" + tail)
    result = json.loads(text)
    if result.get("error") or not os.path.exists(glb):
        raise RuntimeError("The fixes failed: %s" % result.get("error", "no file was written"))
    after = check(blender, glb, os.path.join(outdir, "report-after"), target)
    lines = list(result["done"])
    worse = side_effects(before, after)
    worse += ["The %s fix didn't fully work." % k for k in after.get("fixable", {}) if k in before["fixable"]]
    lines += ["WARNING: " + w for w in worse]
    return ("BY HAND" if worse or after["overall"] == "FAIL" else "READY"), before, after, lines


def pack(outdir):
    name = os.path.basename(outdir)
    path = os.path.join(outdir, name + "_gameready.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(outdir):
            for f in sorted(files):
                if f != "result.json" and not f.endswith(".zip"):
                    full = os.path.join(root, f)
                    z.write(full, os.path.join(name, os.path.relpath(full, outdir)))
    return path


def main():
    with open(TARGETS, encoding="utf-8") as f:
        cfg = json.load(f)
    ap = argparse.ArgumentParser(prog="gameready_fix", description="Check, fix and re-check 3D models.")
    ap.add_argument("paths", nargs="+", help="model files or folders")
    ap.add_argument("--target", choices=sorted(cfg["targets"]), default=cfg.get("default_target", "pc"))
    ap.add_argument("--out", default="gameready-fixed", help="where results go (default: ./gameready-fixed)")
    ap.add_argument("--blender", help="path to blender (otherwise found automatically)")
    a = ap.parse_args()
    blender = find_blender(a.blender)
    if not blender or not os.path.exists(blender):
        print("GameReady needs Blender (free, blender.org). Install it, or pass --blender PATH or set GAMEREADY_BLENDER.")
        return 2
    files = collect(a.paths, False)
    if not files:
        print("No models found (GameReady reads %s)." % ", ".join(EXTS))
        return 2
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, ".gdignore"), "w").close()   # keeps Godot from importing the results
    code = 0
    for model in files:
        stem = re.sub(r"[^\w.-]+", "_", os.path.splitext(os.path.basename(model))[0]) or "model"
        name, n = stem, 2
        while os.path.exists(os.path.join(a.out, name)):  # never write over an earlier job
            name, n = "%s_%d" % (stem, n), n + 1
        outdir = os.path.abspath(os.path.join(a.out, name))
        os.makedirs(outdir)
        print("\n%s ..." % os.path.basename(model), flush=True)
        try:
            status, before, after, lines = handle(blender, model, outdir, a.target)
        except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError) as e:
            print("  ERROR  %s" % e)
            code = 2
            continue
        text = ["%s, checked for %s" % (os.path.basename(model), before["target_label"]),
                "Before: %s   After: %s" % (before["overall"], after["overall"]), ""] + ["- " + l for l in lines]
        left = problems(after)
        if left:
            text += ["", "Still to look at:"] + ["- %s: %s" % (c["title"], c["summary"]) for c in left]
        with open(os.path.join(outdir, "summary.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(text) + "\n")
        print("  " + "\n  ".join(text))
        if status == "READY":
            print("  READY. Look at the pictures in report-after, then send: %s" % pack(outdir))
        elif status == "ALREADY FINE":
            print("  ALREADY FINE. Nothing to fix.")
        else:
            print("  NEEDS WORK BY HAND, no zip made. See %s" % outdir)
            code = max(code, 1)
    return code


if __name__ == "__main__":
    sys.exit(main())
