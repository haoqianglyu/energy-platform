# 路上和停车场的车：轿车、SUV、商务车、厢式货车——Blender 程序化建模 + 导出 GLB + 预览
# 用法: Blender -b -P cars.py -- --lod hi|lo [--render] [--noexport]
# 坐标: Blender Z 向上, 车头 +X, 原点在车身正中的地面。一个 GLB 四个节点, 每台 4 个材质:
#   paint（网页按台染色）、glass、trim（轮胎/轮辋/黑塑料/车牌, 顶点色区分）、light（前灯白、尾灯红, 顶点色区分）
# 车身是沿 X 的一圈圈截面放样; 截面从底盘中线绕到车顶中线, 玻璃、车灯、门缝按「第几段 × 第几圈」指定材质。
import bmesh, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kit import HI, TI, MATS, Matrix, start, put, rbox, lathe, bool_cut, finish, export, preview

BUDGET = 4500 if HI else 1300   # 每台三角形上限（tests/pano-cars.vitest.js 查同样的数）
start({
    'paint': ('paint', 'ffffff'), 'glass': ('glass', 'ffffff'), 'black': ('trim', '17181a'), 'tire': ('trim', '141516'),
    'rim': ('trim', '8d9296' if HI else '6f7478'), 'chrome': ('trim', 'b4b9bd'), 'plate': ('trim', '1b3a78'), 'box': ('trim', 'a9adb0'), 'stripe': ('trim', '34557f'), 'edge': ('trim', '565b61'), 'under': ('trim', '0c0d0e'),
    'head': ('light', 'fff4e0'), 'tail': ('light', 'ff1c12'),
})

def wheel(dst, x, y, R, w):
    """y = 轮胎外侧面的位置（带正负号）"""
    s = 1 if y > 0 else -1; rr = R * 0.66
    if not HI:
        lathe(dst, 'tire', [(R, -w), (R, 0), (rr, 0.0), (rr, -0.06)], x, y, R, s, 10)
        lathe(dst, 'rim', [(rr, -0.01), (rr * 0.3, -0.03)], x, y, R, s, 8); return
    lathe(dst, 'tire', [(R * 0.6, -w), (R - 0.03, -w), (R, -w + 0.03), (R, -0.03), (R - 0.03, 0), (rr, -0.004), (rr * 0.98, -0.07)], x, y, R, s, 22)
    lathe(dst, 'black', [(rr, -0.07), (rr * 0.2, -0.065)], x, y, R, s, 16)
    for k in range(5):                       # 五辐轮辋
        a = 2 * math.pi * k / 5 + 0.3; b = bmesh.new(); bmesh.ops.create_cube(b, size=1.0)
        bmesh.ops.scale(b, vec=(rr * 0.86, 0.03, rr * 0.3), verts=b.verts)
        put(dst, b, 'rim', Matrix.Translation((x, y - s * 0.03, R)) @ Matrix.Rotation(a, 4, 'Y') @ Matrix.Translation((rr * 0.52, 0, 0)))
    lathe(dst, 'rim', [(rr * 0.28, -0.05), (rr * 0.26, -0.005), (rr * 0.1, 0.0)], x, y, R, s, 10)
    ring = bmesh.new(); R0 = []
    for j in range(22):
        a = 2 * math.pi * j / 22; R0.append([ring.verts.new((x + r * math.cos(a), y + s * o, R + r * math.sin(a))) for r, o in ((rr, 0.0), (rr * 0.9, -0.01), (rr * 0.9, -0.05))])
    for j in range(22):
        A, B = R0[j], R0[(j + 1) % 22]
        for i in range(2): ring.faces.new((A[i], A[i + 1], B[i + 1], B[i]))
    put(dst, ring, 'rim')

# ---------------- 车身放样 ----------------
def half_ring(s):
    """半边截面：(y, z) 从底盘中线到车顶中线。s = (zb 底, belt 腰线, top 顶, w 半宽, wt 车顶半宽)"""
    zb, belt, top, w, wt = s; h = belt - zb; g = top - belt
    p = [(0, zb), (.86 * w, zb), (.97 * w, zb + .2 * h), (w, zb + .55 * h), (.985 * w, belt - .27 * h), (.935 * w, belt),
         (.90 * w, belt + min(.03, g * .3)), (wt, top - min(.075, g * .4)), (.87 * wt, top - min(.022, g * .15)), (.45 * wt, top - .004), (0, top)]
    return p if HI else [p[i] for i in (0, 1, 3, 5, 6, 7, 8, 10)]
BAND = list(range(10)) if HI else [0, 2, 4, 5, 6, 7, 8]   # 每段对应高模里的第几段

def loft(keys, tag_of, extra=()):
    """keys: [(x, zb, belt, top, w, wt)] 从前到后; tag_of(x 中点, 段号) → 标签; extra: 多插几圈的 x（门缝、立柱）"""
    xs = [k[0] for k in keys]
    def at(x):
        for a, b in zip(keys, keys[1:]):
            if a[0] >= x >= b[0]:
                t = (a[0] - x) / (a[0] - b[0]); return [a[i] + (b[i] - a[i]) * t for i in range(1, 6)]
    allx = sorted({round(x, 4) for x in [*xs, *extra]}, reverse=True)
    bm = bmesh.new(); rings = []
    for x in allx:
        h = half_ring(at(x)); full = h + [(-y, z) for y, z in h[-2:0:-1]]
        rings.append([bm.verts.new((x, y, z)) for y, z in full])
    n, P = len(half_ring(at(allx[0]))), len(rings[0])
    for j in range(len(rings) - 1):
        xm = (allx[j] + allx[j + 1]) / 2
        for i in range(P):
            b = BAND[i if i < n - 1 else P - 1 - i]; i2 = (i + 1) % P
            f = bm.faces.new((rings[j][i], rings[j + 1][i], rings[j + 1][i2], rings[j][i2])); f.material_index = TI[tag_of(xm, b)]
    for r, t in ((rings[0], 'paint'), (rings[-1], 'paint')): bm.faces.new(r).material_index = TI[t]
    return bm

def smooth_keys(keys, hard):
    """高模：车头、车尾、车顶的圈之间再插一圈（Catmull-Rom）；hard 里的 x 区间保持直线（挡风玻璃、后窗）"""
    if not HI: return keys
    out = []
    for i, k in enumerate(keys):
        out.append(k)
        if i + 1 == len(keys): break
        n = keys[i + 1]; xm = (k[0] + n[0]) / 2
        if any(a >= xm >= b for a, b in hard) or k[0] - n[0] < 0.1: continue
        p, q = keys[max(0, i - 1)], keys[min(len(keys) - 1, i + 2)]
        out.append((xm, *[(9 * (k[j] + n[j]) - p[j] - q[j]) / 16 for j in range(1, 6)]))
    return out

def car(spec):
    bm = bmesh.new(); s = spec; G = s['glass']; seam = 0.014
    doors = s['doors'] if HI else []
    def tag(x, b):
        if b == 0: return 'under'
        if any(abs(x - d) < seam for d in doors) and 1 <= b <= 5: return 'black'
        if b == 4 and x > s['head']: return 'head'
        if b == 4 and x < s['tail']: return 'tail'
        if b == 6 and any(a > x > c for a, c in s['side']): return 'glass'
        if b == 6 and G[0][0] > x > G[1][1]: return 'black'            # 立柱
        if b in (8, 9) and any(a > x > c for a, c in G): return 'glass'
        if b in (8, 9) and s.get('sun') and s['sun'][0] > x > s['sun'][1]: return 'glass'  # 天窗
        return 'paint'
    extra = [x for a in s['side'] for x in a] + [x for d in doors for x in (d - seam / 2, d + seam / 2)] + [s['head'], s['tail']] + [x for x in s.get('sun', ())]
    body = loft(smooth_keys(s['keys'], G), tag, extra)
    W, R = s['W'] / 2, s['R']
    cut = bmesh.new()
    for x in s['axles']:
        for y in (-1, 1):
            c = bmesh.new(); bmesh.ops.create_cone(c, cap_ends=True, segments=20 if HI else 10, radius1=R + .055, radius2=R + .055, depth=.5)
            put(cut, c, 'under', Matrix.Translation((x, y * (W + .02), R + .01)) @ Matrix.Rotation(math.pi / 2, 4, 'X'))
    put(bm, bool_cut(body, cut))
    for x in s['axles']:
        for y in (-1, 1): wheel(bm, x, y * (W - .035), R, .22)
    xf, xr = s['keys'][0][0], s['keys'][-1][0]; nose, nb = s['keys'][0], s['keys'][-1]
    zl, zh = nose[1], nose[2]
    rbox(bm, 'black', xf - .12, xf + .012, -nose[4] * .82, nose[4] * .82, zl + (zh - zl) * .42, zl + (zh - zl) * .92, .01)  # 中网
    rbox(bm, 'black', xf - .2, xf - .015, -W * .62, W * .62, nose[1] - .05, nose[1] + .03)                                       # 下进气口
    rbox(bm, 'plate', xf, xf + .022, -.22, .22, zl + (zh - zl) * .12, zl + (zh - zl) * .12 + .13)
    zt = nb[1] + (nb[2] - nb[1]) * .45
    rbox(bm, 'plate', xr - .02, xr + .01, -.22, .22, zt - .07, zt + .07)
    rbox(bm, 'black', xr + .02, xr + .2, -W * .62, W * .62, .22, .34)                                        # 后保险杠下沿
    mx = G[0][0] - .2
    for y in ((-1, 1) if HI else ()):
            z = s['mz']; a, b = sorted((y * (W - .05), y * (W + .13))); rbox(bm, 'black', mx - .1, mx, a, b, z, z + .12, .025)
            for d in s['handles']: a, b = sorted((y * (W - .012), y * (W + .012))); rbox(bm, 'chrome', d - .09, d + .09, a, b, s['hz'], s['hz'] + .03)
            if s.get('rails'): a, b = sorted((y * s['rails'], y * (s['rails'] + .04))); rbox(bm, 'chrome', -1.75, .0, a, b, s['H'] - .01, s['H'] + .03)
    return bm

SPECS = {
    'sedan': dict(W=1.82, H=1.45, R=.33, axles=(1.38, -1.37), head=2.02, tail=-2.06, mz=.93, hz=.8, handles=(.0, -1.0), doors=(.92, -.1, -1.1),
        glass=[(.98, .12), (-1.22, -1.86)], side=[(.78, -.12), (-.2, -1.42)],
        keys=[(2.35, .30, .56, .60, .66, .50), (2.29, .22, .62, .67, .78, .62), (2.12, .19, .69, .76, .86, .70), (1.8, .18, .77, .85, .90, .76), (1.38, .18, .83, .92, .91, .78), (.98, .18, .88, .98, .91, .78),
              (.12, .18, .92, 1.405, .91, .60), (-.3, .18, .93, 1.45, .91, .60), (-.8, .18, .94, 1.44, .91, .59), (-1.22, .18, .95, 1.385, .91, .58), (-1.86, .19, .96, 1.07, .90, .69), (-2.12, .22, .95, 1.03, .87, .68), (-2.29, .28, .90, .97, .80, .62), (-2.35, .38, .82, .87, .70, .54)]),
    'suv': dict(W=1.88, H=1.69, R=.37, axles=(1.36, -1.36), head=1.98, tail=-2.08, mz=1.1, hz=.95, handles=(.0, -1.0), doors=(.9, -.12, -1.15), rails=.6, sun=(-.1, -1.1),
        glass=[(1.0, .28), (-1.93, -2.2)], side=[(.82, -.14), (-.22, -1.18), (-1.27, -1.82)],
        keys=[(2.3, .34, .70, .76, .72, .56), (2.25, .26, .80, .87, .83, .68), (2.1, .23, .88, .95, .90, .76), (1.8, .22, .94, 1.02, .93, .80), (1.36, .22, .98, 1.07, .94, .81), (1.0, .22, 1.01, 1.12, .94, .81),
              (.28, .22, 1.05, 1.61, .94, .65), (-.2, .22, 1.06, 1.68, .94, .65), (-1.1, .22, 1.08, 1.68, .94, .64), (-1.93, .22, 1.10, 1.60, .93, .62), (-2.2, .25, 1.08, 1.16, .90, .72), (-2.27, .30, 1.0, 1.06, .85, .68), (-2.31, .4, .9, .95, .76, .6)]),
    'mpv': dict(W=1.86, H=1.8, R=.35, axles=(1.52, -1.5), head=2.1, tail=-2.28, mz=1.05, hz=.92, handles=(.1, -.5), doors=(1.1, .05, -1.15),
        glass=[(1.45, .55), (-2.2, -2.42)], side=[(1.15, .06), (-.04, -1.12), (-1.2, -2.08)],
        keys=[(2.5, .30, .64, .70, .70, .54), (2.44, .22, .74, .80, .82, .66), (2.25, .20, .83, .90, .89, .74), (1.9, .19, .91, .99, .92, .79), (1.45, .19, .98, 1.08, .93, .80),
              (.55, .19, 1.02, 1.70, .93, .68), (.05, .19, 1.03, 1.79, .93, .70), (-1.2, .19, 1.04, 1.8, .93, .70), (-2.2, .20, 1.05, 1.74, .92, .68), (-2.42, .24, 1.03, 1.12, .90, .76), (-2.47, .30, .98, 1.04, .86, .72), (-2.5, .4, .9, .95, .78, .62)]),
}

def box_truck():
    """4.2 米厢式货车：平头驾驶室 + 白色货箱 + 大梁"""
    bm = bmesh.new()
    keys = [(3.0, .42, 1.12, 1.18, .88, .80), (2.95, .36, 1.18, 1.28, .95, .86), (2.82, .34, 1.22, 2.0, .98, .84), (2.66, .34, 1.22, 2.12, .99, .84), (1.6, .34, 1.22, 2.14, .99, .84), (1.46, .36, 1.22, 2.1, .97, .82)]
    def tag(x, b):
        if b == 0: return 'under'
        if b == 6 and 2.66 > x > 1.78: return 'glass'
        if b in (8, 9) and 2.95 > x > 2.66: return 'glass'
        if b == 4 and x > 2.9: return 'head'
        return 'paint'
    body = loft(keys, tag, (1.78, 2.9)); R = .39
    cut = bmesh.new(); c = bmesh.new(); bmesh.ops.create_cone(c, cap_ends=True, segments=20 if HI else 10, radius1=R + .07, radius2=R + .07, depth=3)
    put(cut, c, 'under', Matrix.Translation((2.15, 0, R + .02)) @ Matrix.Rotation(math.pi / 2, 4, 'X')); put(bm, bool_cut(body, cut))
    rbox(bm, 'black', 2.96, 3.03, -.75, .75, .66, .86, .01); rbox(bm, 'black', 2.94, 3.04, -.96, .96, .36, .56, .03); rbox(bm, 'plate', 3.04, 3.055, -.22, .22, .40, .53)
    rbox(bm, 'box', -3.0, 1.34, -1.05, 1.05, .98, 2.95, .03)
    for y in (-1, 1):                                   # 侧面：色带、上下包边、立筋
        a, b = sorted((y * 1.04, y * 1.056)); rbox(bm, 'stripe', -2.95, 1.3, a, b, 1.62, 2.12)
        a, b = sorted((y * 1.0, y * 1.066))
        for z in (.97, 2.9): rbox(bm, 'edge', -3.01, 1.35, a, b, z, z + .07)
        for x in ([-3.0, -1.9, -.8, .3, 1.32] if HI else [-3.0, 1.32]): rbox(bm, 'edge', x - .03, x + .03, a, b, .98, 2.95)
        if HI:
            for d in (.12, .62): a, b = sorted((y * d, y * (d + .035))); rbox(bm, 'chrome', -3.05, -3.0, a, b, 1.02, 2.88)   # 尾门锁杆
            a, b = sorted((y * .72, y * 1.03)); rbox(bm, 'black', -2.5, -2.46, a, b, .2, .9)                              # 挡泥板
    rbox(bm, 'black', -3.0, 1.6, -.42, .42, .62, .98); rbox(bm, 'black', -3.04, -2.94, -1.0, 1.0, .5, .62); rbox(bm, 'chrome', -3.012, -2.99, -.02, .02, 1.0, 2.92)
    for y in (-1, 1):
        a, b = sorted((y * .72, y * .98)); rbox(bm, 'tail', -3.06, -2.98, a, b, .68, .82); rbox(bm, 'plate', -3.06, -3.0, -.22, .22, .66, .79) if y > 0 else None
        a, b = sorted((y * .5, y * 1.0)); rbox(bm, 'black', .2, 1.1, a, b, .45, .9, .03)          # 油箱 / 电瓶箱
        a, b = sorted((y * 1.0, y * 1.2)); rbox(bm, 'black', 2.6, 2.7, a, b, 1.45, 1.85, .02)      # 后视镜
        wheel(bm, 2.15, y * .97, R, .24); wheel(bm, -1.75, y * 1.0, R, .5)
    return bm

objs = [finish(k, car(s), BUDGET) for k, s in SPECS.items()] + [finish('truck', box_truck(), BUDGET)]
export(objs, 'cars')
for i, o in enumerate(objs): o.location = ((i % 2) * 7 - 3.5, (i // 2) * -4.2 + 1.5, 0)
preview('cars', {'front': (11, 9, 5.5), 'rear': (-11, -10, 5), 'side': (0, 17, 3)}, (0, -.6, .7))
