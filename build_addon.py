#!/usr/bin/env python3
"""Packs the GameReady Blender add-on into installable zips in dist/.

  dist/gameready-<version>.zip          Blender 4.2 and newer: Edit > Preferences > Get Extensions >
                                         (arrow menu) Install from Disk
  dist/gameready-<version>-blender3.zip Blender 3.x: Edit > Preferences > Add-ons > Install

Stops if the version numbers in the code, the add-on info and the manifest disagree.
"""
import os, re, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "gameready_core")
FILES = ["__init__.py", "addon.py", "fixes.py", "blender_check.py", "report.py", "targets.json", "blender_manifest.toml"]


def read(name):
    with open(os.path.join(SRC, name), encoding="utf-8") as f:
        return f.read()


def versions():
    v = {}
    v["blender_manifest.toml"] = re.search(r'^version\s*=\s*"([^"]+)"', read("blender_manifest.toml"), re.M).group(1)
    v["__init__.py bl_info"] = ".".join(re.search(r'"version":\s*\((\d+),\s*(\d+),\s*(\d+)\)', read("__init__.py")).groups())
    v["blender_check.py"] = re.search(r'^VERSION = "([^"]+)"', read("blender_check.py"), re.M).group(1)
    with open(os.path.join(HERE, "gameready.py"), encoding="utf-8") as f:
        v["gameready.py"] = re.search(r'^VERSION = "([^"]+)"', f.read(), re.M).group(1)
    return v


def main():
    v = versions()
    if len(set(v.values())) != 1:
        print("Version numbers disagree, fix them first:")
        for k, x in v.items():
            print("  %-24s %s" % (k, x))
        return 1
    version = next(iter(v.values()))
    dist = os.path.join(HERE, "dist")
    os.makedirs(dist, exist_ok=True)
    ext = os.path.join(dist, "gameready-%s.zip" % version)
    legacy = os.path.join(dist, "gameready-%s-blender3.zip" % version)
    with zipfile.ZipFile(ext, "w", zipfile.ZIP_DEFLATED) as z:         # extension: files at the top
        for f in FILES:
            z.write(os.path.join(SRC, f), f)
    with zipfile.ZipFile(legacy, "w", zipfile.ZIP_DEFLATED) as z:      # legacy add-on: one folder
        for f in FILES:
            if f != "blender_manifest.toml":
                z.write(os.path.join(SRC, f), "gameready/" + f)
    for p in (ext, legacy):
        print("%s  (%d KB)" % (p, os.path.getsize(p) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
