# GameReady: is this 3D model ready for a game?
# This folder is both the Blender add-on (View3D > Sidebar > GameReady) and the shared core that the
# command line (gameready.py) uses. Outside Blender only report.py is imported, so bpy is optional here.
#
# Free software: GPL-3.0-or-later. Made by the team behind arcadeai.io.

bl_info = {
    "name": "GameReady",
    "author": "ArcadeAI",
    "version": (0, 3, 0),
    "blender": (3, 3, 0),
    "location": "View3D > Sidebar > GameReady",
    "description": "Check if a 3D model is ready for a game: animation stretch heat maps, polygons, textures, scale, mesh and rig health",
    "doc_url": "https://arcadeai.io",
    "category": "Import-Export",
}

try:
    import bpy  # noqa: F401
except ImportError:      # imported by the command line, outside Blender
    bpy = None

if bpy is not None:
    from . import addon

    def register():
        addon.register()

    def unregister():
        addon.unregister()
