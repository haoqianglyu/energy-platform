# cars.py / people.py / forklift.py 共用：标签色、几何小工具、收成网格、导出、预览。
# 标签 = (材质, 顶点色)。同一材质里的不同零件靠顶点色区分，网页上少几次绘制。
import bpy, bmesh, math, sys, os
from mathutils import Vector, Matrix

ARGV = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
LOD = ARGV[ARGV.index('--lod') + 1] if '--lod' in ARGV else 'hi'
HI = LOD == 'hi'
OUT = os.path.dirname(os.path.abspath(__file__))
SUF = '' if HI else '-lo'
TAGS, TL, TI, TM, MATS = {}, [], {}, {}, {}

def lin(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]

def start(tags):
    """清空场景，登记标签：{ 标签: (材质名, 顶点色 sRGB) }"""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    TAGS.update(tags); TL.extend(tags); TI.update({t: i for i, t in enumerate(TL)})
    TM.update({t: bpy.data.materials.new('tag-' + t) for t in TL})
    for name in dict.fromkeys(m for m, _ in tags.values()):   # 真材质网页里自己建，这里只为导出名字和预览
        m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; p = nt.nodes['Principled BSDF']
        p.inputs['Roughness'].default_value = .08 if name == 'glass' else .5
        a = nt.nodes.new('ShaderNodeVertexColor'); a.layer_name = 'Color'; nt.links.new(a.outputs['Color'], p.inputs['Base Color']); MATS[name] = m

def put(dst, src, tag=None, M=None):
    if M is not None: src.transform(M)
    bmesh.ops.recalc_face_normals(src, faces=src.faces[:])
    src.verts.index_update()
    vm = [dst.verts.new(v.co) for v in src.verts]
    for f in src.faces:
        nf = dst.faces.new([vm[v.index] for v in f.verts]); nf.smooth = True
        nf.material_index = TI[tag] if tag else f.material_index
    src.free()

def rbox(dst, tag, x0, x1, y0, y1, z0, z1, bev=0.0):
    b = bmesh.new(); bmesh.ops.create_cube(b, size=1.0)
    bmesh.ops.scale(b, vec=(x1 - x0, y1 - y0, z1 - z0), verts=b.verts)
    if bev and HI: bmesh.ops.bevel(b, geom=b.edges[:], offset=bev, segments=1, affect='EDGES', clamp_overlap=True)
    put(dst, b, tag, Matrix.Translation(((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)))

def lathe(dst, tag, prof, cx, cy, cz, side, seg):
    """绕 Y 轴旋转的轮廓 [(半径, 朝外的偏移)]，side = ±1 朝哪一侧"""
    b = bmesh.new(); R = []
    for j in range(seg):
        a = 2 * math.pi * j / seg
        R.append([b.verts.new((cx + r * math.cos(a), cy + side * o, cz + r * math.sin(a))) for r, o in prof])
    for j in range(seg):
        A, B = R[j], R[(j + 1) % seg]
        for i in range(len(prof) - 1): b.faces.new((A[i], A[i + 1], B[i + 1], B[i]))
    b.faces.new([r[-1] for r in R])
    put(dst, b, tag)

def bool_cut(bm, cutters):
    """车身减掉轮拱（切出来的面是黑色内衬）"""
    def obj(b, n):
        me = bpy.data.meshes.new(n); b.to_mesh(me); b.free()
        for t in TL: me.materials.append(TM[t])
        o = bpy.data.objects.new(n, me); bpy.context.scene.collection.objects.link(o); return o
    oa, ob = obj(bm, 'a'), obj(cutters, 'b')
    m = oa.modifiers.new('b', 'BOOLEAN'); m.operation = 'DIFFERENCE'; m.object = ob; m.solver = 'EXACT'
    out = bmesh.new(); out.from_mesh(oa.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh())
    bpy.data.objects.remove(oa); bpy.data.objects.remove(ob)
    return out
def finish(name, bm, budget, sharp=34):
    """合并重点、三角化、写顶点色；超面数预算就失败"""
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.0004)
    bmesh.ops.dissolve_degenerate(bm, dist=0.0005, edges=bm.edges[:])
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    names = list(MATS); tags = [TL[f.material_index] for f in bm.faces]
    for f, t in zip(bm.faces, tags): f.material_index = names.index(TAGS[t][0])
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    for m in names: me.materials.append(MATS[m])
    col = me.color_attributes.new('Color', 'FLOAT_COLOR', 'CORNER')
    for p, t in zip(me.polygons, tags):
        for li in p.loop_indices: col.data[li].color = (*lin(TAGS[t][1]), 1)
    me.color_attributes.active_color = col
    me.set_sharp_from_angle(angle=math.radians(sharp))
    o = bpy.data.objects.new(name, me); bpy.context.scene.collection.objects.link(o)
    n = len(me.polygons); print('LOD', LOD, name, 'TRIS', n, 'DIM', [round(v, 2) for v in o.dimensions])
    if n > budget: sys.exit(f'超预算：{name} {n} > {budget}')
    return o

def export(objs, name):
    if '--noexport' in ARGV: return
    bpy.ops.object.select_all(action='DESELECT')
    for o in objs: o.select_set(True)
    bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, f'{name}{SUF}.glb'), export_format='GLB', use_selection=True, export_yup=True, export_morph_normal=True, export_animations=False,
                              export_texcoords=False, export_vertex_color='ACTIVE', export_cameras=False, export_lights=False)

def preview(name, views, look, lens=42):
    """--render：日光下的灰底预览；views = { 名字: 相机位置 }"""
    if '--render' not in ARGV: return
    sc = bpy.context.scene; sc.render.engine = 'BLENDER_EEVEE'; sc.render.resolution_x, sc.render.resolution_y = 1500, 900; sc.eevee.taa_render_samples = 32
    w = bpy.data.worlds.new('w'); sc.world = w; w.use_nodes = True; w.node_tree.nodes['Background'].inputs[0].default_value = (.25, .28, .34, 1); w.node_tree.nodes['Background'].inputs[1].default_value = .7
    gm = bpy.data.meshes.new('g'); b = bmesh.new(); bmesh.ops.create_grid(b, size=40); b.to_mesh(gm); b.free(); sc.collection.objects.link(bpy.data.objects.new('g', gm))
    L = bpy.data.lights.new('s', 'SUN'); L.energy = 3; lo = bpy.data.objects.new('s', L); lo.rotation_euler = (.6, .3, .5); sc.collection.objects.link(lo)
    cd = bpy.data.cameras.new('c'); cd.lens = lens; cam = bpy.data.objects.new('c', cd); sc.collection.objects.link(cam); sc.camera = cam
    for nm, loc in views.items():
        cam.location = loc; cam.rotation_euler = (Vector(look) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
        sc.render.filepath = os.path.join(OUT, f'preview-{name}{SUF}-{nm}.png'); bpy.ops.render.render(write_still=True)
