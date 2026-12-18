# 2.5 吨平衡重叉车——Blender 程序化建模 + 导出 GLB + 预览
# 用法: Blender -b -P forklift.py -- --lod hi|lo [--render] [--noexport]
# 坐标: Blender Z 向上, 货叉朝 +X, 原点在车身正中的地面。2 个材质: body（顶点色分零件）、light（灯）。驾驶员另用 people 的坐姿。
import bmesh, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kit import HI, Matrix, Vector, start, put, rbox, lathe, finish, export, preview

BUDGET = 3500 if HI else 1100   # 三角形上限（tests/pano-people.vitest.js 查同样的数）
start({
    'paint': ('body', 'd08a12'), 'dark': ('body', '24272b'), 'tire': ('body', '141516'), 'rim': ('body', 'b9bcbe'), 'steel': ('body', '5d646b'), 'fork': ('body', '2e3236'),
    'seat': ('body', '1b1c1f'), 'grey': ('body', '6d747a'), 'lamp': ('light', 'fff0d8'), 'tail': ('light', 'ff2a1a'), 'beacon': ('light', 'ff9a1a'),
})

def side(dst, tag, pts, w, bev=.03):
    """侧面轮廓 (x, z) 沿 Y 挤出，宽 w"""
    b = bmesh.new(); A, B = ([b.verts.new((x, y, z)) for x, z in pts] for y in (-w / 2, w / 2)); n = len(pts)
    b.faces.new(A); b.faces.new(B[::-1])
    for i in range(n): b.faces.new((A[i], A[(i + 1) % n], B[(i + 1) % n], B[i]))
    bmesh.ops.recalc_face_normals(b, faces=b.faces[:])
    if HI: bmesh.ops.bevel(b, geom=b.edges[:], offset=bev, segments=2, affect='EDGES', clamp_overlap=True)
    put(dst, b, tag)

def rod(dst, tag, p, q, r, seg=8):
    p, q = Vector(p), Vector(q); d = q - p; b = bmesh.new()
    bmesh.ops.create_cone(b, cap_ends=True, segments=seg if HI else 4, radius1=r, radius2=r, depth=d.length)
    put(dst, b, tag, Matrix.Translation((p + q) / 2) @ d.to_track_quat('Z', 'Y').to_matrix().to_4x4())

def wheel(dst, x, y, R, w):
    s = 1 if y > 0 else -1
    lathe(dst, 'tire', [(R * .5, -w), (R - .03, -w), (R, -w + .03), (R, -.03), (R - .03, 0), (R * .62, 0), (R * .6, -.05)] if HI else [(R, -w), (R, 0), (R * .6, 0), (R * .6, -.04)], x, y, R, s, 20 if HI else 10)
    lathe(dst, 'rim', [(R * .6, -.045), (R * .25, -.02), (R * .2, .0)] if HI else [(R * .6, -.03), (R * .2, -.02)], x, y, R, s, 12 if HI else 8)

def forklift():
    bm = bmesh.new()
    side(bm, 'dark', [(-1.2, .32), (-1.24, .95), (-1.1, 1.08), (-.62, 1.06), (-.62, .24), (-1.05, .24)], 1.08, .06)    # 配重
    side(bm, 'paint', [(-.72, .2), (-.72, .88), (-.2, .88), (-.12, .46), (.5, .44), (.62, .92), (.8, .92), (.86, .44), (.86, .22)], 1.0)   # 车身：发动机罩、脚踏、前围
    side(bm, 'seat', [(-.62, .88), (-.64, .98), (-.1, .98), (-.08, .88)], .52, .03); side(bm, 'seat', [(-.66, .95), (-.78, 1.42), (-.66, 1.44), (-.5, .97)], .48, .04)   # 座椅
    rbox(bm, 'dark', -.12, .55, -.46, .46, .445, .46)                                                                  # 脚垫
    rod(bm, 'dark', (.66, 0, .9), (.4, 0, 1.2), .022)                                                                  # 方向盘
    b = bmesh.new(); n = 16 if HI else 8; R = [[b.verts.new(((.17 + .016 * math.cos(p)) * math.cos(a), (.17 + .016 * math.cos(p)) * math.sin(a), .016 * math.sin(p))) for p in (0, 2.09, 4.19)] for a in (2 * math.pi * i / n for i in range(n))]
    for i in range(n):
        for k in range(3): b.faces.new((R[i][k], R[(i + 1) % n][k], R[(i + 1) % n][(k + 1) % 3], R[i][(k + 1) % 3]))
    put(bm, b, 'seat', Matrix.Translation((.39, 0, 1.21)) @ Matrix.Rotation(-.7, 4, 'Y'))
    for y in (-.13, -.2): rod(bm, 'dark', (.6, y, .9), (.55, y, 1.12), .012)                                            # 液压操纵杆
    for y in (-.47, .47):                                                                                              # 护顶架
        rod(bm, 'dark', (.74, y, .9), (.42, y, 2.08), .032); rod(bm, 'dark', (-.86, y, 1.05), (-.7, y, 2.08), .032); rod(bm, 'dark', (.42, y, 2.08), (-.7, y, 2.08), .034)
    for i in range(7 if HI else 4): x = -.68 + i * (1.08 / (6 if HI else 3)); rbox(bm, 'dark', x - .02, x + .02, -.47, .47, 2.07, 2.1)
    for y in (-1, 1):                                                                                                  # 门架：外轨、内轨、油缸、链条
        a, c = sorted((y * .34, y * .42)); rbox(bm, 'steel', .98, 1.1, a, c, .1, 2.12, .01)
        a, c = sorted((y * .26, y * .33)); rbox(bm, 'fork', 1.0, 1.1, a, c, .14, 2.02, .01)
        rod(bm, 'rim', (1.0, y * .2, .2), (1.0, y * .2, 1.6), .028); rod(bm, 'steel', (.7, y * .4, .5), (1.0, y * .4, .85), .03)
        a, c = sorted((y * .2, y * .33)); rbox(bm, 'fork', 1.16, 1.2, a, c, .1, .62); rbox(bm, 'fork', 1.16, 2.2, a, c, .08, .115)                    # 货叉
        rbox(bm, 'lamp', .78, .86, *sorted((y * .4, y * .5)), 1.3, 1.38); rbox(bm, 'tail', -1.26, -1.2, *sorted((y * .36, y * .46)), .84, .9)
        rod(bm, 'dark', (.66, y * .45, 1.18), (.8, y * .45, 1.32), .015)
        wheel(bm, .62, y * .58, .33, .22); wheel(bm, -.82, y * .54, .26, .18)
    for z in (.18, 1.15, 2.06): rbox(bm, 'steel', .99, 1.09, -.42, .42, z, z + .08)
    for z in (.24, .54): rbox(bm, 'fork', 1.1, 1.16, -.5, .5, z, z + .09, .01)                                          # 叉架 + 挡货架
    for y in ([-.48, -.24, 0, .24, .48] if HI else [-.48, 0, .48]): rbox(bm, 'fork', 1.11, 1.14, y - .015, y + .015, .6, 1.2)
    rbox(bm, 'fork', 1.11, 1.14, -.5, .5, 1.18, 1.22)
    rod(bm, 'beacon', (-.62, .3, 2.1), (-.62, .3, 2.2), .05); rbox(bm, 'grey', -1.0, -.75, -.3, .3, 1.07, 1.1)         # 警示灯、罩盖
    for y in (-1, 1): rbox(bm, 'dark', -.6, .5, *sorted((y * .5, y * .512)), .62, .7)                     # 侧面黑条
    return bm

bm = forklift(); bmesh.ops.scale(bm, vec=(1.08, 1.08, 1.06), verts=bm.verts)   # 整体放到 2.5 吨叉车的尺寸
o = finish('forklift', bm, BUDGET, sharp=32)
export([o], 'forklift')
preview('forklift', {'front': (4.6, 3.6, 2.6), 'rear': (-4.6, 3.4, 2.4)}, (.35, 0, 1.0), lens=50)
