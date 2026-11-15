<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { user, logout } from '../auth.js'
import { stationId, overview } from '../store.js'
import ChangePassword from './account/ChangePassword.vue'
import StationAccess from './account/StationAccess.vue'
import { ACCESS_ROLES } from './account/roles.js'

const router = useRouter()
const open = ref(false)
const root = ref(null)
const name = computed(() => user.value?.username || '')
// 有任何有效授权：菜单里多一个「管理平台」外链（线上看板域名的 /admin.html 由 Caddy 跳到管理子域）
const ADMIN_URL = import.meta.env.VITE_ADMIN_URL || '/admin.html'
const canAdmin = computed(() => (user.value?.scopes || []).length > 0)   // 所有角色都能进管理平台（计划 §1.3），没有有效授权才不出
const roleText = computed(() => (user.value?.scopes || []).map((s) => `${s.role_name} · ${s.label}`).join('；'))
const canAccess = computed(() => (user.value?.scopes || []).some((s) => ACCESS_ROLES.includes(s.role)))
const pwOpen = ref(false), accessOpen = ref(false)
const onDoc = (e) => { if (root.value && !root.value.contains(e.target)) open.value = false }
onMounted(() => document.addEventListener('click', onDoc))
onBeforeUnmount(() => document.removeEventListener('click', onDoc))

async function doLogout() {
  open.value = false
  await logout()
  router.replace({ name: 'login' })
}
</script>

<template>
  <div class="user" ref="root">
    <button type="button" class="user-btn" :aria-expanded="open" aria-haspopup="menu" :title="roleText" @click="open = !open">
      <span class="avatar" aria-hidden="true">{{ name.slice(0, 1).toUpperCase() }}</span>
      <span class="user-name">{{ name }}</span><span class="caret" aria-hidden="true">▾</span>
    </button>
    <div v-if="open" class="user-pop" role="menu">
      <div class="user-pop-head"><b>{{ user?.display_name || name }}</b><small v-if="roleText">{{ roleText }}</small></div>
      <a v-if="canAdmin" :href="ADMIN_URL" target="_blank" rel="noopener" role="menuitem" class="user-pop-item" @click="open = false">管理平台 ↗</a>
      <button v-if="canAccess" type="button" role="menuitem" class="user-pop-item" data-testid="menu-access" @click="open = false; accessOpen = true">谁能看我的数据</button>
      <button type="button" role="menuitem" class="user-pop-item" data-testid="menu-password" @click="open = false; pwOpen = true">修改密码</button>
      <button type="button" role="menuitem" class="user-pop-item" @click="doLogout">退出登录</button>
    </div>
    <ChangePassword v-model:open="pwOpen" />
    <StationAccess v-model:open="accessOpen" :station-id="stationId" :station-name="overview?.site?.name" :admin-url="ADMIN_URL" />
  </div>
</template>
