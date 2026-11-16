<script setup>
// 用户与权限（计划第 9 段、§1.3 细则 2）：平台全部；代理商管理员 = 本代理商名下项目；租户管理员 = 本租户；
// 管理员 = 自己是管理员的站，只能建 / 授运维员、巡查员。只读（can('users','rw') 为假，如演示账号）整页没有写按钮。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { Search, Plus } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import UsersTable from '../components/UsersTable.vue'
import UserDrawer from '../components/UserDrawer.vue'
import GrantDialog from '../components/GrantDialog.vue'
import ExpiryDialog from '../components/ExpiryDialog.vue'
import ConfirmDanger from '../components/ConfirmDanger.vue'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { grantStations, PROJECT_ROLES } from '../users.js'

// 服务端按账号分页（列表分页规范第 10 项）：角色页签 / 搜索 / 页码进请求和地址栏；页签数量来自 facets=role + total_all
const route = useRoute(), router = useRouter()
let useq = 0
const meta = ref({}), stations = ref([])
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, debounce: { q: 300 },
  filters: { q: '', role: '' }, facets: ['role'],
  // 只认最后一次请求（同 P3 操作日志）：旧搜索的响应晚到时不能把「全部」计数改回旧值
  fetch: async (p) => { const my = ++useq; const r = await api.users(p); if (my === useq) meta.value = { role_names: r.role_names, total_all: r.total_all ?? meta.value.total_all }; return r } })
const err = computed(() => (list.error ? `账号列表加载失败（${errText(list.error)}）` : ''))
const drawer = ref(false), grantFor = ref(null), expiryFor = ref(null)
const dz = reactive({ open: false, busy: false, error: '', kind: '', user: null, grant: null, password: '' })
const rw = computed(() => can('users', 'rw'))
const canCreate = computed(() => rw.value && grantStations(me.value, stations.value).length > 0)
const roleNames = computed(() => meta.value.role_names || {})
const counts = computed(() => list.facets?.role || {})

onMounted(() => { api.stations().then((s) => { stations.value = s }).catch(() => {}) })
const load = () => list.reload()

const TEXT = {
  revoke: (u, g) => ({ title: '撤销授权', desc: `撤销后 ${u.display_name} 立即看不到「${g.station_name}」的数据（${g.role_name}）。账号本身和其他项目的授权不受影响。`, ok: '撤销授权' }),
  disable: (u) => ({ title: '停用账号', desc: `${u.display_name} 会立即退出所有设备，之后无法登录。随时可以再启用。`, ok: '停用账号' }),
  enable: (u) => ({ title: '启用账号', desc: `${u.display_name} 可以重新用原密码登录。`, ok: '启用账号' }),
  reset: (u) => ({ title: '重置密码', desc: `${u.display_name} 会立即退出所有设备，需要用新密码重新登录。`, ok: '重置密码' }),
}
const dzText = computed(() => (dz.kind ? TEXT[dz.kind](dz.user, dz.grant) : {}))
function act(a, u) {
  if (a.key === 'grant') { grantFor.value = u; return }
  if (a.key === 'expiry') { expiryFor.value = { user: u, grant: a.grant }; return }
  Object.assign(dz, { open: true, busy: false, error: '', kind: a.key, user: u, grant: a.grant || null, password: '' })
}
async function confirm(typed) {
  dz.busy = true; dz.error = ''
  try {
    if (dz.kind === 'revoke') await api.revokeGrant(dz.grant.id, typed)
    else if (dz.kind === 'reset') await api.resetPassword(dz.user.id, typed, dz.password)
    else await api.setUserStatus(dz.user.id, dz.kind === 'enable', typed)
    toast.success({ revoke: '授权已撤销', disable: '账号已停用', enable: '账号已启用', reset: '密码已重置，请把新密码交给本人' }[dz.kind])
    dz.open = false; await load()
  } catch (e) { dz.error = errText(e) } finally { dz.busy = false }
}
function created(r) { toast.success(r.created === false ? `${r.login} 已存在，已追加项目授权` : `已创建 ${r.login}`); load() }
</script>

<template>
  <div class="flex flex-col gap-6">
    <div class="flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />用户与权限</h1>
        <p class="mt-1 text-sm text-muted-foreground">{{ rw ? '谁能看哪个项目、以什么角色。撤销和停用立即生效。' : '谁能看哪个项目、以什么角色。当前账号只能查看。' }}</p>
      </div>
      <Button v-if="canCreate" data-testid="user-new" @click="drawer = true"><Plus />新建账号</Button>
    </div>

    <div class="flex flex-wrap items-center gap-3">
      <div class="inline-flex rounded-lg bg-muted p-0.5 text-sm" role="tablist" aria-label="按角色筛选">
        <button v-for="r in ['', ...PROJECT_ROLES]" :key="r" type="button" role="tab" :aria-selected="list.filters.role === r" :data-testid="`role-${r || 'all'}`"
          :class="['rounded-md px-3 py-1.5 transition-colors', list.filters.role === r ? 'bg-background font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground']" @click="list.filters.role = r">
          {{ r ? roleNames[r] || r : '全部' }}<span class="ml-1.5 tabular-nums text-muted-foreground">{{ list.facets ? (r ? counts[r] || 0 : meta.total_all ?? '') : '' }}</span>
        </button>
      </div>
      <div class="relative ml-auto w-full sm:w-64">
        <Search class="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input v-model="list.filters.q" class="pl-8" placeholder="搜索姓名、登录名" aria-label="搜索账号" />
      </div>
    </div>

    <p v-if="err" class="text-sm text-destructive">{{ err }}</p>
    <div v-if="!list.loaded && !list.error" class="flex flex-col gap-2"><Skeleton v-for="i in 5" :key="i" class="h-12 w-full" /></div>
    <template v-else>
      <UsersTable :users="list.items" :stations="stations" :empty="list.filters.q || list.filters.role ? '没有符合条件的账号' : '还没有账号'" :class="list.loading ? 'opacity-60' : ''" @act="act" />
      <ListPager :list="list" />
    </template>

    <UserDrawer v-model:open="drawer" :stations="stations" :role-names="roleNames" @saved="created" />
    <GrantDialog :open="!!grantFor" :user="grantFor" :stations="stations" :role-names="roleNames" @update:open="(o) => !o && (grantFor = null)" @saved="toast.success('已追加授权'); load()" />
    <ExpiryDialog :open="!!expiryFor" :user="expiryFor?.user" :grant="expiryFor?.grant" @update:open="(o) => !o && (expiryFor = null)" @saved="(t) => { toast.success(t); load() }" />
    <ConfirmDanger v-model:open="dz.open" @confirm="confirm" :title="dzText.title" :description="dzText.desc" :expect="dz.user?.login || ''" expect-label="登录名"
      :confirm-text="dzText.ok" :busy="dz.busy" :error="dz.error" :blocked="dz.kind === 'reset' && dz.password.length < 8">
      <label v-if="dz.kind === 'reset'" class="mb-2 flex flex-col gap-1.5">新密码（至少 8 位）<Input v-model="dz.password" class="font-mono" autocomplete="off" data-testid="reset-password" /></label>
    </ConfirmDanger>
  </div>
</template>
