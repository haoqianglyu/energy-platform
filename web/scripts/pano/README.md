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
