"""Rork Blender shot renderer.

Run inside Blender (headless)::

    blender -b --python src/rork/blender_scene.py -- --shot shots/reveal.json [--device auto|cpu|gpu]
            [--still-frame N --still-path out.png] [--force]

The shot JSON is produced by Rork from the project spec + Feel preset.  This file
must stay dependency-free beyond Blender's bundled Python (bpy, bmesh, mathutils).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time

import bpy
from mathutils import Vector


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    print(f"[rork-scene] {msg}", flush=True)


def ease_value(kind: str, t: float) -> float:
    t = min(1.0, max(0.0, t))
    if kind == "linear":
        return t
    if kind == "ease_in":
        return t * t * t
    if kind == "ease_out":
        return 1.0 - (1.0 - t) ** 3
    if kind == "gentle":
        # soft start, long elegant settle
        return 1.0 - (1.0 - t) ** 2.2
    # "smooth" / default: smootherstep
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp3(a, b, t: float):
    return [lerp(a[i], b[i], t) for i in range(3)]


def polar_position(target, az_deg: float, el_deg: float, dist: float) -> Vector:
    """Position around *target*. az=0 is in front of the product (-Y), positive az
    swings toward +X (product's right-hand cup), el raises the point."""
    az = math.radians(az_deg)
    el = math.radians(el_deg)
    return Vector(
        (
            target[0] + dist * math.sin(az) * math.cos(el),
            target[1] - dist * math.cos(az) * math.cos(el),
            target[2] + dist * math.sin(el),
        )
    )


def aim_rotation(obj, target: Vector) -> None:
    direction = target - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def set_linear(obj) -> None:
    ad = obj.animation_data
    if not ad or not ad.action:
        return
    try:
        fcurves = ad.action.fcurves
    except AttributeError:
        fcurves = []
        for layer in getattr(ad.action, "layers", []):
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", []):
                    fcurves.extend(bag.fcurves)
    for fc in fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"


def make_material(name: str, color=(0.02, 0.02, 0.02), roughness=0.4, metallic=0.0, specular=0.5):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular
    return mat


def make_emission_material(name: str, color=(1.0, 0.8, 0.5), strength=10.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*color, 1.0)
    em.inputs["Strength"].default_value = strength
    nt.links.new(em.outputs[0], out.inputs[0])
    return mat


# --------------------------------------------------------------------------- #
# scene construction
# --------------------------------------------------------------------------- #
def reset_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def import_product(asset: str, spec: dict, collection):
    product = spec.get("product", {})
    lift = float(product.get("lift", 0.075))
    scale = float(product.get("scale", 1.0))
    bpy.ops.import_scene.gltf(filepath=asset)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(f"no meshes imported from {asset}")
    rig = bpy.data.objects.new("RorkProductRig", None)
    rig.empty_display_size = 0.05
    collection.objects.link(rig)
    for m in meshes:
        m.parent = rig
    rig.scale = (scale, scale, scale)
    rig.location = (0.0, 0.0, lift)
    if product.get("tilt"):
        tx, ty, tz = product["tilt"]
        rig.rotation_euler = (math.radians(tx), math.radians(ty), math.radians(tz))
    log(f"imported {len(meshes)} meshes, lift={lift} scale={scale}")
    return rig


def build_backdrop(spec: dict, collection):
    bd = spec.get("backdrop", {})
    color = bd.get("color", (0.014, 0.015, 0.019))
    roughness = float(bd.get("roughness", 0.34))
    wall_height = float(bd.get("wall_height", 3.4))
    curve_start = float(bd.get("curve_start", 1.05))
    curve_radius = float(bd.get("curve_radius", 1.0))
    floor_back = float(bd.get("floor_back", 5.5))
    half_width = float(bd.get("half_width", 7.0))

    profile = []
    # floor from behind the camera to the start of the cove
    steps = 6
    for i in range(steps + 1):
        y = lerp(-floor_back, curve_start, i / steps)
        profile.append((y, 0.0))
    arc_steps = 20
    for i in range(1, arc_steps + 1):
        a = -math.pi / 2 + (math.pi / 2) * (i / arc_steps)
        profile.append((curve_start + curve_radius * math.cos(a), curve_radius + curve_radius * math.sin(a)))
    wall_steps = 4
    wall_start = curve_radius
    for i in range(1, wall_steps + 1):
        profile.append((curve_start + curve_radius, lerp(wall_start, wall_height, i / wall_steps)))

    xs = [-half_width, -half_width * 0.5, 0.0, half_width * 0.5, half_width]
    verts = []
    for x in xs:
        for (y, z) in profile:
            verts.append((x, y, z))
    n = len(profile)
    faces = []
    for xi in range(len(xs) - 1):
        for pi in range(n - 1):
            a = xi * n + pi
            b = a + 1
            c = (xi + 1) * n + pi + 1
            d = (xi + 1) * n + pi
            faces.append((a, b, c, d))
    mesh = bpy.data.meshes.new("RorkCyclorama")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("RorkCyclorama", mesh)
    collection.objects.link(obj)
    mat = make_material("RorkCycloramaMat", color=color, roughness=roughness, specular=0.5)
    obj.data.materials.append(mat)
    for poly in mesh.polygons:
        poly.use_smooth = True
    return obj


def build_bokeh(spec: dict, collection):
    count = 0
    for i, b in enumerate(spec.get("bokeh", []) or []):
        pos = b.get("pos", [0.0, 1.4, 0.8])
        radius = float(b.get("radius", 0.02))
        bpy.ops.mesh.primitive_uv_sphere_add(segments=20, ring_count=12, radius=radius, location=pos)
        obj = bpy.context.active_object
        obj.name = f"RorkBokeh_{i}"
        # operator links into the active collection; move to ours for determinism
        for coll in list(obj.users_collection):
            coll.objects.unlink(obj)
        collection.objects.link(obj)
        mat = make_emission_material(
            f"RorkBokehMat_{i}",
            color=b.get("color", (1.0, 0.78, 0.55)),
            strength=float(b.get("strength", 12.0)),
        )
        obj.data.materials.append(mat)
        obj.visible_shadow = False
        obj.visible_diffuse = False
        obj.visible_glossy = False
        count += 1
    if count:
        log(f"bokeh orbs: {count}")


def default_aim(spec: dict) -> list:
    product = spec.get("product", {})
    lift = float(product.get("lift", 0.075))
    return [0.0, 0.0, lift + 0.055]


def build_lights(spec: dict, collection):
    lights = []
    fallback_target = default_aim(spec)
    for i, ls in enumerate(spec.get("lights", [])):
        name = ls.get("name", f"light_{i}")
        ltype = ls.get("type", "area")
        ld = bpy.data.lights.new(f"Rork_{name}", type=ltype.upper())
        ld.color = ls.get("color", (1.0, 1.0, 1.0))
        energy = ls.get("energy", 30.0)
        ld.energy = float(energy[0] if isinstance(energy, (list, tuple)) else energy)
        if ltype == "area":
            size = ls.get("size", 0.5)
            if isinstance(size, (list, tuple)):
                ld.shape = "RECTANGLE"
                ld.size = float(size[0])
                ld.size_y = float(size[1])
            else:
                ld.shape = "SQUARE"
                ld.size = float(size)
            if "spread" in ls:
                ld.spread = math.radians(float(ls["spread"]))
        elif ltype == "spot":
            ld.spot_size = float(ls.get("spot_size", 1.0))
            ld.spot_blend = float(ls.get("spot_blend", 0.5))
            ld.shadow_soft_size = float(ls.get("radius", 0.05))
        elif ltype == "point":
            ld.shadow_soft_size = float(ls.get("radius", 0.05))

        lo = bpy.data.objects.new(f"Rork_{name}", ld)
        collection.objects.link(lo)
        aim = list(ls.get("aim", fallback_target))
        pos = polar_position(aim, float(ls.get("az", 0.0)), float(ls.get("el", 45.0)), float(ls.get("dist", 1.2)))
        lo.location = pos
        aim_rotation(lo, Vector(aim))
        lights.append((lo, ld, energy, ls))
    if lights:
        log(f"lights: {', '.join(l[0].name for l in lights)}")
    return lights


def build_camera(spec: dict, collection):
    cam_spec = spec["camera"]
    start = cam_spec["start"]
    end = cam_spec.get("end", start)
    cd = bpy.data.cameras.new("RorkCam")
    cd.sensor_width = 36.0
    cd.sensor_fit = "HORIZONTAL"
    cd.clip_start = 0.01
    cd.clip_end = 80.0
    fov = float(start["fov"])
    cd.lens = 18.0 / math.tan(math.radians(fov) / 2.0)
    fstop = float(cam_spec.get("fstop", 0.0) or 0.0)
    if fstop > 0:
        cd.dof.use_dof = True
        cd.dof.aperture_fstop = fstop
        cd.dof.aperture_blades = 7
    cam = bpy.data.objects.new("RorkCam", cd)
    collection.objects.link(cam)
    bpy.context.scene.camera = cam

    s_target = start.get("target", default_aim(spec))
    e_target = end.get("target", s_target)
    ease = cam_spec.get("ease", "smooth")
    roll = cam_spec.get("roll", 0.0)
    bias = float(cam_spec.get("focus_bias", 0.0))
    cam_keys = []
    for f in range(int(spec["frame_count"])):
        t = f / max(1, int(spec["frame_count"]) - 1)
        u = ease_value(ease, t)
        az = lerp(float(start["az"]), float(end["az"]), u)
        el = lerp(float(start["el"]), float(end["el"]), u)
        dist = lerp(float(start["dist"]), float(end["dist"]), u)
        fov_f = lerp(fov, float(end.get("fov", fov)), u)
        target = lerp3(s_target, e_target, u)
        pos = polar_position(target, az, el, dist)
        cam.location = pos
        aim_rotation(cam, Vector(target))
        if roll:
            cam.rotation_euler.rotate_axis("Z", math.radians(roll))
        cam_keys.append((pos.copy(), cam.rotation_euler.copy(), 18.0 / math.tan(math.radians(fov_f) / 2.0), dist + bias))
    return cam, cam_keys


def configure_render(spec: dict, device: str) -> str:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.resolution_x = int(spec["width"])
    scene.render.resolution_y = int(spec["height"])
    scene.render.resolution_percentage = 100
    scene.render.fps = int(spec.get("fps", 24))
    scene.render.fps_base = 1.0
    scene.render.use_file_extension = True
    scene.render.use_persistent_data = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 18
    scene.render.film_transparent = False
    scene.render.threads_mode = "AUTO"

    cy = scene.cycles
    cy.samples = int(spec.get("samples", 64))
    cy.use_adaptive_sampling = True
    cy.adaptive_threshold = float(spec.get("adaptive_threshold", 0.02))
    cy.use_denoising = bool(spec.get("denoise", True))
    if cy.use_denoising:
        cy.denoiser = spec.get("denoiser", "OPENIMAGEDENOISE")
        try:
            cy.denoising_input_passes = "RGB_ALBEDO_NORMAL"
        except Exception:
            pass
        try:
            cy.denoising_prefilter = "ACCURATE"
        except Exception:
            pass
    cy.max_bounces = 6
    cy.diffuse_bounces = 3
    cy.glossy_bounces = 4
    cy.transmission_bounces = 4
    cy.volume_bounces = 0
    cy.transparent_max_bounces = 4
    cy.caustics_reflective = False
    cy.caustics_refractive = False
    try:
        cy.use_light_tree = True
    except Exception:
        pass

    used = "cpu"
    if device in ("auto", "gpu"):
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for dt in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
            try:
                prefs.compute_device_type = dt
                prefs.refresh_devices()
            except Exception:
                continue
            devs = [d for d in prefs.devices if d.type == dt]
            if not devs:
                continue
            for d in prefs.devices:
                d.use = d.type == dt
            cy.device = "GPU"
            try:
                cy.denoising_use_gpu = True
            except Exception:
                pass
            used = f"gpu:{dt}"
            break
        else:
            cy.device = "CPU"
    else:
        cy.device = "CPU"
    if used == "cpu":
        cy.denoising_use_gpu = False

    vs = scene.view_settings
    vs.view_transform = spec.get("view_transform", "AgX")
    look = spec.get("look", "AgX - Medium High Contrast")
    try:
        vs.look = look
    except Exception:
        log(f"look '{look}' unavailable, keeping default")
    vs.exposure = float(spec.get("exposure", 0.0))
    vs.gamma = 1.0
    scene.display_settings.display_device = "sRGB"
    log(
        f"render {spec['width']}x{spec['height']} @ {scene.render.fps}fps, "
        f"{cy.samples} spp, denoise={cy.use_denoising}, device={used}, look={vs.look}, exposure={vs.exposure:+.2f}"
    )
    return used


def build_world(spec: dict):
    wspec = spec.get("world", {})
    world = bpy.data.worlds.new("RorkWorld")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs[0].default_value = (*wspec.get("color", (0.012, 0.016, 0.03)), 1.0)
    bg.inputs[1].default_value = float(wspec.get("strength", 0.35))
    bpy.context.scene.world = world


def apply_frame(f: int, rig, product_spec: dict, spin_ease: str, cam, cam_keys, lights, frame_count: int):
    n = max(1, frame_count - 1)
    t = f / n
    pos, rot, lens, focus = cam_keys[f]
    cam.location = pos
    cam.rotation_euler = rot
    cam.data.lens = lens
    if cam.data.dof.use_dof:
        cam.data.dof.focus_distance = focus

    spin0 = float(product_spec.get("spin_start", 0.0))
    spin1 = float(product_spec.get("spin_end", spin0))
    u = ease_value(spin_ease, t)
    rig.rotation_euler.z = math.radians(lerp(spin0, spin1, u))

    for lo, ld, energy, ls in lights:
        if isinstance(energy, (list, tuple)):
            ld.energy = float(lerp(energy[0], energy[1], t))


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    p = argparse.ArgumentParser(description="Rork Blender shot renderer")
    p.add_argument("--shot", required=True, help="path to shot JSON")
    p.add_argument("--device", default="auto", choices=["auto", "cpu", "gpu"])
    p.add_argument("--still-frame", type=int, default=None)
    p.add_argument("--still-path", default=None)
    p.add_argument("--force", action="store_true", help="re-render existing frames")
    p.add_argument("--frame-offset", type=int, default=0, help="testing: render only a slice")
    p.add_argument("--frame-limit", type=int, default=None)
    return p.parse_args(argv)


def main():
    args = parse_args()
    shot_path = os.path.abspath(args.shot)
    shot_dir = os.path.dirname(shot_path)
    with open(shot_path, "r", encoding="utf-8-sig") as fh:
        spec = json.load(fh)

    def resolve(p: str) -> str:
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(shot_dir, p))

    asset = resolve(spec["asset"])
    out_dir = resolve(spec["out_dir"])
    prefix = spec.get("frame_prefix", "f_")
    frame_count = int(spec["frame_count"])
    if args.frame_limit is not None:
        frame_count = min(frame_count, args.frame_limit)

    t0 = time.time()
    reset_scene()
    scene = bpy.context.scene
    coll = scene.collection

    rig = import_product(asset, spec, coll)
    build_backdrop(spec, coll)
    build_bokeh(spec, coll)
    build_world(spec)
    lights = build_lights(spec, coll)
    cam, cam_keys = build_camera(spec, coll)
    if len(cam_keys) < frame_count:
        # slice requested beyond original; reuse last key
        last = cam_keys[-1]
        cam_keys = cam_keys + [last] * (frame_count - len(cam_keys))
    used = configure_render(spec, args.device)

    product_spec = spec.get("product", {})
    spin_ease = product_spec.get("spin_ease", "smooth")

    if args.still_frame is not None:
        f = int(args.still_frame)
        still_path = os.path.abspath(args.still_path or os.path.join(out_dir, f"{prefix}{f:04d}.png"))
        os.makedirs(os.path.dirname(still_path), exist_ok=True)
        apply_frame(f, rig, product_spec, spin_ease, cam, cam_keys, lights, frame_count)
        scene.frame_set(f)
        scene.render.filepath = still_path
        log(f"RORK_SHOT_START {spec.get('id')} still={f} path={still_path}")
        bpy.ops.render.render(write_still=True)
        log(f"RORK_SHOT_DONE {spec.get('id')} still={f} elapsed={time.time() - t0:.1f}s")
        return

    os.makedirs(out_dir, exist_ok=True)
    log(f"RORK_SHOT_START {spec.get('id')} frames={frame_count} device={used}")
    rendered = 0
    skipped = 0
    for f in range(frame_count):
        path = os.path.join(out_dir, f"{prefix}{f:04d}.png")
        if (not args.force) and os.path.exists(path) and os.path.getsize(path) > 4096:
            skipped += 1
            continue
        apply_frame(f, rig, product_spec, spin_ease, cam, cam_keys, lights, frame_count)
        scene.frame_set(f)
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
        rendered += 1
        log(f"RORK_FRAME {spec.get('id')} {f + 1}/{frame_count} rendered={rendered} skipped={skipped} elapsed={time.time() - t0:.1f}s")
    log(f"RORK_SHOT_DONE {spec.get('id')} rendered={rendered} skipped={skipped} elapsed={time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
