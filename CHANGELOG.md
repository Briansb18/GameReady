# Changelog

## Unreleased
- `gameready_fix.py`: check, fix and re-check models from the command line, with before and after reports and a zip.

## 0.3.0
- **Fix it** panel in the Blender add-on: one-click fixes that work on a copy of your model (the original is hidden, never changed):
  - remove loose bits
  - limit bones per vertex
  - move the origin to the feet
  - fix a 100x size mix-up
  - shrink textures
  - reduce triangles (small parts are kept whole; the big meshes take the cut)
- After each fix the copy is checked again.

## 0.2.0
- Blender add-on: a **GameReady** tab in the 3D view sidebar. Checks run in a background Blender, so your scene is never changed.
- Click a stretched animation to see it on your model at its worst frame.
- Works as a Blender 4.2+ extension and as a Blender 3.x add-on.

## 0.1.0
- Command line checker: animation stretch with heat maps, polygon budget, textures, scale and orientation, mesh health, rig health, animation list and file size, graded for web, mobile or PC.
- HTML report for each model, plus a summary page for folders.
