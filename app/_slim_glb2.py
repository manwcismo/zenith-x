import bpy, os

SRC = r"C:/zenith/app/_mascot3d.glb"
OUT = r"C:/zenith/app/zx_data/models/mascot.glb"

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=SRC)

# 不减面！之前 Decimate 破坏了 UV，贴图投影错乱（脸部/衣服出现噪点斑驳）。
# 只做两件不破坏 UV 的事：贴图降采样 2048 + 编码转 JPEG。
for img in bpy.data.images:
    try:
        if img.size[0] > 2048 or img.size[1] > 2048:
            img.scale(min(2048, img.size[0]), min(2048, img.size[1]))
        img.file_format = 'JPEG'
    except Exception as e:
        print('tex skip', img.name, e)

verts = sum(len(o.data.vertices) for o in bpy.data.objects if o.type == 'MESH')
mats = len(bpy.data.materials)
texs = [(i.name, tuple(i.size)) for i in bpy.data.images]

os.makedirs(os.path.dirname(OUT), exist_ok=True)
bpy.ops.export_scene.gltf(
    filepath=OUT, export_format='GLB',
    export_apply=True, export_yup=True,
    export_image_format='JPEG',
    export_image_quality=88,
)

print('MASCOT_EXPORT', OUT,
      'verts', verts,
      'size', round(os.path.getsize(OUT) / 1024 / 1024, 2), 'MB',
      'mats', mats, 'texs', texs[:4])
