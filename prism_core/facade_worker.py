"""FreeCAD worker helpers for assembling a model-authored facade plan."""


def architectural_facade(plan):
    width, depth, height = plan["width"], plan["depth"], plan["height"]
    trim = max(.035, min(.22, width / 115))
    stone, fine = "STONE", "STONEFINE"
    inward = Vector(0, 1, 0)
    up = Vector(0, 0, 1)

    def box(role, x, y, z, w, d, h):
        add(role, Part.makeBox(w, d, h, Vector(x, y, z)))

    def profile(role, points, y, thickness):
        vertices = [Vector(x, y, z) for x, z in points]
        face = Part.Face(Part.makePolygon(vertices + [vertices[0]]))
        add(role, face.extrude(Vector(0, thickness, 0)))

    def frame_panel(x, z, w, h, y):
        rib = min(trim * .48, w*.18, h*.18)
        for bx in (x-w/2, x+w/2-rib):
            box(fine, bx, y, z, rib, .09, h)
        for bz in (z, z+h-rib):
            box(fine, x-w/2+rib, y, bz, w-2*rib, .09, rib)

    facade = Part.makeBox(width, depth, height, Vector(-width/2, 0, 0))
    for bay in plan["openings"]:
        x, w, sill, spring = (bay[k] for k in ("x", "width", "sill", "spring"))
        pocket = depth+.12 if bay["type"] == "passage" else bay["niche_depth"] or depth*.64-.1
        facade = facade.cut(arch_void(x, -.1, sill, w, spring, pocket+.1))
        bands = min(trim, w*.09)
        for tier in range(3):
            setback = .055 + tier*.065
            add(stone if tier == 1 else fine, arch_band(
                x, -setback, sill, w + (2-tier)*bands*1.45, spring, setback+.025, bands*.8,
            ))
        keystone_width = min(w*.14, trim*1.6)
        box(fine, x-keystone_width/2, -.19, spring+w/2+bands*.35,
            keystone_width, .22, bands*2.35)
        if sill > .25:
            box(fine, x-w/2-bands, -.15, sill-.12, w+2*bands, .18, .11)
        gap = height - (spring + w/2)
        panel = bay["panel"]
        if panel == "above" or (panel == "auto" and gap > height*.30 and w >= .95):
            frame_panel(x, spring+w/2+gap*.28, w*.68, gap*.40, -.105)
        elif panel == "recess":
            panel_width = w*.32
            panel_height = (spring-sill)*.42
            panel_z = sill+(spring-sill)*.18
            box("IRON", x-panel_width/2, pocket-.012, panel_z, panel_width, .014, panel_height)
            frame_panel(x, panel_z, panel_width, panel_height, pocket-.10)
    add("ASHLAR", facade)

    for column in plan["columns"]:
        x, radius, role = (column[k] for k in ("x", "radius", "role"))
        y = -radius*.74
        shaft_base, capital = height*.215, height*.90
        box(stone, x-radius*1.45, y-radius*1.30, 0, radius*2.9, radius*2.8, shaft_base*.80)
        box(fine, x-radius*1.55, y-radius*1.41, shaft_base*.80, radius*3.1, radius*3.0, shaft_base*.12)
        add(fine, Part.makeCylinder(radius*1.24, shaft_base*.1, Vector(x, y, shaft_base*.92), up))
        shaft_role = role + "_SHAFT" if role != "STONE" else role
        add(shaft_role, Part.makeCone(radius, radius*.85, capital-shaft_base, Vector(x, y, shaft_base), up))
        add(fine, Part.makeCone(radius*.85, radius*1.35, height*.047, Vector(x, y, capital), up))
        box(fine, x-radius*1.38, y-radius*1.38, height*.947, radius*2.76, radius*2.76, height*.053)
        for wing in (-1, 1):
            add(fine, Part.makeCylinder(radius*.36, radius*.29,
                                        Vector(x+wing*radius*.93, y-radius*.95, height*.943), inward))

    band_height = min(.75, height*.078)
    z = height
    for level, projection in ((.17, .24), (.33, .39), (.14, .49), (.36, .60)):
        extension = trim*projection*3
        box(fine, -width/2-extension, -extension, z, width+extension*2,
            depth+extension, band_height*level)
        z += band_height*level
    dentils = max(10, min(70, round(width / max(.30, trim*2.60))))
    pitch = width / dentils
    for index in range(dentils):
        box(fine, -width/2+pitch*(index+.32), -trim*1.55, height+band_height*.45,
            pitch*.35, trim*.47, band_height*.17)
    if plan["frieze"]:
        detail("inscription", plan["frieze"], (0, -trim*.39*3-.004, height+band_height*.23),
               max(.025, band_height*.18), width*.83)

    attic = plan["attic"]
    if attic:
        aw, ah, cw, rise = (attic[k] for k in ("width", "height", "crown_width", "crown_rise"))
        front = trim*.22
        box(stone, -aw/2, front, z, aw, depth*.67, ah)
        panel_y = front-trim*.50
        box(fine, -aw*.45, panel_y, z+ah*.14, aw*.90, trim*.68, ah*.72)
        frame_panel(0, z+ah*.12, aw*.92, ah*.76, panel_y-.05)
        for side in (-1, 1):
            box(fine, side*aw*.47-trim*.45, panel_y-.025, z+ah*.08, trim*.9, trim*.65, ah*.84)
        count = len(attic["lines"])
        for index, phrase in enumerate(attic["lines"]):
            if phrase:
                baseline = z+ah*.76 - (index+.23)*ah*.61/max(1,count)
                detail("inscription", phrase, (0,panel_y-.006,baseline),
                       max(.025, min(.68, ah*.38/max(1,count))), aw*.82)
        box(fine, -aw/2-trim*.35, front-trim*.73, z+ah-trim*.12,
            aw+trim*.70, depth*.72, trim*.47)
        crown_z = z+ah
        if attic["finials"]:
            size = max(.16, min(.66, ah*.19))
            for side in (-1, 1):
                for x, base_z in ((side*aw*.47, crown_z+trim*.35), (side*width*.44, z+trim)):
                    box(fine, x-size*.37, front-trim*.42, base_z, size*.74, size*.71, size*.30)
                    add(fine, Part.makeCone(size*.27, size*.39, size*.48,
                                            Vector(x,front+size*.22,base_z+size*.30),up))
                    add(fine, Part.makeSphere(size*.27, Vector(x,front+size*.22,base_z+size*.74)))
        if attic["scrolls"]:
            shoulder = max(0, (width-aw)*.5)
            if shoulder > trim:
                for side in (-1, 1):
                    edge = [(side*(aw/2+shoulder*i/32), z+trim+(ah*.63)*(1-i/32)**3)
                            for i in range(33)]
                    profile(stone, [(edge[0][0],z), *edge, (edge[-1][0],z)], front, depth*.45)
                    profile(fine, edge+[(x,v-trim*.42) for x,v in reversed(edge)],
                            front-trim*.48, trim*.55)
        if rise > .12:
            crest = [(-cw/2+cw*i/48,
                      crown_z+rise*math.sqrt(max(0,1-(2*i/48-1)**2)))
                     for i in range(49)]
            profile(stone, [(-cw/2,crown_z-trim*.12), *crest, (cw/2,crown_z-trim*.12)],
                    front, depth*.64)
            profile(fine, crest+[(x,v-trim*.52) for x,v in reversed(crest)],
                    front-trim*.72, trim*.70)
            for side in (-1, 1):
                box(fine, side*cw/2-trim*.60, front-trim*.75, crown_z,
                    trim*1.2, trim*1.5, rise*.42)
            shoulder = (aw-cw)/2
            if attic["scrolls"] and shoulder > trim:
                for side in (-1, 1):
                    edge = [(side*(cw/2+shoulder*i/32), crown_z+trim*.5+rise*.62*(1-i/32)**3)
                            for i in range(33)]
                    profile(stone, [(edge[0][0], crown_z), *edge, (edge[-1][0], crown_z)],
                            front, depth*.38)
                    profile(fine, edge+[(x, v-trim*.32) for x, v in reversed(edge)],
                            front-trim*.55, trim*.66)
            if attic["emblem"]:
                relief_z = crown_z+rise*.46
                relief_w = min(cw*.22, rise*.62)
                relief = [(relief_w*math.cos(a), relief_z+relief_w*1.16*math.sin(a))
                          for a in (i*2*math.pi/48 for i in range(48))]
                profile(fine, relief, front-trim*.98, trim*1.03)
                inner = [(x*.76,relief_z+(v-relief_z)*.76) for x,v in relief]
                profile(stone, inner, front-trim*1.20, trim*.25)
                for side in (-1,1):
                    for i in range(4):
                        add(fine, Part.makeSphere(relief_w*.18,
                                                Vector(side*(relief_w+trim*.1),front-trim*.7,
                                                       relief_z+relief_w*(i/3-.5))))
            crown_z += rise
        if attic["cross"]:
            size = max(.28, min(1.7, width*.053))
            box(fine, -size*.22, front, crown_z-trim*.08, size*.44, trim*1.4, size*.14)
            box("IRON", -size*.039, front+trim*.40, crown_z, size*.078, size*.08, size)
            box("IRON", -size*.35, front+trim*.40, crown_z+size*.64, size*.7, size*.08, size*.075)

    basin = plan["basin"]
    if basin:
        rx, ry, rim, level = (basin[k] for k in ("radius_x", "radius_y", "height", "water_level"))
        y = -trim*.55
        wall = min(rx*.115, ry*.16, rim*.37)
        bottom = min(level*.36, rim*.23)
        hull = half_ellipse(0,y,0,rx,ry,rim)
        cavity = half_ellipse(0,y+.004,bottom,rx-wall,ry-wall,rim-bottom+.02)
        add(stone, hull.cut(cavity))
        cap_height = min(rim*.24, .24)
        cap = half_ellipse(0,y,rim-cap_height,rx+wall*.13,ry+wall*.13,cap_height)
        cap_cut = half_ellipse(0,y+.006,rim-cap_height-.01,rx-wall,ry-wall,cap_height+.02)
        add(fine, cap.cut(cap_cut))
        add("WATER", half_ellipse(0,y-.004,bottom+.006,rx-wall-.013,ry-wall-.013,level-bottom-.006))
        posts = max(7, min(19, round(rx*1.2)))
        post_radius = max(.062,min(.24,rx*.023))
        post_height = max(.27,min(.92,rim*.92))
        previous = None
        for i in range(posts):
            a = math.pi*i/(posts-1)
            px, py = (rx+post_radius*2.2)*math.cos(a), y-(ry+post_radius*2.2)*math.sin(a)
            add(fine, Part.makeCylinder(post_radius, post_height, Vector(px,py,0), up))
            add(fine, Part.makeSphere(post_radius*.95, Vector(px,py,post_height)))
            point = Vector(px,py,post_height*.68)
            if previous is not None:
                edge = point-previous
                add("IRON", Part.makeCylinder(post_radius*.14,edge.Length,previous,edge))
            previous = point
        for jet in basin["jets"]:
            x, w, top = (jet[k] for k in ("x", "width", "height"))
            reach = (ry-wall)*math.sqrt(max(.035,1-(x/(rx-wall*.55))**2))
            lip_depth = min(.36, reach*.28)
            box(fine, x-w*.46, y-lip_depth, top, w*.92, lip_depth+.13, min(.15,w*.13))
            if jet["spout"] == "shell":
                for index in range(-3, 4):
                    ray = index / 3
                    direction = Vector(ray*w*.35, 0, w*(.45-.12*abs(ray)))
                    add(fine, Part.makeCone(w*.035, w*.075, direction.Length,
                                            Vector(x+ray*w*.09, y+.005, top), direction))
            detail("cascade", (x,y-lip_depth-.018,top), w, top-level, min(1.5, max(.055, reach*.29)))

    for entry in plan["context"]:
        detail(*entry)
    if camera := plan["camera"]:
        detail("camera", camera["position"], camera["target"], camera["lens"])
