"""Render bounded scene declarations under Blender. No project-specific layout."""

import math
import os
import sys
import textwrap
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from olw import mats
from olw.core import to_object
from olw.plants_trees2 import stone_pine
from olw.props_lights import lamp_post
from stage import Stage

PLASTER = {"ochre": "#b78856", "ivory": "#c0b49a", "rust": "#a57158"}


def principled(name, color, roughness, transmission=0):
    material = bpy.data.materials.get(name)
    if material:
        return material
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1)
    material.use_nodes = True
    bsdf = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Transmission Weight"].default_value = transmission
    bsdf.inputs["IOR"].default_value = 1.333 if transmission else 1.5
    return material


def serif():
    if sys.platform == "win32":
        paths = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/times.ttf"]
    elif sys.platform == "darwin":
        paths = [Path("/System/Library/Fonts/Supplemental/Times New Roman.ttf")]
    else:
        paths = [Path("/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf")]
    return next((bpy.data.fonts.load(str(path), check_existing=True) for path in paths if path.is_file()), None)


def inscription(scene, font, surfaces, message, position, height, max_width):
    text = bpy.data.curves.new("Iscrizione", "FONT")
    wrap_width = max(18, min(72, round(max_width / (height * .71))))
    text.body = textwrap.fill(message, width=wrap_width) if len(message) > wrap_width else message
    text.align_x = "CENTER"
    text.size = height / .69
    text.extrude = min(.0015, height * .02)
    text.resolution_u = 8
    if font:
        text.font = font
    obj = bpy.data.objects.new("Iscrizione", text)
    scene.collection.objects.link(obj)
    x, y, z = position
    direction = Vector((0, 1, 0))
    origin = Vector((x, y-.025, z+height*.35))
    hit, surface, normal, _, owner, _ = scene.ray_cast(
        bpy.context.evaluated_depsgraph_get(), origin, direction, distance=min(.65, max(.10, height*1.8))
    )
    if hit and owner.name in surfaces and normal.dot(direction) < -.7:
        position = (x, surface.y - max(.002, text.extrude*2), z)
    obj.location = position
    obj.rotation_euler.x = math.pi / 2
    text.materials.append(principled("Patina delle iscrizioni", (.18, .144, .105), .82))
    bpy.context.view_layer.update()
    if obj.dimensions.x > max_width:
        obj.scale.x = max_width / obj.dimensions.x
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    name = text.name
    bpy.ops.object.convert(target="MESH")
    if (unused := bpy.data.curves.get(name)) is not None and unused.users == 0:
        bpy.data.curves.remove(unused)


def waterfall(scene, seed, position, width, fall, outward):
    rng = np.random.default_rng(seed)
    x, y, z = position
    stream = bpy.data.curves.new("Filamenti d'acqua", "CURVE")
    stream.dimensions = "3D"
    stream.bevel_resolution = 2
    stream.bevel_depth = min(.022, width * .034)
    stream.materials.append(principled("Acqua aerata", (.54, .77, .73), .18, .76))
    foam = principled("Schiuma e gocce", (.83, .91, .88), .3, .26)
    stream.materials.append(foam)
    vertices, faces = [], []

    def droplet(px, py, pz, radius, stretch):
        i = len(vertices)
        vertices.extend([(px+radius, py, pz), (px-radius, py, pz), (px, py+radius, pz),
                         (px, py-radius, pz), (px, py, pz+radius*stretch), (px, py, pz-radius*stretch)])
        faces.extend(tuple(i+j for j in triangle) for triangle in
                     ((0, 2, 4), (2, 1, 4), (1, 3, 4), (3, 0, 4),
                      (2, 0, 5), (1, 2, 5), (3, 1, 5), (0, 3, 5)))

    for j in range(25):
        path = stream.splines.new("POLY")
        n = int(rng.integers(16, 29))
        path.points.add(n - 1)
        rel = (j - 12) / 12
        bend = float(rng.uniform(.80, 1.19))
        for i, t in enumerate(np.linspace(0, 1, n)):
            px = x + rel * width * (.43 + .26*t) + math.sin(17*t + j) * width * .048*t
            py = y - outward * t**.72 * bend
            pz = z - fall*t**1.53
            path.points[i].co = (px, py, pz, 1)
            path.points[i].radius = (.25 + .75 * math.sin(.83 + 1.80*t)) * rng.uniform(.7, 1.16)
            if t > .12 and rng.random() < .58:
                scatter = min(.074, width*.09) * t
                radius = min(.017, width*.025) * rng.uniform(.27, 1.0)
                droplet(px + rng.normal(0,scatter), py + rng.normal(0,scatter), pz + rng.normal(0,scatter),
                        radius, rng.uniform(.9, 2.4))
        path.material_index = int(j % 3 == 0)
    for _ in range(200):
        radius = min(.04, width*.033) * rng.uniform(.18, 1.0)
        droplet(x + rng.normal(0,width*.37), y - outward + rng.normal(0,max(.03,outward*.19)),
                z - fall + .005 + rng.random()**3*min(.21,fall*.15), radius, rng.uniform(.4, 1.2))
    scene.collection.objects.link(bpy.data.objects.new("Cascata", stream))
    drops = bpy.data.meshes.new("Spruzzi")
    drops.from_pydata(vertices, [], faces)
    drops.update()
    drops.materials.append(foam)
    scene.collection.objects.link(bpy.data.objects.new("Spruzzi e schiuma", drops))


def add_details(scene, details, objects):
    stage = Stage(seed=22)
    font = serif() if any(kind == "inscription" for kind, *_ in details) else None
    surfaces = {obj.name for obj in objects}
    camera = None
    for index, (kind, *args) in enumerate(details):
        if kind == "inscription":
            inscription(scene, font, surfaces, *args)
        elif kind == "cascade":
            waterfall(scene, 4703 + index, *args)
        elif kind == "camera":
            camera = args
        elif kind == "pine":
            position, height = args
            stage.add("Pino", stone_pine(seed=23 + index, h=height, density=.40), *position)
        elif kind == "lamp":
            position, height = args
            geometry, _ = lamp_post(seed=34 + index, arms=1, height=height, power=0)
            stage.add("Lampione", geometry, *position)
        elif kind == "house":
            (x, y, z), width, floors, style = args
            start = len(stage.parts)
            stage.house("Edificio", x, y, width, PLASTER[style], "#484034", floors=floors)
            for name, geometry in stage.parts[start:]:
                if geometry.tris():
                    to_object(geometry, name, mats.get, weighted=False).location.z = z
            del stage.parts[start:]
    for name, geometry in stage.parts:
        if geometry.tris():
            to_object(geometry, name, mats.get, weighted=False)
    if font and font.users == 0:
        bpy.data.fonts.remove(font)
    return camera
