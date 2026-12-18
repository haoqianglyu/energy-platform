# 工人：工装 + 安全帽的人形低模，一份网格，几种姿势做成形变目标（morph），网页上按权重混合出动作
# 用法: Blender -b -P people.py -- --lod hi|lo [--render] [--noexport]
# 材质: coat（工装上衣，网页按人染色）、helmet（同样按人染色）、body（其余，顶点色分零件）
# 坐标: Blender Z 向上, 面朝 +X, 原点在两脚之间的地面, 戴帽身高约 1.8 m。
# 做法: 先建站姿（手臂自然下垂），每个顶点记住跟哪根骨头、占多少；每种姿势在脚本里转骨头算出新位置，写成形变目标。
import bpy, bmesh, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kit import HI, TI, Vector, Matrix, start, finish, export, preview

BUDGET = 2200 if HI else 800   # 每人三角形上限（tests/pano-people.vitest.js 查同样的数）
start({
    'coat': ('coat', 'ffffff'), 'coat2': ('coat', 'd2d2d2'), 'band': ('body', 'd5dacb'), 'trouser': ('body', '2c3642'), 'boot': ('body', '17181a'), 'glove': ('body', 'b9b4a6'),
    'skin': ('body', 'c08a66'), 'hair': ('body', '1b1816'), 'tool': ('body', '2a2d31'), 'tool2': ('body', 'c9701c'), 'screen': ('body', '8fb9c9'), 'helmet': ('helmet', 'ffffff'),
})
# 骨头: 名字 → (父, 关节位置)
BONES = {
    'hip': (None, (0, 0, .95)), 'chest': ('hip', (0, 0, 1.08)), 'head': ('chest', (0, 0, 1.5)),
    **{f'{n}{s}': (f'{p}{s}' if p in ('arm', 'fore', 'thigh', 'shin') else p, (x, y * k, z)) for s, k in (('L', 1), ('R', -1)) for n, p, x, y, z in
       (('arm', 'chest', 0, .205, 1.41), ('fore', 'arm', 0, .235, 1.13), ('hand', 'fore', .01, .245, .88), ('thigh', 'hip', 0, .095, .92), ('shin', 'thigh', .005, .1, .5), ('foot', 'shin', 0, .105, .1))},
}
SEG = 12 if HI else 6
verts, faces = [], []   # (位置, [(骨头, 权重)]) / ([顶点号], 标签)

def tube(rings, seg=SEG, mirror=1, caps=(True, True)):
    """竖着的一串椭圆圈：[(z, cx, cy, rx, ry, {骨头: 权重}, 这圈到下一圈的标签)]"""
    base = len(verts)
    for z, cx, cy, rx, ry, w, _ in rings:
        for k in range(seg):
            a = 2 * math.pi * (k + .5) / seg; verts.append((Vector((cx + rx * math.cos(a), mirror * cy + ry * math.sin(a), z)), list(w.items())))
    for j in range(len(rings) - 1):
        for k in range(seg): k2 = (k + 1) % seg; faces.append(([base + j * seg + k, base + j * seg + k2, base + (j + 1) * seg + k2, base + (j + 1) * seg + k], rings[j][6]))
    if caps[0]: faces.append(([base + k for k in range(seg)][::-1], rings[0][6]))
    if caps[1]: faces.append(([base + (len(rings) - 1) * seg + k for k in range(seg)], rings[-2][6]))

def mix(a, b, t=.5): return {a: 1 - t, b: t}
def lod(rings): return rings if HI else [r for r in rings if len(r) < 8]   # 第 8 项 = 只有高模才要的圈
H = {'hip': 1}; C = {'chest': 1}; HD = {'head': 1}
tube([r[:7] for r in lod([   # 上身：下摆 → 腰 → 胸 → 肩 → 领口
    (.85, 0, 0, .134, .18, H, 'coat2'), (.97, 0, 0, .13, .174, H, 'coat2'), (1.0, 0, 0, .122, .166, H, 'coat'), (1.09, 0, 0, .118, .162, mix('hip', 'chest'), 'coat', 1), (1.17, .004, 0, .122, .170, C, 'band'), (1.215, .006, 0, .125, .174, C, 'coat'),
    (1.33, .008, 0, .125, .188, C, 'coat2'), (1.41, 0, 0, .108, .186, C, 'coat2'), (1.455, -.004, 0, .085, .145, C, 'coat2', 1), (1.49, -.006, 0, .064, .075, C, 'coat2')])])
tube([(1.45, -.004, 0, .058, .062, C, 'skin'), (1.54, .004, 0, .055, .058, HD, 'skin')], max(6, SEG - 4), caps=(False, False))
HEAD = len(verts)
tube([r[:7] for r in lod([   # 头：下巴 → 脸 → 帽檐下
    (1.535, .022, 0, .05, .046, HD, 'skin'), (1.555, .02, 0, .076, .063, HD, 'skin', 1), (1.6, .014, 0, .094, .076, HD, 'skin'), (1.66, .008, 0, .103, .083, HD, 'skin'), (1.72, .004, 0, .105, .085, HD, 'skin')])])
if HI:
    tube([(1.62, -.052, 0, .054, .074, HD, 'hair'), (1.7, -.044, 0, .07, .084, HD, 'hair')], SEG, caps=(True, False))   # 后脑头发，不盖到脸侧
    tube([(1.6, .106, 0, .016, .011, HD, 'skin'), (1.648, .105, 0, .007, .007, HD, 'skin')], 6)                        # 鼻子
tube([r[:7] for r in lod([   # 安全帽：帽檐（前长后短）→ 帽壳
    (1.694, .024, 0, .15, .112, HD, 'helmet'), (1.705, .02, 0, .145, .109, HD, 'helmet'), (1.71, .0, 0, .118, .104, HD, 'helmet'), (1.755, -.003, 0, .11, .097, HD, 'helmet'), (1.793, -.004, 0, .085, .076, HD, 'helmet', 1), (1.812, -.004, 0, .048, .043, HD, 'helmet')])])
for i in range(HEAD, len(verts)): verts[i][0].z -= .032   # 脖子短一点
for s, k in (('L', 1), ('R', -1)):
    A, F, N, T, S, B = ({f'{b}{s}': 1} for b in ('arm', 'fore', 'hand', 'thigh', 'shin', 'foot'))
    tube([r[:7] for r in lod([   # 胳膊：肩 → 肘 → 腕
        (1.44, 0, .18, .046, .046, mix('chest', f'arm{s}'), 'coat2'), (1.405, 0, .208, .06, .052, A, 'coat'), (1.28, 0, .228, .056, .052, A, 'coat', 1), (1.24, 0, .23, .054, .05, A, 'band', 1), (1.17, 0, .234, .05, .047, A, 'coat'),
        (1.13, 0, .235, .048, .046, mix(f'arm{s}', f'fore{s}'), 'coat'), (1.09, .002, .237, .047, .044, F, 'coat'), (.9, .008, .244, .037, .036, F, 'coat')])][::-1], max(6, SEG - 4), k)
    tube([(.78, .022, .244, .026, .013, N, 'glove'), (.82, .022, .245, .04, .02, N, 'glove'), (.87, .014, .245, .038, .024, N, 'glove'), (.91, .009, .244, .03, .028, F, 'glove')], 6, k)
    tube([r[:7] for r in lod([   # 腿：裤脚 → 膝 → 胯
        (.075, -.004, .105, .066, .058, S, 'trouser'), (.28, -.004, .104, .067, .06, S, 'trouser', 1), (.45, .004, .102, .069, .064, S, 'trouser'), (.5, .006, .1, .073, .067, mix(f'shin{s}', f'thigh{s}'), 'trouser'), (.55, .004, .099, .077, .07, T, 'trouser'),
        (.76, 0, .094, .092, .081, T, 'trouser'), (.93, 0, .08, .084, .068, mix(f'thigh{s}', 'hip'), 'trouser')])], max(6, SEG - 2), k)
    tube([(0, .04, .108, .13, .052, B, 'boot'), (.045, .04, .108, .13, .053, B, 'boot'), (.085, .026, .107, .11, .05, B, 'boot'), (.13, -.004, .105, .066, .058, B, 'boot')], max(6, SEG - 2), k)

# ---------------- 道具：电动扳手（右手）、平板。不用的姿势里藏进胸腔 ----------------
PROPS = {}   # 顶点号 → (道具名, 手里的位置)
def prop(name, tag, x0, x1, y0, y1, z0, z1):
    base = len(verts); HID = Vector((0, 0, 1.25))
    for x in (x0, x1):
        for y in (y0, y1):
            for z in (z0, z1): PROPS[len(verts)] = (name, Vector((x, y, z))); verts.append((HID + Vector(((x - x0 - .03) * .2, (y - (y0 + y1) / 2) * .4, (z - (z0 + z1) / 2) * .4)), [('chest', 1)]))
    for f in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)): faces.append(([base + i for i in f], tag))
prop('tool', 'tool', -.02, .05, -.27, -.22, .74, .84); prop('tool', 'tool2', -.03, .06, -.28, -.21, .64, .74); prop('tool', 'tool', .0, .03, -.26, -.23, .5, .64)   # 握把、机身、套筒
prop('pad', 'tool', 0, .02, -.13, .13, 0, .19); prop('pad', 'screen', -.004, 0, -.115, .115, .015, .175)
USES = {'workA': 'tool', 'workB': 'tool', 'reach': 'tool', 'tablet': 'pad'}

# ---------------- 姿势：骨头转角（度）。pitch 往前为正（胳膊前摆、弯腰、抬腿），out 往外张，yaw 往左转 ----------------
def P(drop=0, lean=0, fwd=0, **b): return dict(drop=drop, lean=lean, fwd=fwd, b=b)
POSES = {
    'stand': P(armL=(6, 5), armR=(2, 5), foreL=(14, 0), foreR=(12, 0), head=(4, 0), thighL=(3, 2), thighR=(-3, 2), shinR=(-2, 0)),
    # 台面上干活：两手在身前来回
    'workA': P(chest=(16, 0), head=(20, 0), armL=(38, 8), foreL=(52, 0), armR=(52, 6), foreR=(38, 0), thighL=(5, 3), thighR=(-6, 3), shinR=(-4, 0)),
    'workB': P(chest=(21, 0, -7), head=(22, 0, 5), armL=(50, 4), foreL=(36, 0), armR=(40, 10), foreR=(64, 0), thighL=(5, 3), thighR=(-6, 3), shinR=(-4, 0)),
    # 举手拧吊着的扳手 / 够高处
    'reach': P(chest=(-3, 0), head=(-16, 0), armL=(96, 6), foreL=(44, 0), armR=(128, 8), foreR=(28, 0), thighL=(8, 3), thighR=(-8, 3), shinR=(-6, 0)),
    # 蹲下看底盘
    'squat': P(drop=.5, fwd=-.12, chest=(22, 0), head=(-6, 0), armL=(48, 4), foreL=(30, 0), armR=(62, 4), foreR=(26, 0), thighL=(102, 9), shinL=(-118, 0), footL=(16, 0), thighR=(68, 12), shinR=(-122, 0), footR=(54, 0)),
    # 低头看平板
    'tablet': P(head=(24, 0), armL=(28, 2, -12), foreL=(72, 0, -18), armR=(30, 2, 12), foreR=(76, 0, 24), thighL=(2, 2), thighR=(-2, 4)),
    # 走路：左脚前 → 左腿支撑 → 右脚前 → 右腿支撑
    'walk0': P(drop=.028, chest=(4, 0, -5), armL=(-20, 4), foreL=(12, 0), armR=(24, 4), foreR=(26, 0), thighL=(25, 0), shinL=(-4, 0), footL=(10, 0), thighR=(-20, 0), shinR=(-14, 0), footR=(-16, 0)),
    'walk1': P(drop=.004, chest=(4, 0), armL=(2, 4), foreL=(16, 0), armR=(4, 4), foreR=(16, 0), thighL=(2, 0), shinL=(-4, 0), thighR=(22, 0), shinR=(-50, 0), footR=(-4, 0)),
    'walk2': P(drop=.028, chest=(4, 0, 5), armR=(-20, 4), foreR=(12, 0), armL=(24, 4), foreL=(26, 0), thighR=(25, 0), shinR=(-4, 0), footR=(10, 0), thighL=(-20, 0), shinL=(-14, 0), footL=(-16, 0)),
    'walk3': P(drop=.004, chest=(4, 0), armR=(2, 4), foreR=(16, 0), armL=(4, 4), foreL=(16, 0), thighR=(2, 0), shinR=(-4, 0), thighL=(22, 0), shinL=(-50, 0), footL=(-4, 0)),
    # 坐着开叉车：一手方向盘、一手操纵杆
    'sit': P(drop=0, chest=(-4, 0), head=(4, 0), armL=(44, 4), foreL=(44, 0), armR=(26, 10), foreR=(62, 0), thighL=(84, 7), shinL=(-74, 0), thighR=(84, 7), shinR=(-66, 0)),
}

def solve(pose):
    """前向运动学：骨头 → 世界矩阵（作用在站姿坐标上）"""
    out = {}
    for n, (par, j) in BONES.items():
        a = pose['b'].get(n, (0, 0)); pitch, abd, yaw = (*a, 0)[:3]; k = -1 if n.endswith('R') else 1
        sgn = 1 if n in ('hip', 'chest', 'head') else -1   # 躯干往前弯 = 上端向 +X；四肢往前抬 = 下端向 +X
        R = Matrix.Rotation(math.radians(yaw), 4, 'Z') @ Matrix.Rotation(math.radians(sgn * pitch), 4, 'Y') @ Matrix.Rotation(math.radians(k * abd), 4, 'X')
        J = Matrix.Translation(j); L = J @ R @ J.inverted()
        out[n] = (out[par] @ L) if par else Matrix.Translation((pose['fwd'], 0, -pose['drop'])) @ L
    return out

def shaped(pose, name=''):
    M = solve(pose); out = [sum(((M[b] @ p) * w for b, w in ws), Vector()) for p, ws in verts]
    pad = (M['handL'] @ Vector((.03, .245, .8)) + M['handR'] @ Vector((.03, -.245, .8))) / 2
    for i, (n, p) in PROPS.items():   # 在用的道具跟着手走：扳手跟右手，平板端在两手中间、朝脸倾斜
        if USES.get(name) == n: out[i] = M['handR'] @ p if n == 'tool' else pad + Matrix.Rotation(math.radians(58), 3, 'Y') @ (p - Vector((.01, 0, .07)))
    return out

stand = shaped(POSES['stand'])
bm = bmesh.new(); src = bm.verts.layers.int.new('src')   # 先建层再建点：加层会让已有的点失效
V = [bm.verts.new(p) for p in stand]; bm.verts.index_update()
for i, v in enumerate(bm.verts): v[src] = i
for f, t in faces: g = bm.faces.new([V[i] for i in f]); g.material_index = TI[t]; g.smooth = True
bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
o = finish('worker', bm, BUDGET, sharp=50)
ids = [d.value for d in o.data.attributes['src'].data]; o.data.attributes.remove(o.data.attributes['src'])
o.shape_key_add(name='stand')
for name, pose in POSES.items():
    if name == 'stand': continue
    k = o.shape_key_add(name=name); k.value = 0; pts = shaped(pose, name)
    for i, d in enumerate(k.data): d.co = pts[ids[i]]
    lo = min(p.z for p in pts); print(f'  {name:7s} 最低点 {lo:.3f}  最高点 {max(p.z for p in pts):.3f}')
export([o], 'people')

if '--render' in sys.argv:
    o.hide_render = True
    for i, name in enumerate(POSES):
        c = o.copy(); c.data = o.data.copy(); c.hide_render = False; bpy.context.scene.collection.objects.link(c); c.location = (-(i // 6) * 1.7, (i % 6) * 1.15 - 2.9, 0)
        if name != 'stand': c.data.shape_keys.key_blocks[name].value = 1
    preview('people', {'front': (11, 4, 4), 'side': (4, 12, 2.6), 'close': (4.2, -2.2, 2.2)}, (-.6, 0, .85), lens=48)
