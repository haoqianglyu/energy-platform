// 网关远程升级：版本列表、上传、补传、下架，网关抽屉的「程序升级」。真挂载组件，只 mock 接口。菜单和开关见 admin-nav.test.mjs。
import { createHash } from 'node:crypto'
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const api = vi.hoisted(() => ({})), NAMES = ['otaReleases', 'createOtaRelease', 'uploadOtaArtifact', 'yankOtaRelease', 'gatewayOta']
vi.mock('../src/admin/api.js', async (orig) => { const m = await orig(); return { ...m, api: { ...m.api, ...Object.fromEntries(NAMES.map((k) => [k, (...a) => api[k](...a)])) } } })
vi.mock('vue-router', () => ({ RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' } }))
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import { readManifest } from '../src/admin/ota.js'
import ReleaseList from '../src/admin/components/ota/ReleaseList.vue'
import GatewayOta from '../src/admin/components/drawer/GatewayOta.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick(); await new Promise((r) => setTimeout(r, 2)) } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const sha = (s) => createHash('sha256').update(s).digest('hex')
const PKG = { aarch64: 'arm 的包', x86_64: 'x86 的包' }
const arts = (done = []) => Object.entries(PKG).map(([arch, s]) => ({ arch, python: '3.13', size: 6000000, sha256: sha(s), uploaded: done.includes(arch) }))
const rel = (x) => ({ id: 7, version: '0.4.2', status: 'uploading', git_sha: 'a'.repeat(40), kid: 'k', min_from: '0.4.0', rollback_floor: '0.4.0', artifacts: arts(), notes: '', created_at: '2026-12-16T01:00:00Z', created_by_name: '张三', ready_at: null, yanked_at: null, yank_reason: '', ...x })
const manifest = (x = {}) => JSON.stringify({ kid: 'k', sig: 's', payload: JSON.stringify({ type: 'ota.release.v1', version: '0.4.2', git: 'a'.repeat(40), created_at: '', min_from: '0.4.0', rollback_floor: '0.4.0', artifacts: arts(), ...x }) })
const file = (name, s) => new File([s], name)
async function choose(...files) { const i = $('ota-files'); Object.defineProperty(i, 'files', { value: files, configurable: true }); i.dispatchEvent(new Event('change', { bubbles: true })); await settle() }
let w, anim
async function open(comp, props = {}) { w = mount(comp, { attachTo: document.body, props }); await settle() }
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = { role: 'platform_admin', features: { gateway_ota: true } }
  api.otaReleases = vi.fn(async () => ({ items: [rel({ artifacts: arts(['aarch64']) })], total: 1, page: 1, page_size: 20 }))
  api.createOtaRelease = vi.fn(async () => rel())
  api.uploadOtaArtifact = vi.fn(async (id, h, f, p) => { p(100); return { uploaded: true } })
  api.yankOtaRelease = vi.fn(async () => rel({ status: 'yanked' }))
})
afterEach(() => { Element.prototype.animate = anim; w?.unmount(); w = null; document.body.innerHTML = ''; me.value = null })

describe('发布清单', () => {
  test('信封里的内容读得出来；不是清单的一律不认', () => {
    expect(readManifest(manifest())).toMatchObject({ version: '0.4.2', min_from: '0.4.0', artifacts: [{ arch: 'aarch64' }, { arch: 'x86_64' }] })
    for (const bad of ['', '{}', '[]', 'x', manifest({ type: 'x' }), manifest({ artifacts: [] }), manifest({ artifacts: [{ sha256: 'x' }] }), JSON.parse(manifest()).payload]) expect(readManifest(bad)).toBeNull()
  })
})

describe('上传版本', () => {
  test('清单和包一起选：按内容对上，先传清单再传包；不认识的文件说出来', async () => {
    await open(ReleaseList); await click('ota-upload-open')
    expect($('ota-go').disabled).toBe(true)
    await choose(file('随便起的名.tar.gz', PKG.x86_64), file('release.json', manifest()), file('别的.tar.gz', '别的'), file('a.tar.gz', PKG.aarch64))
    expect($('ota-info').textContent).toContain('0.4.2'); expect($('ota-unknown').textContent).toContain('别的.tar.gz')
    await click('ota-go')
    expect(api.createOtaRelease).toHaveBeenCalledWith({ manifest: manifest() })
    expect(api.uploadOtaArtifact.mock.calls.map((c) => [c[0], c[1]])).toEqual([[7, sha(PKG.aarch64)], [7, sha(PKG.x86_64)]])
    expect($('ota-upload')?.dataset.state).not.toBe('open')
  })
  test('传到一半断了：再点一次接着传，不重建、不重传传好的', async () => {
    let n = 0
    api.uploadOtaArtifact = vi.fn(async () => { if (++n === 2) throw new ApiError(0, '断了'); return { uploaded: true } })
    await open(ReleaseList); await click('ota-upload-open')
    await choose(file('r.json', manifest()), file('a', PKG.aarch64), file('b', PKG.x86_64)); await click('ota-go')
    expect($('ota-err').textContent).toContain('再点一次'); await click('ota-go')
    expect(api.createOtaRelease).toHaveBeenCalledTimes(1); expect(api.uploadOtaArtifact.mock.calls.map((c) => c[1])).toEqual([sha(PKG.aarch64), sha(PKG.x86_64), sha(PKG.x86_64)])
  })
  test('清单上次其实传上去了：包一样就接着传；不一样照实报错', async () => {
    api.createOtaRelease = vi.fn(async () => { throw new ApiError(409, '版本 0.4.2 已经上传过，版本号不能重复用', 'version_exists') })
    await open(ReleaseList); await click('ota-upload-open')
    await choose(file('r.json', manifest()), file('b', PKG.x86_64)); await click('ota-go')
    expect(api.uploadOtaArtifact.mock.calls.map((c) => [c[0], c[1]])).toEqual([[7, sha(PKG.x86_64)]])
    w.unmount(); document.body.innerHTML = ''; api.uploadOtaArtifact.mockClear()
    api.otaReleases = vi.fn(async () => ({ items: [rel({ artifacts: [arts()[0]] })], total: 1, page: 1, page_size: 20 }))
    await open(ReleaseList); await click('ota-upload-open')
    await choose(file('r.json', manifest()), file('b', PKG.x86_64)); await click('ota-go')
    expect($('ota-err').textContent).toContain('已经上传过'); expect(api.uploadOtaArtifact).not.toHaveBeenCalled()
  })
  test('补传：不用清单，只传缺的', async () => {
    await open(ReleaseList); await click('ota-fill-7')
    await choose(file('b', PKG.x86_64)); await click('ota-go')
    expect(api.createOtaRelease).not.toHaveBeenCalled(); expect(api.uploadOtaArtifact).toHaveBeenCalledTimes(1)
  })
})

test('上传卡住可以停，停了接着传', async () => {
  let n = 0
  api.uploadOtaArtifact = vi.fn((id, h, f, p, signal) => (++n === 1 ? new Promise((_, no) => signal.addEventListener('abort', () => no(new ApiError(0, '断了')))) : Promise.resolve({ uploaded: true })))
  await open(ReleaseList); await click('ota-upload-open')
  await choose(file('r.json', manifest()), file('a', PKG.aarch64), file('b', PKG.x86_64)); await click('ota-go'); await click('ota-stop')
  expect($('ota-err').textContent).toContain('已经停了'); expect($('ota-stop')).toBeNull(); expect(n).toBe(1)
  await click('ota-go'); expect(n).toBe(3)
})

test('下架：要写原因、输入版本号', async () => {
  await open(ReleaseList); await click('ota-yank-7')
  const type = async (sel, v) => { const e = document.querySelector(sel); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
  await type('#confirm-input', '0.4.2'); expect($('confirm-ok').disabled).toBe(true)
  document.querySelector('#confirm-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); await settle(); expect(api.yankOtaRelease).not.toHaveBeenCalled()
  await type('#ota-yank-reason', '有问题'); await click('confirm-ok')
  expect(api.yankOtaRelease).toHaveBeenCalledWith(7, { confirm: '0.4.2', reason: '有问题' })
})

describe('网关抽屉', () => {
  const d = (x) => ({ sw_version: '0.4.1', arch: 'aarch64', python: '3.13', caps_ok: true, online: true, ota: { prev: '0.4.0' }, history: [], ...x })
  test('支持、历史；不支持时说原因', async () => {
    api.gatewayOta = vi.fn(async () => d({ history: [{ rollout_id: 1, from_version: '0.4.0', to_version: '0.4.1', status: 'rolled_back', reason: '读不到数', finished_at: '2026-12-16T01:00:00Z' }] }))
    await open(GatewayOta, { gatewayId: 'gw-1' })
    expect($('drawer-ota-support').textContent).toBe('支持'); expect($('drawer-ota-history').textContent).toContain('已退回旧版本')
    api.gatewayOta = vi.fn(async () => d({ caps_ok: false })); await w.setProps({ gatewayId: 'gw-2' }); await settle()
    expect($('drawer-ota-support').textContent).toContain('不支持')
  })
  test('开关关着、不是平台管理员：不出现，也不请求', async () => {
    for (const m of [{ role: 'platform_admin', features: {} }, { role: 'agent_admin', features: { gateway_ota: true } }]) {
      me.value = m; api.gatewayOta = vi.fn(async () => d()); await open(GatewayOta, { gatewayId: 'gw-1' })
      expect($('drawer-ota')).toBeNull(); expect(api.gatewayOta).not.toHaveBeenCalled(); w.unmount()
    }
  })
})
