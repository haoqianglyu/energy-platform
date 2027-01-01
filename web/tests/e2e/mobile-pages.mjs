// 手机端检查清单（规划 1.4：所有改动适配手机端）。CI 的 web-mobile 任务按这份清单逐页查横向溢出，
// 见 mobile-overflow.e2e.mjs。**新页面、新页签合并时把自己加进来**；菜单里的页面漏加会被
// tests/mobile-pages.test.mjs 拦住（详情页、页签这类不在菜单里的入口靠评审核对）。
//
// 每一项：
//   app    'board' 看板（index.html，history 路由）| 'admin' 管理平台（/admin.html#，hash 路由）
//   path   路由路径
//   name   报告里显示的名字
//   ready  （可选）页面数据渲染出来的标志：CSS 选择器，等到它出现才量；不写就等路由内容区里出现看得见的字
//   content（可选）路由内容区的选择器：白屏判定只数这一块里看得见的字。默认：管理平台登录后的页面是外壳里面那层 <main>，
//          其余是 <main>；页面的根不是 <main> 时在这里指明
//   steps  （可选）量之前要做的操作：[{ click: 选择器 }, { fill: 选择器, value: 字 }, { upload: 选择器, file: 相对 web/ 的路径 }, ...]，用来切到某个页签、打开对话框、选文件
//   strict （可选）[选择器, ...]：这几块在 390 / 430 下另外量字号 ≥ 12px、输入框 ≥ 16px、可点区域 ≥ 40px（按这三条做过的块才写）
//   selftest（可选）true：strict 自检在这一页做（往 strict 块里塞 4 个问题，要正好量出 4 个）
//   public （可选）true = 未登录才看得到的页面（登录页）：脚本让 /api/auth/me 返回 401
//   empty  （可选）假数据里没有这一页的数据，现在只查到了空状态：写原因。补了假数据或样例后去掉
//   ignore （可选）量溢出时整块跳过的选择器（纯装饰、有意裁掉一部分的图）：[选择器, ...]，旁边写原因
//   storage（可选）{ 键: 值 }：这一页打开前写进 localStorage、量完删掉（模拟后端功能开关，如 newco.mockStageFlow = '1' = PROJECT_STAGE_FLOW 开）
//   viewports（可选）[{ name, width, height }]：只在这几个视口量（不跑标准的 VIEWPORTS），用来查某个断点之间的样子
//   fullWidth（可选）[选择器, ...]：这几块必须贴左边、和视口一样宽（手机上的底部面板）
//   noScroll（可选）[选择器, ...]：这几块自己也不许横向滚动（scrollWidth ≤ clientWidth），也不许带 tw2d-scroll 类（工艺图进了横滑模式）。
//          页面级的溢出检查放过「能横向滚动的容器」，工艺图在自己的 .tw2d-wrap 里横滑不算页面溢出，要不许它横滑就写在这里
//   query  （可选）地址后面加的查询串（如 '?view=2d'）
//   minH   （可选）[选择器, px]：这块的高度不小于 px（1280 展示模式的工艺图）
//   known  （可选）已知还没适配的页面：写原因和待办出处。仍然会量，只是不算失败；
//          哪天不再溢出了脚本会报「已修好，请去掉 known」，免得这个标记留着没人管。
//
// 数据来自开发模式的内置假数据（src/api/mock*.js），所以 path 里的 id 要用假数据里存在的。
const DESK = [{ name: '1350', width: 1350, height: 700 }, { name: '1440', width: 1440, height: 900 }, { name: '1920', width: 1920, height: 1080 }]
export const VIEWPORTS = [
  { name: '390', width: 390, height: 844 },      // 11-12 定的标准：390 / 430 宽，加横屏
  { name: '430', width: 430, height: 932 },
  { name: '横屏 844', width: 844, height: 390 },
]

// 设备配置页签的几步操作（卡片上的按钮和表格里的按钮各有各的 testid：竖屏点卡片上的，横屏点表格里的）
const DEVCFG = [{ click: '[data-testid=tab-devcfg]' }, { click: '[data-testid=pick-gateway]' }, { click: '[role=option]:has-text("1 号网关")' }]
const RETIRED = [{ click: '[data-testid=devcfg-status]' }, { click: '[role=option]:has-text("已移出")' }]
const REMOVE = '[data-testid=card-remove], [data-testid=remove-device]', RESTORE = '[data-testid=card-restore], [data-testid=restore-device]'
// 项目阶段（P1-08）：假数据里 62 = 跟进（服务商 2 名下）、63 = 已签合同；登记单 101 待审
const APPROVE = [{ click: '[data-testid=app-row-101]' }, { click: '[data-testid=app-approve]' }]
// 产品模块（P1-12）：看板假数据的实验台站码 st-lab-01（默认站）；管理平台 21 = 付费许可两个都开
const ENERGY = { 'newco.mock.products': '{"st-lab-01":["energy"]}' }, ENFORCE = { 'newco.mock.productEnforce': '1' }
// 用电分类（P1-14）：模拟 ENERGY_CONFIG 开（me.js devMe 读 newco.mockEnergy）
const EN = { 'newco.mockEnergy': '1' }, EN_TAB = [{ click: '[data-testid=tab-energy]' }]
const AUTO = { 'newco.mockAutomation': '1' }, AUTO_TAB = [{ click: '[data-testid=tab-automation]' }]
// 点表上传（P1-20）：型号详情 1 号 → 新建草稿 → 来源选「上传文件」
const UPLOAD = [{ click: '[data-testid=draft-new]' }, { click: '[data-testid=draft-from-upload]' }]
// 点表上传认新类型（P2-27b）：模拟 POINT_TYPES_EXT 开（me.js devMe 和 mockModels.js 的预演读 newco.mockPointTypes），标准视口之外再量 360
const PT = { 'newco.mockPointTypes': '1' }, PT_VIEWPORTS = [...VIEWPORTS, { name: '360', width: 360, height: 780 }]
// 贴牌（P1-18）：AGENT = 服务商管理员的样例账号；BRAND = 看板模拟服务商客户的账号（mockBrand.js：实验台是演示服务商的牌子，2 号空压站直营）
const AGENT = { 'newco.adminMockRole': 'agent_admin' }, BRAND = { 'newco.mock.brand': '1' }
const TWIN = [{ click: '[data-testid=tab-twin]' }]
const PANO = { 'newco.mock.pano': '1', 'newco.station': '291' }
// 系列 / 规格（P2-02）：模拟 MODEL_SPEC 开（me.js 读 newco.mockModelSpec）。2 号型号 DTSU666 在假数据里有三条规格。
// viewports 会替换标准视口，所以把标准三个和 360 一起列上（规划 2.1：另加 360 宽）
const MS = { 'newco.mockModelSpec': '1' }, W360 = [...VIEWPORTS, { name: '360', width: 360, height: 780 }]
const OWN = { 'newco.mockAgentModels': '1', 'newco.mockCategoryForms': '1', 'newco.adminMockRole': 'agent_admin' }
const REV = { ...OWN, 'newco.mockModelReview': '1' }   // 型号提交公共库（P2-10）：模拟 MODEL_REVIEW 开
const OTA = { 'newco.mockOta': '1' }, OTA_NEW = { ...OTA, 'newco.mockOtaIdle': '1' }   // 网关远程升级；Idle = 没有在跑的任务，能新建
const OTA_WIZ = [{ click: '[data-testid=ota-new]' }, { click: '[data-testid=ota-w-next]' }]
const RV = { 'newco.mockAgentModels': '1', 'newco.mockModelReview': '1' }   // 平台审核（P2-10b）
const AI = { 'newco.mockAiImport': '1' }   // 点表 AI 导入（P2-30b）：模拟 PROFILE_AI_IMPORT 开
const ADD_DTSU = [{ click: '[data-testid=add-device]' }, { click: '[data-testid=pick-cat]' }, { click: '[role=option]:has-text("电表")' },
  { click: '[data-testid=pick-brand]' }, { click: '[role=option]:has-text("正泰")' }, { click: '[data-testid=pick-model]' }, { click: '[role=option]:has-text("DTSU666 ·")' }]
const UC100 = { 'newco.mockUc100': '1' }
const CF = { 'newco.mockCategoryForms': '1' }
const ADD_CHILLER = [{ click: '[data-testid=add-device]' }, { click: '[data-testid=pick-cat]' }, { click: '[role=option]:has-text("冷机")' }, { click: '[data-testid=pick-brand]' },
  { click: '[role=option]:has-text("通用")' }, { click: '[data-testid=pick-model]' }, { click: '[role=option]:has-text("冷水机组")' }]
const MCF = { 'newco.mockCategoryForms': '1' }   // 同 P2-04a 的 CF（两个 PR 各自定义，免得合并冲突）
// 选完类别先填型号号、名称再开品牌下拉：类别下拉关掉时把焦点还给类别框（Combobox onCloseFocus），紧接着打开的品牌下拉会被这次焦点移出关掉（自动化点得太快才有）
const newModel = (cat, brand = '阿特拉斯') => [{ click: '[data-testid=model-new]' }, { click: '[data-testid=md-cat]' }, { click: `[role=option]:has-text("${cat}")` },
  { fill: '#md-no', value: 'DTSU666-H' }, { fill: '#md-name', value: '三相导轨电表' }, { click: '[data-testid=md-brand]' }, { click: `[role=option]:has-text("${brand}")` }]
const ADD_THERMO = [{ click: '[data-testid=add-device]' }, { click: '[data-testid=pick-cat]' }, { click: '[role=option]:has-text("房间温控器")' }, { click: '[data-testid=pick-brand]' },
  { click: '[role=option]:has-text("通用")' }, { click: '[data-testid=pick-model]' }, { click: '[role=option]:has-text("FCU-TH")' }]
const ADD_SENSOR = [{ click: '[data-testid=add-device]' }, { click: '[data-testid=pick-cat]' }, { click: '[role=option]:has-text("温湿度传感器")' }, { click: '[data-testid=pick-brand]' },
  { click: '[role=option]:has-text("建大仁科")' }, { click: '[data-testid=pick-model]' }, { click: '[role=option]:has-text("温湿度大气压")' }]
// AI 问答（P2-13a）：模拟 AI_CHAT 开（看板 mock.js 读 newco.mockAiChat）；标准视口 + 360
const CHAT = { 'newco.mockAiChat': '1' }, V360 = [...VIEWPORTS, { name: '360', width: 360, height: 780 }]
// 孪生图工艺图在窄手机上不横滑（计划 §9.3）：看板模拟数据换站形（mock.js 的 newco.mock.twinBoard），360 / 375 / 390 三个宽度
const NARROW = [{ name: '360', width: 360, height: 780 }, { name: '375', width: 375, height: 812 }, { name: '390', width: 390, height: 844 }]
const TWIN_CASE = { c1: '1 台空压机', '': '3 台空压机（st-demo-01）', c4: '4 台空压机', c6: '6 台空压机', c7: '7 台空压机', dryers2: '两台并联冷干机' }

export const PAGES = [
  // —— 看板 ——
  { app: 'board', path: '/login', name: '看板 登录', public: true },
  { app: 'board', path: '/', name: '看板 总览' },
  { app: 'board', path: '/realtime', name: '看板 实时监控' },
  { app: 'board', path: '/history', name: '看板 历史曲线' },
  { app: 'board', path: '/report', name: '看板 诊断报告', content: '.rpt', empty: '开发模式没有 AI 日报的假数据，页面显示「日报没有取到」' },
  { app: 'board', path: '/savings', name: '看板 节能对比' },
  { app: 'board', path: '/alarms', name: '看板 告警' },
  { app: 'board', path: '/library', name: '看板 3D 图元库' },
  { app: 'board', path: '/display', name: '看板 展示模式', content: '.dsp' },
  // 产品模块（P1-12）：底栏按当前项目开通的模块排（strict 量底栏）；ENERGY = 实验台只开能源管理（mock 的本地开关），ENFORCE = 后端 PRODUCT_ENFORCE 开
  // 服务商贴牌（P1-18）：页头换成演示服务商的 logo，页脚「技术支持：刻度云」
  { app: 'board', path: '/', name: '看板 总览·服务商贴牌', storage: BRAND, ready: '[data-testid=powered-by]', strict: ['[data-testid=board-brand]', '[data-testid=site-icp-foot]'] },
  { app: 'board', path: '/', name: '看板 总览·对不上的数', storage: { 'newco.mockMismatch': '1' }, ready: '[data-testid=mismatch-silent]', strict: ['[data-testid=mismatch]'], steps: [{ click: '[data-testid=mismatch-all]' }] },
  { app: 'board', path: '/', name: '看板 总览·手机底栏', strict: ['.tabbar'] },
  { app: 'board', path: '/', name: '看板 总览·只开能源管理', storage: ENERGY, strict: ['.tabbar'] },
  { app: 'board', path: '/realtime', name: '看板 实时监控·没开通（开关开）', storage: { ...ENERGY, ...ENFORCE }, ready: '[data-testid=product-gate]', strict: ['[data-testid=product-gate]'] },
  // 手机竖排折行（组态孪生图计划 §9.3，#138）：看板模拟换成 4 台空压机（mock.js 的 newco.mock.twinBoard），390 宽下工艺图 2 × 2 折行、不横滑。
  // 只量 390：430 宽更宽；横屏 844 是横排（桌面式）图，本来就可能横滑
  // 窄手机（计划 §9.3 第 2 条）：360 / 375 / 390 三个宽度，空压机 1 / 3 / 4 / 6 / 7 台和两台并联冷干机都不横滑；twin 另外量工艺图里的字（字号、不出占位框、不重叠，见 twinCheck）
  ...['c1', '', 'c4', 'c6', 'c7', 'dryers2'].map((k) => ({ app: 'board', path: '/', name: `看板 总览·手机清单（${TWIN_CASE[k]}）`, storage: k ? { 'newco.mock.twinBoard': k } : undefined,
    viewports: NARROW, ready: '[data-testid=twin-list]', noScroll: ['.tw2d-wrap'], twin: { list: k === 'c6' || k === 'c7' ? 1.5 : 1 } })),
  // 电脑上的工艺图：字号（≥ 12px）、重叠；空压站几种站形在 1350 / 1440 / 1920 都一屏看全、不横滑
  ...['', 'c7', 'dryers2', 'chiller'].map((k) => ({ app: 'board', path: '/', name: `看板 总览·工艺图的字（电脑，${TWIN_CASE[k] || '冷站'}）`, storage: k ? { 'newco.mock.twinBoard': k } : undefined,
    viewports: DESK, ready: '.tw2d-wrap svg', noScroll: k === 'chiller' ? ['.tw2d-wrap', '.tsc-wrap'] : ['.tw2d-wrap'], twin: k === 'chiller' ? 'font' : true })),
  // 最坏的字：每台都有长告警、每台都离线
  ...['alarm', 'offline'].map((k) => ({ app: 'board', path: '/', name: `看板 总览·工艺图的字（${k === 'alarm' ? '每台都有告警' : '每台都离线'}）`, storage: { 'newco.mock.twinLive': k, 'newco.mock.twinBoard': 'c7' },
    viewports: [DESK[1]], ready: '.tw2d-wrap svg', twin: true })),
  { app: 'board', path: '/', name: '看板 总览·手机清单（iPad mini 竖屏，宽度在分界附近，不来回切）', storage: { 'newco.mock.twinBoard': 'c4' }, viewports: [{ name: '744', width: 744, height: 1133 }], ready: '[data-testid=twin-list]', noScroll: ['.tw2d-wrap'], twin: { list: 1 } },
  ...['alarm', 'offline', 'states'].map((k) => ({ app: 'board', path: '/', name: `看板 总览·手机清单的字（${{ alarm: '每台都有告警', offline: '每台都离线', states: '各种状态' }[k]}）`, storage: { 'newco.mock.twinLive': k, 'newco.mock.twinBoard': 'c7' },
    viewports: NARROW, ready: '[data-testid=twin-list]', noScroll: ['.tw2d-wrap'], twin: { list: 9 } })),
  // 手机 3D 的视角条：画框底部通栏（dock：贴左右和底、不压设备标签），只出总览和分区 / 设备组，360 / 375 / 390 下按钮可点区域 ≥ 40 px（strict）
  { app: 'board', path: '/', name: '看板 总览·3D 视角条（手机）', viewports: NARROW, gl: true, cores: 8, steps: [{ click: '[data-testid=twin-view-switch] button:nth-child(2)' }], ready: '[data-testid=tw3-views]', strict: ['[data-testid=tw3-views]'], dock: { el: '[data-testid=tw3-views]', box: '.tw3' } },
  // 能源全景（看板项目下的「全景」，有 3D 厂区的项目才有菜单）：PANO = 模拟出洋马项目并选中它（mock.js 的 newco.mock.pano，站 291）。
  // 底部机位条在手机上自己横滑。/pano/show = 全屏演示（隐藏看板菜单）；没有厂区的项目打开 /pano 是一句说明
  { app: 'board', path: '/pano', name: '看板 全景', storage: PANO, content: '.pano', gl: true, cores: 8, ready: '.pano[data-ready]' },
  { app: 'board', path: '/pano/show', name: '看板 全景·全屏演示', storage: PANO, content: '.pano', gl: true, cores: 8, ready: '.pano[data-ready]' },
  { app: 'board', path: '/pano', name: '看板 全景·没有厂区的项目', content: '.pano', ready: '[data-testid=pano-none]' },
  // 1280 展示模式（组态孪生图-3D方案 §4）：冷站 2D 在 1280×800 下工艺图高 ≥ 520 px（65%），1920×1080 一起量（不溢出）
  { app: 'board', path: '/display', query: '?view=2d', name: '看板 展示模式·1280 冷站工艺图', storage: { 'newco.mock.twinBoard': 'chiller' }, content: '.dsp', ready: '.tsc',
    viewports: [{ name: '1280×800', width: 1280, height: 800 }, { name: '1920×1080', width: 1920, height: 1080 }], minH: ['.tsc', 520] },
  { app: 'board', path: '/display', name: '看板 展示模式·只开能源管理', storage: ENERGY, content: '.dsp', ready: '[data-testid=display-no-ops]' },
  // 用能分析（P1-16）：EN = 模拟 ENERGY_CONFIG 开（mockEnergyAnalysis.js 也读 newco.mockEnergy），整页 strict；下钻到设备、超总表 / 没总表两种提示；开关关 = 一句说明
  { app: 'board', path: '/energy', name: '看板 用能分析', storage: EN, ready: '[data-testid=energy-rows]', strict: ['[data-testid=energy-page]'] },
  { app: 'board', path: '/energy', name: '看板 用能分析·下钻到设备', storage: EN, ready: '[data-row=meter-ch1]', strict: ['[data-testid=energy-page]'],
    steps: [{ click: '[data-row=hvac] button' }, { click: '[data-row="1"] button' }] },
  { app: 'board', path: '/energy', name: '看板 用能分析·自定义范围', storage: EN, ready: '[data-testid=ec-start]', strict: ['[data-testid=energy-page]'], steps: [{ click: '[data-testid=er-custom]' }] },
  { app: 'board', path: '/energy', name: '看板 用能分析·超总表', storage: { ...EN, 'newco.mock.energyCase': 'over_total' }, ready: '[data-testid=energy-notice-over_total]', strict: ['[data-testid=energy-page]'] },
  { app: 'board', path: '/energy', name: '看板 用能分析·没有总表', storage: { ...EN, 'newco.mock.energyCase': 'no_total' }, ready: '[data-testid=energy-notice-no_point_meters]', strict: ['[data-testid=energy-page]'] },
  { app: 'board', path: '/energy', name: '看板 用能分析·未开启', ready: '[data-testid=energy-off]', strict: ['[data-testid=energy-page]'] },
  // AI 问答抽屉（P2-13a）：CHAT = 模拟 AI_CHAT 开且是平台管理员（mock.js mockStations 读 newco.mockAiChat）；问题里的关键词决定假数据走哪条路（mockAiChat.js）。
  // 标准视口之外加 360 宽（viewports 是替换，所以把标准的也列上）；手机上抽屉全屏，strict 量整个抽屉
  { app: 'board', path: '/', name: '看板 总览·AI 问答按钮', storage: CHAT, ready: '[data-testid=ai-chat-open]', viewports: V360 },
  ...[['提问中', '3 号车间昨天用了多少电', '[data-testid=ai-chat-live]'], ['候选点选', '空压机昨天用了多少电', '[data-testid=ai-chat-candidates]'],
    ['候选同名', '3 号照明用了多少电', '[data-testid=ai-chat-candidates]'],
    ['回答和数据来源', '3 号车间昨天用了多少电', '[data-testid=ai-chat-sources]'], ['失败', '查数据出错了吗', '[data-testid=ai-chat-note]'],
    ['表格', '三台空压机昨天各用了多少电', '[data-testid=ai-table]'], ['限流', '限流测试', '[data-testid=ai-chat-note]']].map(([k, q, ready]) => (
    { app: 'board', path: '/', name: `看板 AI 问答·${k}`, storage: CHAT, viewports: V360, ready, strict: ['[data-testid=ai-chat]'],
      steps: [{ click: '[data-testid=ai-chat-open]' }, { fill: '[data-testid=ai-chat-input]', value: q }, { click: '[data-testid=ai-chat-send]' }] })),
  // —— 管理平台：菜单页 ——
  // .al-scene：登录页顶部的 3D 厂房装饰图，窄屏上有意只露出左半边（外层 .al-stage 裁掉右边），不是内容
  { app: 'admin', path: '/login', name: '管理 登录', public: true, ignore: ['.al-scene'] },
  { app: 'admin', path: '/overview', name: '管理 运营概览' },
  { app: 'admin', path: '/overview', name: '管理 运营概览 系统状态有问题', storage: { mock_ops: 'crit' } },
  { app: 'admin', path: '/agents', name: '管理 服务商' },
  { app: 'admin', path: '/projects', name: '管理 项目', viewports: W360, ready: '[data-testid^=project-row-]', strict: ['[data-testid=projects-table]'] },   // 阶段等并进项目格，表不用横滑
  { app: 'admin', path: '/projects', name: '管理 项目·排序后打开操作菜单', viewports: W360, ready: '[role=menu]', strict: ['[data-testid=projects-table]'], steps: [{ click: '[data-testid=sort-name]' }, { click: '[data-testid^=project-menu-]' }] },
  { app: 'admin', path: '/users', name: '管理 用户与权限' },
  // 设备台账（P1-10）：资产编码一列 / 卡片上的资产编码链接，strict 量手机卡片
  { app: 'admin', path: '/devices', name: '管理 设备台账', ready: '[data-testid^=device-card-], [data-testid^=device-row-]', strict: ['[data-testid=device-cards]'], selftest: true },
  // 设备台账「分级」：手机上一级一级点进去（横屏 844 是左边的树）
  ...[['各项目', ''], ['项目里的区域', '?station_id=21'], ['类别下的设备', '?station_id=21&area_id=212&kind=compressor']].map(([n, q]) => ({ app: 'admin', path: '/devices', query: q, name: `管理 设备台账·分级·${n}`, viewports: W360,
    storage: { 'newco.devices.view': 'tree', 'newco.mockEnergy': '1' }, ready: '[data-testid^="drill-21/"], [data-testid^=drill-1], [data-testid=device-tree] li, [data-testid^=device-card-]', strict: ['[data-testid=device-drill]'] })),
  { app: 'admin', path: '/devices', name: '管理 设备台账·分级·一路点到设备', viewports: W360.filter((v) => v.width < 768), storage: { 'newco.devices.view': 'tree', 'newco.mockEnergy': '1' }, ready: '[data-testid^=device-card-]', strict: ['[data-testid=device-drill]', '[data-testid=device-cards]'],
    steps: ['21//', '21/211/', '21/212/', '21/212/compressor'].map((k) => ({ click: `[data-testid="drill-${k}"]` })) },
  // 项目名、区域名很长（长中文、连续英文）：列表和面包屑换行、不横滑，面包屑还点得着（回到上一级）
  ...[['列表', ['21//']], ['面包屑', ['21//', '21/211/', '21/212/', '21/212/compressor']], ['面包屑点回上一级', ['21//', '21/211/', '21/212/'], 2]].map(([n, ks, back]) => ({ app: 'admin', path: '/devices', name: `管理 设备台账·分级·长名称·${n}`, viewports: W360.filter((v) => v.width < 768),
    storage: { 'newco.devices.view': 'tree', 'newco.mockEnergy': '1', 'newco.mockLongAreas': '1' }, ready: back ? '[data-testid="drill-21/212/"]' : n === '列表' ? '[data-testid="drill-21/211/"]' : '[data-testid^=device-card-]', strict: ['[data-testid=device-drill]'],
    steps: [...ks.map((k) => ({ click: `[data-testid="drill-${k}"]` })), ...(back ? [{ click: `[data-testid=crumb-${back}]` }] : [])] })),
  { app: 'admin', path: '/gateways', name: '管理 网关状态' },
  { app: 'admin', path: '/models', name: '管理 型号库' },
  // P2-07：服务商的型号库（模拟 AGENT_MODELS 开），整页不横滑；新建型号里现场建品牌
  { app: 'admin', path: '/models', query: '?vis=mine', name: '管理 型号库·服务商·我的型号', storage: OWN, ready: '[data-testid^=model-row-]', strict: ['[data-testid=models-vis]', '[data-testid=models-page] table'], viewports: W360 },
  { app: 'admin', path: '/models', query: '?vis=mine', name: '管理 型号库·服务商·我的型号空', storage: { ...OWN, 'newco.mockNoOwnModels': '1' }, ready: 'td:has-text("还没有自己的型号")', strict: ['[data-testid=models-page] .overflow-x-auto.border'], viewports: W360 },
  { app: 'admin', path: '/models', query: '?tab=brands', name: '管理 型号库·服务商·品牌', storage: OWN, ready: '[data-testid^=brand-owner-]', strict: ['[data-testid=models-page] table'], viewports: W360 },
  { app: 'admin', path: '/models', name: '管理 型号库·服务商·新建型号里建品牌', storage: OWN, steps: [{ click: '[data-testid=model-new]' }, { click: '[data-testid=md-brand-new]' }], ready: '[data-testid=brand-dialog]',
    strict: ['[data-testid=model-dialog]', '[data-testid=brand-dialog]'], viewports: W360 },
  { app: 'admin', path: '/models/14', name: '管理 型号详情·服务商自己的', storage: OWN, ready: '[data-testid=model-edit]', strict: ['[data-testid=model-detail]'], viewports: W360 },
  { app: 'admin', path: '/models/14', name: '管理 型号详情·服务商自己的·编辑', storage: OWN, steps: [{ click: '[data-testid=model-edit]' }], ready: '[data-testid=model-edit-dialog]', strict: ['[data-testid=model-edit-dialog]'], viewports: W360 },
  { app: 'admin', path: '/models/14', name: '管理 型号详情·服务商自己的·新增用法', storage: OWN, steps: [{ click: '[data-testid=variant-new]' }], ready: '[data-testid=variant-dialog]', strict: ['[data-testid=variant-dialog]'], viewports: W360 },
  { app: 'admin', path: '/models/15', name: '管理 型号详情·提交检查没过', storage: REV, ready: '[data-testid=sub-problems]', strict: ['[data-testid=submission]'], viewports: W360 },
  { app: 'admin', path: '/models/16', name: '管理 型号详情·待审核撤回', storage: REV, steps: [{ click: '[data-testid=sub-withdraw]' }], ready: '[data-testid=sub-dialog]', strict: ['[data-testid=submission]', '[data-testid=sub-dialog]'], viewports: W360 },
  { app: 'admin', path: '/models/18', name: '管理 型号详情·提交到公共库', storage: REV, steps: [{ click: '[data-testid=sub-submit]' }], ready: '[data-testid=sub-dialog]', strict: ['[data-testid=sub-dialog]'], viewports: W360 },
  { app: 'admin', path: '/models/2', name: '管理 型号详情·复制为我的型号', storage: REV, steps: [{ click: '[data-testid=model-copy]' }], ready: '[data-testid=copy-dialog]', strict: ['[data-testid=copy-dialog]'], viewports: W360 },
  { app: 'admin', path: '/models', query: '?tab=categories', name: '管理 型号库·服务商·类别', storage: OWN, ready: '[data-testid^=cat-row-]', strict: ['[data-testid=models-page] table'], viewports: W360 },
  { app: 'admin', path: '/models', query: '?tab=station_types', name: '管理 型号库·服务商·站房类型', storage: OWN, ready: '[data-testid^=stype-row-]', strict: ['[data-testid=models-page] table'], viewports: W360 },
  { app: 'admin', path: '/alarms', name: '管理 告警中心' },
  { app: 'admin', path: '/maintenance', name: '管理 维护窗口' },
  { app: 'admin', path: '/model-reviews', name: '管理 型号审核', storage: RV, ready: '[data-testid^=rv-card-], [data-testid^=rv-row-]', strict: ['[data-testid=model-reviews]'], viewports: W360 },
  { app: 'admin', path: '/model-reviews/2', name: '管理 审核型号', storage: RV, ready: '[data-testid=rv-evidence]', strict: ['[data-testid=model-review]'], viewports: W360 },
  { app: 'admin', path: '/model-reviews/2', name: '管理 审核型号·通过', storage: RV, steps: [{ click: '[data-testid=rv-approve]' }, { click: '[data-testid=rv-merge]' }], ready: '[data-testid=rv-brand-pick]', strict: ['[data-testid=rv-dialog]'], viewports: W360 },
  { app: 'admin', path: '/model-reviews/2', name: '管理 审核型号·驳回', storage: RV, steps: [{ click: '[data-testid=rv-reject]' }], ready: '[data-testid=rv-dialog]', strict: ['[data-testid=rv-dialog]'], viewports: W360 },
  // 开通包（P13b）：清单、作废确认框、签发记录
  ...[['', []], ['·作废', ['作废'], '[data-testid=confirm-danger]'], ['·签发记录', ['签发记录'], '[data-testid=pv-history] li']].map(([n, t, r]) => ({ app: 'admin', path: '/gateway-provisions', name: `管理 开通包${n}`, storage: { 'newco.mockProvision': '1' }, viewports: t.length ? W360.filter((v) => v.width < 768) : W360,
    steps: t.map((x) => ({ click: `[data-testid=pv-card-kd-gw-3v9x7c] button:has-text("${x}")` })), ready: r || '[data-testid^=pv-card-], [data-testid^=pv-row-]', strict: [t.length ? r.split(' ')[0] : '[data-testid=pv-cards]'] })),
  { app: 'admin', path: '/gateway-ota', query: '?tab=releases', name: '管理 网关升级·版本', storage: OTA, ready: '[data-testid^=ota-rel-card-], [data-testid^=ota-rel-row-]', strict: ['[data-testid=ota]'], viewports: W360 },
  { app: 'admin', path: '/gateway-ota', query: '?tab=releases', name: '管理 网关升级·上传版本', storage: OTA, steps: [{ click: '[data-testid=ota-upload-open]' }], ready: '[data-testid=ota-upload]', strict: ['[data-testid=ota-upload]'], viewports: W360 },
  { app: 'admin', path: '/gateway-ota', name: '管理 网关升级·任务', storage: OTA, ready: '[data-testid^=ota-ro-]', strict: ['[data-testid=ota]'], viewports: W360 },
  { app: 'admin', path: '/gateway-ota', name: '管理 网关升级·新建·选网关', storage: OTA_NEW, steps: [...OTA_WIZ, { click: '[data-testid=ota-w-kind-gateway_ids]' }], ready: '[data-testid=ota-w-pick]', strict: ['[data-testid=ota-wizard]'], viewports: W360 },
  { app: 'admin', path: '/gateway-ota', name: '管理 网关升级·新建·核对', storage: OTA_NEW, steps: [...OTA_WIZ, { click: '[data-testid=ota-w-next]' }, { click: '[data-testid=ota-w-excluded] button' }], ready: '[data-testid=ota-w-stage-1]', strict: ['[data-testid=ota-wizard]'], viewports: W360 },
  { app: 'admin', path: '/gateway-ota/2', name: '管理 网关升级·任务详情', storage: OTA, ready: '[data-testid=ota-d-stage-1]', strict: ['[data-testid=ota-rollout]'], viewports: W360 },
  { app: 'admin', path: '/gateway-ota/2', name: '管理 网关升级·继续', storage: OTA, steps: [{ click: '[data-testid=ota-d-resume]' }], ready: '[data-testid=ota-a-bad]', strict: ['[data-testid=confirm-danger]'], viewports: W360 },
  { app: 'admin', path: '/gateway-ota/2', name: '管理 网关升级·看过了', storage: OTA, steps: [{ click: '[data-testid^=ota-d-reviewed-]' }], ready: '[data-testid=ota-note]', strict: ['[data-testid=ota-note]'], viewports: W360 },
  { app: 'admin', path: '/gateways', name: '管理 网关状态·程序升级', storage: OTA, steps: [{ click: '[data-testid^=gw-card-], [data-testid^=gw-sw-]' }], ready: '[data-testid=drawer-ota-history]', strict: ['[data-testid=drawer-ota]'], viewports: W360 },
  // 一个 UC100 接几块电表、低频网关登记（开关 UC100_SPLIT）
  { app: 'admin', path: '/gateways', name: '管理 网关状态·低频网关', storage: UC100, steps: [{ click: '[data-testid^=gw-card-], [data-testid^=gw-sw-]' }], ready: '[data-testid=drawer-low-freq] input:enabled', strict: ['[data-testid=drawer-low-freq]'], viewports: W360 },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备·UC100 分表', storage: UC100, ready: '[data-testid=uc100-slot]', strict: ['[data-testid=add-device-dialog]'], viewports: W360,
    steps: [...DEVCFG, ...ADD_DTSU, { click: '[data-testid=pick-bus]' }, { click: '[role=option]:has-text("lora-1")' }, { click: '[data-testid=pick-profile]' }, { click: '[role=option]:has-text("UC100 分表")' },
      { fill: '[data-testid=dev-conn-dev_eui]', value: '24e124128c147502' }, { click: '[data-testid=uc100-slot]' }, { click: '[role=option]:has-text("第 2 块")' }] },
  { app: 'admin', path: '/logs', name: '管理 操作日志' },
  { app: 'admin', path: '/settings', name: '管理 平台设置' },
  // 品牌设置（P1-18）：只给服务商范围，storage 切成服务商管理员的样例账号（me.js 读 newco.adminMockRole）；假数据里服务商 2 有演示牌子
  { app: 'admin', path: '/brand', name: '管理 品牌设置', storage: AGENT, ready: '[data-testid=brand-preview]', strict: ['[data-testid=brand-panel]'], viewports: PT_VIEWPORTS },
  // —— 管理平台：详情页和页签 ——
  { app: 'admin', path: '/account', name: '管理 我的账号' },
  { app: 'admin', path: '/projects/applications', name: '管理 登记审核' },
  // P1-04：登记表单填完地址自动选上省市（strict 量省市这一块）；审核抽屉里「所选与地址不一致」标红（假数据 101：所选无锡、地址常州）
  { app: 'admin', path: '/projects/applications', name: '管理 登记表单·省市自动选上', ready: '[data-testid=ap-city-auto]', strict: ['[data-testid=ap-city-field]'],
    steps: [{ click: '[data-testid=project-apply]' }, { fill: '[data-testid=ap-address]', value: '江苏省常州市武进区湖塘镇 1 号' }, { click: '[data-testid=ap-customer]' }] },
  { app: 'admin', path: '/projects/applications', name: '管理 登记审核·省市不一致', steps: [{ click: '[data-testid=app-row-101]' }], ready: '[data-testid=app-city-mismatch]', strict: ['[data-testid=app-city-mismatch]'] },
  { app: 'admin', path: '/agents/2', name: '管理 服务商详情' },
  { app: 'admin', path: '/models/1', name: '管理 型号详情' },
  // P2-08b：2 号（DTSU666）的已发布版带默认告警；标准视口之外加 360
  { app: 'admin', path: '/models/2', name: '管理 型号详情·默认告警', ready: '[data-testid=alarms] tbody tr', viewports: [...VIEWPORTS, NARROW[0]] },
  // 点表普通上传（P1-20）：新建草稿 → 上传文件；用标准模板（全对）和 tests/fixtures/pointmap-upload.csv（有问题行）各传一次，再就地改一行
  // 上传处拖放（FileDropZone）：上传区域整块成了虚线框，标准视口之外再量 360（PT_VIEWPORTS 就是标准 + 360）
  { app: 'admin', path: '/models/1', name: '管理 型号详情·新建草稿·上传文件', ready: '[data-testid=upload-panel]', strict: ['[data-testid=draft-dialog]'], steps: UPLOAD, viewports: PT_VIEWPORTS },
  { app: 'admin', path: '/models/1', name: '管理 型号详情·新建草稿·上传预览', ready: '[data-testid=upload-summary]', strict: ['[data-testid=draft-dialog]'],
    steps: [...UPLOAD, { upload: '[data-testid=upload-file]', file: 'public/templates/pointmap-template.xlsx' }] },
  { app: 'admin', path: '/models/1', name: '管理 型号详情·新建草稿·上传预览·改一行', ready: '[data-testid=upload-form-6]', strict: ['[data-testid=draft-dialog]'],
    steps: [...UPLOAD, { upload: '[data-testid=upload-file]', file: 'tests/fixtures/pointmap-upload.csv' }, { click: '[data-testid=upload-edit-6]' }] },
  { app: 'admin', path: '/models/1', name: '管理 型号详情·新建草稿·上传预览·不导入问题行', ready: '[data-testid=upload-dropped]', strict: ['[data-testid=draft-dialog]'],
    steps: [...UPLOAD, { upload: '[data-testid=upload-file]', file: 'tests/fixtures/pointmap-upload.csv' }, { click: '[data-testid=upload-drop]' }] },
  { app: 'admin', path: '/models/1', name: '管理 型号详情·新建草稿·上传预览·新类型（开关开）', ready: '[data-testid=upload-summary]', strict: ['[data-testid=draft-dialog]'],
    storage: PT, viewports: PT_VIEWPORTS, steps: [...UPLOAD, { upload: '[data-testid=upload-file]', file: 'tests/fixtures/pointmap-upload-ext.csv' }] },
  { app: 'admin', path: '/models/1', name: '管理 型号详情·新建草稿·上传预览·新类型·改位号（开关开）', ready: '[data-testid=ed-bit]', strict: ['[data-testid=draft-dialog]'],
    storage: PT, viewports: PT_VIEWPORTS, steps: [...UPLOAD, { upload: '[data-testid=upload-file]', file: 'tests/fixtures/pointmap-upload-ext.csv' }, { click: '[data-testid=upload-edit-12]' }] },   // 第 12 行键短（u）：长键（fault_code）在 390 下输入框里放不下、改动前就这样，见 PR 说明
  // 硬件详情（P1-10，原设备库的设备详情）：1 = 设备库假数据里的硬件；1010 = 设备配置假数据里按型号一步建的台账（惠山一号 1 号网关第 1 台）
  { app: 'admin', path: '/hardware/1', name: '管理 硬件详情', ready: '[data-testid=asset-status]' },
  { app: 'admin', path: '/hardware/1010', name: '管理 硬件详情·按型号建的台账', ready: '[data-testid=asset-status]' },
  { app: 'admin', path: '/alarms/1', name: '管理 告警详情' },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情' },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·修改名称', storage: { 'newco.mockAddressEdit': '1' }, steps: [{ click: '[data-testid=name-edit]' }], ready: '[data-testid=rename-dialog]', strict: ['[data-testid=rename-dialog]'] },
  // 设备配置（P1-01）：设备表在手机上是卡片。DEVCFG 先切到设备多的那台网关（1 号网关：在用 3 台、已移出 2 台）。
  // 页签里另外三张表（配置版本、点表覆盖、两版差异）还是横向滚动，所以 strict 只量设备那一块和两个对话框。
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置', steps: DEVCFG, ready: '[data-testid=devcfg-card], [data-testid=devcfg-devices] [data-code]', strict: ['[data-testid=devcfg-device-section]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·移出确认框', steps: [...DEVCFG, { click: REMOVE }], ready: '[data-testid=remove-platform]', strict: ['[data-testid=remove-dialog]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·移出确认框·客户自有', ready: '[data-testid=remove-customer]', strict: ['[data-testid=remove-dialog]'],
    steps: [...DEVCFG, { click: '[data-card=power-03] [data-testid=card-remove], [data-code=power-03] [data-testid=remove-device]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·状态下拉展开', steps: [...DEVCFG, { click: '[data-testid=devcfg-status]' }], ready: '[role=listbox]', strict: ['[role=listbox]'] },
  // 位号 ai-01、power-03 是假数据（mockDevcfg.js 的种子）里 1 号网关第 1、3 台设备的位号，种子变了这里跟着改
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·移出后的提示', ready: '[data-testid=devcfg-notice]', strict: ['[data-testid=devcfg-notice]'],
    steps: [...DEVCFG, { click: REMOVE }, { fill: '[data-testid=remove-confirm-input]', value: 'ai-01' }, { click: '[data-testid=remove-ok]' }] },
  // 设备别名（P2-11c）：模拟 AI_CHAT 开（me.js devMe 读 newco.mockAiChat），卡片上多一个「别名」；对话框里有学来的（mockDevcfg.js 种子）
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·别名', storage: { 'newco.mockAiChat': '1' }, steps: DEVCFG, ready: '[data-testid=card-alias], [data-testid=alias-device]', strict: ['[data-testid=devcfg-device-section]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·别名对话框', storage: { 'newco.mockAiChat': '1' }, steps: [...DEVCFG, { click: '[data-testid=card-alias], [data-testid=alias-device]' }], ready: '[data-testid=alias-learned]', strict: ['[data-testid=alias-dialog]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·已移出', steps: [...DEVCFG, ...RETIRED], ready: RESTORE, strict: ['[data-testid=devcfg-device-section]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·移回对话框', ready: '[data-testid=restore-conn-unit_id]', strict: ['[data-testid=restore-dialog]'],
    steps: [...DEVCFG, ...RETIRED, { click: RESTORE }, { click: '[data-testid=restore-bus]' }, { click: '[role=option]:has-text("rs485-a")' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·移回对话框·总线下拉展开', ready: '[role=listbox]', strict: ['[role=listbox]'],
    steps: [...DEVCFG, ...RETIRED, { click: RESTORE }, { click: '[data-testid=restore-bus]' }] },
  // 找不到移出前硬件记录的那台（vfd-07，mockDevcfg.js 种子里的老数据）：点「移回」被拒后露出「换一台硬件」和报错。
  // 原硬件在维修的那台（chiller-06）现在不带 asset_id 会按型号自动新建台账（P1-09），不再被拒
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·移回换硬件', ready: '[data-testid=restore-asset]', strict: ['[data-testid=restore-dialog]'],
    steps: [...DEVCFG, ...RETIRED, { click: '[data-card=vfd-07] [data-testid=card-restore], [data-code=vfd-07] [data-testid=restore-device]' }, { click: '[data-testid=restore-bus]' }, { click: '[role=option]:has-text("rs485-a")' }, { click: '[data-testid=restore-ok]' }] },
  // 添加设备（P1-10）：类别 → 品牌 → 型号、硬件归属单选、铭牌序列号；次要入口「从闲置硬件选」
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备', ready: '[data-testid=ownership]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, { click: '[data-testid=add-device]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备·从闲置硬件选', ready: '[data-testid=idle-pick]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, { click: '[data-testid=add-device]' }, { click: '[data-testid=toggle-idle]' }] },
  // 用电分类（P1-14）：storage 打开 ENERGY_CONFIG 的模拟开关。电表在手机上是卡片；编辑 / 批量 / 区域对话框、就地新建区域；
  // 添加设备选「电表」类别后的用电配置字段；设备「配置」对话框里电表（power-02，mockDevcfg.js 种子 1 号网关第 2 台）的用电配置
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·用电分类', storage: EN, steps: EN_TAB, ready: '[data-testid=energy-card], [data-testid=energy-table] [data-code]', strict: ['[data-testid=energy-meters]', '[data-testid=energy-areas]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·用电分类·编辑', storage: EN, ready: '[data-testid=ef-measures]', strict: ['[data-testid=energy-edit-dialog]'],
    steps: [...EN_TAB, { click: '[data-card=meter-ch1] [data-testid=card-energy-edit], [data-code=meter-ch1] [data-testid=energy-edit]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·用电分类·编辑·就地新建区域', storage: EN, ready: '[data-testid=ef-area-form]', strict: ['[data-testid=energy-edit-dialog]'],
    steps: [...EN_TAB, { click: '[data-card=meter-ch1] [data-testid=card-energy-edit], [data-code=meter-ch1] [data-testid=energy-edit]' }, { click: '[data-testid=ef-new-sub]' }, { click: '[data-testid=ef-new-area]' }] },
  // 多路进线确认框（决策记录 2026-12-10）：假数据里已有总表 meter-main，把 meter-new 勾成总表保存 → 409 multi_total_confirm → 弹框
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·用电分类·多路进线确认框', storage: EN, ready: '[data-testid=multi-total-list] li', strict: ['[data-testid=multi-total-confirm]'],
    steps: [...EN_TAB, { click: '[data-card=meter-new] [data-testid=card-energy-edit], [data-code=meter-new] [data-testid=energy-edit]' },
      { click: 'label:has([data-testid=ef-total])' }, { click: '[data-testid=energy-save]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·用电分类·批量', storage: EN, ready: '[data-testid=ef-cat]', strict: ['[data-testid=energy-batch-dialog]'],
    steps: [...EN_TAB, { click: 'label:has([data-testid=pick-all-card]), label:has([data-testid=pick-all])' }, { click: '[data-testid=energy-batch]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·用电分类·区域', storage: EN, ready: '[data-testid=area-name]', strict: ['[data-testid=area-dialog]'],
    steps: [...EN_TAB, { click: '[data-testid=area-new]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加电表·用电配置', storage: EN, ready: '[data-testid=add-energy]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, { click: '[data-testid=add-device]' }, { click: '[data-testid=pick-cat]' }, { click: '[role=option]:has-text("电表")' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·配置电表·用电配置', storage: EN, ready: '[data-testid=edit-energy]', strict: ['[data-testid=edit-energy]'],
    steps: [...DEVCFG, { click: '[data-card=power-02] [data-testid=card-edit], [data-code=power-02] [data-testid=edit-device]' }] },
  { app: 'admin', path: '/models', name: '管理 型号库·用电大类', storage: EN, steps: [{ click: '[data-testid=tab-energy-dict]' }], ready: '[data-testid=energy-dict]', strict: ['[data-testid=energy-dict-cards]'] },
  { app: 'admin', path: '/models', name: '管理 型号库·用电大类·编辑', storage: EN, ready: '[data-testid=ecat-name]', strict: ['[data-testid=ecat-dialog]'],
    steps: [{ click: '[data-testid=tab-energy-dict]' }, { click: '[data-testid=ecat-card-edit-hvac], [data-testid=ecat-edit-hvac]' }] },
  { app: 'admin', path: '/models', name: '管理 型号库·用电大类·停用确认', storage: EN, ready: '[data-testid=ecat-off-ok]', strict: ['[data-testid=ecat-off-dialog]'],
    steps: [{ click: '[data-testid=tab-energy-dict]' }, { click: '[data-testid=ecat-card-toggle-hvac], [data-testid=ecat-toggle-hvac]' }] },
  // 项目阶段（P1-08）：阶段条、两个对话框、跟进阶段的设备配置说明、登记审核「通过」对话框按 PROJECT_STAGE_FLOW 两种状态
  { app: 'admin', path: '/projects/62', name: '管理 项目详情·阶段条（跟进）', ready: '[data-testid=stage-sign]', strict: ['[data-testid=stage-bar]'] },
  { app: 'admin', path: '/projects/62', name: '管理 项目详情·标记已签合同对话框', steps: [{ click: '[data-testid=stage-sign]' }], ready: '[data-testid=sign-dialog]', strict: ['[data-testid=sign-dialog]'] },
  { app: 'admin', path: '/projects/63', name: '管理 项目详情·标记已交付对话框', steps: [{ click: '[data-testid=stage-deliver]' }], ready: '[data-testid=deliver-dialog]', strict: ['[data-testid=deliver-dialog]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·许可卡片', ready: '[data-testid=lic-模块]', strict: ['[data-testid=license-card]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·续费对话框', steps: [{ click: '[data-testid=lic-renew]' }], ready: '[data-testid=renew-products]', strict: ['[data-testid=renew-products]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·改开通模块对话框', steps: [{ click: '[data-testid=lic-products]' }], ready: '[data-testid=lic-prods]', strict: ['[data-testid=lic-prods]'] },
  { app: 'admin', path: '/projects/62', name: '管理 项目详情·设备配置（跟进）', steps: [{ click: '[data-testid=tab-devcfg]' }], ready: '[data-testid=devcfg-lead]', strict: ['[data-testid=devcfg-lead]'] },
  { app: 'admin', path: '/projects/applications', name: '管理 登记审核·通过对话框（开关关）', steps: APPROVE, ready: '[data-testid=approve-license]', strict: ['[data-testid=app-act-dialog]'] },
  { app: 'admin', path: '/projects/applications', name: '管理 登记审核·通过对话框（开关开）', storage: { 'newco.mockStageFlow': '1' }, steps: APPROVE, ready: '[data-testid=approve-desc]', strict: ['[data-testid=app-act-dialog]'] },
  // 孪生图（组态孪生图 PR-6）：21 = 平台已发布第 7 版 + 草稿（mockTwin.js 种子）；手机上只看（没有发布 / 回滚）、「请在电脑上编辑」；
  // 31 用租户管理员看（只读：没有写按钮，手机上只有提示语）。工艺图本身宽于屏幕时在图自己的横向滚动容器里（TwinProcess2D）
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·孪生图', steps: TWIN, ready: '[data-testid=twin-issue], [data-testid=twin-issues] p' },
  // 页签预览的工艺图在窄手机上不横滑（计划 §9.3 第 2 条）：预览 = 看板模拟图 + 4# 空压机；6 台、两台并联冷干机两种站形
  ...['', 'c6', 'dryers2'].map((k) => ({ app: 'admin', path: '/projects/21', name: `管理 项目详情·孪生图·手机清单预览（${k ? TWIN_CASE[k] : '4 台空压机'}）`, storage: k ? { 'newco.mock.twinBoard': k } : undefined,
    steps: TWIN, viewports: NARROW, ready: '[data-testid=twin-list]', noScroll: ['.tw2d-wrap'], twin: { list: 9 } })),
  // 手机上只看不改（强哥 12-12）：发布 / 回滚 / 撤销草稿都不在手机上，只有「请在电脑上编辑」提示 + 2D / 3D 和版本记录（没有写入口由 twin-admin-tab.vitest 断言）
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·孪生图·手机只看（请在电脑上编辑）', steps: TWIN, ready: '[data-testid=twin-edit-hint]' },
  // 编辑器路由在手机上（编辑器设计 §5）：「请在电脑上编辑」+ 草稿只读预览，不加载编辑器；整页没有侧栏，内容区是 <main>。横屏 844 宽也按手机（触屏、短边 < 760，twin-editor-gate.vitest 有一条），这里只量竖屏两档
  { app: 'admin', path: '/projects/21/twin', name: '管理 孪生图编辑器·手机（请在电脑上编辑）', viewports: VIEWPORTS.slice(0, 2), content: 'main', ready: '[data-testid=twin-phone-preview] svg' },
  { app: 'admin', path: '/projects/31', name: '管理 项目详情·孪生图·只读（租户管理员）', storage: { 'newco.adminMockRole': 'tenant_admin' }, steps: TWIN, ready: '[data-testid=twin-readonly], [data-testid=twin-edit-hint]' },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·账号', steps: [{ click: '[data-testid=tab-users]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·操作日志', steps: [{ click: '[data-testid=tab-logs]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设置', steps: [{ click: '[data-testid=tab-settings]' }] },
  { app: 'admin', path: '/agents/2', name: '管理 服务商详情·账号', steps: [{ click: '[data-testid=tab-users]' }] },
  { app: 'admin', path: '/agents/2', name: '管理 服务商详情·操作日志', steps: [{ click: '[data-testid=tab-logs]' }] },
  { app: 'admin', path: '/agents/2', name: '管理 服务商详情·设置', steps: [{ click: '[data-testid=tab-settings]' }] },
  { app: 'admin', path: '/agents/2', name: '管理 服务商详情·品牌（平台）', steps: [{ click: '[data-testid=tab-brand]' }], ready: '[data-testid=brand-enabled]', strict: ['[data-testid=brand-panel]'] },
  // 登记网关（P1-10）：不选网关资产，成功后对话框里显示平台编号（大写）供贴标
  { app: 'admin', path: '/gateways', name: '管理 网关状态·登记网关', ready: '[data-testid=gw-reg-name]', strict: ['[data-testid=gw-register]'], steps: [{ click: '[data-testid=gw-register-btn]' }] },
  { app: 'admin', path: '/gateways', name: '管理 网关状态·登记网关·成功编号', ready: '[data-testid=gw-reg-done]', strict: ['[data-testid=gw-register]'],
    steps: [{ click: '[data-testid=gw-register-btn]' }, { click: '[data-testid=gw-reg-station]' }, { click: '[role=option]:has-text("惠山")' }, { fill: '[data-testid=gw-reg-name]', value: '1 号站房网关' }, { click: '[data-testid=gw-reg-ok]' }] },
  { app: 'admin', path: '/models', name: '管理 型号库·品牌', steps: [{ click: '[data-testid=tab-brands]' }] },
  { app: 'admin', path: '/models', name: '管理 型号库·类别', steps: [{ click: '[data-testid=tab-categories]' }] },
  { app: 'admin', path: '/models', name: '管理 型号库·站房类型', steps: [{ click: '[data-testid=tab-station-types]' }] },
  // P1-05 3D 图元模板下拉：新建弹窗里展开；编辑弹窗用 10 号型号（假数据里它的模板是清单外的旧值 vfd）
  { app: 'admin', path: '/models', name: '管理 型号库·新建型号·3D 模板下拉展开', ready: '[role=listbox]', strict: ['[data-testid=md-twin-field]', '[role=listbox]'],
    steps: [{ click: '[data-testid=model-new]' }, { click: '[data-testid=md-twin]' }] },
  { app: 'admin', path: '/models/10', name: '管理 型号详情·编辑·3D 模板清单外旧值', ready: '[data-testid=me-twin-field]', strict: ['[data-testid=me-twin-field]'],
    steps: [{ click: '[data-testid=model-edit]' }] },
  // 系列 / 规格（P2-02）：开关开时的列表、型号详情「规格」页签（平台管理员 / 服务商只读）、加一条 / 编辑 / 粘贴对话框、添加设备选规格；关时的三处见上面原有条目，另补 360
  { app: 'admin', path: '/models', name: '管理 型号库·系列（规格开）', storage: MS, viewports: W360, ready: '[data-testid=spec-n-2], [data-testid=spec-n-sub-2]' },
  { app: 'admin', path: '/models/2', name: '管理 型号详情·规格', storage: MS, viewports: W360, ready: '[data-testid=specs-panel]', strict: ['[data-testid=specs-panel]'], steps: [{ click: '[data-testid=tab-specs]' }] },
  { app: 'admin', path: '/models/2', name: '管理 型号详情·规格·服务商只读', storage: { ...MS, ...AGENT }, viewports: W360, ready: '[data-testid=specs-panel]', steps: [{ click: '[data-testid=tab-specs]' }] },
  { app: 'admin', path: '/models/2', name: '管理 型号详情·规格·编辑（第 2 条，非默认）', storage: MS, viewports: W360, ready: '[data-testid=sd-suffix]', strict: ['[data-testid=spec-dialog]'],
    steps: [{ click: '[data-testid=tab-specs]' }, { click: '[data-testid=specs-cards] li:nth-child(2) button, [data-testid=specs-table] tbody tr:nth-child(2) button' }] },
  { app: 'admin', path: '/models/2', name: '管理 型号详情·规格·粘贴预览', storage: MS, viewports: W360, ready: '[data-testid=paste-row-2]', strict: ['[data-testid=spec-paste-dialog]'],
    steps: [{ click: '[data-testid=tab-specs]' }, { click: '[data-testid=spec-paste]' }, { fill: '[data-testid=paste-text]', value: '后缀\t完整型号\tct_ratio\ti_max_a\n-H\t\t300\t6\n-LONG-SUFFIX-FOR-WIDTH\tDTSU666-LONG-SUFFIX-FOR-WIDTH-CHECK\t400\t6' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备·选规格', storage: MS, viewports: W360, ready: '[data-testid=spec-pick]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, ...ADD_DTSU] },
  // 按表单族分添加设备表单（P2-04a）：模拟 CATEGORY_FORMS 开（me.js、mockModels.js 读 newco.mockCategoryForms），用电分类也开（电表表单带用电配置、设备表单带区域）
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备·电表表单', storage: { ...CF, ...EN }, viewports: W360, ready: '[data-testid=meter-form]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, ...ADD_DTSU] },
  // 量整个对话框：冷机的假型号名很长（「冷水机组控制器 Modbus 映射 · 螺杆机控制器（经 BMS 网关）」），合并前公共部分的 grid 被它撑宽、要横着滑（P2-04a 评审第 1 轮）；开关关时也量一遍
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备·设备表单', storage: { ...CF, ...EN }, viewports: W360, ready: '[data-testid=df-area]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, ...ADD_CHILLER] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备·长型号名（表单开关关）', storage: EN, viewports: W360, ready: '[data-testid=ownership]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, ...ADD_CHILLER] },
  // 新建型号按表单族分表单（P2-05）：模拟 CATEGORY_FORMS 开（me.js、mockModels.js 读 newco.mockCategoryForms）。整个对话框按页面量溢出（品牌在没有型号的类别里选名字最长的
  // 「阿特拉斯·科普柯」，有型号的类别里它排在长列表下面、横屏点不到，选本类别已有的；冷机的假规格参数里有一个长显示名，量窄屏下标签换行）。strict 只量新加的那一块：对话框原有部分（36px 输入框、32px 核实方式按钮）
  // 没按 strict 改过，改了开关关时就不是「和现在一样」。输入框里不填长字：输入框自己横向裁字是正常的，③ 会把它当成被裁掉。开关关的同一路径也量一遍
  { app: 'admin', path: '/models', name: '管理 型号库·新建型号·电表表单', storage: MCF, viewports: W360, ready: '[data-testid=mf-meter]', strict: ['[data-testid=mf-meter]'], steps: newModel('电表', '正泰') },
  { app: 'admin', path: '/models', name: '管理 型号库·新建型号·设备表单（长规格参数名）', storage: MCF, viewports: W360, ready: '[data-testid=mf-device]', strict: ['[data-testid=mf-device]'], steps: newModel('冷机', '通用') },
  { app: 'admin', path: '/models', name: '管理 型号库·新建型号·传感器表单', storage: MCF, viewports: W360, ready: '[data-testid=mf-sensor]', strict: ['[data-testid=mf-sensor]'], steps: newModel('压力变送器') },
  { app: 'admin', path: '/models', name: '管理 型号库·新建型号·温控器表单', storage: MCF, viewports: W360, ready: '[data-testid=mf-thermostat]', strict: ['[data-testid=mf-thermostat]'], steps: newModel('房间温控器') },
  { app: 'admin', path: '/models', name: '管理 型号库·新建型号（表单开关关）', viewports: W360, ready: '[data-testid=model-dialog]', steps: newModel('电表') },
  // 温控器、传感器两套（P2-04b）：温控器「一次加一层楼」填好范围（假数据 1 号楼 3 层有 301–305）停在预览；传感器选「接在采集模块的通道上」（藏掉总线和地址）
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备·温控器一次加一层', storage: { ...CF, ...EN }, viewports: W360, ready: '[data-testid=tf-preview]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, ...ADD_THERMO, { fill: '[data-testid=dev-code]', value: 'rt' }, { fill: '[data-testid=dev-unit]', value: '11' }, { click: 'label:has([data-testid=tf-batch])' },
      { select: '[data-testid=tf-floor]', value: { label: '1 号楼 / 3 层' } }, { fill: '[data-testid=tf-from]', value: '301' }, { fill: '[data-testid=tf-to]', value: '305' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备·传感器表单', storage: { ...CF, ...EN }, viewports: W360, ready: '[data-testid=sf-ai-hint]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, ...ADD_SENSOR, { click: 'label:has([data-testid=sf-access-ai_channel])' }] },
  { app: 'admin', path: '/models', name: '管理 型号库（规格关，360）', viewports: [{ name: '360', width: 360, height: 780 }] },
  { app: 'admin', path: '/models/2', name: '管理 型号详情（规格关，360）', viewports: [{ name: '360', width: 360, height: 780 }] },
  // 点表 AI 导入（P2-30b）：开关开；2 号型号有四次导入（401 等核对、402 整理中、403 失败、404 已取消）
  { app: 'admin', path: '/models/2', name: '管理 型号详情·AI 导入', storage: AI, viewports: W360, ready: '[data-testid=import-list]', strict: ['[data-testid=profile-imports]'] },
  { app: 'admin', path: '/models/2', name: '管理 型号详情·AI 导入·上传', storage: AI, viewports: W360, ready: '[data-testid=import-agree]', strict: ['[data-testid=import-dialog]'], steps: [{ click: '[data-testid=import-new]' }] },
  { app: 'admin', path: '/models/2/imports/401', name: '管理 AI 导入·等核对', storage: AI, viewports: W360, ready: '[data-testid=import-review]', strict: ['[data-testid=import-page]'] },
  { app: 'admin', path: '/models/2/imports/401', name: '管理 AI 导入·等核对·字节序卡', storage: { ...AI, 'newco.mockImportCards': '1', 'newco.mockImportOrder': '1' }, viewports: W360, ready: '[data-testid=order-card-ok]', strict: ['[data-testid=import-page]'],
    steps: [{ click: '[data-testid=order-pick-CDAB]' }] },
  { app: 'admin', path: '/models/2/imports/401', name: '管理 AI 导入·等核对·字节序没写', storage: { ...AI, 'newco.mockImportCards': '1' }, viewports: W360, ready: '[data-testid=order-card-ok]', strict: ['[data-testid=import-page]'] },
  { app: 'admin', path: '/models/2/imports/401', name: '管理 AI 导入·核对一行', storage: AI, viewports: W360, ready: '[data-testid=source]', strict: ['[data-testid=review-detail-1]'], steps: [{ click: '[data-testid=review-open-1]' }] },
  { app: 'admin', path: '/models/2/imports/401', name: '管理 AI 导入·不用核对的格', storage: AI, viewports: W360, ready: '[data-testid=cell-type]', strict: ['[data-testid=review-detail-4]'], steps: [{ click: '[data-testid=review-open-4]' }] },
  { app: 'admin', path: '/models/2/imports/401', name: '管理 AI 导入·AI 漏掉的一行', storage: AI, viewports: W360, ready: '[data-testid=source]', strict: ['[data-testid=review-detail-6]'], steps: [{ click: '[data-testid=review-open-6]' }] },
  { app: 'admin', path: '/models/2/imports/402', name: '管理 AI 导入·整理中', storage: AI, viewports: W360, ready: '[data-testid=import-waiting]', strict: ['[data-testid=import-page]'] },
  { app: 'admin', path: '/models/2/imports/403', name: '管理 AI 导入·失败', storage: AI, viewports: W360, ready: '[data-testid=import-failed]', strict: ['[data-testid=import-page]'] },
  { app: 'admin', path: '/models/2/imports/401', name: '管理 AI 导入·取消确认', storage: AI, viewports: W360, ready: '[data-testid=import-cancel-ok]', strict: ['[data-testid=import-cancel-dialog]'], steps: [{ click: '[data-testid=import-cancel]' }] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·设备配置·添加设备（规格关，360）', viewports: [{ name: '360', width: 360, height: 780 }], ready: '[data-testid=ownership]', strict: ['[data-testid=add-device-dialog]'],
    steps: [...DEVCFG, { click: '[data-testid=add-device]' }] },
  // 自动化页签（自动化 A 期 R6a）：模拟 AUTOMATION_RULES 开；列表、没在判断、停用确认（手机上是底部面板）、空状态（62 没有规则）、只读（租户管理员，31）
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·自动化·没在判断', storage: { ...AUTO, 'newco.mock.rulesCase': 'stopped' }, steps: AUTO_TAB, viewports: W360,
    ready: '[data-testid=rules-stopped]', strict: ['[data-testid=automation-tab]'] },
  { app: 'admin', path: '/projects/21', name: '管理 项目详情·自动化·停用确认', storage: AUTO, steps: [...AUTO_TAB, { click: 'div[data-testid^=rule-card-]:nth-child(2) button' }], viewports: W360.filter((v) => v.width < 768),
    ready: '[data-testid=rule-disable-alarms]', strict: ['[data-testid=rule-disable-dialog]'], fullWidth: ['[data-testid=rule-disable-dialog]'] },
  // 搭建页（R6b）：模拟里 100 = 发布过、有草稿（时间段 + 一组条件）；改错一处
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页', storage: AUTO, viewports: W360, ready: '[data-testid=rule-sentence]', strict: ['[data-testid=rule-builder]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页·填错了', storage: AUTO, steps: [{ fill: '[data-path="trigger.value"]', value: '9' }], viewports: W360, ready: '[data-testid=field-msg]', strict: ['[data-testid=rule-builder]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页·到点', storage: AUTO, steps: [{ click: '[data-testid=type-schedule]' }, { fill: '[data-path="trigger.during"]', value: '2100' }], viewports: W360, ready: '[data-path="trigger.during"]', strict: ['[data-testid=rule-builder]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页·选设备', storage: AUTO, steps: [{ click: 'button[data-path="trigger.targets"]' }], viewports: W360, ready: '[data-slot=popover-content]', strict: ['[data-slot=popover-content]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页·改名', storage: AUTO, steps: [{ click: '[data-testid=rule-rename]' }], viewports: W360.filter((v) => v.width < 768), ready: '[data-testid=rename-dialog]', strict: ['[data-testid=rename-dialog]'], fullWidth: ['[data-testid=rename-dialog]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页·别人也改了', storage: { ...AUTO, 'newco.mock.rulesCase': 'conflict' }, steps: [{ fill: '[data-path="trigger.value"]', value: '0.5' }], viewports: W360.filter((v) => v.width < 768), ready: '[data-testid=conflict-mine]', strict: ['[data-testid=rule-conflict]'], fullWidth: ['[data-testid=rule-conflict]'] },
  // R6c：发布确认、删除草稿确认（手机上是底部面板；模拟里 103 = 没发布过的草稿）
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页·发布确认', storage: AUTO, steps: [{ click: '[data-testid=rule-publish]' }], viewports: W360.filter((v) => v.width < 768),
    ready: '[data-testid=publish-dialog]', strict: ['[data-testid=publish-dialog]'], fullWidth: ['[data-testid=publish-dialog]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页·丢弃草稿确认', storage: AUTO, steps: [{ click: '[data-testid=rule-discard]' }], viewports: W360.filter((v) => v.width < 768),
    ready: '[data-testid=rule-drop]', strict: ['[data-testid=rule-drop]'], fullWidth: ['[data-testid=rule-drop]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·搭建页·没存上', storage: { ...AUTO, 'newco.mock.rulesCase': 'down' }, steps: [{ fill: '[data-path="trigger.value"]', value: '0.5' }], viewports: W360, ready: '[data-testid=rule-state] button', strict: ['[data-testid=rule-builder]'] },
  { app: 'admin', path: '/projects/21/automation/rules/103', name: '管理 自动化·搭建页·删除草稿确认', storage: AUTO, steps: [{ click: '[data-testid=rule-delete]' }], viewports: W360.filter((v) => v.width < 768),
    ready: '[data-testid=rule-drop]', strict: ['[data-testid=rule-drop]'], fullWidth: ['[data-testid=rule-drop]'] },
  // R7：版本（点开看内容）、退回确认、刚被别人停用、触发记录（点开看每个条件）、只读
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·版本', storage: AUTO, steps: [{ click: '[data-testid=view-versions]' }, { click: '[data-testid=version-look-1]' }], viewports: W360, ready: '[data-testid=version-body-1] [data-testid=change]', strict: ['[data-testid=rule-builder]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·版本·退回确认', storage: AUTO, steps: [{ click: '[data-testid=view-versions]' }, { click: '[data-testid=version-back-1]' }], viewports: W360.filter((v) => v.width < 768),
    ready: '[data-testid=rollback-sentence]', strict: ['[data-testid=rollback-dialog]'], fullWidth: ['[data-testid=rollback-dialog]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·版本·退回时刚被停用', storage: { ...AUTO, 'newco.mock.rulesCase': 'raced' }, steps: [{ click: '[data-testid=view-versions]' }, { click: '[data-testid=version-back-1]' }, { click: '[data-testid=rollback-ok]:not([disabled])' }], viewports: W360.filter((v) => v.width < 768),
    ready: '[data-testid=rollback-err]', strict: ['[data-testid=rollback-dialog]'], fullWidth: ['[data-testid=rollback-dialog]'] },
  { app: 'admin', path: '/projects/21/automation/rules/100', name: '管理 自动化·触发记录', storage: AUTO, steps: [{ click: '[data-testid=view-runs]' }, { click: '[data-testid=run-look-899]' }], viewports: W360, ready: '[data-testid=run-facts-899]', strict: ['[data-testid=rule-builder]'] },
  { app: 'admin', path: '/projects/31/automation/rules/100', name: '管理 自动化·版本·只读（租户管理员）', storage: { ...AUTO, 'newco.adminMockRole': 'tenant_admin' }, steps: [{ click: '[data-testid=view-versions]' }], ready: '[data-testid=version-1]', strict: ['[data-testid=rule-builder]'] },
  { app: 'admin', path: '/projects/62', name: '管理 项目详情·自动化·空状态', storage: AUTO, steps: AUTO_TAB, ready: '[data-testid=rules-empty]' },
  { app: 'admin', path: '/projects/31', name: '管理 项目详情·自动化·只读（租户管理员）', storage: { ...AUTO, 'newco.adminMockRole': 'tenant_admin' }, steps: AUTO_TAB, ready: '[data-testid^=rule-card-], [data-testid=rules-table]' },
  // 没进清单的入口：管理平台 /forbidden（「没有任何有效授权」页）要一个没有任何授权的账号才到得了，假数据的开发用户有全部权限，
  // 会被路由守卫送回首页；它是一张居中的小卡片，没有表格。等假数据支持无授权角色后再加。
]
