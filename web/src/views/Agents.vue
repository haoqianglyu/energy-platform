<script setup>
// 代理商管理（只给平台管理员）：刻度云（平台运营方）→ 代理商 → 站点。
// - 权限：路由守卫按角色拦（nav.js roles），接口 /api/admin/agents 后端再校验 platform_admin（非管理员 403）。
// - 站点挂代理商不改组织树（集团 → 分厂 → 站不变）；没挂的站 = 运营方直属。代理商管理员（agent_admin）看其名下全部站点。
import { ref, computed, onMounted } from 'vue'
import { getAgents, createAgent, updateAgent, attachStation, detachStation, createAgentUser } from '../api/client.js'

const data = ref(null)
const err = ref('')
const msg = ref('')
const busy = ref(false)
const selId = ref(null)
const ERR = { 'HTTP 400': '输入不合法', 'HTTP 403': '只有平台管理员可以管理代理商', 'HTTP 404': '对象不存在（可能已被修改，请刷新）', 'HTTP 409': '编码 / 账号已存在', 'HTTP 422': '输入不合法（密码至少 8 位）' }
const errText = (e) => ERR[e?.message] || e?.message || String(e)

const agents = computed(() => data.value?.agents || [])
const sel = computed(() => agents.value.find((a) => a.id === selId.value) || null)
const agentName = computed(() => Object.fromEntries(agents.value.map((a) => [a.id, a.name])))
// 可挂到当前代理商的站：不在它名下的（已挂别家的会改挂，选项里注明）
const candidates = computed(() => (data.value?.stations || []).filter((s) => sel.value && s.agent_id !== sel.value.id))
const direct = computed(() => (data.value?.stations || []).filter((s) => s.agent_id == null))

async function load() {
  try {
    data.value = await getAgents()
    err.value = ''
    if (selId.value == null || !agents.value.some((a) => a.id === selId.value)) selId.value = agents.value[0]?.id ?? null
  } catch (e) { err.value = errText(e) }
}
async function run(fn, ok) {
  if (busy.value) return
  busy.value = true; msg.value = ''; err.value = ''
  try { await fn(); msg.value = ok; await load() } catch (e) { err.value = errText(e) } finally { busy.value = false }
}

// 新建代理商
const nw = ref({ code: '', name: '', region: '' })
const createNew = () => run(async () => {
  const r = await createAgent({ ...nw.value })
  selId.value = r.id
  nw.value = { code: '', name: '', region: '' }
}, '已新建代理商')

// 编辑名称 / 地区
const edit = ref(null)
const startEdit = () => { edit.value = { name: sel.value.name, region: sel.value.region } }
const saveEdit = () => run(async () => { await updateAgent(sel.value.id, edit.value); edit.value = null }, '已保存')

// 挂站 / 移出
const pick = ref('')
const attach = () => { const sid = pick.value; if (sid) run(async () => { await attachStation(sel.value.id, sid); pick.value = '' }, '已挂到该代理商') }
const detach = (s) => { if (confirm(`把「${s.name}」移出「${sel.value.name}」？移出后归运营方直属，该代理商账号将看不到它。`)) run(() => detachStation(sel.value.id, s.id), '已移出') }

// 建代理商管理员账号
const nu = ref({ login: '', display_name: '', password: '' })
const createUser = () => run(async () => {
  await createAgentUser(sel.value.id, { ...nu.value })
  nu.value = { login: '', display_name: '', password: '' }
}, '已新建账号（代理商管理员，只能看该代理商名下站点）')

const day = (t) => (t ? t.slice(0, 16).replace('T', ' ') : '—')
onMounted(load)
</script>

<template>
  <main class="page ag">
    <div class="pg-head">
      <h1>代理商</h1>
      <span class="pg-sub">刻度云（平台运营方）→ 代理商 → 站点 · 共 <b class="num">{{ agents.length }}</b> 家 · 运营方直属站 <b class="num">{{ direct.length }}</b> 个</span>
    </div>
    <div v-if="err" class="err-line" role="alert">{{ err }}</div>
    <div v-if="msg" class="ag-ok" role="status">{{ msg }}</div>

    <div class="ag-split">
      <section class="panel">
        <div class="ph"><h2>代理商列表</h2></div>
        <table class="rt-table">
          <thead><tr><th>名称</th><th>地区</th><th class="r">站点</th><th class="r">账号</th></tr></thead>
          <tbody>
            <tr v-for="a in agents" :key="a.id" class="ag-row" :class="{ sel: a.id === selId }" tabindex="0" @click="selId = a.id; edit = null" @keydown.enter="selId = a.id; edit = null">
              <td><b>{{ a.name }}</b><div class="pg-sub">{{ a.code }}</div></td><td>{{ a.region || '—' }}</td>
              <td class="r num">{{ a.stations.length }}</td><td class="r num">{{ a.users.length }}</td>
            </tr>
            <tr v-if="data && !agents.length"><td colspan="4" class="pg-sub">还没有代理商</td></tr>
          </tbody>
        </table>
        <form class="ag-form" @submit.prevent="createNew">
          <b>新建代理商</b>
          <input v-model="nw.name" class="sel" placeholder="名称，如 某某代理商（苏州）" required maxlength="100" aria-label="代理商名称">
          <input v-model="nw.code" class="sel" placeholder="编码，如 ag-suzhou" required pattern="[a-z0-9][a-z0-9\-]{1,39}" title="小写字母、数字、连字符，2–40 位" aria-label="代理商编码">
          <input v-model="nw.region" class="sel" placeholder="地区（可空）" maxlength="50" aria-label="地区">
          <button type="submit" class="btn pri" :disabled="busy">新建</button>
        </form>
      </section>

      <section v-if="sel" class="panel" aria-label="代理商详情">
        <div class="ph"><h2>{{ sel.name }}</h2><span class="ph-sub pg-sub">{{ sel.code }} · {{ sel.region || '未填地区' }} · 建于 {{ day(sel.created_at) }}</span>
          <button v-if="!edit" type="button" class="btn ph-link" @click="startEdit">编辑名称</button></div>
        <form v-if="edit" class="ag-form" @submit.prevent="saveEdit">
          <input v-model="edit.name" class="sel" required maxlength="100" aria-label="名称">
          <input v-model="edit.region" class="sel" maxlength="50" placeholder="地区" aria-label="地区">
          <button type="submit" class="btn pri" :disabled="busy">保存</button><button type="button" class="btn" @click="edit = null">取消</button>
        </form>

        <h3 class="ag-h">名下站点（{{ sel.stations.length }}）</h3>
        <table class="rt-table">
          <thead><tr><th>站点</th><th>所属集团 / 分厂</th><th></th></tr></thead>
          <tbody>
            <tr v-for="s in sel.stations" :key="s.id"><td>{{ s.name }}<div class="pg-sub">{{ s.code }}</div></td><td>{{ s.tenant }} / {{ s.org_unit }}</td>
              <td class="r"><button type="button" class="btn" :disabled="busy" @click="detach(s)">移出</button></td></tr>
            <tr v-if="!sel.stations.length"><td colspan="3" class="pg-sub">还没有挂站点</td></tr>
          </tbody>
        </table>
        <div class="ag-form">
          <select v-model="pick" class="sel" aria-label="选择要挂上的站点">
            <option value="">选择站点挂到该代理商…</option>
            <option v-for="s in candidates" :key="s.id" :value="s.id">{{ s.name }}（{{ s.code }}）{{ s.agent_id ? ` · 现属「${agentName[s.agent_id]}」，将改挂` : ' · 运营方直属' }}</option>
          </select>
          <button type="button" class="btn pri" :disabled="busy || !pick" @click="attach">挂上</button>
        </div>

        <h3 class="ag-h">代理商管理员账号（{{ sel.users.length }}）</h3>
        <table class="rt-table">
          <thead><tr><th>账号</th><th>名称</th><th>状态</th><th>最近登录</th></tr></thead>
          <tbody>
            <tr v-for="u in sel.users" :key="u.login"><td class="num">{{ u.login }}</td><td>{{ u.display_name }}</td><td>{{ u.status === 'active' ? '启用' : '停用' }}</td><td class="num">{{ day(u.last_login_at) }}</td></tr>
            <tr v-if="!sel.users.length"><td colspan="4" class="pg-sub">还没有账号</td></tr>
          </tbody>
        </table>
        <form class="ag-form" autocomplete="off" @submit.prevent="createUser">
          <input v-model="nu.login" class="sel" placeholder="登录账号" required pattern="[A-Za-z0-9][A-Za-z0-9_.\-]{2,39}" title="字母、数字、_ . -，3–40 位" aria-label="登录账号">
          <input v-model="nu.display_name" class="sel" placeholder="显示名称" required maxlength="100" aria-label="显示名称">
          <input v-model="nu.password" class="sel" type="password" placeholder="初始密码（≥ 8 位）" required minlength="8" autocomplete="new-password" aria-label="初始密码">
          <button type="submit" class="btn pri" :disabled="busy">新建账号</button>
        </form>
        <p class="note">新账号角色 = 代理商管理员：能看该代理商名下全部站点的数据、确认告警；看不到其他站，也不能进管理后台。</p>
      </section>
      <section v-else class="panel"><div class="awaiting">{{ data ? '选择或新建一个代理商' : '加载中' }}</div></section>
    </div>
  </main>
</template>

<style scoped>
.ag-split{display:grid;grid-template-columns:minmax(320px,2fr) minmax(0,3fr);gap:var(--gap);align-items:start}
@media (max-width:900px){.ag-split{grid-template-columns:1fr}}
.ag .panel{gap:10px}
.ag-row{cursor:pointer}
.ag-row:hover td{background:color-mix(in srgb,var(--ink-1) 4%,transparent)}
.ag-row.sel td{background:color-mix(in srgb,var(--accent,#2f80ed) 10%,transparent)}
.ag-form{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:4px}
.ag-form input.sel{min-width:150px;flex:1}
.ag-form select.sel{flex:1;min-width:220px}
.ag-h{font-size:13px;font-weight:600;margin-top:10px}
.ag-ok{padding:8px 12px;border:1px solid var(--st-good);border-left-width:4px;font-size:12px;color:var(--ink-1)}
.rt-table td.r{text-align:right}
</style>
