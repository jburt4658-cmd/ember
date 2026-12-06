"""Render the controller-pairing animation for EMBER's setup screens.

    blender -b --python tools/render-controller.py -- MODEL.glb OUTDIR [FRAMES]

Uses the GPU automatically when there is one (RENDER_DEVICE=cpu forces the CPU).

Writes OUTDIR/power_000.png..., OUTDIR/pair_000.png... (transparent PNGs) and
OUTDIR/anim.json with the on-screen position of the Xbox button and the pair
button in every frame, so the launcher can draw highlights on them.

The model (glTF: Y up, front facing -Z) is mirrored left-to-right, which this
particular model needs for the face buttons to sit on the right.
"""
import json
import math
import os
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
MODEL, OUT = argv[0], argv[1]
FRAMES = int(argv[2]) if len(argv) > 2 else 32
W, H = 560, 360
os.makedirs(OUT, exist_ok=True)

# ---------------------------------------------------------------- scene ----
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
bpy.ops.import_scene.gltf(filepath=MODEL)
meshes = [o for o in scene.objects if o.type == "MESH"]
for o in meshes:
    if o.name.startswith("Cube"):          # a stray default cube in the export
        bpy.data.objects.remove(o, do_unlink=True)
meshes = [o for o in scene.objects if o.type == "MESH"]

# A pivot at the controller's centre: mirrors it and does the gentle sway.
lo = Vector((min(v[i] for o in meshes for v in (o.matrix_world @ Vector(c) for c in o.bound_box)) for i in range(3)))
hi = Vector((max(v[i] for o in meshes for v in (o.matrix_world @ Vector(c) for c in o.bound_box)) for i in range(3)))
centre = (lo + hi) / 2
pivot = bpy.data.objects.new("pivot", None)
scene.collection.objects.link(pivot)
pivot.location = centre
for o in meshes:
    if o.parent is None:
        o.parent = pivot
        o.matrix_parent_inverse = pivot.matrix_world.inverted()
pivot.scale = (-1, 1, 1)                   # mirror left-to-right
# Blender's importer lays this model on its back (face up, top edge toward -Y):
# stand it up so the face looks at the camera (+Y) with the top edge up.
UPRIGHT = math.radians(-90)
pivot.rotation_euler = (UPRIGHT, 0, 0)

# Camera in front (+Y) and a little above (+Z), so the top edge (pair button) shows.
cam_data = bpy.data.cameras.new("cam")
cam_data.lens = 58
cam = bpy.data.objects.new("cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
direction = Vector((0, 1.0, 0.62)).normalized()      # in front, from above
cam.location = centre + direction * 36
track = cam.constraints.new("TRACK_TO")
track.target = pivot
track.track_axis = "TRACK_NEGATIVE_Z"
track.up_axis = "UP_Y"


def light(name, kind, loc, energy, size=6, color=(1, 1, 1)):
    d = bpy.data.lights.new(name, kind)
    d.energy = energy
    d.color = color
    if kind == "AREA":
        d.size = size
    o = bpy.data.objects.new(name, d)
    o.location = centre + Vector(loc)
    scene.collection.objects.link(o)
    t = o.constraints.new("TRACK_TO")
    t.target = pivot
    t.track_axis = "TRACK_NEGATIVE_Z"
    t.up_axis = "UP_Y"


light("key", "AREA", (-14, 18, 20), 5200, 10)
light("fill", "AREA", (16, 14, 6), 1600, 12, (1.0, 0.93, 0.85))
light("rim", "AREA", (0, -20, 14), 3000, 8, (1.0, 0.75, 0.55))     # warm EMBER rim light

world = bpy.data.worlds.new("world")
scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.05, 0.045, 0.045, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.6

# ------------------------------------------------- the Xbox button's glow ----
xbox = scene.objects.get("Xbox_button")
pair_btn = scene.objects.get("Top_button")
glow_mats = []
if xbox:
    for slot in xbox.material_slots:
        m = slot.material
        if m and "white" in m.name.lower():       # the light-up logo part, not the black outline
            g = m.copy()
            g.name = "xbox_glow"
            slot.link = "OBJECT"
            slot.material = g
            bsdf = next(n for n in g.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            bsdf.inputs["Emission Color"].default_value = (1, 1, 1, 1)
            glow_mats.append(bsdf)

# --------------------------------------------------------------- render ----
scene.render.engine = "CYCLES"


def use_gpu():
    """Use the GPU if there is one (OptiX on RTX cards, then CUDA/HIP/oneAPI/Metal)."""
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
    except KeyError:
        return False
    for kind in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.get_devices()
        gpus = [d for d in prefs.devices if d.type == kind]
        if gpus:
            for d in prefs.devices:
                d.use = d.type == kind
            scene.cycles.device = "GPU"
            print(f"Rendering on {kind}: " + ", ".join(d.name for d in gpus), flush=True)
            return True
    return False


if os.environ.get("RENDER_DEVICE", "auto").lower() == "cpu" or not use_gpu():
    scene.cycles.device = "CPU"
    print("Rendering on the CPU", flush=True)
# Denoise when this Blender has a denoiser (blender.org builds do; Ubuntu's
# doesn't): then far fewer samples are needed for clean frames.
try:
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    denoise = bpy.app.build_options.openimagedenoise if hasattr(bpy.app.build_options, "openimagedenoise") else True
except (TypeError, AttributeError):
    denoise = False
scene.cycles.use_denoising = bool(denoise)
scene.cycles.samples = int(os.environ.get("SAMPLES", "32" if denoise else "96"))
scene.render.film_transparent = True
scene.render.resolution_x, scene.render.resolution_y = W, H
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
scene.view_settings.view_transform = "Filmic" if "Filmic" in [i.name for i in type(scene.view_settings).bl_rna.properties["view_transform"].enum_items] else "Standard"


def screen_pos(obj):
    if not obj:
        return None
    bpy.context.view_layer.update()
    c = sum((obj.matrix_world @ Vector(v) for v in obj.bound_box), Vector()) / 8
    p = world_to_camera_view(scene, cam, c)
    return [round(p.x * W, 1), round((1 - p.y) * H, 1)]


meta = {"size": [W, H], "frames": FRAMES, "fps": 16, "clips": {}}
# Per clip: "power" faces the controller; "pair" looks down more, so the
# pair button on the top edge is clearly visible.
CAMERA = {"power": (Vector((0, 1.0, 0.5)), 36), "pair": (Vector((0, 0.75, 1.15)), 32)}
for clip in ("power", "pair"):
    view, dist = CAMERA[clip]
    cam.location = centre + view.normalized() * dist
    positions = []
    for f in range(FRAMES):
        t = f / FRAMES                                  # 0..1, loops seamlessly
        pivot.rotation_euler = (UPRIGHT + math.radians(4 * math.sin(2 * math.pi * t * 2)), 0,
                                math.radians(9 * math.sin(2 * math.pi * t)))
        if clip == "power":                             # slow "breathing" glow
            level = 0.5 + 0.5 * math.sin(2 * math.pi * t)
            strength = 0.4 + 7 * level
        else:                                           # fast flashing: pairing mode
            strength = 9 if (f // 2) % 2 == 0 else 0.3
        for b in glow_mats:
            b.inputs["Emission Strength"].default_value = strength
        scene.render.filepath = os.path.join(OUT, f"{clip}_{f:03d}.png")
        bpy.ops.render.render(write_still=True)
        positions.append({"xbox": screen_pos(xbox), "pair": screen_pos(pair_btn)})
        print(f"rendered {clip} {f + 1}/{FRAMES}", flush=True)
    meta["clips"][clip] = positions
json.dump(meta, open(os.path.join(OUT, "anim.json"), "w"), indent=1)
print("done", OUT)
