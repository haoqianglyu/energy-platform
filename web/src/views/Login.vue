<script setup>
import { ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { login } from '../auth.js'
import ThemeToggle from '../components/ThemeToggle.vue'

const route = useRoute()
const router = useRouter()
const username = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)
const userInput = ref(null)

// 只接受站内路径，防止 ?redirect= 被用来跳到别的站
function target() {
  const r = typeof route.query.redirect === 'string' ? route.query.redirect : ''
  return r.startsWith('/') && !r.startsWith('//') && !r.startsWith('/login') ? r : '/'
}

async function submit() {
  if (busy.value) return
  error.value = ''
  if (!username.value.trim() || !password.value) { error.value = '请输入用户名和密码'; return }
  busy.value = true
  const err = await login(username.value.trim(), password.value)
  busy.value = false
  if (err) { error.value = err; password.value = ''; return }
  router.replace(target())
}
onMounted(() => userInput.value?.focus())
</script>

<template>
  <main class="login-page">
    <div class="login-theme"><ThemeToggle /></div>
    <form class="login-card" @submit.prevent="submit" novalidate>
      <div class="login-brand"><span class="logo" aria-hidden="true"></span><h1>空压站 AI 节能平台</h1></div>
      <p class="login-sub">请登录后继续</p>
      <label class="field">
        <span>用户名</span>
        <input ref="userInput" v-model="username" name="username" autocomplete="username" autocapitalize="off" spellcheck="false" :disabled="busy" />
      </label>
      <label class="field">
        <span>密码</span>
        <input v-model="password" name="password" type="password" autocomplete="current-password" :disabled="busy" />
      </label>
      <p class="login-error" role="alert" aria-live="assertive">{{ error }}</p>
      <button class="login-btn" type="submit" :disabled="busy">{{ busy ? '登录中…' : '登录' }}</button>
    </form>
  </main>
</template>
