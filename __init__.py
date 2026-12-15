bl_info = {"name": "Tower Unite Rig Fitter", "author": "UncleSkeleton", "version": (1, 2, 1),
           "blender": (5, 0, 0), "location": "View3D > Sidebar > Tower Unite",
           "description": "Fit a rigged character to the Tower Unite Workshop v3 rig, and export DAE.", "doc_url": "https://github.com/UncleSkeleton/TowerUniteRigFitter",
           "category": "Rigging"}

import os
from math import atan2
import re
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import quote
import bpy
import numpy as np
from bpy.props import (CollectionProperty, IntProperty, PointerProperty, StringProperty)
from bpy_extras.io_utils import ExportHelper
from mathutils import Matrix, Vector

SDK = "TowerUnite_WorkshopRig_v3.blend"
BUNDLED_RIG = Path(__file__).resolve().parent / "WorkshopRigv3_Release" / SDK
ALIASES = {"root": ["HumanoidRootPart"], "pelvis": ["LowerTorso", "Hips"],
           "spine_03": ["UpperTorso", "UpperChest", "Spine3"], "spine_01": ["Spine"],
           "spine_02": ["Chest", "Spine2", "Spine1"], "neck_01": ["Neck"]}
SDK_NAMES = ('root', 'pelvis', 'thigh_r', 'calf_r', 'foot_r', 'ball_r', 'spine_01', 'spine_02', 'spine_03', 'clavicle_r', 'upperarm_r', 'lowerarm_r', 'hand_r', 'index_01_r', 'index_02_r', 'index_03_r', 'middle_01_r', 'middle_02_r', 'middle_03_r', 'ring_01_r', 'ring_02_r', 'ring_03_r', 'pinky_01_r', 'pinky_02_r', 'pinky_03_r', 'thumb_01_r', 'thumb_02_r', 'thumb_03_r', 'gun_r', 'clavicle_l', 'upperarm_l', 'lowerarm_l', 'hand_l', 'index_01_l', 'index_02_l', 'index_03_l', 'middle_01_l', 'middle_02_l', 'middle_03_l', 'ring_01_l', 'ring_02_l', 'ring_03_l', 'pinky_01_l', 'pinky_02_l', 'pinky_03_l', 'thumb_01_l', 'thumb_02_l', 'thumb_03_l', 'gun_l', 'neck_01', 'head', 'thigh_l', 'calf_l', 'foot_l', 'ball_l', 'ik_knee_r', 'ik_knee_l', 'ik_elbow_r', 'ik_elbow_l', 'ik_foot_root', 'ik_foot_r', 'ik_foot_l')
NEXT = {}
for side, word in (("l", "Left"), ("r", "Right")):
    for tu, synonyms in {"thigh": ["UpperLeg", "UpLeg"], "calf": ["LowerLeg", "Knee", "Shin"],
                         "foot": ["Foot", "Ankle"], "ball": ["ToeBase", "Toe", "Toes"], "clavicle": ["Shoulder"],
                         "upperarm": ["UpperArm", "Arm"], "lowerarm": ["LowerArm", "ForeArm", "ArmLower", "Elbow"],
                         "hand": ["Hand", "Wrist"]}.items():
        ALIASES[tu + "_" + side] = [word + n for n in synonyms] + [n + side for n in synonyms] + [n + word for n in synonyms]
    for chain in (("upperarm", "lowerarm", "hand"), ("thigh", "calf", "foot")):
        for a, b in zip(chain, chain[1:]):
            NEXT[a + "_" + side] = b + "_" + side

def norm(name):
    name = re.sub(r"(?<=_)0+(?=\d)", "", name.lower().split(":")[-1])
    return re.sub("[^a-z0-9]", "", name)

FINGER_NAMES = {"thumb":"thumb", "index":"index", "fore":"index", "pointer":"index",
                "middle":"middle", "ring":"ring", "pinky":"pinky", "pinkie":"pinky",
                "little":"pinky", "small":"pinky"}

def finger_key(name):
    raw = name.rsplit(":",1)[-1].lower()
    raw = re.sub(r"^(?:def[-_]|mixamorig[0-9]*[_-]?)", "", raw)
    duplicate = re.search(r"(?<=[lr])\.(00[12])$", raw)
    if duplicate:
        raw = raw[:duplicate.start()]
    key = re.sub("[^a-z0-9]", "", raw)
    for side, word in (("l","left"),("r","right")):
        for marker in (word,side):
            bodies = []
            if key.startswith(marker):
                bodies.append(key[len(marker):])
            if key.endswith(marker):
                bodies.append(key[:-len(marker)])
            mid = re.fullmatch(r"(.+?)"+marker+r"(0*[123])", key)
            if mid:
                bodies.append(mid[1]+mid[2])
            for body in bodies:
                match = re.fullmatch(r"(?:hand)?(?:finger|f)?([a-z]+?)(?:finger)?(0*[123]|proximal|intermediate|distal)?",body)
                if not match or match[1] not in FINGER_NAMES:
                    continue
                number = match[2]
                if duplicate and number:
                    continue
                if duplicate:
                    segment = int(duplicate[1])+1
                elif number and number.isdigit():
                    segment = int(number)
                else:
                    segment = {None:1,"proximal":1,"intermediate":2,"distal":3}[number]
                return norm(f"{FINGER_NAMES[match[1]]}_{segment:02d}_{side}")
    return None

def arm(self, obj):
    return obj.type == 'ARMATURE'

SPINE_TARGETS = ("spine_01", "spine_02", "spine_03")

def fittable(name):
    return name != "root" and not name.startswith(("ik_", "gun_"))

def spine_chain(bones, hips, end):
    if not hips or not end or hips not in bones or end not in bones:
        return None
    chain = []
    bone = bones[end].parent
    while bone and bone.name != hips:
        chain.append(bone.name)
        bone = bone.parent
    return chain[::-1] if bone else None

def refresh(self, ctx):
    s = self
    s.rows.clear()
    if not s.source:
        return
    bones = s.source.data.bones
    targets = [b.name for b in s.target.data.bones if "twist" not in b.name.lower()] if s.target else SDK_NAMES
    targets = [t for t in targets if fittable(t)]
    names = defaultdict(list)
    for bone in bones:
        key = finger_key(bone.name) or norm(bone.name)
        if key in ("leftleg","rightleg"):
            word = key[:-3]
            parent = norm(bone.parent.name) if bone.parent else ""
            lower = any(p.startswith("mixamorig") for p in bone.name.lower().split(":")[:-1])
            lower = lower or parent in (word+"upleg",word+"upperleg","thigh"+word[0])
            key = ("calf" if lower else "thigh")+word[0]
        if key in ("spine","spine1","spine2","spine3") and any(
                p.startswith("mixamorig") for p in bone.name.lower().split(":")[:-1]):
            level = {"spine":1,"spine1":2,"spine2":2,"spine3":3}[key]
            key = f"spine{level}"
        names[key].append(bone.name)
    used = set()
    picked = {}

    def match(target):
        for alias in [target,*ALIASES.get(target, [])]:
            candidates = names[norm(alias)]
            if target in candidates:
                candidates = [target]
            if len(candidates)==1 and candidates[0] not in used:
                used.add(candidates[0])
                picked[target] = candidates[0]
                return

    for target in targets:
        if target not in SPINE_TARGETS:
            match(target)
    chain = spine_chain(bones, picked.get("pelvis"), picked.get("neck_01") or picked.get("head"))
    if chain is None:
        for target in SPINE_TARGETS:
            if target in targets:
                match(target)
    else:
        if "neck_01" not in picked and chain and "neck" in norm(chain[-1]):
            picked["neck_01"] = chain.pop()
        for target, name in zip(SPINE_TARGETS, [n for n in chain if n not in used]):
            if target in targets:
                picked[target] = name
                used.add(name)
    for target in targets:
        row = s.rows.add()
        row.name = target
        row.source = picked.get(target, "")

def find_character(ctx,s):
    candidates = [o for o in ctx.scene.objects if o.type == 'ARMATURE'
                  and o not in (s.target,s.result) and linked_meshes(ctx.scene,o)]
    active = ctx.active_object
    if active in candidates:
        return active
    for rig in candidates:
        if active in linked_meshes(ctx.scene,rig):
            return rig
    return candidates[0] if len(candidates)==1 else None

def repair_saved_neck(s):
    neck = s.rows.get("neck_01")
    if neck is None or not s.source:
        return
    for row in s.rows:
        if row.name.startswith("spine_") and norm(row.source) in ("neck","neck1"):
            if not neck.source and row.source in s.source.data.bones:
                neck.source = row.source
            row.source = ""

def frame_rig(ctx):
    if not ctx.screen:
        return
    area = ctx.area if ctx.area and ctx.area.type == 'VIEW_3D' else next(
        (a for a in ctx.screen.areas if a.type == 'VIEW_3D'), None)
    if area:
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with ctx.temp_override(area=area, region=region):
            if bpy.ops.view3d.view_selected.poll():
                bpy.ops.view3d.view_selected(use_all_regions=False)

class TU_Row(bpy.types.PropertyGroup):
    source: StringProperty()

class TU_Settings(bpy.types.PropertyGroup):
    source: PointerProperty(type=bpy.types.Object, poll=arm, update=refresh)
    target: PointerProperty(type=bpy.types.Object, poll=arm)
    result: PointerProperty(type=bpy.types.Object, poll=arm)
    rows: CollectionProperty(type=TU_Row)
    index: IntProperty()
    auto_twists: bpy.props.BoolProperty(name="Auto-Weight Twist", default=True,
        description="Split upper arm, forearm and calf weights using the Workshop SDK example")
    fitting: bpy.props.BoolProperty(default=False)

class TU_Start(bpy.types.Operator):
    bl_idname = "tu.start"
    bl_label = "Start Fitting"
    bl_options = {'REGISTER','UNDO'}

    def execute(self, ctx):
        s = ctx.scene.tu_fit
        s.source = find_character(ctx,s) or s.source
        refresh(s,ctx)
        s.fitting = True
        if not s.source:
            self.report({'INFO'}, "Choose your character armature to autofill the bone list")
        return {'FINISHED'}

class TU_Remap(bpy.types.Operator):
    bl_idname = "tu.remap"
    bl_label = "Reset and Auto-Pair"
    bl_options = {'REGISTER','UNDO'}

    def execute(self, ctx):
        refresh(ctx.scene.tu_fit, ctx)
        return {'FINISHED'}

class TU_UL_pairs(bpy.types.UIList):
    def draw_item(self, ctx, layout, data, item, icon, active_data, active_propname, index):
        row = layout.split(factor=.45)
        row.label(text=item.name)
        if data.source:
            row.prop_search(item, "source", data.source.data, "bones", text="")

class TU_Load(bpy.types.Operator):
    bl_idname = "tu.load_sdk"
    bl_label = "Load Workshop Rig"
    bl_options = {'REGISTER', 'UNDO'}
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default='*.blend', options={'HIDDEN'})

    def invoke(self, ctx, event):
        if BUNDLED_RIG.is_file():
            self.filepath = str(BUNDLED_RIG)
            return self.execute(ctx)
        ctx.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, ctx):
        s = ctx.scene.tu_fit
        if not s.source:
            active = ctx.active_object
            rigs = [o for o in ctx.scene.objects if o.type == 'ARMATURE']
            s.source = active if active in rigs else next(iter(rigs), None)
        try:
            with bpy.data.libraries.load(self.filepath, link=False) as (src, dst):
                if "Armature" not in src.objects:
                    raise ValueError("The file must contain the Workshop v3 Armature object")
                dst.objects = ["Armature"]
            obj = dst.objects[0]
            ctx.collection.objects.link(obj)
            obj["tu_imported_template"] = True
            s.target = obj
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

def ordered(rig):
    return sorted(rig.data.bones, key=lambda b: len(b.parent_recursive))

def linked_meshes(scene, rig):
    return [o for o in scene.objects if o.type == 'MESH' and
            (any(m.type == 'ARMATURE' and m.object == rig for m in o.modifiers)
             or o.parent == rig and o.parent_type == 'BONE')]

def geometry(s):
    src, tu = s.source, s.target
    pairs = {r.name: r.source for r in s.rows if r.source and fittable(r.name)}
    if "head" not in pairs:
        raise ValueError("Pair the SDK head bone first")
    if len(set(pairs.values())) != len(pairs) or any(n not in src.data.bones for n in pairs.values()):
        raise ValueError("Each paired source bone must exist and appear only once")
    rev = {v: k for k, v in pairs.items()}
    space = tu.matrix_world.inverted() @ src.matrix_world
    bones = ordered(src)
    sh = {b.name: space @ b.head_local for b in bones}
    st = {b.name: space @ b.tail_local for b in bones}
    tb = tu.data.bones
    feet = [k for k in ("foot_l", "foot_r") if k in pairs]
    drop = {}
    if feet:
        a = space.translation.z
        drop = {k: max(sh[pairs[k]].z - a, 0.0) for k in feet}
        b = tb["root"].head_local.z if "root" in tb else min(min(j.head_local.z, j.tail_local.z) for j in tb)
    else:
        a = min(v.z for v in list(sh.values()) + list(st.values()))
        b = min(min(j.head_local.z, j.tail_local.z) for j in tb)
    height = sh[pairs["head"]].z - a
    if height <= 1e-7 or tb["head"].head_local.z <= b:
        raise ValueError("Head must be above the feet in the rig's upright rest pose")
    scale = (tb["head"].head_local.z - b) / height
    trans = {}
    heads, tails = {}, {}
    for bone in bones:
        n = bone.name
        parent = trans[bone.parent.name] if bone.parent else Matrix.Scale(scale, 4)
        h = parent @ sh[n]
        key = rev.get(n, "")
        rot = Matrix.Identity(4)
        if key and key != "pelvis" and not key.startswith(("foot_", "ball_", "toe_")):
            old = parent.to_3x3() @ (st[n] - sh[n])
            target = tb[key].tail_local - tb[key].head_local
            if old.length > 1e-7:
                rot = old.rotation_difference(target).to_matrix().to_4x4()
        elif key.startswith(("foot_", "ball_", "toe_")):
            rot = parent.to_quaternion().inverted().to_matrix().to_4x4()
        trans[n] = Matrix.Translation(h) @ rot @ Matrix.Translation(-h) @ parent
        heads[n], tails[n] = h, trans[n] @ st[n]
    if feet:
        floor = sum(heads[pairs[k]].z - scale*drop[k] for k in feet) / len(feet)
        reach = heads[pairs["head"]].z - floor
        if reach <= 1e-7:
            raise ValueError("Check head and foot pairs: fitted height is zero or inverted")
        factor = (tb["head"].head_local.z - b) / reach
        scale *= factor
        trans = {k: Matrix.Scale(factor, 4) @ m for k,m in trans.items()}
        heads = {k: p*factor for k,p in heads.items()}
        tails = {k: p*factor for k,p in tails.items()}
    shift = tb["head"].head_local - heads[pairs["head"]]
    trans = {k: Matrix.Translation(shift) @ v for k, v in trans.items()}
    heads = {k: v + shift for k, v in heads.items()}
    tails = {k: v + shift for k, v in tails.items()}
    fitted = {}
    for bone in ordered(tu):
        n = bone.name
        direction = (bone.tail_local - bone.head_local).normalized()
        owner = bone.parent
        helper = re.sub(r"_twist_\d+_", "_", n)
        for prefix, limb in (("ik_knee_", "calf_"), ("ik_elbow_", "lowerarm_"),
                             ("gun_", "hand_"), ("ik_foot_", "foot_"), ("ik_hand_", "hand_")):
            if n.startswith(prefix):
                helper = limb + n.split("_")[-1].replace("left","l").replace("right","r")
        if helper != n and helper in fitted:
            owner = tb[helper]
        h = bone.head_local.copy()
        ratio = 1.0
        if owner and owner.name in fitted:
            oh, ot = fitted[owner.name]
            ratio = (ot-oh).length / owner.length
            h = oh + (h-owner.head_local)*ratio
        length = bone.length * (ratio if helper != n else 1.0)
        if n in pairs:
            sn = pairs[n]
            h = heads[sn]
            if NEXT.get(n) in pairs:
                length = (heads[pairs[NEXT[n]]] - h).length
            else:
                length = (tails[sn] - h).length
        fitted[n] = (h, h + direction * max(length, 1e-5))
    for bone in ordered(tu):
        n = bone.name
        children = [c for c in bone.children if c.use_connect and c.name in pairs]
        if children and not n.startswith("foot_"):
            h, t = fitted[n]
            axis = (t-h).normalized()
            length = (fitted[children[0].name][0]-h).dot(axis)
            if length > 1e-5:
                fitted[n] = h, h + axis*length
        if bone.use_connect and bone.parent and not n.startswith("ball_"):
            h,t = fitted[n]
            joint = fitted[bone.parent.name][1]
            fitted[n] = joint, joint + (t-h)
        if n.startswith("foot_") and n in pairs:
            h, t = fitted[n]
            axis = (t-h).normalized()
            toe = pairs.get("ball_" + n[5:])
            goal = (heads[toe] if toe else tails[pairs[n]]).z
            span = (goal-h.z)/axis.z if abs(axis.z) > 1e-3 else 0.0
            if 0 < span <= 2*(t-h).length:
                fitted[n] = h, h + axis*span
    chain = tb["head"]
    while chain.parent and chain.use_connect:
        chain = chain.parent
    delta = tb["head"].head_local - fitted["head"][0]
    for bone in [chain] + list(chain.children_recursive):
        if bone.name == "root":
            continue
        if bone != chain and bone.name in pairs and not bone.use_connect:
            continue
        if bone != chain:
            ancestor = bone
            while ancestor != chain and ancestor.use_connect:
                ancestor = ancestor.parent
            if ancestor != chain:
                continue
        h,t = fitted[bone.name]
        fitted[bone.name] = h+delta,t+delta
    for bone in ordered(tu):
        n = bone.name
        if n in pairs or bone.use_connect:
            continue
        driver = re.sub(r"_twist_\d+_", "_", n)
        for prefix, limb in (("ik_knee_", "calf_"), ("ik_elbow_", "lowerarm_"),
                             ("gun_", "hand_"), ("ik_foot_", "foot_"), ("ik_hand_", "hand_")):
            if n.startswith(prefix):
                driver = limb + n.split("_")[-1].replace("left","l").replace("right","r")
        if driver != n and driver in fitted:
            parent = tb[driver]
            h,t = fitted[driver]
            ratio = (t-h).length / parent.length
            fitted[n] = tuple(h + (p-parent.head_local)*ratio for p in (bone.head_local,bone.tail_local))
    return pairs, trans, fitted, scale


def activate(ctx, obj):
    bpy.ops.object.select_all(action='DESELECT')
    obj.hide_set(False)
    obj.select_set(True)
    ctx.view_layer.objects.active = obj

def copy_rig(ctx, col, original, name, points, frames=None):
    rig = bpy.data.objects.new(name, original.data.copy())
    col.objects.link(rig)
    rig.matrix_world = original.matrix_world.copy()
    rig.show_in_front = True
    activate(ctx, rig)
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        edits = rig.data.edit_bones
        connected = {b.name for b in edits if b.use_connect}
        for b in edits:
            b.use_connect = False
        for b in edits:
            b.head, b.tail = points[b.name]
            if frames:
                b.align_roll(frames[b.name])
            else:
                b.align_roll(original.data.bones[b.name].matrix_local.to_3x3().col[2])
        for n in connected:
            b = edits[n]
            if (b.head - b.parent.tail).length < 1e-5:
                b.use_connect = True
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    return rig

def roll_correction(actual, expected):
    axis = actual.col[1].normalized()
    current = actual.col[2].normalized()
    wanted = expected.col[2].normalized()
    return atan2(axis.dot(current.cross(wanted)), current.dot(wanted))

def verify_sdk_frames(rig, sdk):
    for attempt in range(4):
        corrections = {}
        for bone in sdk.data.bones:
            actual = rig.data.bones[bone.name].matrix_local.to_3x3()
            expected = bone.matrix_local.to_3x3()
            error = max(abs(actual[i][j] - expected[i][j])
                        for i in range(3) for j in range(3))
            if error > 5e-5:
                corrections[bone.name] = (roll_correction(actual, expected), error)
        if not corrections:
            for bone in sdk.data.bones:
                rig.data.bones[bone.name]["tu_sdk_axes"] = [
                    v for row in bone.matrix_local.to_3x3() for v in row]
            return
        if attempt == 3:
            name, (_, error) = max(corrections.items(), key=lambda item: item[1][1])
            raise ValueError(f"Could not preserve SDK rest axes on {name} (matrix error {error:.6g})")
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            for name, (angle, _) in corrections.items():
                rig.data.edit_bones[name].roll += angle
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')

TWIST_PROFILES = {
    "upperarm": ("lowerarm", (0., .184, .446, .758, .927)),
    "lowerarm": ("hand", (.176, .287, .517, .778, 1.)),
    "calf": ("foot", (.007, .107, .405, .794, .966)),
}

def split_twist_weights(weights, mesh, rig):
    coords = np.empty(len(mesh.vertices)*3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)
    coords = coords.reshape(-1,3)
    backups = set()
    bones = rig.data.bones
    for limb, (child, profile) in TWIST_PROFILES.items():
        for side in ("l","r"):
            base = f"{limb}_{side}"
            near, far = [f"{limb}_twist_{i}_{side}" for i in ("01","02")]
            if not weights.get(base) or near not in bones or far not in bones:
                continue
            start = np.array(bones[base].head_local)
            endpoint = bones.get(f"{child}_{side}")
            end = endpoint.head_local if endpoint else bones[base].tail_local
            axis = np.array(end) - start
            if axis.dot(axis) < 1e-12:
                continue
            entries = weights.pop(base)
            backup = base + "_OLD"
            weights[backup] = entries
            backups.add(backup)
            ids = [index for index, weight in entries]
            projection = ((coords[ids]-start) @ axis) / axis.dot(axis)
            distal = np.interp(projection, (-.25,0,.25,.5,.75,1,1.25), (0,*profile,1))
            weights[near] = [(i,w*(1-f)) for (i,w),f in zip(entries,distal) if f < 1]
            weights[far] = [(i,w*f) for (i,w),f in zip(entries,distal) if f > 0]
    return backups

def fit_mesh(obj, col, source, sdk, rig, tables, pairs, auto_twists=False):
    dup = obj.copy()
    dup.data = obj.data.copy()
    col.objects.link(dup)
    dup.name = obj.name + " - TU"
    world = obj.matrix_world.copy()
    dup.parent = rig
    dup.parent_type = 'OBJECT'
    dup.matrix_parent_inverse = Matrix.Identity(4)
    dup.matrix_world = rig.matrix_world.copy()
    dup.animation_data_clear()
    for constraint in list(dup.constraints):
        dup.constraints.remove(constraint)
    for m in list(dup.modifiers):
        if m.type == 'ARMATURE' and m.object == source:
            m.object = rig
            m.use_vertex_groups = True
            m.use_bone_envelopes = False
    if not any(m.type == 'ARMATURE' and m.object == rig for m in dup.modifiers):
        dup.modifiers.new("Workshop Rig", 'ARMATURE').object = rig
    rev = {v:k for k,v in pairs.items()}
    owners = {}
    for b in ordered(source):
        owners[b.name] = rev.get(b.name) or (owners[b.parent.name] if b.parent else ("root" if "root" in sdk.data.bones else None))
    local = sdk.matrix_world.inverted() @ world
    mats = {n: np.array(t @ local, dtype=float)[:3] for n,t in tables.items()}
    group_names = [g.name for g in obj.vertex_groups]
    matrices = np.empty((len(dup.data.vertices),3,4), dtype=float)
    weights = defaultdict(list)
    for v in obj.data.vertices:
        influences = [(group_names[g.group], g.weight) for g in v.groups
                      if g.weight > 0 and group_names[g.group] in tables]
        if not influences and obj.parent_type == 'BONE' and obj.parent_bone in tables:
            influences = [(obj.parent_bone, 1.)]
        if not influences:
            raise ValueError(f"{obj.name} has no usable skin weight on vertex {v.index}")
        accum = defaultdict(float)
        total = sum(w for _,w in influences)
        matrices[v.index] = sum(mats[n] * (w / total) for n,w in influences)
        for n,w in influences:
            if owners[n]:
                accum[owners[n]] += w
        if not accum:
            raise ValueError(f"Pair a bone or ancestor influencing {obj.name}, vertex {v.index}")
        total = sum(accum.values())
        for n,w in accum.items():
            weights[n].append((v.index, w/total))
    mesh = dup.data
    def transform(data):
        coords = np.empty(len(data)*3, dtype=np.float32)
        data.foreach_get("co", coords)
        xyz = np.einsum('vij,vj->vi',matrices[:,:,:3],coords.reshape(-1,3)) + matrices[:,:,3]
        data.foreach_set("co", np.ascontiguousarray(xyz, dtype=np.float32).ravel())
    transform(mesh.vertices)
    if mesh.shape_keys:
        for key in mesh.shape_keys.key_blocks:
            transform(key.data)
    backups = split_twist_weights(weights, mesh, rig) if auto_twists else {}
    for g in list(dup.vertex_groups):
        if g.name in tables or g.name in weights:
            dup.vertex_groups.remove(g)
    for n, entries in weights.items():
        group = dup.vertex_groups.new(name=n)
        group.lock_weight = n in backups
        unit = [i for i,w in entries if w == 1.]
        if unit:
            group.add(unit, 1., 'REPLACE')
        for i,w in entries:
            if w != 1.:
                group.add([i], w, 'REPLACE')
    mesh.update()
    return dup

class TU_Fit(bpy.types.Operator):
    bl_idname = "tu.fit"
    bl_label = "Fit Character to Workshop Rig"
    bl_description = 'Fit a rigged character to the Tower Unite Workshop v3 rig, and export DAE.'
    bl_options = {'REGISTER','UNDO'}

    def execute(self, ctx):
        s = ctx.scene.tu_fit
        col = None
        template = None
        prev = ctx.active_object
        try:
            if ctx.mode != 'OBJECT' and ctx.active_object:
                bpy.ops.object.mode_set(mode='OBJECT')
            if not s.source:
                selected = find_character(ctx,s)
                if selected is None:
                    raise ValueError("Select your character or choose it in the Character field")
                s.source = selected
            if not len(s.rows):
                refresh(s,ctx)
            repair_saved_neck(s)
            if not s.target:
                if not BUNDLED_RIG.is_file():
                    raise ValueError("Bundled rig missing. Reinstall the add-on or use Load Workshop Rig")
                bpy.ops.tu.load_sdk(filepath=str(BUNDLED_RIG))
            src, sdk = s.source, s.target
            if ctx.mode != 'OBJECT' or not src or not sdk or src == sdk:
                raise ValueError("Choose two different armatures in Object Mode")
            if sdk.get("tu_imported_template") and not sdk.children and not linked_meshes(ctx.scene, sdk):
                template = sdk
            meshes = linked_meshes(ctx.scene, src)
            if not meshes:
                raise ValueError("The source has no bound meshes")
            pairs, tables, points, scale = geometry(s)
            col = bpy.data.collections.new("Tower Unite Fit")
            ctx.scene.collection.children.link(col)
            rig = copy_rig(ctx,col,sdk,"Workshop Rig - Fitted",points)
            verify_sdk_frames(rig, sdk)
            if (rig.data.bones["head"].head_local-sdk.data.bones["head"].head_local).length > 1e-4:
                raise ValueError("Head alignment check failed")
            for obj in meshes:
                fit_mesh(obj,col,src,sdk,rig,tables,pairs,s.auto_twists)
            for obj in [src] + meshes:
                obj.hide_set(True)
            activate(ctx,rig)
            s.result = rig
            ctx.scene.unit_settings.system = "METRIC"
            ctx.scene.unit_settings.scale_length = 0.01
            frame_rig(ctx)
            self.report({'INFO'}, f"Fitted {len(pairs)} pairs and {len(meshes)} meshes at {scale:.4g}×")
            return {'FINISHED'}
        except Exception as exc:
            if col:
                for obj in list(col.objects):
                    data = obj.data
                    bpy.data.objects.remove(obj, do_unlink=True)
                    if data and data.users == 0:
                        bpy.data.batch_remove([data])
                bpy.data.collections.remove(col)
            if prev and prev.name in ctx.view_layer.objects:
                ctx.view_layer.objects.active = prev
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        finally:
            if template is not None:
                data = template.data
                s.target = None
                bpy.data.objects.remove(template, do_unlink=True)
                if data.users == 0:
                    bpy.data.armatures.remove(data)



def el(parent, tag, value=None, **attrs):
    node = ET.SubElement(parent, tag, {k:str(v) for k,v in attrs.items()})
    if value is not None:
        node.text = str(value)
    return node

def nums(values):
    return " ".join(format(float(v), ".9g") for v in values)

def matrix_values(m):
    return [x for row in m for x in row]

def source_array(parent, name, values, fields, kind="float", stride=None):
    src = el(parent,"source",id=name)
    stride = stride or len(fields)
    array = name+"-array"
    el(src, "Name_array" if kind=="Name" else "float_array",
       " ".join(values) if kind=="Name" else nums(values), id=array,count=len(values))
    acc = el(el(src,"technique_common"),"accessor",source="#"+array,count=len(values)//stride,stride=stride)
    for field in fields:
        el(acc,"param",name=field,type=kind)
    return "#"+name

def inp(parent, semantic, ref, **attrs):
    return el(parent,"input",semantic=semantic,source=ref,**attrs)

def diffuse_image(mat):
    if not mat or not mat.node_tree:
        return None
    output = next((n for n in mat.node_tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output),None)
    if output and output.inputs["Surface"].is_linked:
        shader = output.inputs["Surface"].links[0].from_node
        color = shader.inputs.get("Base Color")
        if color and color.is_linked:
            node = color.links[0].from_node
            if node.type == 'TEX_IMAGE':
                return node.image
    return None

def add_material(libs, mat, idx, dest):
    images,effects,materials = libs
    key = f"material{idx}"
    name = mat.name if mat else "Default"
    el(el(materials,"material",id=key,name=name),"instance_effect",url="#"+key+"-fx")
    profile = el(el(effects,"effect",id=key+"-fx"),"profile_COMMON")
    image = diffuse_image(mat)
    sampler = None
    if image:
        disk = Path(bpy.path.abspath(image.filepath, library=image.library))
        if image.packed_file:
            data = bytes(image.packed_file.data)
            ext = {b'\x89PNG':'.png', b'\xff\xd8\xff':'.jpg', b'DDS ':'.dds' }
            suffix = next((v for k,v in ext.items() if data.startswith(k)), disk.suffix or ".png")
            stem = bpy.path.clean_name(name) + "_Diffuse"
            disk = dest.parent / (stem + suffix)
            i = 1
            while disk.exists() and disk.read_bytes() != data:
                disk = dest.parent / (stem + "_" + str(i) + suffix)
                i += 1
            if not disk.exists():
                with disk.open('xb') as stream:
                    stream.write(data)
        if disk.is_file():
            try:
                uri = quote(Path(os.path.relpath(disk,dest.parent)).as_posix(),safe="/.")
            except ValueError:
                uri = disk.resolve().as_uri()
            iid = key+"-image"
            el(el(images,"image",id=iid,name=image.name),"init_from",uri)
            surface = el(el(profile,"newparam",sid="surface"),"surface",type="2D")
            el(surface,"init_from",iid)
            sampler = el(el(profile,"newparam",sid="sampler"),"sampler2D")
            el(sampler,"source","surface")
    diff = el(el(el(profile,"technique",sid="common"),"lambert"),"diffuse")
    if sampler is not None:
        el(diff,"texture",texture="sampler",texcoord="UVMap")
    else:
        el(diff,"color",nums(mat.diffuse_color if mat else (0.8,0.8,0.8,1)))
    return key

def export_rest(bone):
    rest = bone.matrix_local.copy()
    axes = bone.get("tu_sdk_axes")
    if axes is not None:
        for i in range(3):
            for j in range(3):
                rest[i][j] = axes[3*i+j]
    return rest

def write_mesh(mesh,obj,rig,geo,ctrl,scene,idx,materials,bones,roots):
    key = f"mesh{idx}"
    m = el(el(geo,"geometry",id=key,name=obj.name),"mesh")
    world = rig.matrix_world.inverted() @ obj.matrix_world
    pos = source_array(m,key+"-pos",[a for v in mesh.vertices for a in world @ v.co],("X","Y","Z"))
    normal_mat = world.to_3x3().inverted().transposed()
    normal = source_array(m,key+"-norm",[a for n in mesh.corner_normals for a in (normal_mat @ n.vector).normalized()],("X","Y","Z"))
    layer = mesh.uv_layers.active
    uv = source_array(m,key+"-uv",[a for x in layer.uv for a in x.vector],("S","T")) if layer else None
    inp(el(m,"vertices",id=key+"-vertices"),"POSITION",pos)
    polys = defaultdict(list)
    for p in mesh.polygons:
        polys[p.material_index].append(p)
    used = {}
    for slot, faces in polys.items():
        material = mesh.materials[slot] if slot<len(mesh.materials) else None
        symbol = materials(material)
        used[slot] = symbol
        group = el(m,"polylist",material=symbol,count=len(faces))
        inp(group,"VERTEX","#"+key+"-vertices",offset=0)
        inp(group,"NORMAL",normal,offset=1)
        if uv:
            inp(group,"TEXCOORD",uv,offset=2,set=0)
        el(group,"vcount"," ".join(str(len(p.vertices)) for p in faces))
        data = []
        for p in faces:
            for li in p.loop_indices:
                data.extend((str(mesh.loops[li].vertex_index),str(li)))
                if uv:
                    data.append(str(li))
        el(group,"p"," ".join(data))
    skin = el(el(ctrl,"controller",id=key+"-skin"),"skin",source="#"+key)
    el(skin,"bind_shape_matrix",nums(matrix_values(Matrix.Identity(4))))
    joint = source_array(skin,key+"-joints",list(bones),("JOINT",),"Name")
    bind = source_array(skin,key+"-bind",[v for b in rig.data.bones for v in matrix_values(export_rest(b).inverted())],("TRANSFORM",),"float4x4",16)
    names = [g.name for g in obj.vertex_groups]
    values,counts,indexes = [],[],[]
    for v in mesh.vertices:
        weights = [(bones[names[g.group]],g.weight) for g in v.groups
                   if g.group < len(names) and names[g.group] in bones and g.weight>0]
        if not weights:
            raise ValueError(f"{obj.name} vertex {v.index} has no SDK bone weights")
        total = sum(w for _,w in weights)
        counts.append(str(len(weights)))
        for j,w in weights:
            indexes.extend((str(j),str(len(values))))
            values.append(w/total)
    weight = source_array(skin,key+"-weights",values,("WEIGHT",))
    joints = el(skin,"joints")
    inp(joints,"JOINT",joint)
    inp(joints,"INV_BIND_MATRIX",bind)
    vw = el(skin,"vertex_weights",count=len(counts))
    inp(vw,"JOINT",joint,offset=0)
    inp(vw,"WEIGHT",weight,offset=1)
    el(vw,"vcount"," ".join(counts))
    el(vw,"v"," ".join(indexes))
    node = el(scene,"node",id=key+"-node",name=obj.name,type="NODE")
    inst = el(node,"instance_controller",url="#"+key+"-skin")
    for root in roots:
        el(inst,"skeleton","#Armature_"+root.name)
    common = el(el(inst,"bind_material"),"technique_common")
    for symbol in dict.fromkeys(used.values()):
        im = el(common,"instance_material",symbol=symbol,target="#"+symbol)
        if uv:
            el(im,"bind_vertex_input",semantic="UVMap",input_semantic="TEXCOORD",input_set=0)

def export_dae(ctx,rig,dest):
    meshes = linked_meshes(ctx.scene,rig)
    if not meshes:
        raise ValueError("The export rig has no bound meshes")
    root = ET.Element("COLLADA",xmlns="http://www.collada.org/2005/11/COLLADASchema",version="1.4.1")
    asset = el(root,"asset")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    el(asset,"created",stamp)
    el(asset,"modified",stamp)
    el(asset,"unit",name="centimeter",meter="0.01")
    el(asset,"up_axis","Z_UP")
    libs = [el(root,"library_"+name) for name in ("images","effects","materials")]
    cache = {}
    def material(mat):
        if mat not in cache:
            cache[mat] = add_material(libs,mat,len(cache),dest)
        return cache[mat]
    geo,ctrl,scenes = [el(root,"library_"+n) for n in ("geometries","controllers","visual_scenes")]
    scene = el(scenes,"visual_scene",id="Scene",name="Scene")
    arm_node = el(scene,"node",id="Armature",name="Armature",type="NODE")
    el(arm_node,"matrix",nums(matrix_values(rig.matrix_world)),sid="transform")
    nodes = {}
    roots = [b for b in rig.data.bones if not b.parent]
    if len(roots)!=1:
        raise ValueError("The export armature must have one SDK root")
    for b in ordered(rig):
        node = el(nodes[b.parent.name] if b.parent else arm_node,"node",id="Armature_"+b.name,
                  sid=b.name,name=b.name,type="JOINT")
        nodes[b.name] = node
        mat = export_rest(b.parent).inverted() @ export_rest(b) if b.parent else export_rest(b)
        el(node,"matrix",nums(matrix_values(mat)),sid="transform")
    bone_ids = {b.name:i for i,b in enumerate(rig.data.bones)}
    previous = rig.data.pose_position
    try:
        rig.data.pose_position = 'REST'
        ctx.view_layer.update()
        deps = ctx.evaluated_depsgraph_get()
        for index,obj in enumerate(meshes):
            ev = obj.evaluated_get(deps)
            mesh = ev.to_mesh(preserve_all_data_layers=True,depsgraph=deps)
            try:
                write_mesh(mesh,obj,rig,geo,ctrl,arm_node,index,material,bone_ids,roots)
            finally:
                ev.to_mesh_clear()
    finally:
        rig.data.pose_position = previous
        ctx.view_layer.update()
    el(el(root,"scene"),"instance_visual_scene",url="#Scene")
    for lib in libs:
        if len(lib)==0:
            root.remove(lib)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent,suffix=".dae",delete=False) as stream:
            tmp = Path(stream.name)
            ET.ElementTree(root).write(stream,encoding="utf-8",xml_declaration=True)
        os.replace(tmp,dest)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)

class TU_Export(bpy.types.Operator,ExportHelper):
    bl_idname = "tu.export_dae"
    bl_label = "Export Tower Unite DAE"
    filename_ext = ".dae"
    filter_glob: StringProperty(default="*.dae",options={'HIDDEN'})

    def execute(self,ctx):
        try:
            rig = ctx.scene.tu_fit.result
            if not rig:
                raise ValueError("Select the fitted export rig first")
            export_dae(ctx,rig,Path(self.filepath))
        except Exception as exc:
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}
        self.report({'INFO'},"Exported Tower Unite DAE")
        return {'FINISHED'}

class TU_Panel(bpy.types.Panel):
    bl_label = "Tower Unite Rig Fitter"
    bl_idname = "TU_PT_fit"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Tower Unite"

    def draw(self,ctx):
        layout = self.layout
        s = ctx.scene.tu_fit
        if s.fitting:
            layout.prop(s,"source",text="Character")
            if s.source:
                layout.operator("tu.remap")
            if s.rows:
                layout.template_list("TU_UL_pairs","",s,"rows",s,"index",rows=10)
            layout.operator("tu.fit",text="Fit Character",icon='ARMATURE_DATA')
            layout.prop(s,"auto_twists")
        else:
            layout.operator("tu.start",icon='ARMATURE_DATA')
        layout.separator()
        if s.result:
            layout.prop(s,"result",text="Fitted Rig")
        layout.operator("tu.export_dae")

CLASSES = (TU_Row,TU_Settings,TU_Start,TU_Remap,TU_UL_pairs,TU_Load,TU_Fit,TU_Export,TU_Panel)

def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.tu_fit = PointerProperty(type=TU_Settings)

def unregister():
    del bpy.types.Scene.tu_fit
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)