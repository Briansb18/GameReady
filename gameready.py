#!/usr/bin/env python3
"""GameReady: is this 3D model ready for a game?

Checks .glb / .gltf / .fbx / .obj models for animation stretch (with heat maps), polygon budget,
textures, scale, mesh health, rig health, animations and file size, graded against a target
platform, and writes an HTML report. Uses Blender (free) in the background to read the models.

  python gameready.py model.glb                    check one model (target from targets.json)
  python gameready.py model.glb --target web       grade for web (also: mobile, pc)
  python gameready.py path/to/folder --recursive   check every model in a folder
  python gameready.py model.glb --open             open the report when done

Exit code: 0 = everything passed or warned, 1 = something failed, 2 = could not run.
"""
import argparse, glob, json, os, shutil, subprocess, sys, webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from gameready_core.report import write_report, write_index  # noqa: E402

VERSION = "0.3.0"
EXTS = (".glb", ".gltf", ".fbx", ".obj")
CORE = os.path.join(HERE, "gameready_core", "blender_check.py")
TARGETS = os.path.join(HERE, "gameready_core", "targets.json")


def find_blender(given):
    if given:
        return given
    if os.environ.get("GAMEREADY_BLENDER"):
        return os.environ["GAMEREADY_BLENDER"]
    found = shutil.which("blender")
    if found:
        return found
    cands = []
    for base in (r"C:\Program Files\Blender Foundation", os.path.expandvars(r"%LOCALAPPDATA%\Programs\Blender Foundation")):
        cands += glob.glob(os.path.join(base, "Blender*", "blender.exe"))
    cands += glob.glob(r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe")
    cands += glob.glob("/Applications/Blender*.app/Contents/MacOS/Blender")
    cands += glob.glob("/usr/bin/blender") + glob.glob("/snap/bin/blender")

    def ver(p):   # newest Blender first: "Blender 4.2" -> (4, 2)
        name = os.path.basename(os.path.dirname(p))
        nums = "".join(ch if ch.isdigit() or ch == "." else " " for ch in name).split()
        try:
            return tuple(int(x) for x in nums[0].split(".") if x) if nums else (0,)
        except ValueError:
            return (0,)
    cands.sort(key=ver, reverse=True)
    return cands[0] if cands else None


def collect(paths, recursive):
    files = []
    for p in paths:
        if os.path.isdir(p):
            pattern = os.path.join(p, "**", "*") if recursive else os.path.join(p, "*")
            files += sorted(f for f in glob.glob(pattern, recursive=recursive) if f.lower().endswith(EXTS))
        elif os.path.isfile(p):
            files.append(p)
        else:
            print("Not found: %s" % p)
    return files


def main():
    with open(TARGETS, encoding="utf-8") as f:
        cfg = json.load(f)
    ap = argparse.ArgumentParser(prog="gameready", description="Check if 3D models are game-ready.")
    ap.add_argument("paths", nargs="+", help="model files or folders")
    ap.add_argument("--target", choices=sorted(cfg["targets"]), default=cfg.get("default_target", "pc"))
    ap.add_argument("--out", default="gameready-reports", help="where reports go (default: ./gameready-reports)")
    ap.add_argument("--blender", help="path to blender (otherwise found automatically)")
    ap.add_argument("--frames", type=int, help="frames sampled per animation (default from targets.json)")
    ap.add_argument("--recursive", action="store_true", help="look in sub-folders too")
    ap.add_argument("--open", action="store_true", help="open the report in your browser when done")
    ap.add_argument("--version", action="version", version="GameReady " + VERSION)
    a = ap.parse_args()

    blender = find_blender(a.blender)
    if not blender or not os.path.exists(blender):
        print("GameReady needs Blender (free, blender.org). Install it, or pass --blender PATH or set GAMEREADY_BLENDER.")
        return 2
    files = collect(a.paths, a.recursive)
    if not files:
        print("No models found (GameReady reads %s)." % ", ".join(EXTS))
        return 2

    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, ".gdignore"), "w").close()   # keeps Godot from importing report pictures
    label = cfg["targets"][a.target].get("label", a.target)
    print("GameReady %s  |  target: %s  |  %d model%s  |  %s" % (VERSION, label, len(files), "" if len(files) == 1 else "s", blender))
    rows, used, any_fail, any_error = [], set(), False, False
    for path in files:
        stem = os.path.splitext(os.path.basename(path))[0]
        name, n = stem, 2
        while name in used:
            name, n = "%s_%d" % (stem, n), n + 1
        used.add(name)
        outdir = os.path.join(a.out, name)
        if os.path.isdir(outdir):
            for old in glob.glob(os.path.join(outdir, "*.png")) + glob.glob(os.path.join(outdir, "result.json")):
                os.remove(old)
        cmd = [blender, "-b", "--factory-startup", "-P", CORE, "--", os.path.abspath(path), os.path.abspath(outdir),
               TARGETS, a.target, str(a.frames or "")]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        except subprocess.TimeoutExpired:
            print("%-28s ERROR  took over 30 minutes" % os.path.basename(path))
            any_error = True
            continue
        if not os.path.exists(os.path.join(outdir, "result.json")):
            print("%-28s ERROR  Blender stopped before finishing" % os.path.basename(path))
            tail = [l for l in (p.stdout + p.stderr).splitlines() if l.strip()][-6:]
            for l in tail:
                print("    " + l)
            any_error = True
            continue
        report, r = write_report(outdir)
        rows.append((os.path.relpath(report, a.out), r))
        overall = r.get("overall", "ERROR")
        any_fail |= overall == "FAIL"
        any_error |= overall == "ERROR"
        print("%-28s %-5s  %s" % (os.path.basename(path), overall, r.get("error") or ""))
        for c in r.get("checks", []):
            if c["grade"] in ("WARN", "FAIL"):
                print("    %-4s %-22s %s" % (c["grade"], c["title"], c["summary"]))
    if not rows:
        return 2
    first = os.path.join(a.out, rows[0][0])
    if len(rows) > 1:
        first = write_index(a.out, rows, VERSION, label)
    print("\nReport: %s" % os.path.abspath(first))
    if a.open:
        webbrowser.open("file:///" + os.path.abspath(first).replace("\\", "/"))
    return 1 if any_fail else (2 if any_error else 0)


if __name__ == "__main__":
    sys.exit(main())
