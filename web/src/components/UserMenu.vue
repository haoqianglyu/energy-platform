<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { user, logout } from '../auth.js'

const router = useRouter()
const open = ref(false)
const root = ref(null)
const name = computed(() => user.value?.username || '')
// 平台管理员 / 代理商管理员：菜单里多一个「管理平台」外链（线上看板域名的 /admin.html 由 Caddy 跳到管理子域）
const ADMIN_URL = import.meta.env.VITE_ADMIN_URL || '/admin.html'
const canAdmin = computed(() => (user.value?.roles || []).some((r) => r === 'platform_admin' || r === 'agent_admin'))
const roleText = computed(() => (user.value?.scopes || []).map((s) => `${s.role_name} · ${s.label}`).join('；'))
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
      <button type="button" role="menuitem" class="user-pop-item" @click="doLogout">退出登录</button>
    </div>
  </div>
</template>
