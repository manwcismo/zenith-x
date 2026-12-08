# ZENITH-X 3D 模型优化与验收报告

生成时间：2026-11-07 21:50:38

## 结论

- 已解析 `C:/3dmodles` 下 28 个参考压缩包，提取出 33 个可读 Blender 工程、1 个 VRM、2 个 GLB、8 个 glTF 分件和 1 个可解析 PMX；另有若干空/占位 PMX 未采用。
- 参考工程只做只读结构分析，未把任何第三方模型部件、贴图或脚本复制进 Zenith。
- 已为 `C:/zenith/app/zx_data/models` 中全部 19 个正式 GLB 生成同结构优化副本。
- 19/19 通过 Blender 4.5 回读；回读后的 meshes / armatures / bones / actions / 包围盒与原版一致。
- 19/19 的优化前后渲染帧逐像素一致（最大差异 0/255）。
- 当前页面已切换到 `mascot_eyes_v29_opt.glb`；原 `mascot_eyes_v29.glb` 未覆盖，页面修改有备份。

## 采用的参考方案

1. **语义部件命名**：保留并扩展 `Face / EyeBall / Iris / Lid / Lash / PartT*` 命名，不做破坏性改名。
2. **赛璐璐/无金属体系**：参考 VRM 常用 metallic 0、roughness 0.8~0.9，glTF 游戏件常用 metallic 0.1、roughness 0.5。为避免改变 PBR 预览，本次不覆写原缺失参数，只补充元数据。
3. **极薄描边壳层**：参考件常用 0.0005~0.004 的 solidify 厚度。Zenith 的 `PartTdddd` 方案保留，并把换算厚度写入 `extras.zxOutlineThickness`。
4. **轻量网格与干净缓冲区**：焊接全属性完全一致的重复顶点；移除未引用访问器与越界残留；合并重叠 bufferView；无损重压缩 PNG。
5. **蒙皮与动画一致性**：保留 25 根骨骼、`blink / idle / talk` 动作、反向绑定矩阵和通道；权重归一化仅在发现异常时写入。

## 通用修改项

- 全属性完全一致的重复顶点焊接，索引同步重映射。
- 蒙皮权重归一化（仅在非 1.0 求和时修改）。
- 法线归一化（仅在长度异常时修改）。
- 未引用访问器清理，含越界残留访问器清零。
- bufferView 区间合并压缩，不复制共享/重叠数据。
- PNG 无损重压缩；JPEG 原字节保留。
- 材质新增 `zxRegion`（head/torso/legs）与 PartT 的 `zxOutlineThickness`。
- `asset.extras.ZX_OPTIMIZER` 记录来源哈希、方案与修改清单。
- 不改节点名、网格名、材质名、骨骼名、动画名、层级和 PBR 默认参数。

## 每个模型的实际修改

### mascot.glb → mascot_opt.glb

- 体积：4.26 MiB → 4.27 MiB（+0.0%）
- 网格：vertices 68070 → 68070，triangles 79996 → 79996
- 结构：nodes 1 → 1，meshes 1 → 1，materials 1 → 1，images 3 → 3
- 骨骼/动作：skins 0 → 0，joints 0 → 0，clips [] → []
- Blender 回读：meshes 1 → 1，bones 0 → 0，polygons 79996 → 79996
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 为 1 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
- 统计：{"image_bytes_after": 1331970, "image_bytes_before": 1331970, "images_packaged": 3, "materials_tagged": 1}

### mascot_cloth3.glb → mascot_cloth3_opt.glb

- 体积：6.45 MiB → 6.45 MiB（+0.0%）
- 网格：vertices 68700 → 68700，triangles 80788 → 80788
- 结构：nodes 32 → 32，meshes 6 → 6，materials 4 → 4，images 3 → 3
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 7 → 7，bones 25 → 25，polygons 80868 → 80868
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 为 4 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
- 统计：{"image_bytes_after": 2025347, "image_bytes_before": 2025347, "images_packaged": 3, "materials_tagged": 4}

### mascot_eyes_v12.glb → mascot_eyes_v12_opt.glb

- 体积：7.01 MiB → 6.98 MiB（-0.3%）
- 网格：vertices 77334 → 77334，triangles 97492 → 97492
- 结构：nodes 40 → 40，meshes 14 → 14，materials 17 → 17，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 97572 → 97572
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 44 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 17 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.99 MiB → 1.99 MiB
- 统计：{"image_bytes_after": 2087940, "image_bytes_before": 2089267, "images_packaged": 4, "materials_tagged": 17, "unused_accessors_removed": 44}

### mascot_eyes_v13.glb → mascot_eyes_v13_opt.glb

- 体积：8.01 MiB → 6.83 MiB（-14.7%）
- 网格：vertices 77334 → 77334，triangles 97492 → 97492
- 结构：nodes 40 → 40，meshes 14 → 14，materials 17 → 17，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 97572 → 97572
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 44 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 17 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.84 MiB → 1.84 MiB
- 统计：{"image_bytes_after": 1929682, "image_bytes_before": 1931009, "images_packaged": 4, "materials_tagged": 17, "unused_accessors_removed": 44}

### mascot_eyes_v14.glb → mascot_eyes_v14_opt.glb

- 体积：8.99 MiB → 6.82 MiB（-24.2%）
- 网格：vertices 77334 → 77334，triangles 97492 → 97492
- 结构：nodes 40 → 40，meshes 14 → 14，materials 17 → 17，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 97572 → 97572
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 44 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 17 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.83 MiB → 1.83 MiB
- 统计：{"image_bytes_after": 1917565, "image_bytes_before": 1918892, "images_packaged": 4, "materials_tagged": 17, "unused_accessors_removed": 44}

### mascot_eyes_v15.glb → mascot_eyes_v15_opt.glb

- 体积：8.99 MiB → 6.81 MiB（-24.3%）
- 网格：vertices 77334 → 77334，triangles 97492 → 97492
- 结构：nodes 40 → 40，meshes 14 → 14，materials 17 → 17，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 97572 → 97572
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 44 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 17 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.82 MiB → 1.82 MiB
- 统计：{"image_bytes_after": 1909937, "image_bytes_before": 1911264, "images_packaged": 4, "materials_tagged": 17, "unused_accessors_removed": 44}

### mascot_eyes_v16.glb → mascot_eyes_v16_opt.glb

- 体积：8.99 MiB → 6.77 MiB（-24.7%）
- 网格：vertices 77334 → 77334，triangles 97492 → 97492
- 结构：nodes 40 → 40，meshes 14 → 14，materials 17 → 17，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 97572 → 97572
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 44 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 17 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.78 MiB → 1.78 MiB
- 统计：{"image_bytes_after": 1864936, "image_bytes_before": 1866263, "images_packaged": 4, "materials_tagged": 17, "unused_accessors_removed": 44}

### mascot_eyes_v2.glb → mascot_eyes_v2_opt.glb

- 体积：6.64 MiB → 6.62 MiB（-0.3%）
- 网格：vertices 70728 → 70728，triangles 84532 → 84532
- 结构：nodes 40 → 40，meshes 14 → 14，materials 7 → 7，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 84612 → 84612
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 20 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 7 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.99 MiB → 1.99 MiB
- 统计：{"image_bytes_after": 2087940, "image_bytes_before": 2089267, "images_packaged": 4, "materials_tagged": 7, "unused_accessors_removed": 20}

### mascot_eyes_v24.glb → mascot_eyes_v24_opt.glb

- 体积：6.76 MiB → 6.66 MiB（-1.6%）
- 网格：vertices 85451 → 85144，triangles 97420 → 97420
- 结构：nodes 40 → 40，meshes 13 → 13，materials 16 → 16，images 5 → 5
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 14 → 14，bones 25 → 25，polygons 97500 → 97500
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 焊接 307 个全属性完全一致的重复顶点（1 组）
  - 为 16 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 5 张贴图：2.11 MiB → 2.02 MiB
- 统计：{"groups_deduped": 1, "image_bytes_after": 2113031, "image_bytes_before": 2209675, "images_packaged": 5, "materials_tagged": 16, "vertices_removed": 307}

### mascot_eyes_v25.glb → mascot_eyes_v25_opt.glb

- 体积：6.47 MiB → 6.42 MiB（-0.8%）
- 网格：vertices 84886 → 84461，triangles 97420 → 97420
- 结构：nodes 40 → 40，meshes 13 → 13，materials 16 → 16，images 5 → 5
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 14 → 14，bones 25 → 25，polygons 97500 → 97500
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 焊接 425 个全属性完全一致的重复顶点（1 组）
  - 为 16 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 5 张贴图：1.84 MiB → 1.81 MiB
- 统计：{"groups_deduped": 1, "image_bytes_after": 1902291, "image_bytes_before": 1934552, "images_packaged": 5, "materials_tagged": 16, "vertices_removed": 425}

### mascot_eyes_v26.glb → mascot_eyes_v26_opt.glb

- 体积：6.48 MiB → 6.42 MiB（-0.8%）
- 网格：vertices 84886 → 84461，triangles 97420 → 97420
- 结构：nodes 40 → 40，meshes 13 → 13，materials 16 → 16，images 5 → 5
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 14 → 14，bones 25 → 25，polygons 97500 → 97500
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 焊接 425 个全属性完全一致的重复顶点（1 组）
  - 为 16 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 5 张贴图：1.85 MiB → 1.82 MiB
- 统计：{"groups_deduped": 1, "image_bytes_after": 1904516, "image_bytes_before": 1937562, "images_packaged": 5, "materials_tagged": 16, "vertices_removed": 425}

### mascot_eyes_v27.glb → mascot_eyes_v27_opt.glb

- 体积：6.48 MiB → 6.42 MiB（-0.8%）
- 网格：vertices 84886 → 84461，triangles 97420 → 97420
- 结构：nodes 40 → 40，meshes 13 → 13，materials 16 → 16，images 5 → 5
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 14 → 14，bones 25 → 25，polygons 97500 → 97500
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 焊接 425 个全属性完全一致的重复顶点（1 组）
  - 为 16 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 5 张贴图：1.85 MiB → 1.82 MiB
- 统计：{"groups_deduped": 1, "image_bytes_after": 1904516, "image_bytes_before": 1937562, "images_packaged": 5, "materials_tagged": 16, "vertices_removed": 425}

### mascot_eyes_v29.glb → mascot_eyes_v29_opt.glb

- 体积：5.71 MiB → 5.66 MiB（-0.9%）
- 网格：vertices 84979 → 84643，triangles 97488 → 97488
- 结构：nodes 43 → 43，meshes 16 → 16，materials 17 → 17，images 3 → 3
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 17 → 17，bones 25 → 25，polygons 97568 → 97568
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 焊接 336 个全属性完全一致的重复顶点（1 组）
  - 为 17 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 3 张贴图：1.08 MiB → 1.04 MiB
- 统计：{"groups_deduped": 1, "image_bytes_after": 1091839, "image_bytes_before": 1129153, "images_packaged": 3, "materials_tagged": 17, "vertices_removed": 336}

### mascot_eyes_v2_clean.glb → mascot_eyes_v2_clean_opt.glb

- 体积：6.27 MiB → 6.25 MiB（-0.3%）
- 网格：vertices 70728 → 70728，triangles 84532 → 84532
- 结构：nodes 40 → 40，meshes 14 → 14，materials 7 → 7，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 84612 → 84612
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 20 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 7 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.62 MiB → 1.62 MiB
- 统计：{"image_bytes_after": 1700119, "image_bytes_before": 1701446, "images_packaged": 4, "materials_tagged": 7, "unused_accessors_removed": 20}

### mascot_eyes_v3.glb → mascot_eyes_v3_opt.glb

- 体积：6.64 MiB → 6.62 MiB（-0.3%）
- 网格：vertices 70728 → 70728，triangles 84532 → 84532
- 结构：nodes 40 → 40，meshes 14 → 14，materials 7 → 7，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 84612 → 84612
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 20 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 7 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.99 MiB → 1.99 MiB
- 统计：{"image_bytes_after": 2087940, "image_bytes_before": 2089267, "images_packaged": 4, "materials_tagged": 7, "unused_accessors_removed": 20}

### mascot_eyes_v5.glb → mascot_eyes_v5_opt.glb

- 体积：7.56 MiB → 6.62 MiB（-12.4%）
- 网格：vertices 70728 → 70728，triangles 84532 → 84532
- 结构：nodes 40 → 40，meshes 14 → 14，materials 10 → 10，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 84612 → 84612
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 21 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 10 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.99 MiB → 1.99 MiB
- 统计：{"image_bytes_after": 2087940, "image_bytes_before": 2089267, "images_packaged": 4, "materials_tagged": 10, "unused_accessors_removed": 21}

### mascot_eyes_v6.glb → mascot_eyes_v6_opt.glb

- 体积：7.56 MiB → 6.63 MiB（-12.4%）
- 网格：vertices 70728 → 70728，triangles 84532 → 84532
- 结构：nodes 40 → 40，meshes 14 → 14，materials 17 → 17，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 84612 → 84612
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 21 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 17 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.99 MiB → 1.99 MiB
- 统计：{"image_bytes_after": 2087940, "image_bytes_before": 2089267, "images_packaged": 4, "materials_tagged": 17, "unused_accessors_removed": 21}

### mascot_eyes_v8.glb → mascot_eyes_v8_opt.glb

- 体积：7.56 MiB → 6.63 MiB（-12.4%）
- 网格：vertices 70728 → 70728，triangles 84532 → 84532
- 结构：nodes 40 → 40，meshes 14 → 14，materials 17 → 17，images 4 → 4
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 15 → 15，bones 25 → 25，polygons 84612 → 84612
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 移除 21 个未被网格/骨骼/动画引用的访问器（含越界残留）
  - 为 17 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
  - 无损重压缩 4 张贴图：1.99 MiB → 1.99 MiB
- 统计：{"image_bytes_after": 2087940, "image_bytes_before": 2089267, "images_packaged": 4, "materials_tagged": 17, "unused_accessors_removed": 21}

### mascot_v7.glb → mascot_v7_opt.glb

- 体积：5.79 MiB → 5.79 MiB（+0.0%）
- 网格：vertices 68700 → 68700，triangles 80788 → 80788
- 结构：nodes 32 → 32，meshes 6 → 6，materials 4 → 4，images 3 → 3
- 骨骼/动作：skins 1 → 1，joints 25 → 25，clips ['blink', 'idle', 'talk'] → ['blink', 'idle', 'talk']
- Blender 回读：meshes 7 → 7，bones 25 → 25，polygons 80868 → 80868
- 渲染差异：max_diff=0，pixels>8=0
- 具体修改：
  - 为 4 个材质添加参考方案的区域/描边厚度元数据（不改PBR默认值）
- 统计：{"image_bytes_after": 1331970, "image_bytes_before": 1331970, "images_packaged": 3, "materials_tagged": 4}

## 已安装位置

- 优化源目录：`C:\zenith\optimized_models\*_opt.glb`
- 开发数据目录：`C:\zenith\app\zx_data\models\*_opt.glb`
- 当前页面：`C:\zenith\app\web\index.html` 已指向 `mascot_eyes_v29_opt.glb`
- 页面备份：`C:\zenith\app\web\index.html.bak_zxopt_20261107`
- 安装版数据：`C:\Users\adong\AppData\Local\ZENITH-X\data\models\mascot_eyes_v29_opt.glb`

## 回滚方式

- 页面回滚：把 `index.html.bak_zxopt_20261107` 覆盖回 `index.html`，或把 `model=/models/mascot_eyes_v29_opt.glb` 改回 `mascot_eyes_v29.glb`。
- 模型回滚：所有原始 GLB 均未覆盖；只需不再使用 `*_opt.glb`。

## 注意

- 第三方参考包多数有禁止二次配布、拆件改造或商用条款；本次仅做结构参数分析，未迁移其资产。
- 如果 Zenith-X 正在运行，请重启或在「模型参数」里重新选择，WebView 才会加载新页面和模型。
