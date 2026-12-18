# 红色中型四驱轮式拖拉机（带四柱驾驶室）——Blender 程序化建模 + 导出 GLB + 预览渲染
# 用法: Blender -b -P tractor.py -- --lod hi|lo [--render front,rear,side,top] [--noexport]
# 坐标: Blender Z 向上, 车头 +X, +Y 为车的左侧; 原点在两后轮之间的地面。glTF 导出为 +Y up。
import bpy, bmesh, math, sys, os
from mathutils import Vector, Matrix, Euler

argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
def arg(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default
LOD = arg('--lod', 'hi')
HI = LOD == 'hi'
RENDER = arg('--render', '')
OUT = os.path.dirname(os.path.abspath(__file__))
pi = math.pi
def S(h, l):  # 按细节级别选参数
    return h if HI else l

MAT_NAMES = ['red_paint', 'black_rubber', 'dark_metal', 'steel', 'glass', 'lamp', 'tail_light', 'amber']
MI = {n: i for i, n in enumerate(MAT_NAMES)}
SX = 0.95  # 最后整体平移: 后轴从 x=-0.95 移到 x=0

bpy.ops.wm.read_factory_settings(use_empty=True)

# ---------------- 材质 ----------------
def srgb2lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
def hexcol(h):
    return tuple(srgb2lin(int(h[i:i + 2], 16) / 255) for i in (0, 2, 4))

def mk_mat(name, col, metal=0.0, rough=0.5, coat=0.0, emit=None, emit_s=0.0, alpha=1.0, spec=0.5):
    m = bpy.data.materials.new(name)
    try:
        m.use_nodes = True
    except Exception:
        pass
    p = m.node_tree.nodes.get('Principled BSDF')
    p.inputs['Base Color'].default_value = (*col, 1)
    p.inputs['Metallic'].default_value = metal
    p.inputs['Roughness'].default_value = rough
    if coat:
        p.inputs['Coat Weight'].default_value = coat
        p.inputs['Coat Roughness'].default_value = 0.06
    if emit:
        p.inputs['Emission Color'].default_value = (*emit, 1)
        p.inputs['Emission Strength'].default_value = emit_s
    if alpha < 1:
        p.inputs['Alpha'].default_value = alpha
        try:
            m.surface_render_method = 'BLENDED'
        except Exception:
            m.blend_method = 'BLEND'
        m.use_backface_culling = False
    else:
        m.use_backface_culling = True
    m.diffuse_color = (*col, alpha)
    return m

MATS = [
    mk_mat('red_paint', hexcol('b3141b'), 0.0, 0.32, coat=1.0),
    mk_mat('black_rubber', hexcol('1a1b1d'), 0.0, 0.88),
    mk_mat('dark_metal', hexcol('2b2e33'), 0.55, 0.48),
    mk_mat('steel', hexcol('b9bec4'), 1.0, 0.28),
    mk_mat('glass', hexcol('22313a'), 0.0, 0.03, alpha=0.32),
    mk_mat('lamp', hexcol('e8ecef'), 0.0, 0.12, emit=hexcol('fff1d6'), emit_s=1.5),
    mk_mat('tail_light', hexcol('9a0b0b'), 0.0, 0.2, emit=hexcol('ff1a10'), emit_s=0.8),
    mk_mat('amber', hexcol('ff9a1a'), 0.0, 0.2, emit=hexcol('ff8000'), emit_s=0.8),
]

# ---------------- 几何收集 ----------------
TG = {}  # 目标网格名 -> bmesh
def tgt(name):
    if name not in TG:
        TG[name] = bmesh.new()
    return TG[name]

def put(src, mat, M=None, target='body', recalc=True):
    """把临时 bmesh 合并进目标；mat=None 时保留 src 自带的材质编号"""
    if M is not None:
        src.transform(M)
        if M.to_3x3().determinant() < 0:
            bmesh.ops.reverse_faces(src, faces=src.faces[:])
    if recalc:
        bmesh.ops.recalc_face_normals(src, faces=src.faces[:])
    dst = tgt(target)
    src.verts.index_update()
    vm = [dst.verts.new(v.co) for v in src.verts]
    for f in src.faces:
        try:
            nf = dst.faces.new([vm[v.index] for v in f.verts])
        except ValueError:
            continue
        nf.material_index = MI[mat] if mat else f.material_index
        nf.smooth = True
    src.free()

def M_at(loc=(0, 0, 0), rot=(0, 0, 0), scale=None):
    M = Matrix.Translation(Vector(loc)) @ Euler(rot, 'XYZ').to_matrix().to_4x4()
    if scale:
        M = M @ Matrix.Diagonal((*scale, 1))
    return M

def box_bm(sx, sy, sz, bev=0.0, seg=2):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)
    seg = S(seg, min(seg, 1))
    bev = min(bev, sx * 0.49, sy * 0.49, sz * 0.49)
    if bev > 0.002 and seg > 0:
        bmesh.ops.bevel(bm, geom=bm.verts[:] + bm.edges[:], offset=bev, offset_type='OFFSET',
                        profile_type='SUPERELLIPSE', segments=seg, profile=0.5, affect='EDGES', clamp_overlap=True)
    return bm

def rbox(mat, size, loc, bev=0.02, seg=2, rot=(0, 0, 0), target='body'):
    put(box_bm(*size, bev, seg), mat, M_at(loc, rot), target)

def box2(mat, x0, x1, y0, y1, z0, z1, bev=0.02, seg=2, target='body'):
    rbox(mat, (x1 - x0, y1 - y0, z1 - z0), ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2), bev, seg, target=target)

def cyl_bm(r1, r2, depth, segs):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r1, radius2=r2, depth=depth)
    return bm

def cyl(mat, r1, r2, depth, loc, rot=(0, 0, 0), segs=16, target='body'):
    put(cyl_bm(r1, r2, depth, segs), mat, M_at(loc, rot), target)

def ycyl(mat, r, y0, y1, x, z, segs=16, r2=None, target='body'):
    """沿 Y 轴的圆柱, 从 y0 到 y1"""
    bm = cyl_bm(r, r2 if r2 else r, abs(y1 - y0), segs)
    put(bm, mat, M_at((x, (y0 + y1) / 2, z), (pi / 2, 0, 0)), target)

def orient(p0, p1):
    p0, p1 = Vector(p0), Vector(p1)
    d = p1 - p0
    return (p0 + p1) / 2, d.length, d.to_track_quat('Z', 'Y').to_matrix().to_4x4()

def tube(mat, p0, p1, r, segs=10, r2=None, target='body'):
    c, L, R = orient(p0, p1)
    put(cyl_bm(r, r2 if r2 else r, L, segs), mat, Matrix.Translation(c) @ R, target)

def bar(mat, p0, p1, w, h, bev=0.01, seg=1, target='body'):
    """截面 w(横) x h 的方杆, 沿 p0->p1；h 方向尽量朝上"""
    p0, p1 = Vector(p0), Vector(p1)
    d = (p1 - p0)
    q = d.to_track_quat('X', 'Z')
    put(box_bm(d.length, w, h, bev, seg), mat, Matrix.Translation((p0 + p1) / 2) @ q.to_matrix().to_4x4(), target)

def revolve_bm(profile, segs, a0=0.0, a1=2 * pi, closed=False, cap=False):
    """profile: [(r, y)] 绕 Y 轴旋转; 点 = (r cos a, y, r sin a)"""
    full = abs((a1 - a0) - 2 * pi) < 1e-6
    n = segs if full else segs + 1
    bm = bmesh.new()
    rings = []
    for j in range(n):
        a = a0 + (a1 - a0) * j / segs
        ca, sa = math.cos(a), math.sin(a)
        rings.append([bm.verts.new((r * ca, y, r * sa)) for r, y in profile])
    P = len(profile)
    pe = P if closed else P - 1
    for j in range(segs):
        A, B = rings[j], rings[(j + 1) % n]
        for i in range(pe):
            i2 = (i + 1) % P
            bm.faces.new((A[i], A[i2], B[i2], B[i]))
    if cap and not full:
        bm.faces.new(rings[0])
        bm.faces.new(rings[-1][::-1])
    return bm

def loft_bm(rings, cap0=True, cap1=True):
    bm = bmesh.new()
    R = [[bm.verts.new(p) for p in ring] for ring in rings]
    P = len(rings[0])
    for j in range(len(R) - 1):
        for i in range(P):
            i2 = (i + 1) % P
            bm.faces.new((R[j][i], R[j][i2], R[j + 1][i2], R[j + 1][i]))
    f0 = bm.faces.new(R[0][::-1]) if cap0 else None
    f1 = bm.faces.new(R[-1]) if cap1 else None
    return bm, f0, f1

def extrude_bm(pts2d, depth):
    """XZ 平面多边形 (x,z) 沿 Y 挤出 depth (居中)"""
    bm = bmesh.new()
    a = [bm.verts.new((x, -depth / 2, z)) for x, z in pts2d]
    b = [bm.verts.new((x, depth / 2, z)) for x, z in pts2d]
    n = len(pts2d)
    bm.faces.new(a)
    bm.faces.new(b[::-1])
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((a[i], a[j], b[j], b[i]))
    return bm

def torus_bm(R, r, seg, rseg, arc=2 * pi):
    full = abs(arc - 2 * pi) < 1e-6
    bm = bmesh.new()
    n = seg if full else seg + 1
    rings = []
    for j in range(n):
        a = arc * j / seg
        c = Vector((R * math.cos(a), R * math.sin(a), 0))
        d = Vector((math.cos(a), math.sin(a), 0))
        rings.append([bm.verts.new(c + d * (r * math.cos(b)) + Vector((0, 0, r * math.sin(b))))
                      for b in [2 * pi * i / rseg for i in range(rseg)]])
    for j in range(seg):
        A, B = rings[j], rings[(j + 1) % n]
        for i in range(rseg):
            i2 = (i + 1) % rseg
            bm.faces.new((A[i], A[i2], B[i2], B[i]))
    if not full:
        bm.faces.new(rings[0][::-1]); bm.faces.new(rings[-1])
    return bm

def boolean_diff(bm_a, cutters):
    me_a = bpy.data.meshes.new('ba'); bm_a.to_mesh(me_a); bm_a.free()
    oa = bpy.data.objects.new('ba', me_a); bpy.context.scene.collection.objects.link(oa)
    bc = bmesh.new()
    for c in cutters:
        c.verts.index_update()
        vm = [bc.verts.new(v.co) for v in c.verts]
        for f in c.faces:
            bc.faces.new([vm[v.index] for v in f.verts])
        c.free()
    me_b = bpy.data.meshes.new('bb'); bc.to_mesh(me_b); bc.free()
    ob = bpy.data.objects.new('bb', me_b); bpy.context.scene.collection.objects.link(ob)
    mod = oa.modifiers.new('b', 'BOOLEAN'); mod.operation = 'DIFFERENCE'; mod.object = ob
    try:
        mod.solver = 'EXACT'
    except Exception:
        pass
    dg = bpy.context.evaluated_depsgraph_get()
    ev = oa.evaluated_get(dg)
    me = ev.to_mesh()
    out = bmesh.new(); out.from_mesh(me)
    ev.to_mesh_clear()
    bpy.data.objects.remove(oa); bpy.data.objects.remove(ob)
    bpy.data.meshes.remove(me_a); bpy.data.meshes.remove(me_b)
    return out

# ======================================================================
# 车轮（局部坐标: 轮心为原点, 轴向 Y, +Y 为外侧）
# ======================================================================
def wheel_parts(R, W, rb, lugN, lugH, lugW, dth, yd, hub_r, nuts, front=False):
    parts = []
    hw = W / 2
    Rc = R - lugH
    rc = (rb + Rc) / 2
    hh = (Rc - rb) / 2
    n = 4.0
    sg = lambda v: (v > 0) - (v < 0)
    def sp(t):
        s, c = math.sin(t), math.cos(t)
        return (rc + hh * sg(s) * abs(s) ** (2 / n), hw * sg(c) * abs(c) ** (2 / n))
    pn = S(11, 4)
    tmin = -0.75
    side = [(rb + 0.004, hw * 0.80)] + [sp(tmin + (pi / 2 - tmin) * i / pn) for i in range(pn + 1)]
    if not HI:
        side = [(rb + 0.004, hw * 0.80), sp(-0.5), sp(0.15), sp(0.75), sp(pi / 2)]
    prof = side + [(r, -y) for r, y in reversed(side[:-1])]
    tseg = S(72 if not front else 60, 24)
    parts.append((revolve_bm(prof, tseg), 'black_rubber'))

    def r_surf(y):
        c = min(abs(y) / hw, 0.999) ** (n / 2)
        s = math.sqrt(max(0.0, 1 - c * c))
        return rc + hh * s ** (2 / n)

    # 人字形胎块
    ls = S(5, 1)
    nlug = lugN if HI else lugN // 2
    lw = lugW if HI else lugW * 1.5
    for sd in (1, -1):
        for k in range(nlug):
            th0 = 2 * pi * k / nlug + (0 if sd > 0 else pi / nlug)
            bm = bmesh.new()
            st = []
            for i in range(ls + 1):
                u = i / ls
                y = sd * (0.018 + (hw * 0.96 - 0.018) * u)
                th = th0 + dth * u ** 1.15
                rs = r_surf(y)
                base = rs - 0.012
                top = min(Rc + lugH, rs + lugH)
                a = (lw / 2) / Rc
                at = a * 0.72
                q = [(base, th - a), (base, th + a), (top, th + at), (top, th - at)]
                st.append([bm.verts.new((r * math.cos(t), y, r * math.sin(t))) for r, t in q])
            for i in range(ls):
                A, B = st[i], st[i + 1]
                for e in range(4):
                    e2 = (e + 1) % 4
                    bm.faces.new((A[e], A[e2], B[e2], B[e]))
            bm.faces.new(st[0][::-1]); bm.faces.new(st[-1])
            parts.append((bm, 'black_rubber'))

    # 钢圈（闭合截面）
    a = hw * 0.86
    t = 0.011
    outer = [(rb + 0.03, a + 0.012), (rb + 0.032, a - 0.004), (rb + 0.006, a - 0.02), (rb - 0.016, a - 0.05),
             (rb - 0.016, -(a - 0.05)), (rb + 0.006, -(a - 0.02)), (rb + 0.032, -(a - 0.004)), (rb + 0.03, -(a + 0.012))]
    if not HI:
        outer = [(rb + 0.03, a + 0.01), (rb - 0.016, a - 0.04), (rb - 0.016, -(a - 0.04)), (rb + 0.03, -(a + 0.01))]
    inner = [(r - t, y) for r, y in reversed(outer)]
    rseg = S(48, 16)
    parts.append((revolve_bm(outer + inner, rseg, closed=True), 'steel'))

    # 红色辐板（碟形, 带减重孔）
    ro = rb - 0.016 - t + 0.002
    th = 0.012
    k1, k2 = ro * 0.64, ro * 0.46
    dz = 0.045 if not front else 0.035
    top_ = [(ro, yd), (k1, yd), (k2, yd + dz), (hub_r * 0.95, yd + dz)]
    prof_d = top_ + [(r, y - th) for r, y in reversed(top_)]
    disc = revolve_bm(prof_d, rseg, closed=True)
    if HI:
        hr = (ro - k1) * 0.36
        hc = (ro + k1) / 2
        cutters = []
        nh = 8 if not front else 6
        for i in range(nh):
            ang = 2 * pi * (i + 0.5) / nh
            c = cyl_bm(hr, hr, 0.2, 20)
            c.transform(M_at((hc * math.cos(ang), yd, hc * math.sin(ang)), (pi / 2, 0, 0)))
            cutters.append(c)
        disc = boolean_diff(disc, cutters)
    parts.append((disc, 'red_paint'))
    # 轮辋-辐板连接螺栓
    if HI:
        nb = 10 if not front else 8
        for i in range(nb):
            ang = 2 * pi * i / nb
            c = cyl_bm(0.013, 0.013, 0.02, 6)
            c.transform(M_at(((ro - 0.03) * math.cos(ang), yd + 0.006, (ro - 0.03) * math.sin(ang)), (pi / 2, 0, 0)))
            parts.append((c, 'steel'))
    # 轮毂
    hy0 = yd + dz - 0.01
    hub = cyl_bm(hub_r, hub_r * 0.92, 0.05, S(32, 12))
    hub.transform(M_at((0, hy0 + 0.025, 0), (-pi / 2, 0, 0)))
    parts.append((hub, 'dark_metal'))
    if HI:
        for i in range(nuts):
            ang = 2 * pi * i / nuts
            c = cyl_bm(0.016, 0.016, 0.03, 6)
            c.transform(M_at((hub_r * 0.72 * math.cos(ang), hy0 + 0.06, hub_r * 0.72 * math.sin(ang)), (-pi / 2, 0, 0)))
            parts.append((c, 'steel'))
    if not front:  # 后轮: 伸出的半轴
        c = cyl_bm(0.055, 0.05, 0.16, S(20, 8))
        c.transform(M_at((0, hy0 + 0.05 + 0.08, 0), (-pi / 2, 0, 0)))
        parts.append((c, 'steel'))
        if HI:
            c = cyl_bm(0.085, 0.085, 0.04, 20)
            c.transform(M_at((0, hy0 + 0.07, 0), (-pi / 2, 0, 0)))
            parts.append((c, 'dark_metal'))
    else:  # 前轮: 轮毂盖
        c = cyl_bm(hub_r * 0.55, hub_r * 0.35, 0.06, S(20, 8))
        c.transform(M_at((0, hy0 + 0.075, 0), (-pi / 2, 0, 0)))
        parts.append((c, 'dark_metal'))
    return parts

REAR = dict(x=-0.95, z=0.74, y=0.83)
FRONT = dict(x=1.30, z=0.47, y=0.74)
rear_parts = wheel_parts(R=0.74, W=0.42, rb=0.46, lugN=S(23, 20), lugH=0.045, lugW=0.075, dth=0.30, yd=0.05, hub_r=0.15, nuts=8)
front_parts = wheel_parts(R=0.47, W=0.28, rb=0.30, lugN=S(22, 18), lugH=0.028, lugW=0.05, dth=0.32, yd=0.03, hub_r=0.1, nuts=6, front=True)
WHEELS = {}
for name, parts, P, sd in [('wheel_rear_L', rear_parts, REAR, 1), ('wheel_rear_R', rear_parts, REAR, -1),
                           ('wheel_front_L', front_parts, FRONT, 1), ('wheel_front_R', front_parts, FRONT, -1)]:
    for bm, mat in parts:
        put(bm.copy(), mat, Matrix.Diagonal((1, sd, 1, 1)), target=name)
    WHEELS[name] = (P['x'] + SX, sd * P['y'], P['z'])
for bm, _ in rear_parts + front_parts:
    bm.free()

# ======================================================================
# 车身
# ======================================================================
# ---- 底盘：后桥箱、变速箱、发动机、前桥 ----
box2('dark_metal', -1.30, -0.55, -0.34, 0.34, 0.50, 1.08, 0.06, 2)           # 后桥/提升器箱
box2('dark_metal', -0.60, 0.32, -0.26, 0.26, 0.56, 1.02, 0.05, 2)            # 中间变速箱
box2('dark_metal', 0.28, 1.96, -0.29, 0.29, 0.60, 0.96, 0.05, 2)             # 发动机
box2('dark_metal', 0.40, 1.70, -0.22, 0.22, 0.50, 0.62, 0.04, 1)             # 油底壳
box2('dark_metal', 1.00, 2.26, -0.24, 0.24, 0.48, 0.80, 0.04, 2)             # 前支架
for sd in (1, -1):
    ycyl('dark_metal', 0.15, sd * 0.30, sd * 0.62, -0.95, 0.74, S(24, 10), r2=0.12)  # 后桥喇叭管
    ycyl('dark_metal', 0.12, sd * 0.60, sd * 0.86, -0.95, 0.74, S(24, 10), r2=0.11)
    ycyl('dark_metal', 0.13, sd * 0.84, sd * 0.88, -0.95, 0.74, S(24, 10))      # 法兰
    # 发动机侧面细节
    if HI:
        cyl('dark_metal', 0.05, 0.05, 0.14, (0.75, sd * 0.33, 0.74), (pi / 2, 0, 0), 14)    # 滤清器/起动机
        box2('dark_metal', 0.5, 1.8, sd * 0.29, sd * 0.305, 0.90, 0.94, 0.005, 1) if sd > 0 else \
            box2('dark_metal', 0.5, 1.8, -0.305, -0.29, 0.90, 0.94, 0.005, 1)
# 前桥
box2('dark_metal', 1.22, 1.38, -0.53, 0.53, 0.39, 0.55, 0.03, 1)
cyl('dark_metal', 0.09, 0.09, 0.42, (1.30, 0, 0.56), (0, pi / 2, 0), S(20, 8))  # 摆动销座
tube('dark_metal', (0.30, 0.08, 0.52), (1.22, 0.08, 0.47), 0.04, S(12, 6))      # 前驱动轴
for sd in (1, -1):
    box2('dark_metal', 1.22, 1.38, sd * 0.50 - 0.05, sd * 0.50 + 0.05, 0.33, 0.62, 0.025, 1)  # 转向节
    ycyl('dark_metal', 0.10, sd * 0.52, sd * 0.70, 1.30, 0.47, S(20, 8), r2=0.085)
    tube('steel', (1.42, sd * 0.10, 0.50), (1.42, sd * 0.50, 0.50), 0.018, 8)           # 转向拉杆
# 前配重支架 + 配重块
box2('dark_metal', 2.18, 2.34, -0.30, 0.30, 0.47, 0.80, 0.03, 1)
nW = S(8, 1)
if HI:
    for i in range(nW):
        y = -0.315 + 0.63 * (i + 0.5) / nW
        box2('dark_metal', 2.32, 2.58, y - 0.036, y + 0.036, 0.44, 0.80, 0.018, 2)
        box2('dark_metal', 2.53, 2.62, y - 0.02, y + 0.02, 0.70, 0.79, 0.012, 1)    # 把手
    tube('steel', (2.40, -0.34, 0.52), (2.40, 0.34, 0.52), 0.016, 10)              # 穿杆
else:
    box2('dark_metal', 2.32, 2.58, -0.315, 0.315, 0.44, 0.80, 0.02, 1)
for sd in (1, -1):  # 前挡泥板（随轮）
    fy0, fy1 = sd * 0.585, sd * 0.905
    if sd < 0: fy0, fy1 = fy1, fy0
    pr = [(0.545, 0.585), (0.565, 0.60), (0.565, 0.89), (0.545, 0.905), (0.53, 0.905), (0.551, 0.89), (0.551, 0.60), (0.53, 0.585)]
    if not HI: pr = [(0.565, 0.585), (0.565, 0.905), (0.551, 0.905), (0.551, 0.585)]
    pr = [(r, sd * y) for r, y in pr]
    put(revolve_bm(pr, S(24, 8), math.radians(25), math.radians(150), closed=True, cap=True), 'red_paint',
        M_at((1.30, 0, 0.47)))
    bar('dark_metal', (1.30, sd * 0.55, 0.62), (1.24, sd * 0.66, 1.02), 0.05, 0.03, 0.01)

# ---- 引擎盖：圆角截面放样 ----
def rrect_ring(x, hw, zb, zt, rt, rb, crown, nc):
    pts = [(0, zb)]
    for i in range(nc + 1):
        a = -pi / 2 + (pi / 2) * i / nc; pts.append((hw - rb + rb * math.cos(a), zb + rb + rb * math.sin(a)))
    pts.append((hw, (zb + rb + zt - rt) / 2))
    for i in range(nc + 1):
        a = (pi / 2) * i / nc; pts.append((hw - rt + rt * math.cos(a), zt - rt + rt * math.sin(a)))
    pts += [((hw - rt) * 0.5, zt + crown * 0.75), (0, zt + crown), (-(hw - rt) * 0.5, zt + crown * 0.75)]
    for i in range(nc + 1):
        a = pi / 2 + (pi / 2) * i / nc; pts.append((-hw + rt + rt * math.cos(a), zt - rt + rt * math.sin(a)))
    pts.append((-hw, (zb + rb + zt - rt) / 2))
    for i in range(nc + 1):
        a = pi + (pi / 2) * i / nc; pts.append((-hw + rb + rb * math.cos(a), zb + rb + rb * math.sin(a)))
    return [(x, y, z) for y, z in pts]

HX0, HX1, FIL = 0.15, 2.22, 0.10
def hood_station(x):
    u = (min(x, 2.05) - HX0) / (2.05 - HX0)
    zt = 1.63 - 0.17 * u ** 1.6
    zb = 0.84 if x < 1.5 else 0.84 - (x - 1.5) / (HX1 - 1.5) * 0.08
    hw, rt, rb, crown = 0.43, 0.13, 0.02, 0.025
    xf = HX1 - FIL
    if x > xf:
        d = FIL - math.sqrt(max(0.0, FIL ** 2 - (x - xf) ** 2))
        hw -= d; zt -= d; zb += d * 0.3; rt = max(0.035, rt - d)
    return hw, zb, zt, rt, rb, crown

def hood_top(x, y=0.0):
    hw, zb, zt, rt, rb, crown = hood_station(x)
    return zt + crown * (1 - (abs(y) / max(hw - rt, 0.01)) ** 2) if abs(y) < hw - rt else zt - rt + math.sqrt(max(0, rt ** 2 - (abs(y) - hw + rt) ** 2))

nc = S(5, 2)
xs = [HX0 + (HX1 - FIL - HX0) * i / S(14, 4) for i in range(S(14, 4) + 1)]
xs += [HX1 - FIL + FIL * math.sin(pi / 2 * i / S(7, 2)) for i in range(1, S(7, 2) + 1)]
rings = [rrect_ring(x, *hood_station(x), nc) for x in xs]
hbm, hf0, hf1 = loft_bm(rings)
for f in hbm.faces:
    f.material_index = MI['red_paint']
# 前脸: 内缩一圈唇边 -> 再内缩 -> 推进去成格栅凹槽
bmesh.ops.inset_region(hbm, faces=[hf1], thickness=0.03 if HI else 0.035, depth=0)
r2 = bmesh.ops.inset_region(hbm, faces=[hf1], thickness=0.004, depth=0)
for f in r2['faces']:
    f.material_index = MI['dark_metal']
hf1.material_index = MI['dark_metal']
for v in hf1.verts:
    v.co.x -= 0.065
put(hbm, None)
GX = HX1 - 0.065  # 凹槽底面
hwF, zbF, ztF, _, _, _ = hood_station(HX1)
gy = hwF - 0.034; gz0 = zbF + 0.034; gz1 = ztF - 0.034
# 大灯 (上部两侧)
for sd in (1, -1):
    box2('dark_metal', GX - 0.005, HX1 - 0.012, sd * 0.07, sd * (gy - 0.005), gz1 - 0.125, gz1 - 0.004, 0.012, 2) if sd > 0 else \
        box2('dark_metal', GX - 0.005, HX1 - 0.012, -(gy - 0.005), -0.07, gz1 - 0.125, gz1 - 0.004, 0.012, 2)
    ly = sd * (0.07 + gy - 0.005) / 2
    rbox('lamp', (0.02, gy - 0.1, 0.085), (HX1 - 0.012, ly, gz1 - 0.065), 0.012, 2)
    if HI:  # 灯腔里的两个圆形透镜
        for dy in (-0.055, 0.055):
            cyl('lamp', 0.032, 0.028, 0.012, (HX1 - 0.0, ly + dy, gz1 - 0.065), (0, pi / 2, 0), 16)
# 横向格栅条
nsl = S(8, 3)
for i in range(nsl):
    z = gz0 + 0.03 + (gz1 - 0.16 - gz0 - 0.03) * i / (nsl - 1)
    rbox('dark_metal', (0.04, 2 * gy, 0.016), (GX + 0.028, 0, z), 0.004, 1, rot=(0, -0.35, 0))
rbox('red_paint', (0.04, 2 * gy, 0.03), (GX + 0.03, 0, gz1 - 0.14), 0.008, 1)  # 大灯下横梁
rbox('red_paint', (0.04, 0.035, gz1 - gz0), (GX + 0.03, 0, (gz0 + gz1) / 2), 0.008, 1)  # 中竖梁
# 引擎盖侧面: 进气百叶、腰线、字样
for sd in (1, -1):
    yS = sd * 0.43
    if HI:
        rbox('dark_metal', (0.42, 0.012, 0.22), (1.70, sd * 0.429, 1.14), 0.005, 1)
        for i in range(6):
            rbox('dark_metal', (0.38, 0.02, 0.014), (1.70, sd * 0.434, 1.055 + i * 0.034), 0.004, 1, rot=(sd * 0.5, 0, 0))
        rbox('dark_metal', (1.70, 0.008, 0.035), (1.05, sd * 0.431, 0.95), 0.003, 1)   # 黑色腰线
        rbox('steel', (1.70, 0.008, 0.008), (1.05, sd * 0.432, 0.985), 0.002, 1)        # 亮线
    else:
        rbox('dark_metal', (0.42, 0.012, 0.20), (1.72, sd * 0.429, 1.17), 0.0, 0)
        rbox('dark_metal', (1.50, 0.008, 0.035), (0.95, sd * 0.431, 1.03), 0.0, 0)

if HI:
    for sd in (1, -1):
        cu = bpy.data.curves.new('txt', 'FONT')
        cu.body = 'YM 704'
        cu.size = 0.14
        cu.extrude = 0.003
        cu.align_x = 'CENTER'; cu.align_y = 'CENTER'
        cu.shear = 0.15
        try:
            cu.font = bpy.data.fonts.load('/System/Library/Fonts/Supplemental/Arial Black.ttf')
        except Exception:
            pass
        ob = bpy.data.objects.new('txt', cu); bpy.context.scene.collection.objects.link(ob)
        dg = bpy.context.evaluated_depsgraph_get()
        me = ob.evaluated_get(dg).to_mesh()
        tb = bmesh.new(); tb.from_mesh(me)
        ob.evaluated_get(dg).to_mesh_clear(); bpy.data.objects.remove(ob)
        if sd > 0:
            R = Matrix(((-1, 0, 0), (0, 0, 1), (0, 1, 0))).to_4x4()
        else:
            R = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0))).to_4x4()
        put(tb, 'steel', Matrix.Translation((0.95, sd * 0.432, 1.22)) @ R)

# 引擎盖开启缝（侧面沿上圆角起点 + 后部竖缝）
if HI:
    for sd in (1, -1):
        xs2 = [0.42 + (2.02 - 0.42) * i / 10 for i in range(11)]
        pts = []
        for x in xs2:
            hw_, zb_, zt_, rt_, rb_, cr_ = hood_station(x)
            pts.append((x, sd * (hw_ + 0.001), zt_ - rt_ - 0.02))
        for a, b in zip(pts[:-1], pts[1:]):
            bar('dark_metal', a, b, 0.006, 0.007, 0.0, 0)
        hw_, zb_, zt_, rt_, rb_, cr_ = hood_station(0.42)
        bar('dark_metal', (0.42, sd * (hw_ + 0.001), zb_ + 0.01), (0.42, sd * (hw_ + 0.001), zt_ - rt_ - 0.02), 0.006, 0.007, 0.0, 0)
# ---- 排气管（右侧）与进气 ----
ex, ey = 0.27, -0.30
tube('dark_metal', (ex, ey, 1.50), (ex, ey, 2.62), 0.042, S(16, 8))
if HI:
    tube('dark_metal', (ex, ey, 1.72), (ex, ey, 2.22), 0.07, 20)                 # 消声器隔热罩
    for z in (1.76, 2.18):
        tube('steel', (ex, ey, z - 0.012), (ex, ey, z + 0.012), 0.074, 20)       # 卡箍
    for i in range(6):                                                         # 隔热罩百叶
        tube('black_rubber', (ex + 0.0, ey, 1.82 + i * 0.055), (ex, ey, 1.84 + i * 0.055), 0.0715, 20)
    tube('dark_metal', (ex, ey, 2.62), (ex - 0.05, ey, 2.70), 0.042, 16)       # 斜切出口
    cyl('dark_metal', 0.06, 0.06, 0.03, (ex, ey, hood_top(ex, ey) + 0.005), (0, 0, 0), 16)  # 底座
    bar('dark_metal', (ex, ey - 0.06, 2.0), (0.12, -0.63, 2.0), 0.03, 0.012, 0.004, 1)  # 支架
else:
    tube('dark_metal', (ex, ey, 1.72), (ex, ey, 2.22), 0.07, 8)

# ---- 油箱（右）、电瓶箱与上车踏板（左） ----
box2('red_paint', -0.16, 0.13, -0.64, -0.30, 0.50, 1.10, 0.06, 3)
box2('red_paint', 0.13, 0.62, -0.60, -0.30, 0.52, 0.80, 0.06, 3)
cyl('dark_metal', 0.045, 0.045, 0.04, (-0.02, -0.50, 1.11), (0, 0, 0), 14)
box2('dark_metal', 0.30, 0.62, 0.29, 0.56, 0.54, 0.80, 0.03, 1)
for sd in (1, -1):
    if sd < 0:
        continue
    for x in (-0.15, 0.13):
        box2('dark_metal', x - 0.012, x + 0.012, 0.84, 0.93, 0.42, 1.16, 0.006, 1)
        box2('dark_metal', x - 0.012, x + 0.012, 0.58, 0.93, 1.06, 1.16, 0.006, 1)
    for z in (0.50, 0.83):
        box2('dark_metal', -0.14, 0.12, 0.60, 0.92, z - 0.02, z + 0.02, 0.006, 1)
        if HI:
            for i in range(5):
                box2('steel', -0.13, 0.11, 0.62 + i * 0.06, 0.64 + i * 0.06, z + 0.02, z + 0.026, 0.002, 1)
box2('dark_metal', -0.14, 0.12, -0.92, -0.64, 0.68, 0.72, 0.006, 1)  # 右侧单级踏板（油箱上）
for x in (-0.13, 0.11):
    box2('dark_metal', x - 0.01, x + 0.01, -0.92, -0.64, 0.60, 0.72, 0.004, 1)

# ---- 后挡泥板（绕后轴旋转的截面）----
FR_R = 0.86
FA0, FA1 = math.radians(18), math.radians(172)
def fender_top(x):
    dx = x - REAR['x']
    rr = FR_R + 0.012
    if abs(dx) >= rr:
        return -1
    a = math.atan2(math.sqrt(rr * rr - dx * dx), dx)
    if a < FA0 or a > FA1:
        return -1
    return REAR['z'] + math.sqrt(rr * rr - dx * dx)

for sd in (1, -1):
    pr = [(0.80, 0.545), (FR_R - 0.01, 0.545), (FR_R + 0.012, 0.56), (FR_R + 0.012, 1.03), (FR_R - 0.005, 1.072),
          (FR_R - 0.07, 1.085), (FR_R - 0.07, 1.073), (FR_R - 0.012, 1.06), (FR_R, 1.03), (FR_R, 0.565),
          (FR_R - 0.012, 0.557), (0.80, 0.557)]
    if not HI:
        pr = [(FR_R + 0.012, 0.55), (FR_R + 0.012, 1.08), (FR_R - 0.06, 1.08), (FR_R - 0.06, 1.068), (FR_R, 1.068), (FR_R, 0.55)]
    pr = [(r, sd * y) for r, y in pr]
    put(revolve_bm(pr, S(40, 12), FA0, FA1, closed=True, cap=True), 'red_paint', M_at((REAR['x'], 0, REAR['z'])))
    # 内侧轮罩板（驾驶室里看到的轮拱）
    pr2 = [(0.17, sd * 0.548), (0.80, sd * 0.548), (0.80, sd * 0.56), (0.17, sd * 0.56)]
    put(revolve_bm(pr2, S(32, 10), FA0, FA1, closed=True, cap=True), 'dark_metal', M_at((REAR['x'], 0, REAR['z'])))
    # 尾灯组（挡泥板后上方）
    tx, tz = -1.72, 1.235
    box2('dark_metal', tx - 0.04, tx + 0.045, sd * 0.80 - 0.11, sd * 0.80 + 0.11, tz - 0.07, tz + 0.06, 0.015, 2)
    rbox('tail_light', (0.016, 0.09, 0.085), (tx - 0.043, sd * 0.85, tz), 0.006, 1)
    rbox('amber', (0.016, 0.075, 0.085), (tx - 0.043, sd * 0.745, tz), 0.006, 1)

# ---- 三点悬挂 / 动力输出 / 牵引 ----
for sd in (1, -1):
    p0, p1 = (-1.15, sd * 0.33, 0.50), (-1.95, sd * 0.42, 0.42)
    bar('dark_metal', p0, p1, 0.035, 0.08, 0.01, 1)
    ycyl('steel', 0.05, sd * 0.40, sd * 0.44, -1.95, 0.42, S(16, 6))
    a0, a1 = (-1.25, sd * 0.26, 1.02), (-1.74, sd * 0.29, 0.98)
    bar('dark_metal', a0, a1, 0.05, 0.08, 0.012, 1)                 # 提升臂
    tube('steel', (-1.72, sd * 0.30, 0.98), (-1.63, sd * 0.385, 0.47), 0.022, 8)  # 提升杆
    if HI:
        tube('steel', (-1.70, sd * 0.30, 0.80), (-1.68, sd * 0.32, 0.70), 0.032, 10)  # 调节套筒
        tube('dark_metal', (-1.15, sd * 0.30, 0.62), (-1.55, sd * 0.40, 0.46), 0.016, 8)  # 限位链杆
ycyl('steel', 0.03, -0.26, 0.26, -1.23, 1.00, S(14, 6))                  # 提升轴
tube('steel', (-1.30, 0, 0.93), (-1.62, 0, 0.90), 0.032, S(14, 6))      # 上拉杆
tube('steel', (-1.58, 0, 0.90), (-1.82, 0, 0.88), 0.045, S(14, 6))
tube('steel', (-1.82, 0, 0.88), (-1.95, 0, 0.86), 0.03, S(14, 6))
tube('steel', (-1.28, 0, 0.62), (-1.42, 0, 0.62), 0.034, S(16, 8))      # PTO 轴
box2('red_paint', -1.46, -1.28, -0.17, 0.17, 0.70, 0.725, 0.01, 1)      # PTO 护罩
for sd in (1, -1):
    box2('red_paint', -1.46, -1.30, sd * 0.17 - 0.012, sd * 0.17 + 0.012, 0.56, 0.725, 0.006, 1)
box2('dark_metal', -1.80, -1.10, -0.07, 0.07, 0.36, 0.41, 0.01, 1)      # 牵引杆
if HI:
    for y in (-0.22, -0.14, 0.14, 0.22):                                 # 液压快换接头
        tube('steel', (-1.29, y, 0.80), (-1.36, y, 0.80), 0.016, 8)
        tube('red_paint', (-1.36, y, 0.80), (-1.38, y, 0.80), 0.02, 8)

# ======================================================================
# 驾驶室
# ======================================================================
CX0, CX1, CZF, CZR, CY = -1.45, 0.12, 1.18, 2.55, 0.66
box2('dark_metal', CX0 - 0.02, CX1 + 0.01, -0.64, 0.64, 1.10, CZF, 0.02, 1)   # 地板
PW = 0.075
for x in (CX0, CX1):
    for sd in (1, -1):
        z0 = CZF - 0.06 if x == CX1 else fender_top(CX0) - 0.01
        box2('dark_metal' if False else 'black_rubber', x - PW / 2, x + PW / 2, sd * CY - PW / 2, sd * CY + PW / 2, z0, CZR, 0.022, 2)
# 顶部框
for sd in (1, -1):
    box2('black_rubber', CX0, CX1, sd * CY - 0.03, sd * CY + 0.03, CZR - 0.06, CZR, 0.01, 1)
for x in (CX0, CX1):
    box2('black_rubber', x - 0.03, x + 0.03, -CY, CY, CZR - 0.06, CZR, 0.01, 1)
# 后窗下方护板
box2('dark_metal', CX0 - 0.02, CX0 + 0.02, -CY + 0.03, CY - 0.03, CZF - 0.04, 1.47, 0.01, 1)

# 玻璃
def glass_quad(pts):
    bm = bmesh.new()
    bm.faces.new([bm.verts.new(p) for p in pts])
    put(bm, 'glass', recalc=False)
gi = 0.035
glass_quad([(CX1 + 0.005, -CY + gi, CZF + 0.02), (CX1 + 0.005, CY - gi, CZF + 0.02),
            (CX1 + 0.005, CY - gi, CZR - 0.06), (CX1 + 0.005, -CY + gi, CZR - 0.06)])
glass_quad([(CX0 - 0.005, CY - gi, 1.47), (CX0 - 0.005, -CY + gi, 1.47),
            (CX0 - 0.005, -CY + gi, CZR - 0.06), (CX0 - 0.005, CY - gi, CZR - 0.06)])
def side_bottom(x):
    return max(CZF + 0.02, fender_top(x) + 0.006)
for sd in (1, -1):
    xs_ = [CX0 + gi + (CX1 - gi - CX0 - gi) * i / S(24, 8) for i in range(S(24, 8) + 1)]
    bot = [(x, sd * (CY - 0.005), side_bottom(x)) for x in xs_]
    poly = bot + [(CX1 - gi, sd * (CY - 0.005), CZR - 0.06), (CX0 + gi, sd * (CY - 0.005), CZR - 0.06)]
    glass_quad(poly)
    # 门框（外侧黑色窄框）、门把手
    fy = sd * (CY + 0.012)
    box2('black_rubber', CX1 - 0.075, CX1 - 0.05, fy - 0.012, fy + 0.012, CZF, CZR - 0.06, 0.005, 1)
    box2('black_rubber', -0.62 - 0.012, -0.62 + 0.012, fy - 0.012, fy + 0.012, side_bottom(-0.62), CZR - 0.06, 0.005, 1)
    box2('black_rubber', -0.62, CX1 - 0.06, fy - 0.012, fy + 0.012, CZR - 0.09, CZR - 0.065, 0.005, 1)
    for i in range(S(10, 3)):  # 门下沿沿着挡泥板
        xa = -0.62 + (CX1 - 0.06 + 0.62) * i / S(10, 3)
        xb = -0.62 + (CX1 - 0.06 + 0.62) * (i + 1) / S(10, 3)
        bar('black_rubber', (xa, fy, side_bottom(xa) + 0.01), (xb, fy, side_bottom(xb) + 0.01), 0.024, 0.024, 0.005, 1)
    box2('steel', -0.02, 0.0, fy - 0.01, fy + 0.03, 1.62, 1.82, 0.006, 1)                  # 门把手
    tube('steel', (CX1 + 0.055, sd * 0.66, 1.30), (CX1 + 0.055, sd * 0.66, 2.10), 0.014, 8) if False else None
    tube('steel', (CX0 + 0.06, sd * (CY + 0.06), 1.55), (CX0 + 0.06, sd * (CY + 0.06), 2.15), 0.014, S(10, 6))  # 扶手
    for z in (1.55, 2.15):
        tube('steel', (CX0 + 0.06, sd * (CY + 0.00), z), (CX0 + 0.06, sd * (CY + 0.06), z), 0.012, 6)
    # 后视镜
    tube('dark_metal', (CX1 + 0.01, sd * (CY + 0.03), 2.38), (CX1 + 0.12, sd * 1.02, 2.32), 0.016, S(10, 6))
    tube('dark_metal', (CX1 + 0.12, sd * 1.02, 2.32), (CX1 + 0.12, sd * 1.06, 2.20), 0.014, S(10, 6))
    rbox('black_rubber', (0.05, 0.19, 0.30), (CX1 + 0.12, sd * 1.07, 2.12), 0.02, 2)
    rbox('steel', (0.01, 0.16, 0.26), (CX1 + 0.093, sd * 1.07, 2.12), 0.004, 1)
# 雨刮
for (x, dx) in ((CX1 + 0.02, 1), (CX0 - 0.02, -1)):
    pz = 1.68 if dx > 0 else 1.52
    py = -0.15
    tip = (x, 0.22, pz + 0.62)
    bar('black_rubber', (x, py, pz), tip, 0.016, 0.01, 0.003, 1)
    mid = Vector(((x, py, pz))).lerp(Vector(tip), 0.55)
    bar('black_rubber', (x + dx * 0.008, mid.y - 0.12, mid.z - 0.27), (x + dx * 0.008, mid.y + 0.13, mid.z + 0.29), 0.012, 0.022, 0.003, 1)
    cyl('dark_metal', 0.02, 0.02, 0.03, (x, py, pz), (0, pi / 2, 0), 10)
# 顶棚
RX0, RX1, RW = CX0 - 0.15, CX1 + 0.16, 0.80
box2('red_paint', RX0, RX1, -RW, RW, CZR - 0.02, CZR + 0.16, 0.06, S(4, 1))
box2('red_paint', RX0 + 0.12, RX1 - 0.12, -RW + 0.12, RW - 0.12, CZR + 0.12, CZR + 0.21, 0.045, S(4, 1))
box2('dark_metal', RX0 + 0.03, RX1 - 0.03, -RW + 0.03, RW - 0.03, CZR - 0.035, CZR - 0.015, 0.01, 1)  # 顶棚下沿
for sd in (1, -1):
    for x, fx in ((RX1, 1), (RX0, -1)):
        box2('dark_metal', x - 0.04, x + 0.025, sd * 0.5 - 0.10, sd * 0.5 + 0.10, CZR + 0.03, CZR + 0.12, 0.015, 2) if fx > 0 else \
            box2('dark_metal', x - 0.025, x + 0.04, sd * 0.5 - 0.10, sd * 0.5 + 0.10, CZR + 0.03, CZR + 0.12, 0.015, 2)
        rbox('lamp', (0.012, 0.17, 0.065), (x + fx * 0.028, sd * 0.5, CZR + 0.075), 0.008, 1)
box2('dark_metal', -0.95, -0.25, -0.34, 0.34, CZR + 0.19, CZR + 0.225, 0.02, 2)  # 天窗框
box2('glass', -0.90, -0.30, -0.29, 0.29, CZR + 0.225, CZR + 0.232, 0.004, 1)
# 警示灯
bx, by = RX0 + 0.32, 0.55
cyl('dark_metal', 0.08, 0.08, 0.04, (bx, by, CZR + 0.23), (0, 0, 0), S(20, 8))
cyl('amber', 0.065, 0.05, 0.12, (bx, by, CZR + 0.31), (0, 0, 0), S(20, 8))
cyl('amber', 0.05, 0.02, 0.025, (bx, by, CZR + 0.382), (0, 0, 0), S(20, 8))

# ---- 驾驶室内部 ----
box2('dark_metal', -1.12, -0.92, -0.16, 0.16, CZF, 1.46, 0.02, 1)                 # 座椅底座
box2('black_rubber', -1.26, -0.82, -0.25, 0.25, 1.46, 1.57, 0.045, S(3, 1))       # 坐垫
rbox('black_rubber', (0.11, 0.48, 0.50), (-1.28, 0, 1.84), 0.045, S(3, 1), rot=(0, -0.18, 0))  # 靠背
rbox('black_rubber', (0.08, 0.26, 0.14), (-1.33, 0, 2.17), 0.035, S(2, 1), rot=(0, -0.18, 0))  # 头枕
box2('dark_metal', -1.15, -0.80, -0.36, -0.27, 1.62, 1.68, 0.02, 1)                # 扶手
box2('dark_metal', -0.20, 0.10, -0.22, 0.22, CZF, 1.62, 0.04, 2)                   # 仪表台
rbox('dark_metal', (0.12, 0.34, 0.06), (-0.17, 0, 1.66), 0.02, 1, rot=(0, -0.5, 0))  # 仪表罩
c0, c1 = Vector((-0.12, 0, 1.60)), Vector((-0.42, 0, 1.92))
tube('dark_metal', c0, c1, 0.03, S(12, 6))
dvec = (c1 - c0).normalized()
q = dvec.to_track_quat('Z', 'Y').to_matrix().to_4x4()
put(torus_bm(0.19, 0.018, S(32, 10), S(8, 4)), 'black_rubber', Matrix.Translation(c1) @ q)
for ang in (0, 2.4, 3.9):
    off = (q @ Vector((math.cos(ang) * 0.18, math.sin(ang) * 0.18, 0, 0))).to_3d()
    tube('black_rubber', c1, c1 + off, 0.012, 6)
if HI:
    for i, (x, y) in enumerate(((-0.78, -0.40), (-0.70, -0.43), (-0.62, -0.40))):    # 右侧操纵杆
        tube('dark_metal', (x, y, CZF + 0.25), (x - 0.05, y, CZF + 0.62), 0.01, 6)
        cyl('black_rubber', 0.025, 0.025, 0.05, (x - 0.05, y, CZF + 0.64), (0, 0, 0), 10)
    box2('dark_metal', -0.85, -0.55, -0.46, -0.34, CZF, CZF + 0.26, 0.02, 1)       # 右侧控制台
    box2('black_rubber', -0.20, 0.08, -0.45, 0.45, CZF + 0.002, CZF + 0.012, 0.0, 0)  # 脚垫

# ======================================================================
# 组装、导出
# ======================================================================
root = bpy.data.objects.new('tractor', None)
bpy.context.scene.collection.objects.link(root)
objs = []
for name, bm in TG.items():
    if name == 'body':
        bm.transform(Matrix.Translation((SX, 0, 0)))
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method='BEAUTY', ngon_method='BEAUTY')
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me); bm.free()
    for m in MATS:
        me.materials.append(m)
    try:
        me.set_sharp_from_angle(angle=math.radians(38))
    except Exception as e:
        print('sharp fail', e)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    if name in WHEELS:
        ob.location = WHEELS[name]
    ob.parent = root
    objs.append(ob)

tris = sum(len(o.data.polygons) for o in objs)
print('LOD', LOD, 'TRIS', tris, {o.name: len(o.data.polygons) for o in objs})
# 预算（网页侧 tests/pano-assets.vitest.js 查同样的数）：超了直接失败，不导出
BUDGET = 60000 if HI else 12000
if tris > BUDGET or len(MAT_NAMES) > 8:
    sys.exit(f'超预算：{tris} 三角形 > {BUDGET}，或材质 {len(MAT_NAMES)} 个 > 8')

suffix = '' if HI else '-lo'
if '--noexport' not in argv:
    bpy.ops.object.select_all(action='DESELECT')
    root.select_set(True)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = root
    bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, f'tractor{suffix}.glb'), export_format='GLB',
                              use_selection=True, export_apply=True, export_yup=True,
                              export_cameras=False, export_lights=False,
                              export_draco_mesh_compression_enable=False)

if HI and '--noexport' not in argv:
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, 'tractor.blend'))

# ======================================================================
# 预览渲染
# ======================================================================
if RENDER:
    sc = bpy.context.scene
    for eng in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'):
        try:
            sc.render.engine = eng; break
        except Exception:
            pass
    try:
        sc.eevee.taa_render_samples = 48
    except Exception:
        pass
    sc.render.resolution_x, sc.render.resolution_y = 1280, 800
    sc.view_settings.look = 'AgX - Punchy'
    w = bpy.data.worlds.new('w'); sc.world = w
    try:
        w.use_nodes = True
    except Exception:
        pass
    w.node_tree.nodes['Background'].inputs[0].default_value = (0.010, 0.013, 0.022, 1)
    w.node_tree.nodes['Background'].inputs[1].default_value = 1.0
    # 地面
    gm = bpy.data.meshes.new('ground')
    gb = bmesh.new(); bmesh.ops.create_grid(gb, x_segments=1, y_segments=1, size=30); gb.to_mesh(gm); gb.free()
    g = bpy.data.objects.new('ground', gm); sc.collection.objects.link(g)
    gmat = mk_mat('ground', (0.012, 0.012, 0.014), 0.0, 0.45); gm.materials.append(gmat)
    def light(name, typ, energy, col, loc, size=2.0):
        L = bpy.data.lights.new(name, typ); L.energy = energy; L.color = col
        if typ == 'AREA': L.size = size
        o = bpy.data.objects.new(name, L); o.location = loc; sc.collection.objects.link(o)
        c = o.constraints.new('TRACK_TO'); c.target = tgt_e; c.track_axis = 'TRACK_NEGATIVE_Z'; c.up_axis = 'UP_Y'
        return o
    tgt_e = bpy.data.objects.new('tgt', None); tgt_e.location = (1.25, 0, 1.15); sc.collection.objects.link(tgt_e)
    light('key', 'AREA', 1200, (1.0, 0.80, 0.58), (5.0, 4.5, 6.0), 3.0)
    light('fill', 'AREA', 450, (0.55, 0.70, 1.0), (-3.5, -6.0, 3.0), 4.0)
    light('rim', 'AREA', 1200, (0.6, 0.75, 1.0), (-6.0, 3.0, 4.5), 3.0)
    light('fill2', 'AREA', 250, (0.55, 0.70, 1.0), (7.0, -4.0, 2.0), 4.0)
    camd = bpy.data.cameras.new('cam'); cam = bpy.data.objects.new('cam', camd); sc.collection.objects.link(cam)
    sc.camera = cam
    c = cam.constraints.new('TRACK_TO'); c.target = tgt_e; c.track_axis = 'TRACK_NEGATIVE_Z'; c.up_axis = 'UP_Y'
    views = {
        'front': ((7.6, 5.6, 2.6), 50, (1.35, 0, 1.15)),
        'rear': ((-5.6, -6.2, 3.0), 50, (1.2, 0, 1.2)),
        'side': ((1.25, 9.5, 1.35), 50, (1.25, 0, 1.3)),
        'top': ((1.25, -0.001, 12.0), 50, (1.25, 0, 0.0)),
        'close': ((5.2, 2.2, 1.9), 50, (2.6, 0.2, 1.1)),
        'cab': ((2.0, 4.2, 3.1), 45, (0.4, 0.2, 1.9)),
    }
    for v in RENDER.split(','):
        loc, lens, t = views[v]
        cam.location = loc; camd.lens = lens; tgt_e.location = t
        sc.render.filepath = os.path.join(OUT, f'preview{suffix}-{v}.png')
        bpy.ops.render.render(write_still=True)

