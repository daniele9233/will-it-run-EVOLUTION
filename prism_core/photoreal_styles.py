"""Blender-only look development for Prism Studio's style presets."""

import colorsys
import math
import random

import bpy


DEFAULTS = {
    "cycles": (0.0, 1.0, 1.0, 0.0, 0.0),
    "animation": (.32, 1.18, .92, .35, .08),
    "anime": (.12, .91, 1.06, .20, .04),
    "low-poly": (.18, 1.17, 1.10, .08, .03),
}
KEYS = ("warmth", "saturation", "contrast", "wetness", "exposure")

STONE = (.73, .63, .49)
PALETTES = {
    "animation": (STONE, (.29, .41, .47), (.56, .28, .18), (.23, .28, .33)),
    "anime": ((.83, .73, .58), (.40, .52, .55), (.62, .40, .31), (.31, .37, .44)),
    "low-poly": ((.74, .55, .33), (.26, .45, .55), (.64, .29, .19), (.24, .33, .36)),
}


def tint(color, direction):
    h, s, v = colorsys.rgb_to_hsv(*color)
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, s * direction["saturation"]), v)
    warm = direction["warmth"]
    return min(1, r*(1+.12*warm)), g, min(1, b*(1-.16*warm))


def palette(role, color, style):
    stone, cool, warm, ground = PALETTES[style]
    if "GRANITE" in role:
        return cool if "PALE" in role else warm
    if role in {"STONE", "STONEFINE", "ASHLAR", "BLOCKS", "MARBLE"}:
        return tuple(v * (.86 if role == "STONEFINE" else 1.0) for v in stone)
    if role in {"COBBLE", "COBBLEFAR", "EARTH"}:
        return ground
    return color


def style_material(name, color, style, direction, *, preview=False, ground=False, vertex_tint=False):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1)
    material.use_nodes = True
    tree = material.node_tree
    bsdf = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    if vertex_tint:
        tint_node = tree.nodes.new("ShaderNodeVertexColor")
        tint_node.layer_name = "tint"
        tree.links.new(tint_node.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = (.61 - .46*direction["wetness"] if ground
                                                else .39 if style == "animation" else .85)
    if style == "animation":
        bsdf.inputs["Coat Weight"].default_value = .18 if ground else .12
        bsdf.inputs["Coat Roughness"].default_value = .25
        bsdf.inputs["Specular IOR Level"].default_value = .37
        if not (ground or preview):
            bevel = tree.nodes.new("ShaderNodeBevel")
            bevel.inputs["Radius"].default_value = .065
            bevel.samples = 4
            tree.links.new(bevel.outputs["Normal"], bsdf.inputs["Normal"])
    if style == "anime" and not preview:
        output = next(node for node in tree.nodes if node.type == "OUTPUT_MATERIAL")
        diffuse = tree.nodes.new("ShaderNodeBsdfDiffuse")
        diffuse.inputs["Color"].default_value = (1, 1, 1, 1)
        shader_rgb = tree.nodes.new("ShaderNodeShaderToRGB")
        ramp = tree.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.interpolation = "CONSTANT"
        emission = tree.nodes.new("ShaderNodeEmission")
        emission.inputs["Strength"].default_value = .84
        dark, light = ramp.color_ramp.elements
        dark.position = 0
        dark.color = (*(c*m for c, m in zip(color, (.34, .44, .60))), 1)
        light.position = .73 / direction["contrast"]
        light.color = (*color, 1)
        mid = ramp.color_ramp.elements.new(.38 / direction["contrast"])
        mid.color = (*(c*m for c, m in zip(color, (.68, .75, .85))), 1)
        tree.links.new(diffuse.outputs[0], shader_rgb.inputs[0])
        tree.links.new(shader_rgb.outputs["Color"], ramp.inputs[0])
        shade = ramp.outputs["Color"]
        if vertex_tint:
            multiply = tree.nodes.new("ShaderNodeMixRGB")
            multiply.blend_type = "MULTIPLY"
            multiply.inputs[0].default_value = 1
            tree.links.new(shade, multiply.inputs[1])
            tree.links.new(tint_node.outputs["Color"], multiply.inputs[2])
            shade = multiply.outputs["Color"]
        tree.links.new(shade, emission.inputs["Color"])
        tree.links.new(emission.outputs[0], output.inputs["Surface"])
        tree.nodes.remove(bsdf)
    return material


def direct_lighting(scene, style, direction):
    warmth = direction["warmth"]
    sun = next((obj.data for obj in scene.objects if obj.type == "LIGHT" and obj.data.type == "SUN"), None)
    if sun:
        sun.color = (1, 1-.08*max(0, warmth), 1-.20*max(0, warmth)) if warmth >= 0 else (
            1+.17*warmth, 1+.06*warmth, 1)
        sun.energy *= direction["contrast"]
        if style == "animation":
            sun.angle = math.radians(12)
        elif style == "anime":
            sun.angle = math.radians(2)
    scene.view_settings.exposure += direction["exposure"]
    if style == "animation":
        scene.view_settings.look = "AgX - Medium High Contrast"
    if style == "anime":
        scene.view_settings.view_transform = "Standard"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = direction["exposure"] * .35
        scene.render.use_freestyle = True
        linesets = scene.view_layers[0].freestyle_settings.linesets
        lines = linesets[0] if len(linesets) else linesets.new("Architecture")
        lines.select_silhouette = True
        lines.select_border = True
        lines.select_crease = True
        if lines.linestyle is None:
            lines.linestyle = bpy.data.linestyles.new("Ink")
        lines.linestyle.color = (.055, .074, .089)
        lines.linestyle.alpha = .72
        lines.linestyle.thickness = 1.12


def planar_ground(center, size, z, style, direction):
    """A seeded triangulated plaza for cel and low-poly scenes."""
    rng = random.Random(457)
    vertices, faces = [], []
    divisions = 36
    cells = divisions + 1
    for row in range(cells):
        for col in range(cells):
            x = col/divisions - .5 + (rng.uniform(-.35, .35)/divisions if 0 < col < divisions else 0)
            y = row/divisions - .5 + (rng.uniform(-.35, .35)/divisions if 0 < row < divisions else 0)
            vertices.append((center.x + x*size, center.y + y*size, z))
    for row in range(divisions):
        for col in range(divisions):
            n = row*cells + col
            faces.extend(((n, n+1, n+cells), (n+1, n+cells+1, n+cells)))
    mesh = bpy.data.meshes.new("Piazza triangolata")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("Piazza triangolata", mesh)
    bpy.context.scene.collection.objects.link(obj)
    main = PALETTES[style][-1]
    for index in range(5):
        value = (.72 if style == "low-poly" else .90) + index*.075
        color = tint(tuple(c*value*(1-.26*direction["wetness"]) for c in main), direction)
        mesh.materials.append(style_material(f"Pavimentazione {index+1}", color, style, direction, ground=True))
    for polygon in mesh.polygons:
        polygon.material_index = rng.randrange(5)


def stylize_context(objects, style, direction):
    replacements = {}
    for obj in objects:
        if obj.type not in {"MESH", "CURVE", "FONT"}:
            continue
        vertex_tint = obj.type == "MESH" and obj.data.color_attributes.get("tint") is not None
        for slot in obj.material_slots:
            material = slot.material
            if material is None:
                continue
            key = (material.name, vertex_tint)
            if key not in replacements:
                color = tuple(material.diffuse_color[:3])
                if material.use_nodes:
                    bsdf = next((n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                    if bsdf:
                        color = tuple(bsdf.inputs["Base Color"].default_value[:3])
                name = material.name
                replacements[key] = style_material(name + " · Style", tint(color, direction), style, direction,
                                                   vertex_tint=vertex_tint)
            slot.material = replacements[key]


def reduce_meshes(objects, budget=18000):
    meshes = [obj for obj in objects if obj.type == "MESH" and len(obj.data.polygons)]
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        if len(obj.data.polygons) > 40:
            bpy.context.view_layer.objects.active = obj
            dissolve = obj.modifiers.new("Riduzione superfici piane", "DECIMATE")
            dissolve.decimate_type = "DISSOLVE"
            dissolve.angle_limit = math.radians(10)
            dissolve.delimit = {"MATERIAL"}
            bpy.ops.object.modifier_apply(modifier=dissolve.name)
    faces = sum(len(obj.data.polygons) for obj in meshes)
    if faces > budget:
        ratio = budget / faces
        for obj in meshes:
            if len(obj.data.polygons) < 70:
                continue
            bpy.context.view_layer.objects.active = obj
            collapse = obj.modifiers.new("Budget poligonale", "DECIMATE")
            collapse.ratio = ratio
            bpy.ops.object.modifier_apply(modifier=collapse.name)
    for obj in meshes:
        obj.data.polygons.foreach_set("use_smooth", [False]*len(obj.data.polygons))
    return sum(len(obj.data.polygons) for obj in meshes)
