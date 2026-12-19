---
name: architectural-facade
description: Translate a photograph or brief into a metric facade plan for Prism Studio, including architectural openings, layered stonework, an optional basin and a camera.
---

# Architectural facade

Treat the reference as a measured elevation. Privately estimate the left and right wall edges, base of the wall, underside of the main cornice, arch crowns and visible sills. Do this before assigning metres. Use the main wall width as the scale for both axes so silhouettes and bay proportions match. Compare heights relative to the main wall, excluding the attic, cross, basin and foreground. The facade is at Y=0 facing -Y.

Work in this order:
1. Establish the main wall aspect ratio and attic-to-wall width and height ratios. Set the overall width, height and depth.
2. Read every bay left to right. Estimate each opening's center, width, sill and crown elevation independently. Express crown elevation as crown_ratio: 0 is ground and 1 is the underside of the main cornice. For a crown near the cornice the ratio might be 0.9. A crown halfway up the wall is 0.5. Prism computes the spring from the ratio and opening width. Preserve differences between small outer bays and tall bays wherever visible. Keep mirrored bays equal when the reference is symmetric.
3. Distinguish recesses from through openings using what is visible at the back. Place columns on the piers and copy visible differences in stone colors. Add reliefs, panels, inscriptions and each visible spout after matching the geometry.
4. Place visible buildings and trees in depth. A building seen through a passage belongs behind the wall, with its front at Y > depth. Add side context on the correct side. If the reference has a foreground basin, frame the whole rim and the highest ornament. For a frontal photo prefer x near zero and a modestly elevated exterior camera.

Order every coordinate as [X, Y, Z]. X is left/right, Y is depth, and Z is up.
An exterior camera is at negative Y and looks toward the facade. Set the base of
trees, houses and lamps at Z=0 on the flat scene. The response is one JSON object:
- width, depth, height: main facade dimensions before its attic. Choose a lower height if the upper plaque is a separate tier.
- openings: list of objects with x, width, sill, crown_ratio, type (passage or niche). Set crown_ratio for every arch and omit spring. Existing plans may show spring, the height where the circular curve begins, so the existing crown height in metres is spring + width/2. Optional niche_depth is recess depth in metres measured from Y=0 and is only for a niche. Leave at least 0.1 m of rear wall. Optional panel is above (a framed plaque above the crown), recess (a dark inset panel on the niche back wall) or none. Choose the visible location or none.
- columns: list of objects with x, radius, role (GRANITE, GRANITE_PALE or STONE). Put shafts on solid piers between openings. Bases and capitals are generated. Columns run to the cornice.
- attic: optional object with width, height, crown_width, crown_rise, scrolls (boolean), emblem (boolean), cross (boolean), finials (boolean), lines (short inscriptions top to bottom). Measure width across the vertical edges of the rectangular raised block. Curved shoulders outside it belong to scrolls and extend into the remaining wall span. Measure crown_width separately, across the spring points of the top arch. Attic height ends at the base of the crown. Use crown_rise 0 for a flat silhouette. Omit uncertain inscriptions.
- frieze: optional one-line inscription above the bays.
- basin: optional object with radius_x, radius_y, height, water_level, jets (list of x, width, height, optional spout with value lip or shell). Use one jet per visible outlet. Jet height is the Z at the spout and must be above the water level. Choose an appropriately broad basin, with room for the visible jets to land inside. Use the reference profile from the facade outward. The rim, water, rail and cascades derive from these values.
- context: use these exact arrays when the details are visible: ["house",[x,y,z],width,floors,"ochre"], ["pine",[x,y,z],height], ["lamp",[x,y,z],height]. House x is its left edge, width is 2–20 m, floors is an integer 1–4, and palettes are ochre, ivory and rust. Pine height is 0.4–25 m and lamp height is 0.4–10 m.
- camera: optional object with position [x,y,z], target [x,y,z], lens. For example, [0,-30,4] is 30 m in front and 4 m high. Aim toward the midpoint of the subject above ground. Estimate from the reference or omit the camera and use automatic framing.

When reviewing a candidate, compare wall and attic aspect ratios, each crown height relative to the cornice, opening depth, outlet count and context visibility in that order. Describe each important mismatch with the corresponding value to change. Return defects (list of specific issues) and plan (full revised object), preserving matching parts.
