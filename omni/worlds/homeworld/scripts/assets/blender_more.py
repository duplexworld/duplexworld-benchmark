# new assets, more Blender builders (inkjet printer and its cartridges), loaded by blender_build.py
"""The printer follows the HP OfficeJet Pro 9010e user guide (German edition c07673161, see assets/PRINTER.md):
a white all-in-one; a front door that folds down over the output slot; a cartridge access door that lifts up with the
scanner unit; inside, the carriage on its rail at the access position, four slots C M Y K left to right with a colour
coded letter strip, cartridges loaded from the front, released by pressing their front, pushed in until they seat.

Printer local frame (Blender): origin at the bottom centre, front facing +Y (THOR +z), x to the printer's left
when seen from the front is -x... (Blender +x is the user's left when they face the printer). Sizes in metres.
"""
from __future__ import annotations

import math

TEX = "worlds/homeworld/data/assets/textures"
W, D = 0.40, 0.32           # body width, depth
H_BASE, H_LID = 0.17, 0.06  # base height (to the lid hinge), lid thickness
SLOT_X = {"c": 0.036, "m": 0.012, "y": -0.012, "k": -0.036}  # the user faces -Y: C is on their left (Blender +x)
CART = (0.019, 0.085, 0.058)  # cartridge width, depth, height
CART_SEAT = {"z": 0.095, "y_front": 0.028}  # seated: bottom on the carriage floor, front 8 mm proud of the dividers


def builders(g):
    """g: blender_build's globals (box, cyl, mat, mesh_obj, planar_uv, bmesh, Vector...)."""
    box, cyl, mat, mesh_obj, bmesh, Vector = g["box"], g["cyl"], g["mat"], g["mesh_obj"], g["bmesh"], g["Vector"]

    def box_faces(name, size, center, base_mat, faces=None):
        """An unbevelled box whose faces can carry their own (picture) material: faces {'+y': mat, '+z': mat}.
 UVs: the face as seen from outside, upright (top faces read from the front)."""
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=Vector(size), verts=bm.verts)
        bmesh.ops.translate(bm, vec=Vector(center), verts=bm.verts)
        mats = [base_mat] + [m for m in (faces or {}).values()]
        keys = list((faces or {}).keys())
        uv = bm.loops.layers.uv.new("UV")
        sx, sy, sz = size
        cx, cy, cz = center
        for f in bm.faces:
            n = f.normal
            key = "+y" if n.y > 0.9 else "-y" if n.y < -0.9 else "+z" if n.z > 0.9 else "-z" if n.z < -0.9 else "+x" if n.x > 0.9 else "-x"
            f.material_index = keys.index(key) + 1 if key in keys else 0
            for lp in f.loops:
                x, y, z = lp.vert.co
                ux = ((cx + sx / 2) - x) / sx  # the viewer at +Y sees Blender +x on their left
                if key == "+y":
                    lp[uv].uv = (ux, (z - (cz - sz / 2)) / sz)
                elif key == "+z":
                    lp[uv].uv = (ux, ((cy + sy / 2) - y) / sy)
                else:
                    lp[uv].uv = (0.5, 0.5)
        me = g["bpy"].data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        for m in mats:
            me.materials.append(m)
        ob = g["bpy"].data.objects.new(name, me)
        g["bpy"].context.scene.collection.objects.link(ob)
        return ob

    WHITE = (0.93, 0.93, 0.92)
    GREY = (0.62, 0.63, 0.65)
    DARK = (0.16, 0.17, 0.19)
    METAL = (0.70, 0.71, 0.73)

    def build_printer_body(a):
        """Base, bay, rail, carriage with four labelled slots (empty), control panel, output slot. Pivot bottom centre."""
        shell = mat("shell", WHITE, 0.35)
        grey = mat("grey", GREY, 0.45)
        dark = mat("dark", DARK, 0.6)
        metal = mat("metal", METAL, 0.3, 0.8)
        hw, hd = W / 2, D / 2
        box("base", (W, D, 0.075), (0, 0, 0.0375), shell, bevel=0.006)
        box("tray_seam", (W - 0.02, 0.004, 0.004), (0, hd + 0.001, 0.075), dark)
        box("wall_l", (0.04, D, H_BASE - 0.075), (hw - 0.02, 0, (0.075 + H_BASE) / 2), shell, bevel=0.004)
        box("wall_r", (0.04, D, H_BASE - 0.075), (-hw + 0.02, 0, (0.075 + H_BASE) / 2), shell, bevel=0.004)
        box("wall_b", (W - 0.08, 0.03, H_BASE - 0.075), (0, -hd + 0.015, (0.075 + H_BASE) / 2), shell)
        box("fascia", (W - 0.08, 0.04, 0.05), (0, hd - 0.02, 0.075 + 0.025), shell)
        box("bay_floor", (W - 0.08, D - 0.07, 0.006), (0, 0.005, 0.078), mat("bayfloor", (0.30, 0.31, 0.33), 0.7))
        box("paper_path", (0.26, 0.10, 0.002), (0, 0.06, 0.082), mat("paper", (0.95, 0.95, 0.95), 0.8))
        # rail and carriage at the access position (the middle)
        cyl("rail", 0.005, W - 0.08, (0, -0.075, 0.125), metal, segs=16, axis="X")
        box("rail_beam", (W - 0.08, 0.012, 0.03), (0, -0.087, 0.11), grey)
        # control panel on the fascia's left (the user's left = Blender +x), output slot behind the front door
        disp = mat("display", (0.1, 0.15, 0.25), 0.2, emit=(0.35, 0.45, 0.6), image=f"{TEX}/printer_display.png")
        box_faces("panel", (0.10, 0.006, 0.04), (0.12, hd + 0.003, 0.10), dark, {"+y": disp})
        box("power_btn", (0.012, 0.004, 0.012), (0.18, hd + 0.002, 0.10), mat("btn_led", (0.85, 0.95, 1.0), 0.3, emit=(0.4, 0.6, 0.9)))
        box("out_slot", (0.30, 0.01, 0.045), (0, hd - 0.004, 0.045), dark)
        meta = {"colliders": [[[-hw, 0.0, -hd], [hw, 0.08, hd]], [[hw - 0.04, 0.08, -hd], [hw, H_BASE, hd]],
                              [[-hw, 0.08, -hd], [-hw + 0.04, H_BASE, hd]], [[-hw + 0.04, 0.08, -hd], [hw - 0.04, H_BASE, -hd + 0.03]],
                              [[-hw + 0.04, 0.08, hd - 0.04], [hw - 0.04, 0.125, hd]]],
                "slots": {ch: {"x": x, "y_front": CART_SEAT["y_front"], "z": CART_SEAT["z"]} for ch, x in SLOT_X.items()}}
        # colliders are in THOR (x, y, z) = Blender (x, z, y)
        return meta

    def build_printer_carriage(a):
        """The print carriage with four labelled slots (empty), in body coordinates at the access position (x = 0);
 it slides along the rail (THOR local x) to its parking place when the access door is closed."""
        dark = mat("dark", DARK, 0.6)
        grey = mat("grey", GREY, 0.45)
        box("car_back", (0.11, 0.04, 0.08), (0, -0.08, 0.085 + 0.04), dark, bevel=0.003)
        lab = mat("car_labels", DARK, 0.5, image=f"{TEX}/printer_carriage_labels.png")
        box_faces("car_floor", (0.11, 0.10, 0.02), (0, -0.01, 0.085), dark, {"+y": lab})
        for k in range(5):  # slot dividers
            x = -0.048 + k * 0.024
            box(f"div{k}", (0.003, 0.08, 0.06), (x, -0.02, 0.095 + 0.03), dark)
        box("car_hood", (0.11, 0.05, 0.008), (0, -0.075, 0.161), dark)
        box("car_wheel", (0.03, 0.02, 0.02), (0, -0.075, 0.125), grey)
        return {"colliders": [[[-0.055, 0.075, -0.10], [0.055, 0.165, 0.04]]]}

    def build_printer_lid(a):
        """The cartridge access door with the scanner unit on it, hinged at the back. Pivot = the hinge line's middle
 (body Blender (0, -D/2, H_BASE)); geometry runs forward (+Y) from it. Open = THOR rotation x negative."""
        shell = mat("shell", WHITE, 0.35)
        under = mat("under", (0.55, 0.56, 0.58), 0.5)
        dark = mat("dark", DARK, 0.6)
        box("lid", (W, D, H_LID), (0, D / 2, H_LID / 2), shell, bevel=0.005)
        box("lid_under", (W - 0.08, D - 0.06, 0.004), (0, D / 2, -0.001), under)
        box("scan_seam", (W - 0.03, 0.003, 0.003), (0, D - 0.06, H_LID + 0.0005), dark)
        box("scan_lid_line", (0.003, D - 0.07, 0.003), (W / 2 - 0.03, D / 2 - 0.03, H_LID + 0.0005), dark)
        box("grip", (0.10, 0.006, 0.012), (0, D + 0.002, 0.012), dark)
        return {"hinge_body_thor": [0.0, H_BASE, -D / 2], "colliders": [[[-W / 2, 0.0, 0.0], [W / 2, H_LID, D]]]}

    def build_printer_frontdoor(a):
        """The front door over the output slot, hinged at its bottom edge. Pivot = hinge middle (body Blender
 (0, D/2, 0.012)). Open = THOR rotation x +90 (folds down towards the user)."""
        shell = mat("shell", WHITE, 0.35)
        dark = mat("dark", DARK, 0.6)
        box("door", (0.30, 0.008, 0.058), (0, 0.004, 0.029), shell, bevel=0.002)
        box("door_grip", (0.06, 0.003, 0.006), (0, 0.009, 0.052), dark)
        return {"hinge_body_thor": [0.0, 0.012, D / 2], "colliders": [[[-0.15, 0.0, 0.0], [0.15, 0.058, 0.008]]]}

    def build_printer_cartridge(a):
        """One ink cartridge, ch in c m y k; new adds the orange pull tab. Pivot = bottom centre of its front face, so
 a seated cartridge is spawned at the slot's (x, z, y_front) in printer coordinates."""
        ch, new = a["ink"], bool(a.get("new"))
        body = mat("cart_body", (0.23, 0.24, 0.26), 0.5)
        front = mat(f"cart_front_{ch}{'_new' if new else ''}", (0.3, 0.3, 0.3), 0.5, image=f"{TEX}/cart_front_{ch}{'_new' if new else ''}.png")
        top = mat(f"cart_top_{ch}", (0.3, 0.3, 0.3), 0.4, image=f"{TEX}/cart_top_{ch}.png")
        cw, cd, ch_ = CART
        box_faces("cart", (cw, cd, ch_), (0, -cd / 2, ch_ / 2), body, {"+y": front, "+z": top})
        box("latch", (cw * 0.7, 0.012, 0.006), (0, -0.006, ch_ + 0.003), body)  # the release latch ridge on top
        if new:  # the protective tape tab sticking out at the back
            box("tab", (cw * 0.9, 0.03, 0.002), (0, -cd - 0.012, 0.012), mat("tab", (0.96, 0.52, 0.08), 0.5))
        return {"ink": ch, "new": new, "objectType": "Undefined", "primaryProperty": "CanPickup", "mass": 0.05,
                "colliders": [[[-cw / 2, 0.0, -cd], [cw / 2, ch_, 0.0]]]}

    def tb_factory(piv):
        return lambda p: [p[0] - piv[0], p[2] - piv[2], p[1] - piv[1]]  # THOR -> Blender, relative to the pivot

    def place_local(objs, yaw_deg, offset):
        """Rotate Blender objects built around the origin by a THOR yaw (about the vertical) and move them."""
        from mathutils import Matrix as M
        R = M.Rotation(math.radians(-yaw_deg), 4, "Z")  # THOR yaw about +y = Blender rotation about +z, mirrored
        T = M.Translation(Vector(offset))
        for ob in objs:
            ob.matrix_world = T @ R @ ob.matrix_world

    def build_power_strip(a):
        """A four-outlet power strip with a rocker switch whose red window glows when on; its cord runs to a wall
 socket and ends in a plug seated there; optionally a device's cord comes into outlet 1. All in THOR world
 coordinates relative to ``pivot`` (= the strip's position on the floor), so it is spawned at the pivot.
 a: pivot [x, y, z], yaw, state on|off, socket_plug {pos, forward, up}, path [...] (strip end to the plug's back),
 device_path [...] (from the device to above outlet 1, optional)."""
        on = a.get("state") == "on"
        g2 = g
        piv = a["pivot"]
        tb = tb_factory(piv)
        td = lambda d: [d[0], d[2], d[1]]
        white = mat("strip_white", (0.94, 0.94, 0.93), 0.4)
        face = mat("strip_face", (0.90, 0.89, 0.86), 0.35)
        slot = mat("slot", (0.05, 0.05, 0.05), 0.9)
        rocker = mat(f"rocker_{'on' if on else 'off'}", (1.0, 0.22, 0.15) if on else (0.30, 0.04, 0.04), 0.25,
                     emit=(1.6, 0.25, 0.12) if on else None)
        L, Wd, Hh = 0.30, 0.056, 0.038
        objs = [box("strip", (L, Wd, Hh), (0, 0, Hh / 2), white, bevel=0.008)]
        outlets = []
        for k, x in enumerate((-0.105, -0.055, -0.005, 0.045)):
            outlets.append((x, Hh))
            objs.append(box(f"of{k}", (0.034, 0.040, 0.003), (x, 0, Hh + 0.0005), face, bevel=0.004))
            for dx in (-0.0065, 0.0065):
                objs.append(box(f"os{k}{dx:+.3f}", (0.0022, 0.0085, 0.0012), (x + dx, 0.004, Hh + 0.0022), slot))
            objs.append(cyl(f"og{k}", 0.0024, 0.0012, (x, -0.010, Hh + 0.0022), slot, segs=12))
        objs.append(box("sw_house", (0.036, 0.034, 0.006), (0.115, 0, Hh + 0.002), white, bevel=0.002))
        rk = box("rocker", (0.026, 0.022, 0.009), (0, 0, 0), rocker, bevel=0.002)
        from mathutils import Matrix as M
        rk.matrix_world = M.Translation(Vector((0.115, 0, Hh + 0.008))) @ M.Rotation(math.radians(12 if on else -12), 4, "X")
        objs.append(rk)
        objs.append(cyl("cord_relief", 0.006, 0.02, (-L / 2 - 0.008, 0, 0.014), white, segs=16, axis="X"))
        # the strip (local, around the origin) turned by yaw and moved to its place relative to the pivot (= itself)
        place_local(objs, float(a.get("yaw", 0.0)), (0, 0, 0))
        cordm = mat("cord", (0.90, 0.89, 0.86), 0.55)
        body = mat("plugbody", (0.94, 0.94, 0.93), 0.4)
        sp = a["socket_plug"]
        back, _ = g["plug_parts"]("wplug_", tb(sp["pos"]), td(sp["forward"]), td(sp["up"]), cordm, body, 1.2)
        g["tube"]("strip_cord", g["chaikin"]([tb(p) for p in a["path"]] + [back], 3), 0.0035, cordm)
        if a.get("device_path"):
            yaw = math.radians(float(a.get("yaw", 0.0)))
            ox, oz = outlets[0][0], 0.0
            o_thor = [piv[0] + ox * math.cos(yaw), piv[1] + Hh + 0.032, piv[2] - ox * math.sin(yaw)]
            dback, _ = g["plug_parts"]("dplug_", tb(o_thor), td([0, -1, 0]), td([math.sin(yaw), 0, math.cos(yaw)]), cordm,
                                       mat("dplugbody", (0.12, 0.12, 0.13), 0.4), 1.2)
            g["tube"]("dev_cord", g["chaikin"]([tb(p) for p in a["device_path"]] + [dback], 3), 0.0035, mat("devcord", (0.08, 0.08, 0.09), 0.5))
        return {"state": a.get("state"), "pivot": piv}

    def build_popcorn_bag(a):
        """A puffed microwave popcorn bag: a squared-off ellipsoid with the printed face on top. Pivot bottom centre."""
        L, Wd, T = 0.20, 0.13, 0.05
        prt = mat("popcorn_print", (0.9, 0.3, 0.3), 0.6, image=f"{TEX}/popcorn_print.png")
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=1.0)
        for v in bm.verts:
            x, y, z = v.co
            sq = lambda t, e: math.copysign(abs(t) ** e, t)
            v.co = Vector((sq(x, 0.35) * L / 2, sq(y, 0.35) * Wd / 2, sq(z, 0.9) * T / 2 + T / 2))
        ob = mesh_obj("bag", bm, prt, 50)
        g["planar_uv"](ob, ("x", "y"), flip_u=True)
        crimp = mat("crimp", (0.95, 0.94, 0.90), 0.6)
        for sx in (-1, 1):
            box(f"crimp{sx}", (0.012, Wd * 0.92, 0.006), (sx * (L / 2 - 0.004), 0, T / 2), crimp)
        return {"objectType": "Undefined", "primaryProperty": "CanPickup", "mass": 0.1}

    def build_tv_screen(a):
        """A picture on a TV: a thin glowing panel, the picture is also its emission. Pivot at its back centre,
 facing Blender +Y (THOR +z). a: w, h, image, glow (emission factor of the picture)."""
        w, h = float(a.get("w", 0.89)), float(a.get("h", 0.47))
        pic = mat("screen_pic", (0.5, 0.5, 0.5), 0.15, image=a["image"], emit_image=float(a.get("glow", 0.9)))
        back = mat("screen_back", (0.02, 0.02, 0.02), 0.3)
        box_faces("screen", (w, 0.002, h), (0, 0.001, 0), back, {"+y": pic})
        return {"colliders": [[[-w / 2, -h / 2, 0.0], [w / 2, h / 2, 0.002]]]}

    def build_ceiling_dome(a):
        """A flush ceiling light's glowing dome (shown while the room's light is on). Pivot at the top centre on the
 ceiling; the dome hangs down. a: r, h."""
        r, hh = float(a.get("r", 0.17)), float(a.get("h", 0.08))
        glow = mat("dome_glow", (1.0, 0.95, 0.85), 0.3, emit=(1.4, 1.25, 1.0))
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=40, v_segments=20, radius=1.0)
        for v in list(bm.verts):
            if v.co.z > 1e-6:
                v.co.z = 0.0
        for v in bm.verts:
            v.co = Vector((v.co.x * r, v.co.y * r, v.co.z * hh - 0.012))
        mesh_obj("dome", bm, glow, 60)
        g["torus"]("rim", r + 0.004, 0.006, (0, 0, -0.012), mat("rim", (0.75, 0.72, 0.60), 0.3, 0.8), major=48, minor=8)
        return {"colliders": [[[-r, -hh - 0.02, -r], [r, 0.0, r]]]}

    def build_roller_blind(a):
        """A closed roller blind for one window: a fabric panel pulled down, the roller housing on top, a weighted
 bottom bar with a pull cord. Pivot at the housing's back centre on the wall; the panel hangs down, facing
 Blender +Y (THOR +z; spawn with yaw so it faces the room). a: w, h (the area to cover), color."""
        w, h = float(a["w"]), float(a["h"])
        cloth = mat("blind_cloth", tuple(a.get("color", (0.80, 0.74, 0.62))), 0.9, image=a.get("tex"))
        house = mat("blind_house", (0.93, 0.93, 0.91), 0.4)
        bar = mat("blind_bar", (0.85, 0.85, 0.83), 0.4)
        panel = box("panel", (w, 0.004, h), (0, 0.035, -h / 2 - 0.02), cloth)
        if a.get("tex"):
            g["planar_uv"](panel, ("x", "z"), flip_u=True)
        box("housing", (w + 0.04, 0.06, 0.07), (0, 0.03, -0.01), house, bevel=0.008)
        box("bottom_bar", (w + 0.005, 0.016, 0.022), (0, 0.035, -h - 0.025), bar, bevel=0.004)
        g["tube"]("pull", [[0.0, 0.045, -h - 0.035], [0.0, 0.047, -h - 0.16]], 0.0018, mat("pullcord", (0.9, 0.9, 0.88), 0.6))
        cyl("pull_knob", 0.007, 0.02, (0.0, 0.047, -h - 0.17), bar, segs=12)
        return {"colliders": [[[-w / 2 - 0.02, -h - 0.05, 0.0], [w / 2 + 0.02, 0.025, 0.065]]]}

    return {"printer_body": build_printer_body, "roller_blind": build_roller_blind, "power_strip": build_power_strip, "popcorn_bag": build_popcorn_bag,
            "tv_screen": build_tv_screen, "ceiling_dome": build_ceiling_dome, "printer_carriage": build_printer_carriage, "printer_lid": build_printer_lid, "printer_frontdoor": build_printer_frontdoor,
            "printer_cartridge": build_printer_cartridge}
