// 孪生图页签（组态孪生图 PR-6）的纯函数：显隐、来源叫法、问题清单文案、版本徽标、报错翻译、导入文件解析。界面见 components/TwinTab.vue。
import { can } from './me.js'
import { errText } from './api.js'

/** 页签：caps.twin_layout 不是 none 就显示（6 个角色都能读；后端 authz.ADMIN_CAPS） */
export const canSeeTwin = () => can('twin_layout')
/** 写按钮：能力 rw 且后端说这个项目能编辑（服务商只限本服务商名下，演示账号能力已降成 ro） */
export const canEditTwin = (status) => can('twin_layout', 'rw') && !!status?.can_edit

// 客户现在看到的来源（界面设计 1.2）：界面上不出现 config-local 这类词
export const SOURCES = { db: '平台已发布', repo: '仓库文件', local: '主机文件', auto: '自动图', default: '默认图（只画空压机）' }
export const CHAIN = ['db', 'repo', 'local', 'auto']
export const LEVEL = { error: '错误', warn: '提醒', info: '提示' }
// 问题码 → 标题（找不到对应设备时用；界面设计 1.4 的对照表）
const CODE_TITLE = { review_pending: '系统猜的地方', device_gone: '设备已不在本站', point_gone: '测点已不在本站', pipe_dropped: '管道已拿掉', overlay_orphan: '改动指向不存在的设备',
  new_device: '新设备没摆到图上', unbound_point: '必绑测点没有绑', open_port: '设备没有接管道', dangling_pipe: '管道缺一端', unknown_ref: '引用了不存在的东西',
  unknown_template: '模板找不到', unknown_format: '认不出文件格式', other_station: '不是本项目的文件', mode_mismatch: '格式对不上', bad_json: '不是合法的 JSON',
  too_large: '文件太大', unusable: '这一份画不出来' }
// 草稿 / 导入（严格模式）里同一个码是 error：图里引用了别站的设备 / 测点，不能发布——不是「已不在本站、已自动摘掉」
const ERROR_TITLE = { device_gone: '引用了不在本站的设备', point_gone: '引用了不在本站的测点' }
/** 手机上弹窗改成从底部升起的面板（界面设计 1.9）；加在 DialogContent 上 */
export const SHEET = 'max-md:inset-x-0 max-md:top-auto max-md:bottom-0 max-md:left-0 max-md:max-w-none! max-md:translate-x-0 max-md:translate-y-0 max-md:rounded-b-none max-md:rounded-t-2xl max-md:max-h-[90svh] max-md:overflow-y-auto max-md:pb-[max(1.5rem,env(safe-area-inset-bottom))] max-md:data-[state=open]:zoom-in-100 max-md:data-[state=closed]:zoom-out-100 max-md:data-[state=open]:slide-in-from-bottom max-md:data-[state=closed]:slide-out-to-bottom'
export const CLOSE_BIG = 'max-md:[&>[data-slot=dialog-close]]:top-1 max-md:[&>[data-slot=dialog-close]]:right-1 max-md:[&>[data-slot=dialog-close]]:grid max-md:[&>[data-slot=dialog-close]]:size-11 max-md:[&>[data-slot=dialog-close]]:place-items-center'   // 手机上右上角的叉放大到好点

/** 问题清单的一条：标题优先用图上的设备「名称 + 位号」，其次问题码的中文叫法；dev = 用来在预览图上定位的设备 id */
export function issueRow(i, devices = []) {
  const d = devices.find((x) => x.id === (i.device || i.ref) || (i.device && x.device === i.device))
  const name = d ? [d.name, d.tag].filter(Boolean).join(' ') : i.name
  // where：说明里去掉了位置前缀、标题又不是设备名时，位置（如 assets[3]）单独小字显示，几条同样的问题才分得出来
  return { ...i, msg: issueText(i, !!(d && name)), where: !(d && name) && i.path ? i.path : null, title: name || (i.level === 'error' && ERROR_TITLE[i.code]) || CODE_TITLE[i.code] || `结构有问题（${LEVEL[i.level] || '提示'}）`, dev: d?.id || null }
}

// 接口代号 → 叫法（模板 ports；没列的照原样，前面加「接口」）
const PORT = { in: '进口', out: '出口', bp: '旁通口', a: 'A 口', b: 'B 口', suction: '吸入口', discharge: '排出口', process: '取压口',
  condIn: '冷凝进水口', condOut: '冷凝出水口', evapIn: '蒸发进水口', evapOut: '蒸发出水口' }
const portName = (p) => PORT[p] || (/^(in|out|b)(\d+)$/.test(p) ? `${PORT[p.replace(/\d+$/, '')]} ${p.match(/\d+$/)[0]}` : `接口 ${p}`)
const REF_KEY = { part_of: '所属设备', select: '点选联动的设备', status_of: '状态跟随的设备' }
/** 问题说明换成人话（强哥 12-11：发布提醒前面别露「bindings.f-01.dp：」这种内部代码）。
 *  后端 msg 带「位置：」前缀给导入文件排错用；界面上去掉位置前缀，标题已是设备名时再去掉开头的设备 id，常见两条提醒改写。 */
export function issueText(i, named = false) {
  let m = String(i.msg ?? '')
  if (i.path && m.startsWith(`${i.path}：`)) m = m.slice(i.path.length + 1)
  const ref = i.ref || i.device
  if (ref) {
    const esc = ref.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    if (named) m = m.replace(new RegExp(`^${esc}(（[^）]*）)?：`), '')
    m = m.replace(new RegExp(`^${esc}\\.(part_of|select|status_of) `), (_, k) => (named ? REF_KEY[k] : `${ref} 的${REF_KEY[k]}`))
  }
  if (i.code === 'bad_band') m = '压力带的数不对：要有下限、加载、卸载、上限四个数，从小到大'
  if (i.code === 'unbound_point') m = m.replace(/必绑测点 (\S+?)（(.*?)）未绑/, (_, k, label) => `必绑测点「${label || k}」还没绑`)
  if (i.code === 'open_port') m = m.replace(/接口 (\S+) 没有连接（管路敞口或漏配拓扑）/, (_, p) => `${portName(p).replace(/[\da-zA-Z]$/, '$& ')}没接管道（管道敞口，或拓扑里漏了这根管）`)
  return m
}

/** 版本行的徽标 */
export function versionBadges(v) {
  return [...(v.current ? [{ text: '当前显示', tone: 'ok' }] : []), ...(v.rollback_of_seq ? [{ text: `回滚自第 ${v.rollback_of_seq} 版`, tone: 'muted' }] : [])]
}

/** 写操作的报错：409 draft_conflict 的 detail 是对象（errText 认不了）；422 twin_invalid 的 detail 是问题清单 */
export function twinErr(e) {
  if (e?.code === 'draft_conflict') { const d = e.info || {};   // req 把对象 detail 原样放在 info（detail 已变成一句「HTTP 409」）
    return `${d.by || '别人'}${d.at ? ` ${shortTime(d.at)}` : ''} 刚改过这张图的草稿，已重新载入。关掉这个窗口，看一眼最新的草稿再操作` }
  if (e?.code === 'twin_invalid') return `有 ${e.items?.length || 0} 个问题，见下面清单`
  if (e?.code === 'too_large') return '文件太大：超过 512 KB'
  if (e?.code === 'confirm_required') return '站码不对'
  return errText({ ...e, detail: typeof e?.detail === 'string' ? e.detail : e?.message })
}

/** 导入：读文件文本 → JSON。坏文件不抛错，返回 { issues }（导入弹窗照样逐条列出，不白屏） */
export function parseImport(text) {
  let c
  try { c = JSON.parse(text) } catch (e) { return { issues: [{ level: 'error', code: 'bad_json', msg: `文件不是合法的 JSON：${e.message}` }] } }
  if (!c || typeof c !== 'object' || Array.isArray(c)) return { issues: [{ level: 'error', code: 'unknown_format', msg: '文件最外层应该是一个对象（{ … }）' }] }
  return { content: c, issues: [] }
}

/** 北京时间「12-09 16:42」 */
export const shortTime = (t) => (t ? new Date(new Date(t).getTime() + 8 * 3600e3).toISOString().slice(5, 16).replace('T', ' ') : '')

/** 把 JSON 存成文件下载 */
export function downloadJson(obj, name) {
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' })), download: name })
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

// 手机：只看，不给编辑 / 发布 / 回滚（强哥 12-12「手机上不要有编辑功能 只要看就行」）。
// 窄屏（< 768）之外，横过来的大屏手机（触屏、短边 < 760）也算手机——横屏宽度可能过 768，不能只看宽度
export const phoneDevice = () => { try { return matchMedia('(pointer: coarse)').matches && Math.min(screen.width, screen.height) < 760 } catch { return false } }
