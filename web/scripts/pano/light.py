# 车间地坪的烘焙光：顶灯的光池 + 设备挡光的软影 + 贴地的暗角，按工段各出一张（挪了哪段只重烘哪段）。
# 用法: node plan.mjs weld > /tmp/plan.json
#       Blender -b -P light.py -- /tmp/plan.json ../../public/pano/shop.glb ../../public/pano [工段 id …]
# 坐标: 网页的 (x, z) = Blender 的 (x, -y)。输出 light-<工段 id>.webp，每米 PX 像素，左上角 = 工段的 (x0, z0)。
import bpy, json, math, sys
PLAN, GLB, OUT, *ONLY = sys.argv[sys.argv.index('--') + 1:]
PX, LAMP_H, HALL = 8, 9.3, 23
d = json.load(open(PLAN)); bpy.ops.wm.read_factory_settings(use_empty=True); bpy.ops.import_scene.gltf(filepath=GLB)
src = {o.name: o for o in bpy.data.objects}; sc = bpy.context.scene; col = sc.collection
for m in bpy.data.materials:   # 玻璃板透光；发光件不发光（网页里另外画）
    m.use_nodes = True; nt = m.node_tree; p = nt.nodes.get('Principled BSDF')
    if p and m.name == 'glass': p.inputs['Transmission Weight'].default_value = .8; p.inputs['Roughness'].default_value = .6
def place(mesh, x, y, z, r):
    o = bpy.data.objects.new(mesh.name, mesh); o.location = (x, -z, y); o.rotation_euler = (0, 0, r); col.objects.link(o)
for o in src.values(): o.hide_render = True
for s in d['sections']:
    for k, L in s['items'].items():
        for p in L:
            if k == 'robot':
                for n, (dx, h) in {'robot0': (0, 0), 'robot1': (0, .95), 'robot2': (0, 1.35), 'robot3': (0, 2.2)}.items(): place(src[n].data, p['x'], h, p['z'], p['r'] - math.pi / 2)
            else: place(src[k].data, p['x'], p['y'], p['z'], p['r'])
def mat(name, c):
    m = bpy.data.materials.new(name); m.use_nodes = True; b = m.node_tree.nodes['Principled BSDF']; b.inputs['Base Color'].default_value = (c, c, c, 1); b.inputs['Roughness'].default_value = 1; b.inputs['Specular IOR Level'].default_value = 0; return m
x0, x1 = d['sections'][0]['rect'][:2]; z0, z1 = min(s['rect'][2] for s in d['sections']), max(s['rect'][3] for s in d['sections']); wall = mat('wall', .5)
for x in (x0, x1):
    me = bpy.data.meshes.new('wall'); me.from_pydata([(x, -z0, 0), (x, -z1, 0), (x, -z1, 10), (x, -z0, 10)], [], [(0, 1, 2, 3)]); me.materials.append(wall); col.objects.link(bpy.data.objects.new('wall', me))
L = bpy.data.lights.new('lamp', 'AREA'); L.shape = 'RECTANGLE'; L.size, L.size_y, L.energy, L.color = .4, 1.3, 330, (1, .955, .88); L.spread = math.radians(95)
n = round((x1 - x0) / HALL)
for h in range(n):
    for k in (.22, .5, .78):
        for i, z in enumerate(d['bays']):
            if k == .5 and i % 2: continue   # 通道上隔一个柱距一盏，光池才分得开
            o = bpy.data.objects.new('lamp', L); o.location = (x0 + (h + k) * (x1 - x0) / n, -z, LAMP_H); col.objects.link(o)
w = bpy.data.worlds.new('w'); sc.world = w; w.use_nodes = True; w.node_tree.nodes['Background'].inputs[0].default_value = (.35, .42, .55, 1); w.node_tree.nodes['Background'].inputs[1].default_value = .12
sc.render.engine = 'CYCLES'; sc.cycles.samples = 192; sc.cycles.max_bounces = 3
pr = bpy.context.preferences.addons['cycles'].preferences
try: pr.compute_device_type = 'METAL'; pr.get_devices(); [setattr(v, 'use', True) for v in pr.devices]; sc.cycles.device = 'GPU'
except Exception as e: print('用 CPU：', e)
floor = mat('floor', .35); nt = floor.node_tree
for s in d['sections']:
    if ONLY and s['id'] not in ONLY: continue
    a, b, c, e = s['rect']; W, H = round((b - a) * PX), round((e - c) * PX)
    me = bpy.data.meshes.new('floor'); me.from_pydata([(a, -e, 0), (b, -e, 0), (b, -c, 0), (a, -c, 0)], [], [(0, 1, 2, 3)]); uv = me.uv_layers.new(name='uv')
    for i, q in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))): uv.data[i].uv = q
    me.materials.append(floor); o = bpy.data.objects.new('floor', me); col.objects.link(o)
    im = bpy.data.images.new(s['id'], W, H, float_buffer=True); t = nt.nodes.new('ShaderNodeTexImage'); t.image = im; nt.nodes.active = t
    bpy.ops.object.select_all(action='DESELECT'); o.select_set(True); bpy.context.view_layer.objects.active = o
    bpy.ops.object.bake(type='DIFFUSE', pass_filter={'DIRECT', 'INDIRECT'}, margin=0)
    px = list(im.pixels); lum = sorted(px[0::4]); print(s['id'], W, H, '暗 / 中 / 亮', [round(lum[int(len(lum) * q)], 3) for q in (.02, .5, .98)])
    K = .5 / 1.0   # 固定曝光：各工段亮度一致，接缝处才对得上
    out = bpy.data.images.new(s['id'] + '-o', W, H); out.colorspace_settings.name = 'sRGB'
    enc = lambda v: 12.92 * v if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055
    out.pixels = [1 if i % 4 == 3 else enc(min(1, v * K)) for i, v in enumerate(px)]
    out.filepath_raw = f"{OUT}/light-{s['id']}.webp"; out.file_format = 'WEBP'; sc.render.image_settings.quality = 88; out.save()
    nt.nodes.remove(t); bpy.data.objects.remove(o)
