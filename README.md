# GameReady

**Is this 3D model ready for a game?** Drop in a model made with an AI 3D tool (Hunyuan3D, Meshy, Tripo, Rodin...) or rigged by an auto-rigger, and GameReady tells you what will break before you find out in the engine:

- **Animation stretch, with heat maps.** Plays every animation and shows exactly where the skin tears or stretches.
- **Polygon budget, textures and file size**, graded for web, mobile or PC.
- **Scale and orientation:** 100x-too-big models, characters lying down, origins away from the feet.
- **Mesh health:** loose bits, floating fragments, flipped normals, broken edges.
- **Rig health:** unweighted vertices, too many bones per vertex, extra root bones.

Every problem comes with a plain-language fix.

> **Status:** v0.3.0: command line + Blender add-on with one-click fixes. Early days: tested on Windows with Blender 3.3, 4.2 and 5.3. [Bug reports welcome.](https://github.com/Briansb18/GameReady/issues)

**[Download the latest release](https://github.com/Briansb18/GameReady/releases/latest)**

## Blender add-on
**Install** (the zips are on the [Releases page](https://github.com/Briansb18/GameReady/releases/latest)):
- **Blender 4.2 and newer:** Edit > Preferences > Get Extensions > the arrow menu (top right) > **Install from Disk** > pick `gameready-0.3.0.zip`.
- **Blender 3.3 to 4.1:** Edit > Preferences > Add-ons > **Install** > pick `gameready-0.3.0-blender3.zip`, then tick the box next to GameReady.

**Use:** in the 3D view press **N** and open the **GameReady** tab. Choose web, mobile or PC, select your model and press **Check model** (or **Check a file...** for a model on disk). Blender keeps working while it checks, and your scene is never changed.

You get the verdict, every check with a fix, the stretch heat map and the worst animations. Click an animation to see it on your model at its worst frame. **Open full report** opens the full HTML report.

**Fix it:** under the results, a button for each problem a click can repair:
- remove loose bits
- limit bones per vertex
- move the origin to the feet
- fix a 100x size mix-up
- shrink textures
- reduce triangles

Fixes work on a copy of your model, in a "GameReady fixed" collection. Your original is hidden, never changed, and Ctrl+Z undoes a fix. After each fix the copy is checked again. Stretched animations have no button: they need re-weighting by hand, and the heat maps show where.

In the add-on's preferences you can set the reports folder, your own limits file, and frames per animation.

To build the zips yourself: `python build_addon.py` (they go in `dist/`).

## Command line

### What you need
- This repository (Code > Download ZIP, or `git clone`).
- **Blender** (free, [blender.org](https://www.blender.org)). GameReady runs it in the background to read the models. The command line works with Blender 3.3 and newer.
- **Python 3.8 or newer.**

### Use it
```
python gameready.py model.glb
python gameready.py model.glb --target web --open
python gameready.py my_models_folder --recursive
```
Reads `.glb`, `.gltf`, `.fbx` and `.obj`.

**Options:**

| Option | What it does |
|---|---|
| `--target web` / `mobile` / `pc` | Which budget to grade against (default: `pc`) |
| `--out FOLDER` | Where reports go (default `./gameready-reports`) |
| `--open` | Open the report in your browser when done |
| `--recursive` | Check models in sub-folders too |
| `--blender PATH` | Use a specific Blender (otherwise found automatically, or set `GAMEREADY_BLENDER`) |
| `--frames N` | Frames sampled per animation (more = slower, more thorough) |

It writes an HTML report for each model (plus a summary page when you check several). The reports folder gets a `.gdignore` file, so Godot won't import the report pictures.

### Fix models in one command
```
python gameready_fix.py model.glb --target web
python gameready_fix.py a.glb b.fbx c.glb
```
Checks each model, applies every standard fix it needs, checks again, and puts the fixed `.glb` with before and after reports in `./gameready-fixed`. When nothing fails any more it also makes a zip. If something needs work by hand, such as a stretched animation, it says so and makes no zip. Your original is never changed. Look at the "after" pictures before you use the result.

**Exit code** (checker): 0 = passed or warnings only, 1 = something failed, 2 = couldn't run. You can use it in build scripts.

## Grades
- **PASS:** fine for the target.
- **WARN:** usable, worth fixing.
- **FAIL:** will look or run wrong in a game.
- **INFO** and **SKIP** are notes and don't count.

## Change the limits
All budgets and thresholds live in [`gameready_core/targets.json`](gameready_core/targets.json) (or your own copy, picked in the add-on's preferences): triangles, texture size, bones, bone influences per vertex, file size per target, and the stretch limits. Edit it to match your game.

**How the stretch check grades:** it measures every edge of the skin in each animation against the rest pose. An animation warns when more than 0.25% of the skin stretches past 1.6x, and fails past 0.5%. A professionally rigged mannequin averages about 0.1%.

## Not tested yet
macOS and Linux, Blender versions between 4.3 and 5.2 (should work; tell us if they don't), and `.obj` / `.gltf` files.

## Support GameReady
GameReady is free. If it saves you time, you can [sponsor it on GitHub](https://github.com/sponsors/Briansb18). Bugs and ideas go in [Issues](https://github.com/Briansb18/GameReady/issues).

## Licence
GPL-3.0-or-later, like Blender itself. See [LICENSE](LICENSE). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

---
Free and open source. Made by the team behind [arcadeai.io](https://arcadeai.io), a home for AI-made games.
