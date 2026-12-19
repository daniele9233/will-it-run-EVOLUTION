"""Blender background worker. This file runs under Blender's bundled Python."""
import json
import math
import sys
import time
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Vector

ARGS = sys.argv[sys.argv.index("--") + 1:]
if ARGS != ["--devices"]:
    CONFIG = json.loads(Path(ARGS[0]).read_text(encoding="utf-8"))
    OUT = Path(CONFIG["out"])
    sys.path.insert(0, str(Path(CONFIG["kit"]) / "scripts"))
    sys.path.insert(0, str(Path(__file__).parent))
    from stage import Stage, presets
    from olw import mats, view
    from olw.core import to_object
    from photoreal_details import add_details
    from camera_match import fit_camera, fit_composition
    import photoreal_styles as looks

    STYLE = CONFIG.get("style", "cycles")
    DIRECTION = CONFIG.get("direction") or dict(zip(looks.KEYS, looks.DEFAULTS[STYLE]))

STONES = {"STONE", "STONEFINE", "BLOCKS", "MARBLE", "GRANITE", "GRANITE_PALE", "COBBLE", "PLASTER", "ASHLAR"}
MATERIALS = {
    "STONE": ("STONE", (0.75, 0.68, 0.57)),
    "STONEFINE": ("STONEFINE", (0.65, 0.59, 0.51)),
    "BLOCKS": ("BLOCKS", (0.88, 0.84, 0.76)),
    "GRANITE": ("GRANITE", (0.78, 0.48, 0.41)),
    "GRANITE_PALE": ("GRANITE", (0.92, 0.91, 0.86)),
    "GRANITE_SHAFT": ("GRANITE", (0.66, 0.38, 0.28)),
    "GRANITE_PALE_SHAFT": ("GRANITE", (0.77, 0.73, 0.64)),
    "ASHLAR": ("STONE", (0.75, 0.68, 0.57)),
    "MARBLE": ("STONEFINE", (0.89, 0.87, 0.80)),
    "WATER": ("WATER", (0.011, 0.205, 0.223)),
    "FOAM": ("WATER", (0.91, 0.97, 0.98)),
    "IRON": ("IRON", (0.21, 0.22, 0.24)),
    "BRASS": ("BRASS", (0.63, 0.36, 0.12)),
    "BRONZE": ("BRASS", (0.48, 0.30, 0.115)),
    "WOOD": ("WOOD", (0.72, 0.62, 0.49)),
    "PLASTER": ("PLASTER", (0.90, 0.84, 0.75)),
    "GLASS": ("GLASS", (0.91, 0.97, 0.99)),
    "TERRACOTTA": ("TERRACOTTA", (0.80, 0.51, 0.36)),
    "COBBLE": ("COBBLE", (0.55, 0.53, 0.50)),
    "COBBLEFAR": ("COBBLEFAR", (0.70, 0.68, 0.65)),
    "FOLIAGE": ("LEAF", (0.39, 0.55, 0.22)),
    "EARTH": ("GROUND", (0.41, 0.39, 0.29)),
}


def cycle_devices(*, activate=False):
    available = []
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for candidate in (("METAL",) if sys.platform == "darwin" else ("OPTIX", "CUDA")):
        try:
            prefs.compute_device_type = candidate
            prefs.refresh_devices()
        except (TypeError, RuntimeError):
            continue
        if any(device.type == candidate for device in prefs.devices):
            available.append(candidate)
            if activate:
                for device in prefs.devices:
                    device.use = device.type == candidate
                break
    return [*available, "CPU"]


def cycles(scene):
    scene.render.engine = "CYCLES"
    backend = cycle_devices(activate=True)[0]
    scene.cycles.device = "CPU" if backend == "CPU" else "GPU"
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.max_bounces = 10
    scene.cycles.transmission_bounces = 8
    scene.cycles.sample_clamp_indirect = 4
    scene.cycles.adaptive_threshold = 0.025
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.unit_settings.system = "METRIC"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    print("PRISM_CYCLES_DEVICE", backend, flush=True)
    return backend


def material(role, preview=False):
    key, tint = MATERIALS[role]
    if STYLE != "cycles":
        color = looks.tint(looks.palette(role, tint, STYLE), DIRECTION)
        return looks.style_material(role, color, STYLE, DIRECTION, preview=preview,
                                    ground=role in {"COBBLE", "COBBLEFAR", "EARTH"})
    tint = looks.tint(tint, DIRECTION)
    data = mats.TABLE[key]
    mat = bpy.data.materials.new(f"{role}{' · glTF' if preview else ''}")
    mat.diffuse_color = (*tint, 1)
    mat.use_nodes = True
    k = mats.N(mat)
    bs = next(n for n in k.t.nodes if n.type == "BSDF_PRINCIPLED")
    out = next(n for n in k.t.nodes if n.type == "OUTPUT_MATERIAL")
    bs.inputs["Base Color"].default_value = (*tint, 1)
    bs.inputs["Roughness"].default_value = data.get("rough", .6) * .75
    bs.inputs["Metallic"].default_value = data.get("metal", 0)
    coords = k.n("ShaderNodeTexCoord")
    if "set" in data:
        if preview:
            k.uv = coords.outputs["UV"]
        else:
            k.uv = coords.outputs["Object"]
        def texture(suffix, is_data=False):
            if preview:
                return k.n("ShaderNodeTexImage", image=mats.img(data["set"] + suffix, is_data))
            image = k.tex(data["set"] + suffix, data["uv"], is_data)
            image.projection = "BOX"
            image.projection_blend = .25
            return image
        albedo = texture("_c.jpg").outputs[0]
        roughness = k.sep(texture("_r.jpg", True).outputs[0])[1]
        normal_color = texture("_n.png", True).outputs[0]
        if preview:
            normal = k.n("ShaderNodeNormalMap")
            normal.inputs["Strength"].default_value = data.get("n", 1.0)
            k.l(normal_color, normal.inputs["Color"])
            k.l(normal.outputs[0], bs.inputs["Normal"])
            k.l(roughness, bs.inputs["Roughness"])
        else:
            gain = 1.7 if data.get("neutral") else 1.0
            albedo = k.mix(1.0, albedo, (*(c * gain for c in tint), 1), "MULTIPLY")
            if role in STONES:
                ao = k.n("ShaderNodeAmbientOcclusion", samples=8)
                ao.inputs["Distance"].default_value = .45
                dirt = k.n("ShaderNodeValToRGB")
                lo, hi = dirt.color_ramp.elements
                lo.position, lo.color = .15, (.19, .145, .105, 1)
                hi.position, hi.color = .85, (1, 1, 1, 1)
                k.l(ao.outputs["AO"], dirt.inputs[0])
                albedo = k.mix(1.0, albedo, dirt.outputs[0], "MULTIPLY")
            # Tangent maps cannot be blended across three projected planes in a single tangent basis.
            # The kit's packed AO/roughness and RGB normal variation supply a seamless scalar relief.
            channel = k.sep(normal_color)[2]
            bump = k.n("ShaderNodeBump")
            bump.inputs["Strength"].default_value = .32 * data.get("n", 1.0)
            bump.inputs["Distance"].default_value = .045 if role in STONES else .01
            k.l(k.math("MULTIPLY", channel, k.sep(albedo)[0]), bump.inputs["Height"])
            k.l(bump.outputs[0], bs.inputs["Normal"])
            k.l(k.math("MULTIPLY", roughness, data.get("rough", .8), True), bs.inputs["Roughness"])
        k.l(albedo, bs.inputs["Base Color"])
    if not preview and role == "ASHLAR":
        masonry(k, bs, coords.outputs["Object"])
    if not preview and role in {"GRANITE_SHAFT", "GRANITE_PALE_SHAFT"}:
        polish_granite(k, bs, coords.outputs["Object"], tint)
    if role in {"WATER", "GLASS", "FOAM"}:
        bs.inputs["Transmission Weight"].default_value = {"WATER": .88, "GLASS": .97, "FOAM": .35}[role]
        bs.inputs["IOR"].default_value = 1.333 if role != "GLASS" else 1.45
        bs.inputs["Roughness"].default_value = .35 if role == "FOAM" else .03
    if role == "FOAM":
        bs.inputs["Subsurface Weight"].default_value = .6
    if role in {"WATER", "FOAM"} and not preview:
        coord = coords.outputs["Object"]
        if role == "FOAM":
            stretch = k.n("ShaderNodeVectorMath", operation="MULTIPLY")
            stretch.inputs[1].default_value = (2.5, 2.5, .2)
            k.l(coord, stretch.inputs[0])
            coord = stretch.outputs[0]
        ripple = k.n("ShaderNodeTexNoise")
        micro = k.n("ShaderNodeTexNoise")
        for wave, scale in ((ripple, 5), (micro, 36)):
            k.l(coord, wave.inputs["Vector"])
            wave.inputs["Scale"].default_value = scale
            wave.inputs["Detail"].default_value = 2.5
        wave_height = k.math("ADD", ripple.outputs["Fac"], k.math("MULTIPLY", micro.outputs["Fac"], .32))
        bump = k.n("ShaderNodeBump")
        bump.inputs["Strength"].default_value = .36
        bump.inputs["Distance"].default_value = .065
        k.l(wave_height, bump.inputs["Height"])
        k.l(bump.outputs[0], bs.inputs["Normal"])
        if role == "FOAM":
            k.l(k.smooth(.36, .72, ripple.outputs["Fac"]), bs.inputs["Alpha"])
        else:
            bs.inputs["Base Color"].default_value = (.29, .75, .77, 1)
            absorption = k.n("ShaderNodeVolumeAbsorption")
            absorption.inputs["Color"].default_value = (*tint, 1)
            absorption.inputs["Density"].default_value = .64
            k.l(absorption.outputs[0], out.inputs["Volume"])
    return mat


def masonry(k, bs, coordinate):
    base = bs.inputs["Base Color"].links[0].from_socket
    old_normal = bs.inputs["Normal"].links[0].from_socket
    split = k.n("ShaderNodeSeparateXYZ")
    k.l(coordinate, split.inputs[0])
    layout = k.n("ShaderNodeCombineXYZ")
    for xyz, slot in zip(("X", "Z", "Y"), layout.inputs):
        k.l(split.outputs[xyz], slot)
    joints = k.n("ShaderNodeTexBrick", offset=.5, offset_frequency=2)
    joints.inputs["Scale"].default_value = 1
    joints.inputs["Brick Width"].default_value = 1.08
    joints.inputs["Row Height"].default_value = .40
    joints.inputs["Mortar Size"].default_value = .005
    joints.inputs["Mortar Smooth"].default_value = .003
    joints.inputs["Color1"].default_value = (.86,.82,.75,1)
    joints.inputs["Color2"].default_value = (1,1,.98,1)
    joints.inputs["Mortar"].default_value = (.62,.56,.47,1)
    k.l(layout.outputs[0], joints.inputs["Vector"])
    k.l(k.mix(1, base, joints.outputs["Color"], "MULTIPLY"), bs.inputs["Base Color"])
    cut = k.n("ShaderNodeBump", invert=True)
    cut.inputs["Strength"].default_value = .32
    cut.inputs["Distance"].default_value = .012
    k.l(old_normal, cut.inputs["Normal"])
    k.l(joints.outputs["Fac"], cut.inputs["Height"])
    k.l(cut.outputs[0], bs.inputs["Normal"])


def polish_granite(k, bs, coordinate, tint):
    noise = k.n("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 106
    noise.inputs["Detail"].default_value = 2.8
    k.l(coordinate, noise.inputs["Vector"])
    palette = k.n("ShaderNodeValToRGB")
    lower, upper = palette.color_ramp.elements
    lower.position, lower.color = .24, (*(c*.29 for c in tint),1)
    upper.position, upper.color = .79, (*(min(1,c*1.22) for c in tint),1)
    k.l(noise.outputs["Fac"], palette.inputs[0])
    k.l(palette.outputs[0], bs.inputs["Base Color"])
    k.l(k.math("ADD", .28, k.math("MULTIPLY", noise.outputs["Fac"], .20)), bs.inputs["Roughness"])
    grain = k.n("ShaderNodeBump")
    grain.inputs["Strength"].default_value = .23
    grain.inputs["Distance"].default_value = .012
    k.l(noise.outputs["Fac"], grain.inputs["Height"])
    k.l(grain.outputs[0], bs.inputs["Normal"])


def import_parts():
    objects = []
    replace_cobble = CONFIG["ground"] == "piazza_cobble" and len(CONFIG["parts"]) > 1
    for part in CONFIG["parts"]:
        role = part["role"]
        if role == "COBBLE" and replace_cobble:
            continue
        bpy.ops.wm.stl_import(filepath=str(Path(CONFIG["geometry"]) / part["file"]), use_facet_normal=False)
        obj = bpy.context.selected_objects[0]
        obj.name = role
        obj.data.materials.append(material(role))
        for polygon in obj.data.polygons:
            polygon.use_smooth = True
        obj.data.set_sharp_from_angle(angle=math.radians(35))
        if role not in {"WATER", "FOAM", "FOLIAGE"}:
            bevel = obj.modifiers.new("Micro-smusso CAD", "BEVEL")
            bevel.width = .015
            bevel.segments = 2
            bevel.limit_method = "ANGLE"
            bevel.angle_limit = math.radians(30)
            bevel.use_clamp_overlap = True
            bevel.harden_normals = True
            normal = obj.modifiers.new("Normali pesate", "WEIGHTED_NORMAL")
            normal.keep_sharp = True
        objects.append(obj)
    bpy.context.view_layer.update()
    return objects


def bounds(objects):
    framed = [obj for obj in objects if obj.name != "COBBLE"] or objects
    points = [obj.matrix_world @ Vector(point) for obj in framed for point in obj.bound_box]
    if not points:
        raise RuntimeError("Nessuna geometria da inquadrare.")
    lo = Vector(tuple(min(p[i] for p in points) for i in range(3)))
    hi = Vector(tuple(max(p[i] for p in points) for i in range(3)))
    return lo, hi, points


def ground(lo, hi):
    preset = CONFIG["ground"]
    if preset == "none":
        return
    center = (lo + hi) / 2
    span = max(*(hi - lo), .5)
    z = lo.z - .009
    if preset == "piazza_cobble":
        if STYLE in {"anime", "low-poly"}:
            looks.planar_ground(center, span * 3.2, z, STYLE, DIRECTION)
            horizon = view.ground(span * 20, (.12, .105, .09))
            horizon.data.materials[0] = material("COBBLEFAR")
            horizon.location = (center.x, center.y, z - .04)
            return
        stage = Stage(seed=17)
        half = min(19, max(4, (hi.x - lo.x) * .5 + 2.4))
        front = min(18, max(4, (hi.y - lo.y) * .5 + 9.0))
        stage.pave(half=half, start=-front, end=min(8, front * .55))
        for name, geometry in stage.parts:
            obj = to_object(geometry, name, mats.get, weighted=False)
            obj.location = (center.x, center.y, z)
            if DIRECTION["wetness"]:
                for mat in obj.data.materials:
                    for node in mat.node_tree.nodes if mat and mat.use_nodes else ():
                        if node.type == "BSDF_PRINCIPLED":
                            node.inputs["Coat Weight"].default_value = DIRECTION["wetness"] * .8
                            node.inputs["Coat Roughness"].default_value = .18
        floor = view.ground(span * 20, (.12, .105, .09))
        floor.data.materials[0] = material("COBBLEFAR")
        floor.location = (center.x, center.y, z - .04)
    elif preset == "marble_plinth":
        radius = max(hi.x - lo.x, hi.y - lo.y, .3) * .73
        bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=radius, depth=span * .075,
                                           location=(center.x, center.y, z - span * .0375))
        obj = bpy.context.object
        obj.name = "Basamento"
        obj.data.materials.append(material("MARBLE"))
        bevel = obj.modifiers.new("Bordo", "BEVEL")
        bevel.width = span * .012
        bevel.segments = 4
        view.ground(span * 20, (.16, .17, .18)).location.z = z - span * .075
    elif preset == "studio_cyclorama":
        profile = [(-12, 0), (1.7, 0)]
        profile += [(1.7 + math.sin(a), 1 - math.cos(a))
                    for a in (math.pi * i / 32 for i in range(1, 17))]
        profile.append((2.7, 6))
        mesh = bpy.data.meshes.new("Cyclorama")
        verts = [(center.x + side * span * 9, center.y + y * span, z + h * span)
                 for y, h in profile for side in (-1, 1)]
        mesh.from_pydata(verts, [], [(i, i + 1, i + 3, i + 2)
                                   for i in range(0, len(verts) - 2, 2)])
        obj = bpy.data.objects.new("Cyclorama", mesh)
        bpy.context.scene.collection.objects.link(obj)
        neutral = bpy.data.materials.new("Cyclorama · grigio")
        neutral.diffuse_color = (.23, .24, .26, 1)
        mesh.materials.append(neutral)
        for polygon in mesh.polygons:
            polygon.use_smooth = True
    else:
        floor = view.ground(span * 20)
        floor.data.materials[0] = material("EARTH")
        floor.location = (center.x, center.y, z)


def lighting(scene, center, span):
    preset = CONFIG["light"]
    if preset != "studio":
        cfg = presets()[preset]
        world = view.sky(cfg["sky"], **cfg["colors"])
        tree = world.node_tree
        coords = next(node for node in tree.nodes if node.type == "TEX_COORD")
        vertical = next(node for node in tree.nodes if node.type == "SEPXYZ")
        tree.links.new(coords.outputs["Normal"], vertical.inputs[0])
        sky_backdrop(tree, coords.outputs["Normal"], preset)
        view.sun(cfg["dir"], cfg["sun"], cfg["key"], cfg["angle"])
        scene.view_settings.exposure = min(cfg["exposure"], .35) if preset != "blue" else cfg["exposure"]
        if preset == "blue":
            area(center, Vector((-.46, -.58, .38)), span, 13 * cfg["lamps"], (.99, .62, .32), .25)
            area(center, Vector((.44, -.45, .34)), span, 9 * cfg["lamps"], (1, .71, .47), .27)
        return
    view.sky(.25, zen=(.40, .46, .54), hor=(.56, .57, .60))
    area(center, Vector((-.55, -.64, .75)), span, 180, (1, .90, .78), .65)
    area(center, Vector((.66, -.28, .45)), span, 95, (.73, .85, 1), .75)
    area(center, Vector((.15, .65, .75)), span, 125, (1, .97, .87), .5)


def sky_backdrop(tree, ray, preset):
    """Keep the kit's environment lighting and expose a separate photographic sky to the camera."""
    nodes, links = tree.nodes, tree.links
    outdoor = next(node for node in nodes if node.type == "BACKGROUND")
    output = next(node for node in nodes if node.type == "OUTPUT_WORLD")
    backdrop = nodes.new("ShaderNodeBackground")
    zenith, horizon, cloud = {
        "honey": ((.075, .27, .61, 1), (.48, .55, .66, 1), (.75, .70, .62, 1)),
        "sea": ((.052, .26, .65, 1), (.47, .64, .81, 1), (.93, .95, .98, 1)),
        "blue": ((.013, .023, .082, 1), (.14, .20, .37, 1), (.19, .23, .36, 1)),
    }[preset]
    coord = nodes.new("ShaderNodeVectorMath")
    coord.operation = "SCALE"
    coord.inputs["Scale"].default_value = -1
    links.new(ray, coord.inputs[0])
    xyz = nodes.new("ShaderNodeSeparateXYZ")
    links.new(coord.outputs[0], xyz.inputs[0])
    gradient = nodes.new("ShaderNodeValToRGB")
    lower, upper = gradient.color_ramp.elements
    lower.position, lower.color = 0, horizon
    upper.position, upper.color = .37, zenith
    links.new(xyz.outputs["Z"], gradient.inputs[0])
    texture = nodes.new("ShaderNodeTexNoise")
    texture.inputs["Scale"].default_value = 8.5
    texture.inputs["Detail"].default_value = 4
    links.new(coord.outputs[0], texture.inputs["Vector"])
    cutoff = nodes.new("ShaderNodeMapRange")
    cutoff.interpolation_type = "SMOOTHSTEP"
    cutoff.inputs["From Min"].default_value = .58
    cutoff.inputs["From Max"].default_value = .76
    cutoff.inputs["To Max"].default_value = .72
    links.new(texture.outputs["Fac"], cutoff.inputs["Value"])
    colors = nodes.new("ShaderNodeMix")
    colors.data_type = "RGBA"
    links.new(cutoff.outputs[0], colors.inputs[0])
    links.new(gradient.outputs[0], colors.inputs[6])
    colors.inputs[7].default_value = cloud
    links.new(colors.outputs[2], backdrop.inputs["Color"])
    backdrop.inputs["Strength"].default_value = .78
    path = nodes.new("ShaderNodeLightPath")
    mix = nodes.new("ShaderNodeMixShader")
    links.new(path.outputs["Is Camera Ray"], mix.inputs[0])
    links.new(outdoor.outputs[0], mix.inputs[1])
    links.new(backdrop.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], output.inputs["Surface"])


def area(center, offset, span, power, color, size):
    light = bpy.data.lights.new("Softbox", "AREA")
    light.energy = power * span * span
    light.color = color
    light.shape = "DISK"
    light.size = span * size
    obj = bpy.data.objects.new("Softbox", light)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = center + offset * span
    obj.rotation_euler = (center - obj.location).to_track_quat("-Z", "Y").to_euler()


def frame(center, points, direction, width, height, fill=.83):
    ray = Vector(direction).normalized()
    orient = ray.to_track_quat("Z", "Y")
    half_x = 36 / 70 * fill
    half_y = half_x * height / width
    local = [orient.inverted() @ (point - center) for point in points]
    distance = max(max(abs(p.x) / half_x, abs(p.y) / half_y) + p.z for p in local)
    distance = max(distance, .025)
    cam = view.camera(center + ray * distance, center, 35)
    cam.data.sensor_fit = "HORIZONTAL"
    cam.data.clip_start = max(.001, distance * .001)
    cam.data.clip_end = max(100, distance * 100)
    cam.data.dof.use_dof = True
    cam.data.dof.focus_distance = distance
    cam.data.dof.aperture_fstop = 5.6
    return cam


def frame_model_camera(scene, spec, points, width, height, span, floor):
    position, target, lens = spec
    origin, aim = Vector(position), Vector(target)
    cam = view.camera(origin, aim, lens)
    cam.data.sensor_fit = "HORIZONTAL"
    scene.render.resolution_x, scene.render.resolution_y = width, height
    offset = origin - aim
    for step in range(10):
        # Back away horizontally to keep low-angle shots above the plaza.
        distance = 1.12**step
        cam.location = (aim.x + offset.x*distance, aim.y + offset.y*distance,
                        max(origin.z, floor + .15) if floor is not None else origin.z)
        cam.rotation_euler = (aim - cam.location).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        projected = [world_to_camera_view(scene, cam, point) for point in points]
        if all(p.z > 0 and .022 < p.x < .978 and .022 < p.y < .978 for p in projected):
            cam.data.clip_start = .005
            cam.data.clip_end = max(120, span * 30, (cam.location - aim).length*2)
            cam.data.dof.use_dof = True
            cam.data.dof.focus_distance = (cam.location - aim).length
            cam.data.dof.aperture_fstop = 8
            return cam, step > 0
    bpy.data.objects.remove(cam, do_unlink=True)
    return None, False


def match_photo(cam, spec, minimum_height):
    bpy.context.view_layer.update()
    flip = Matrix.Diagonal(Vector((1, -1, -1)))
    rotation = flip @ cam.matrix_world.to_quaternion().to_matrix().transposed()
    focal = cam.data.lens * spec["width"] / cam.data.sensor_width
    rotation, location, report = fit_camera(spec, cam.location, rotation, focal, minimum_height)
    cam.matrix_world = Matrix.Translation(Vector(location)) @ (Matrix(rotation).transposed() @ flip).to_4x4()
    center = np.mean([pair["world"] for pair in spec["landmarks"]], axis=0)
    cam.data.dof.focus_distance = (cam.location - Vector(center)).length
    cam.data.clip_end = max(cam.data.clip_end, cam.data.dof.focus_distance * 4)
    return report


def compose_photo(objects, spec, width, height, floor):
    framed = [obj for obj in objects if obj.name not in {"COBBLE", "FOAM"}] or objects
    coordinates = []
    for obj in framed:
        values = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
        obj.data.vertices.foreach_get("co", values)
        transform = np.asarray(obj.matrix_world)
        coordinates.append(values.reshape(-1, 3) @ transform[:3, :3].T + transform[:3, 3])
    points = np.concatenate(coordinates)
    location, forward, shift, box = fit_composition(points, spec, width / height, floor)
    cam = view.camera(Vector(location), Vector(location + forward), spec["lens"])
    cam.data.sensor_fit = "HORIZONTAL"
    cam.data.shift_x = -shift[0]
    cam.data.shift_y = shift[1] * height / width
    distance = np.linalg.norm(location - (points.min(axis=0) + points.max(axis=0)) / 2)
    cam.data.clip_start = max(.001, distance * .00025)
    cam.data.clip_end = max(120, distance * 100)
    cam.data.dof.use_dof = True
    cam.data.dof.focus_distance = distance
    cam.data.dof.aperture_fstop = 8
    return cam, box.round(4).ravel().tolist()


def compositor(scene):
    tree = bpy.data.node_groups.new("Prism · Fotografia", "CompositorNodeTree")
    scene.compositing_node_group = tree
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    render = tree.nodes.new("CompositorNodeRLayers")
    glare = tree.nodes.new("CompositorNodeGlare")
    glare.inputs["Type"].default_value = "Fog Glow"
    glare.inputs["Threshold"].default_value = 2.8
    glare.inputs["Strength"].default_value = .12
    tree.links.new(render.outputs["Image"], glare.inputs["Image"])
    mask = tree.nodes.new("CompositorNodeEllipseMask")
    mask.inputs["Size"].default_value = (.96, .91)
    blur = tree.nodes.new("CompositorNodeBlur")
    blur.inputs["Size"].default_value = (190, 190)
    tree.links.new(mask.outputs[0], blur.inputs["Image"])
    fade = tree.nodes.new("ShaderNodeMath")
    fade.operation = "MULTIPLY_ADD"
    fade.inputs[1].default_value = .065
    fade.inputs[2].default_value = .935
    tree.links.new(blur.outputs[0], fade.inputs[0])
    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    tree.links.new(fade.outputs[0], mix.inputs[0])
    tree.links.new(glare.outputs["Image"], mix.inputs[7])
    output = tree.nodes.new("NodeGroupOutput")
    tree.links.new(mix.outputs[2], output.inputs["Image"])


def shot(scene, path, width, height, samples):
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    if scene.render.engine == "BLENDER_EEVEE":
        scene.eevee.taa_render_samples = samples
    else:
        scene.cycles.samples = samples
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def turnaround(scene, center, points):
    w, h = 480, 320
    atlas = np.zeros((2 * h, 2 * w, 4), dtype=np.float32)
    for i, direction in enumerate(((0, -1, .08), (.6, -1, .36), (1, 0, .12), (0, -.01, 1))):
        cam = frame(center, points, direction, w, h)
        cam.data.dof.use_dof = False
        path = OUT / f"view_{i}.png"
        shot(scene, path, w, h, 16)
        image = bpy.data.images.load(str(path))
        pixels = np.empty(w * h * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        row, col = (1 - i // 2) * h, (i % 2) * w
        atlas[row:row + h, col:col + w] = pixels.reshape(h, w, 4)
        bpy.data.images.remove(image)
        bpy.data.objects.remove(cam, do_unlink=True)
        path.unlink()
    image = bpy.data.images.new("Front · 3/4 · Side · Top", 2 * w, 2 * h, alpha=False)
    image.pixels.foreach_set(atlas.ravel())
    image.filepath_raw = str(OUT / "quad_views.png")
    image.file_format = "PNG"
    image.save()


def export_preview(objects):
    bpy.ops.object.select_all(action="DESELECT")
    ratio = min(1.0, 170_000 / sum(len(obj.data.polygons) for obj in objects))
    for obj in objects:
        role = obj.name
        obj.select_set(True)
        obj.data.materials[0] = material(role, preview=True)
        uv = obj.data.uv_layers.new(name="Metric box")
        density = mats.TABLE[MATERIALS[role][0]].get("uv", 1)
        for poly in obj.data.polygons:
            axis = max(range(3), key=lambda i: abs(poly.normal[i]))
            u, v = [i for i in range(3) if i != axis]
            for index in poly.loop_indices:
                p = obj.data.vertices[obj.data.loops[index].vertex_index].co
                uv.data[index].uv = p[u] * density, p[v] * density
        if ratio < 1 and len(obj.data.polygons) > 4000:
            simplify = obj.modifiers.new("WebGL mesh budget", "DECIMATE")
            simplify.ratio = ratio
    bpy.ops.export_scene.gltf(
        filepath=str(OUT / "preview_pbr.glb"), export_format="GLB",
        use_selection=True, export_apply=True,
    )


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    if STYLE == "anime":
        scene.render.engine = "BLENDER_EEVEE"
        scene.unit_settings.system = "METRIC"
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGB"
        backend = "EEVEE"
    else:
        backend = cycles(scene)
    objects = import_parts()
    lo, hi, points = bounds(objects)
    center = (lo + hi) * .5
    span = max(*(hi - lo), .1)
    ground(lo, hi)
    lighting(scene, center, span)
    if STYLE != "cycles" or CONFIG.get("direction"):
        looks.direct_lighting(scene, STYLE, DIRECTION)
    if STYLE in {"cycles", "animation"}:
        compositor(scene)
    existing_objects = set(scene.objects)
    camera = add_details(scene, CONFIG.get("details", []), objects)
    context = [obj for obj in scene.objects if obj not in existing_objects]
    if STYLE != "cycles":
        looks.stylize_context(context, STYLE, DIRECTION)
    mesh_faces = sum(len(obj.data.polygons) for obj in objects)
    if STYLE == "low-poly":
        mesh_faces = looks.reduce_meshes(objects)
        looks.reduce_meshes(context, budget=4000)
    width, height = CONFIG["width"], CONFIG["height"]
    camera_match = CONFIG.get("camera_match")
    if camera_match:
        photo_width, photo_height = camera_match["width"], camera_match["height"]
        scale = max(width, height) / max(photo_width, photo_height)
        width, height = max(1, round(photo_width * scale)), max(1, round(photo_height * scale))
    elevation = .24 if CONFIG["light"] == "studio" else -.075 if CONFIG["ground"] == "piazza_cobble" else .14
    floor = lo.z if CONFIG["ground"] != "none" else None
    composition = CONFIG.get("composition")
    projected_bounds = None
    if composition and not camera_match:
        hero, projected_bounds = compose_photo(objects, composition, width, height, lo.z)
        camera_autofit, model_camera = False, False
    else:
        hero, camera_autofit = frame_model_camera(scene, camera, points, width, height, span, floor) if camera else (None, False)
        model_camera = hero is not None
    if hero is None:
        hero = frame(center, points, (-.11, -1, elevation), width, height, fill=.87)
        if floor is not None and hero.location.z < floor + .15:
            hero.location.z = floor + .15
            hero.rotation_euler = (center - hero.location).to_track_quat("-Z", "Y").to_euler()
    alignment = None
    if camera_match:
        try:
            minimum_height = None if floor is None else floor + min(1.2, .06 * span)
            alignment = match_photo(hero, camera_match, minimum_height)
        except ValueError as exc:
            (OUT / "camera-error.txt").write_text(str(exc), encoding="utf-8")
            raise
    start = time.perf_counter()
    shot(scene, OUT / "hero.png", width, height, CONFIG["samples"])
    hero_seconds = round(time.perf_counter() - start, 2)
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "scene_photoreal.blend"))
    turnaround(scene, center, points)
    scene.camera = hero
    export_preview(objects)
    (OUT / "metrics.json").write_text(json.dumps({
        "device": backend, "engine": scene.render.engine, "mesh_faces": mesh_faces,
        "hero_seconds": hero_seconds, "width": width, "height": height,
        "samples": CONFIG["samples"], "blender_version": bpy.app.version_string,
        "model_camera": model_camera, "camera_autofit": camera_autofit,
        "camera_alignment": alignment,
        "projected_bounds": projected_bounds,
        "camera": {"position": list(hero.location), "lens_mm": hero.data.lens},
    }), encoding="utf-8")


if __name__ == "__main__":
    if ARGS == ["--devices"]:
        print("PRISM_CYCLES_DEVICES=" + json.dumps(cycle_devices()), flush=True)
    else:
        main()
