import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发时：VITE_API_TARGET=http://<后端地址> npm run dev 会把 /api 代理过去；
// 不设置则 /api 请求失败，前端自动切到内置模拟数据。
export default defineConfig(({ mode }) => {
  const env = { ...process.env, ...loadEnv(mode, process.cwd(), '') }
  const target = env.VITE_API_TARGET
  return {
    plugins: [vue()],
    base: './',
    server: {
      host: true,
      proxy: target ? { '/api': { target, changeOrigin: true } } : undefined,
    },
    build: {
      chunkSizeWarningLimit: 1200,
      rollupOptions: {
        output: { manualChunks: (id) => (id.includes('node_modules/echarts') || id.includes('node_modules/zrender') ? 'echarts' : undefined) },
      },
    },
  }
})
