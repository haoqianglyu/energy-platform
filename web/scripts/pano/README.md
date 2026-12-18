# 能源全景的 Blender 模型源

`web/public/pano/*.glb` 由这里的脚本生成（全部程序化建模，没有外部模型、贴图和 logo）。

```sh
# 高模（主角近景）/ 低模（成排停放、手机）
/Applications/Blender.app/Contents/MacOS/Blender -b -P tractor.py -- --lod hi
/Applications/Blender.app/Contents/MacOS/Blender -b -P tractor.py -- --lod lo
# 只出预览图：--render front,rear,side,top --noexport
```

输出在脚本同目录（`tractor.glb`、`tractor-lo.glb`、`tractor.blend`），拷到 `web/public/pano/`。
约定：车头 +X、+Y 向上、原点在后轴下的地面；材质 ≤ 8 个（名字网页里要用：lamp / tail_light / amber 停车时调暗，glass 不投影）；
高模 ≤ 60k 三角形、低模 ≤ 12k（`tests/pano-assets.vitest.js` 会查）。

## 车（cars.py）

```sh
/Applications/Blender.app/Contents/MacOS/Blender -b -P cars.py -- --lod hi   # 每台 ≤ 4500 三角形；lo ≤ 1300，加 --render 出预览图
```

一个 GLB 四个节点（sedan / suv / mpv / truck），每台 4 个材质：paint 网页按台染色，trim / light 用顶点色分零件，材质本身在 `src/pano/cars.js` 里建。
车头 +X，原点在车身正中的地面。共用的小工具在 `kit.py`。灯的位置写在 `cars.js` 的 `LIGHTS`，改了车头车尾要一起改（`tests/pano-cars.vitest.js` 会对）。

## 工人和叉车（people.py、forklift.py）

用法同上。`people.py` 出一份人形网格，姿势（干活、举手、蹲、看平板、走路四帧、坐）做成形变目标，网页按权重混合（`src/pano/people.js` 的 `poseWeights`）。
加姿势：在 `POSES` 里写骨头转角，再在 `poseWeights` 里用上。上衣和安全帽由网页按人染色。面朝 +X、货叉朝 +X，原点在地面。
