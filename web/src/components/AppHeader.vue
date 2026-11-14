<script setup>
import { computed } from 'vue'
import { navFor } from '../nav.js'
import { user } from '../auth.js'
import { overview, now } from '../store.js'
import { ymdhms } from '../format.js'
import { dataSource } from '../api/client.js'
import SiteSelector from './SiteSelector.vue'
import ThemeToggle from './ThemeToggle.vue'
import UserMenu from './UserMenu.vue'
import ModeToggle from './ModeToggle.vue'
import MobileMenu from './MobileMenu.vue'
import BrandLogo from './BrandLogo.vue'
import { brand } from '../brand.js'
const nav = computed(() => navFor(user.value))
const online = computed(() => overview.value?.gateway?.online)
const pending = computed(() => overview.value?.site?.status === 'pending')
const simulated = computed(() => !!overview.value?.site?.simulated)
</script>

<template>
  <header class="top">
    <div class="brand" :title="`${brand.name} ${brand.en} · ${brand.tagline}`"><BrandLogo /><b>{{ brand.name }}</b></div>
    <SiteSelector class="wide-only" />
    <nav class="tabs" aria-label="主导航">
      <router-link v-for="n in nav" :key="n.name" :to="n.path" active-class="" exact-active-class="on">{{ n.title }}<span v-if="n.planned" class="nav-plan" title="规划中：接入真实数据后上线">规划</span></router-link>
    </nav>
    <div class="meta">
      <span v-if="dataSource === 'mock'" class="mock-badge" role="status" title="本地开发：后端 /api 不可用，当前显示前端内置模拟数据（每 30 s 重试后端）"><i aria-hidden="true"></i>模拟数据</span>
      <span v-else-if="simulated" class="mock-badge sim-badge" role="status" title="本站数据来自模拟器（按实际采购设备的协议和寄存器模拟），经真实采集链路上报；真机到货后在配置里切换数据源即为实测"><i aria-hidden="true"></i>模拟数据</span>
      <span v-if="dataSource === 'error'" class="mock-badge recon-badge" role="status" title="接口暂时没有响应，数据停止更新，自动重试中"><i aria-hidden="true"></i>重连中</span>
      <span v-if="pending" class="live pending" title="本站测点均未接入，网关还没有上报过数据"><i aria-hidden="true"></i>等待接入</span>
      <span v-else-if="dataSource !== 'error'" class="live" :class="{ off: online === false }"><i aria-hidden="true"></i>{{ online === false ? '网关离线' : online ? '网关在线' : '连接中' }}</span>
      <span class="clock num">{{ ymdhms(now) }}</span>
      <ModeToggle class="mode-full" />
      <ModeToggle class="mode-icon" compact />
      <ThemeToggle class="wide-only" />
      <UserMenu class="wide-only" />
      <MobileMenu />
    </div>
  </header>
</template>
