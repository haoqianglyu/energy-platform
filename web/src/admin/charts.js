// 运营概览的 ECharts：按安装模块深路径导入 + use()。不用 'echarts/charts' / 'echarts/components' 的具名导入：
// echarts 包声明有副作用，经 vite.config 的 manualChunks 归进 echarts 块后整套图表都会打进来（实测 180 kB gzip）。
// Overview.vue 动态 import 本模块，不进首屏。
import { use, init } from 'echarts/core'
import { install as BarChart } from 'echarts/lib/chart/bar/install.js'
import { install as LineChart } from 'echarts/lib/chart/line/install.js'
import { install as GridComponent } from 'echarts/lib/component/grid/install.js'
import { install as TooltipComponent } from 'echarts/lib/component/tooltip/install.js'
import { install as LegendComponent } from 'echarts/lib/component/legend/installLegendPlain.js'
import { install as CanvasRenderer } from 'echarts/lib/renderer/installCanvasRenderer.js'

use([BarChart, LineChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])
export { init }
