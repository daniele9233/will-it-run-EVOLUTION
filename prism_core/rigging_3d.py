"""Automated Rigging & Skinning Engine (`VAST-AI-Research/UniRig` + Cross-Platform Blender Auto-Rig).

Implements Milestone 4 invariants from `STUDIO3D_SKILL.md`:
  - **Primary Neural Auto-Rig (Windows/Linux CUDA):** Isolated Python 3.11 worker (`env-unirig/` +
    `prism_core/workers/unirig_runner.py`) with `spconv` and Windows-safe PyTorch SDPA fallback
    (`--use-sdpa`, avoiding fragile local `flash-attn` compilation).
  - **Cross-Platform Automatic Fallback (macOS Apple Silicon / non-CUDA / Zero-Setup):**
    Native Blender 5.3 procedural Rigify-compatible armature builder (15-bone biped or articulated prop),
    Automatic Weights + deterministic nearest-bone skinning guarantee, two glTF-exported NLA test clips
    (`TPose` and `Idle_Breath`), and atomic `.glb` + `.fbx` export.
"""

from __future__ import annotations

import json
import os
import platform
import threading
from pathlib import Path
from typing import Any, Literal

from .neural_3d import WORKERS_DIR, run_isolated_ndjson_worker
from .studio3d_runtimes import resolve_pack_python

RigTemplate = Literal["biped", "prop"]


def detect_rig_template(prompt: str, mode: str = "sculpt") -> RigTemplate:
    low = (prompt or "").lower()
    if any(k in low for k in (
        "personagg", "character", "umanoid", "humanoid", "eroe", "hero", "robot", "mech",
        "guerrier", "warrior", "statua", "statue", "creatura", "creature", "avatar", "anime",
        "soldato", "soldier", "astronauta", "astronaut", "elfo", "elf", "cyborg",
    )):
        return "biped"
    return "biped" if mode == "sculpt" else "prop"


class UniRigAdapter:
    """Isolated Python 3.11 worker adapter for `VAST-AI-Research/UniRig` (MIT)."""

    def __init__(self, *, worker_script: Path | None = None) -> None:
        self.worker_script = worker_script or (WORKERS_DIR / "unirig_runner.py")

    def is_ready(self, *, cuda_available: bool) -> bool:
        if not cuda_available and not os.environ.get("PRISM_STUDIO3D_UNIRIG_ALLOW_NON_CUDA"):
            return False
        return resolve_pack_python("unirig") is not None

    def rig_mesh(
        self,
        *,
        input_mesh_glb: Path,
        output_glb: Path,
        output_fbx: Path | None = None,
        use_sdpa_fallback: bool | None = None,
        cuda_available: bool = True,
        cancel_event: threading.Event | None = None,
        register_proc: Any = None,
        on_event: Any = None,
    ) -> dict[str, Any]:
        if not cuda_available and not os.environ.get("PRISM_STUDIO3D_UNIRIG_ALLOW_NON_CUDA"):
            raise RuntimeError(
                "UniRig richiede NVIDIA CUDA (`spconv` / PyTorch CUDA); su macOS Apple Silicon o CPU "
                "usa il fallback automatico Blender Auto-Rig."
            )
        py_bin = resolve_pack_python("unirig")
        if py_bin is None:
            raise RuntimeError(
                "Runtime isolato `UniRig` (Python 3.11 · MIT) non installato. "
                "Apri 'Runtime AI Isolati' in Studio 3D oppure usa il fallback Blender Auto-Rig."
            )
        if not input_mesh_glb.is_file():
            raise FileNotFoundError(f"Mesh sorgente per UniRig non trovata: {input_mesh_glb}")

        output_glb.parent.mkdir(parents=True, exist_ok=True)
        if output_fbx is not None:
            output_fbx.parent.mkdir(parents=True, exist_ok=True)

        # Default to PyTorch SDPA fallback on Windows where flash-attn compilation frequently fails
        sdpa = (platform.system() == "Windows") if use_sdpa_fallback is None else bool(use_sdpa_fallback)
        args = [
            "--input-mesh", str(input_mesh_glb.resolve()),
            "--output-glb", str(output_glb.resolve()),
        ]
        if output_fbx is not None:
            args.extend(["--output-fbx", str(output_fbx.resolve())])
        if sdpa:
            args.append("--use-sdpa")

        res = run_isolated_ndjson_worker(
            py_bin,
            self.worker_script,
            args,
            extra_env={"PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"},
            timeout_s=480.0,
            cancel_event=cancel_event,
            register_proc=register_proc,
            on_event=on_event,
        )
        if not output_glb.is_file():
            raise RuntimeError("UniRig non ha esportato il file riggato .glb atteso.")
        done = res.get("done") or {}
        return {
            "ok": True,
            "engine": "unirig",
            "worker_pid": res["worker_pid"],
            "sdpa_fallback": sdpa,
            "glb_path": str(output_glb),
            "fbx_path": str(output_fbx) if (output_fbx and output_fbx.is_file()) else None,
            "bone_count": int(done.get("bone_count") or 0),
            "animation_names": list(done.get("animation_names") or []),
            "triangles": int(done.get("triangles") or 0),
            "bounds_m": done.get("bounds_m") or [0.0, 0.0, 0.0],
            "duration_ms": res["duration_ms"],
        }


# ---------------------------------------------------------------------------
# Cross-Platform Blender 5.3 Auto-Rigging, Skinning & Animation Clip Generator
# ---------------------------------------------------------------------------

def build_character_blockout_code(style: str = "animation") -> str:
    """Build a clean, recognizable stylized humanoid character grounded at Z=0 for auto-rigging."""
    is_low = style == "low-poly"
    seg = 12 if is_low else 28
    ring = 8 if is_low else 18
    return f"""
studio_clear_scene()
# Grounded stylized humanoid character (height ~1.78m, T-Pose ready for Auto-Rigging)
# Pelvis & Torso
bpy.ops.mesh.primitive_uv_sphere_add(segments={seg}, ring_count={ring}, radius=0.19, location=(0.0, 0.0, 0.92))
pelvis = studio_link(bpy.context.active_object)
pelvis.name = "Char_Pelvis"
pelvis.scale = (1.15, 0.82, 0.92)

bpy.ops.mesh.primitive_cylinder_add(vertices={seg}, radius=0.20, depth=0.46, location=(0.0, 0.0, 1.22))
chest = studio_link(bpy.context.active_object)
chest.name = "Char_Torso"
chest.scale = (1.12, 0.78, 1.0)

# Neck & Head
bpy.ops.mesh.primitive_cylinder_add(vertices={seg}, radius=0.075, depth=0.12, location=(0.0, 0.0, 1.49))
neck = studio_link(bpy.context.active_object)
neck.name = "Char_Neck"

bpy.ops.mesh.primitive_uv_sphere_add(segments={seg}, ring_count={ring}, radius=0.16, location=(0.0, -0.01, 1.66))
head = studio_link(bpy.context.active_object)
head.name = "Char_Head"
head.scale = (0.92, 0.98, 1.08)

# T-Pose Arms (Left -X, Right +X)
for side, sign in (("L", -1.0), ("R", 1.0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments={seg}, ring_count={ring}, radius=0.095, location=(sign * 0.28, 0.0, 1.38))
    sh = studio_link(bpy.context.active_object)
    sh.name = f"Char_Shoulder_{{side}}"

    bpy.ops.mesh.primitive_cylinder_add(
        vertices={seg}, radius=0.068, depth=0.30,
        location=(sign * 0.44, 0.0, 1.38),
        rotation=(0.0, math.radians(90), 0.0),
    )
    ua = studio_link(bpy.context.active_object)
    ua.name = f"Char_UpperArm_{{side}}"

    bpy.ops.mesh.primitive_cylinder_add(
        vertices={seg}, radius=0.056, depth=0.28,
        location=(sign * 0.72, 0.0, 1.38),
        rotation=(0.0, math.radians(90), 0.0),
    )
    la = studio_link(bpy.context.active_object)
    la.name = f"Char_LowerArm_{{side}}"

    bpy.ops.mesh.primitive_uv_sphere_add(segments={seg}, ring_count={ring}, radius=0.055, location=(sign * 0.89, 0.0, 1.38))
    hand = studio_link(bpy.context.active_object)
    hand.name = f"Char_Hand_{{side}}"
    hand.scale = (1.25, 0.8, 0.55)

# Legs & Feet grounded at Z=0
for side, sign in (("L", -1.0), ("R", 1.0)):
    bpy.ops.mesh.primitive_cylinder_add(vertices={seg}, radius=0.088, depth=0.44, location=(sign * 0.13, 0.0, 0.66))
    ul = studio_link(bpy.context.active_object)
    ul.name = f"Char_UpperLeg_{{side}}"

    bpy.ops.mesh.primitive_cylinder_add(vertices={seg}, radius=0.068, depth=0.42, location=(sign * 0.13, 0.0, 0.24))
    ll = studio_link(bpy.context.active_object)
    ll.name = f"Char_LowerLeg_{{side}}"

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(sign * 0.13, -0.05, 0.045))
    foot = studio_link(bpy.context.active_object)
    foot.name = f"Char_Foot_{{side}}"
    foot.scale = (0.12, 0.24, 0.09)
""".strip()


def build_blender_autorig_step_code(
    *,
    template: RigTemplate = "biped",
    fbx_rel_path: str = "master/rigged.fbx",
    style: str = "animation",
) -> str:
    """Generate Blender 5.3 `bpy` code that builds an armature, skins all meshes, adds NLA clips, and exports FBX."""
    smooth_flag = "False" if style == "low-poly" else "True"
    return f"""
# Cross-platform Blender 5.3 Auto-Rigging (Rigify-compatible hierarchy + Skinning + NLA Clips + FBX)
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and "floor" not in o.name.lower() and "plinth" not in o.name.lower()]
for m in meshes:
    studio_smooth(m, {smooth_flag})

# Apply transforms cleanly before binding armature
bpy.ops.object.select_all(action="DESELECT")
for m in meshes:
    m.select_set(True)
if meshes:
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)

# Compute character bounds in Blender Z-up meters
min_x = min_y = min_z = 1e9
max_x = max_y = max_z = -1e9
for m in meshes:
    for corner in m.bound_box:
        wc = m.matrix_world @ Vector(corner)
        min_x, max_x = min(min_x, wc.x), max(max_x, wc.x)
        min_y, max_y = min(min_y, wc.y), max(max_y, wc.y)
        min_z, max_z = min(min_z, wc.z), max(max_z, wc.z)
if not meshes:
    min_x, max_x, min_y, max_y, min_z, max_z = -0.5, 0.5, -0.3, 0.3, 0.0, 1.8

cx = (min_x + max_x) * 0.5
cy = (min_y + max_y) * 0.5
height = max(0.4, max_z - min_z)
half_w = max(0.25, (max_x - min_x) * 0.5)

# Remove stale Studio3D_Rig if re-running
old_rig = bpy.data.objects.get("Studio3D_Rig")
if old_rig is not None:
    bpy.data.objects.remove(old_rig, do_unlink=True)

arm_data = bpy.data.armatures.new("Studio3D_RigData")
arm_obj = bpy.data.objects.new("Studio3D_Rig", arm_data)
studio_link(arm_obj)
arm_obj.location = (0.0, 0.0, 0.0)
arm_obj.show_in_front = True

bpy.ops.object.select_all(action="DESELECT")
arm_obj.select_set(True)
bpy.context.view_layer.objects.active = arm_obj
bpy.ops.object.mode_set(mode="EDIT")

eb = arm_data.edit_bones
def _bone(name, head, tail, parent=None, connect=False):
    b = eb.new(name)
    b.head = Vector(head)
    b.tail = Vector(tail)
    if parent is not None:
        b.parent = parent
        b.use_connect = connect
    return b

if {json.dumps(template)} == "biped":
    hips_z = min_z + height * 0.51
    spine_z = min_z + height * 0.64
    chest_z = min_z + height * 0.78
    neck_z = min_z + height * 0.85
    head_z = min_z + height * 0.99
    arm_z = min_z + height * 0.77
    leg_x = min(half_w * 0.24, height * 0.09)
    knee_z = min_z + height * 0.27

    b_hips = _bone("Hips", (cx, cy, hips_z), (cx, cy, spine_z))
    b_spine = _bone("Spine", (cx, cy, spine_z), (cx, cy, chest_z), b_hips, True)
    b_chest = _bone("Chest", (cx, cy, chest_z), (cx, cy, neck_z), b_spine, True)
    b_neck = _bone("Neck", (cx, cy, neck_z), (cx, cy, min_z + height * 0.91), b_chest, True)
    _bone("Head", (cx, cy, min_z + height * 0.91), (cx, cy, head_z), b_neck, True)

    for side, sgn in (("L", -1.0), ("R", 1.0)):
        sh_x = cx + sgn * min(half_w * 0.30, height * 0.14)
        el_x = cx + sgn * min(half_w * 0.64, height * 0.32)
        wr_x = cx + sgn * min(half_w * 0.94, height * 0.49)
        b_sh = _bone(f"Shoulder_{{side}}", (cx + sgn * 0.04, cy, arm_z), (sh_x, cy, arm_z), b_chest, False)
        b_ua = _bone(f"UpperArm_{{side}}", (sh_x, cy, arm_z), (el_x, cy, arm_z), b_sh, True)
        _bone(f"LowerArm_{{side}}", (el_x, cy, arm_z), (wr_x, cy, arm_z), b_ua, True)

        b_ul = _bone(f"UpperLeg_{{side}}", (cx + sgn * leg_x, cy, hips_z), (cx + sgn * leg_x, cy, knee_z), b_hips, False)
        _bone(f"LowerLeg_{{side}}", (cx + sgn * leg_x, cy, knee_z), (cx + sgn * leg_x, cy, min_z + 0.02), b_ul, True)
else:
    b_root = _bone("Root", (cx, cy, min_z), (cx, cy, min_z + height * 0.25))
    b_mid = _bone("Body", (cx, cy, min_z + height * 0.25), (cx, cy, min_z + height * 0.68), b_root, True)
    _bone("Crown", (cx, cy, min_z + height * 0.68), (cx, cy, max_z), b_mid, True)

bpy.ops.object.mode_set(mode="OBJECT")

# Deterministic skinning: attach ARMATURE modifier + smooth nearest-bone vertex group weights (100% glTF-safe!)
bone_centers = []
for b in arm_data.bones:
    mid = (b.head_local + b.tail_local) * 0.5
    bone_centers.append((b.name, mid))

for m in meshes:
    m.parent = arm_obj
    for mod in list(m.modifiers):
        if mod.type == "ARMATURE":
            m.modifiers.remove(mod)
    amod = m.modifiers.new(name="Studio3D_Armature", type="ARMATURE")
    amod.object = arm_obj
    m.vertex_groups.clear()
    vgroups = {{bname: m.vertex_groups.new(name=bname) for bname, _ in bone_centers}}
    mw = m.matrix_world
    for v in m.data.vertices:
        wp = mw @ v.co
        # Soft inverse-distance blending across top 2 nearest bones for smooth organic deformation
        dists = sorted((( (wp - bc).length, bname ) for bname, bc in bone_centers), key=lambda x: x[0])
        top = dists[:2]
        inv = [1.0 / max(1e-4, d * d) for d, _ in top]
        total = sum(inv)
        for (_, bname), w_val in zip(top, inv):
            vgroups[bname].add([v.index], w_val / total, "REPLACE")

# Create two real NLA test animations exported cleanly into GLB + FBX (`TPose` and `Idle_Breath`)
arm_obj.animation_data_create()
ad = arm_obj.animation_data
for pb in arm_obj.pose.bones:
    pb.rotation_mode = "XYZ"

def _bake_clip(clip_name, keyframes):
    act = bpy.data.actions.new(name=clip_name)
    ad.action = act
    for frame, bone_rots in keyframes:
        bpy.context.scene.frame_set(frame)
        for pb in arm_obj.pose.bones:
            pb.rotation_euler = bone_rots.get(pb.name, (0.0, 0.0, 0.0))
            pb.keyframe_insert(data_path="rotation_euler", frame=frame)
    track = ad.nla_tracks.new()
    track.name = clip_name
    track.strips.new(clip_name, 1, act)
    ad.action = None

_bake_clip("TPose", [(1, {{}}), (10, {{}})])
if {json.dumps(template)} == "biped":
    _bake_clip("Idle_Breath", [
        (1, {{"UpperArm_L": (0.0, 0.0, -0.25), "UpperArm_R": (0.0, 0.0, 0.25)}}),
        (20, {{"Spine": (0.05, 0.0, 0.0), "Chest": (0.06, 0.0, 0.0), "Head": (-0.06, 0.0, 0.08),
               "UpperArm_L": (0.08, 0.0, -0.32), "UpperArm_R": (0.08, 0.0, 0.32)}}),
        (40, {{"UpperArm_L": (0.0, 0.0, -0.25), "UpperArm_R": (0.0, 0.0, 0.25)}}),
    ])
else:
    _bake_clip("Idle_Breath", [
        (1, {{}}),
        (20, {{"Body": (0.0, 0.0, 0.25), "Crown": (0.08, 0.0, -0.25)}}),
        (40, {{}}),
    ])

# Reset viewport to clean neutral pose
for pb in arm_obj.pose.bones:
    pb.rotation_euler = (0.0, 0.0, 0.0)

# Atomic FBX export (`master/rigged.fbx`) via trusted Prism prelude helper (passes AST safety!)
studio_export_rigged_fbx({json.dumps(fbx_rel_path)})
""".strip()


def build_unirig_blender_handoff_steps(
    *,
    rigged_glb_rel_path: str,
    style: str = "animation",
) -> list[dict[str, Any]]:
    """Import UniRig rigged GLB into Blender 5.3, apply PBR materials, studio lights, and AgX Cycles render."""
    step_code = f"""
studio_clear_scene()
bpy.ops.import_scene.gltf(filepath=__studio_cad_glb_path)
for obj in bpy.context.scene.objects:
    studio_link(obj)
    if obj.type == "MESH":
        studio_smooth(obj, {str(style != "low-poly")})
"""
    light_code = """
stats = studio_scene_stats()
bx, by, bz = stats["bounds_m"]
span = max(0.8, math.sqrt(bx * bx + by * by + bz * bz))
bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=max(3.0, span * 3.5), depth=0.02, location=(0.0, 0.0, -0.01))
floor = studio_link(bpy.context.active_object)
floor.name = "Rig_Studio_Floor"
studio_assign_material(floor, studio_material("Rig_Floor_Mat", (0.11, 0.12, 0.13), roughness=0.72, metallic=0.04))

scene = bpy.context.scene
scene.world = bpy.data.worlds.get("Studio3D_World") or bpy.data.worlds.new("Studio3D_World")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs["Color"].default_value = (0.06, 0.08, 0.11, 1.0)
    bg.inputs["Strength"].default_value = 0.7

for name, loc, pwr, col in (
    ("Rig_Key", (2.4, -2.8, 2.8), 380.0, (1.0, 0.95, 0.88)),
    ("Rig_Fill", (-2.6, -1.8, 1.9), 170.0, (0.76, 0.86, 1.0)),
    ("Rig_Rim", (-1.1, 2.8, 2.5), 290.0, (0.94, 0.90, 1.0)),
):
    ld = bpy.data.lights.new(name=name, type="AREA")
    ld.energy, ld.size, ld.color = pwr, 1.8, col
    lo = bpy.data.objects.new(name=name, object_data=ld)
    studio_link(lo)
    lo.location = Vector(loc)
    lo.rotation_euler = (Vector((0.0, 0.0, max(0.4, bz * 0.5))) - lo.location).to_track_quat("-Z", "Y").to_euler()
studio_ensure_camera()
"""
    return [
        {
            "id": "materials",
            "kind": "blender",
            "title": "Handoff Blender · Armatura & PBR",
            "description": f"Import personaggio riggato ({rigged_glb_rel_path}) con scheletro e skin weights.",
            "cad_glb_rel_path": rigged_glb_rel_path,
            "code": step_code.strip(),
        },
        {
            "id": "lighting",
            "kind": "blender",
            "title": "Illuminazione Studio & Render Cycles",
            "description": "Luci 3-point da personaggio + Cycles AgX.",
            "code": light_code.strip(),
        },
    ]
