import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'
import { fileURLToPath } from 'node:url'
import { readdirSync, readFileSync, writeFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { gzipSync, brotliCompressSync, constants as zc } from 'node:zlib'

// 构建后给文本资源生成 .br / .gz（Caddy file_server precompressed 直接发，不用每次现压）
function precompress() {
  let outDir = 'dist'
  return {
    name: 'precompress',
    apply: 'build',
    configResolved(c) { outDir = c.build.outDir },
    closeBundle() {
      const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]))
      for (const f of walk(outDir)) {
        if (!/\.(js|css|html|svg|json|txt|mjs)$/.test(f)) continue
        const buf = readFileSync(f)
        if (buf.length < 1024) continue
        writeFileSync(f + '.br', brotliCompressSync(buf, { params: { [zc.BROTLI_PARAM_QUALITY]: 11, [zc.BROTLI_PARAM_SIZE_HINT]: buf.length } }))
        writeFileSync(f + '.gz', gzipSync(buf, { level: 9 }))
      }
    },
  }
}

// three 的 GLSL 片段（renderers/shaders/**.glsl.js，约 177 KB 文本）去注释 / 缩进 / 空行再打包，
// 预处理指令（#ifdef 等）要独占一行，所以保留换行，只做行内整理
function minifyThreeGlsl() {
  const strip = (src) => src
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .split('\n')
    .map((l) => l.replace(/\/\/.*$/, '').trim().replace(/\s+/g, ' '))
    .filter(Boolean)
    // 非预处理行再去掉括号 / 逗号 / 分号两侧的空格（#define 行不动：FOO (x) 和 FOO(x) 含义不同）
    .map((l) => (l[0] === '#' ? l : l.replace(/ ?([(){}\[\],;]) ?/g, '$1')))
    .join('\n')
  return {
    name: 'minify-three-glsl',
    apply: 'build',
    transform(code, id) {
      if (!/three\/src\/renderers\/shaders\/.*\.glsl\.js$/.test(id)) return null
      return { code: code.replace(/\/\* glsl \*\/`([\s\S]*?)`/g, (_, g) => '`\n' + strip(g) + '\n`'), map: null }
    },
  }
}

// 开发时：VITE_API_TARGET=http://<后端地址> npm run dev 会把 /api 代理过去；
// 不设置则 /api 请求失败，前端自动切到内置模拟数据。
export default defineConfig(({ mode }) => {
  const env = { ...process.env, ...loadEnv(mode, process.cwd(), '') }
  const target = env.VITE_API_TARGET
  return {
    plugins: [vue(), tailwindcss(), minifyThreeGlsl(), precompress()],
    base: '/',   // history 路由：深层路径（/realtime 等）刷新时资源要用绝对路径
    resolve: {
      // three 走源码 ESM（three/src/Three.js）：按模块 tree-shake，只打进实际用到的类（build/three.module.js 是整包）
      alias: [
        { find: /^three$/, replacement: fileURLToPath(new URL('./node_modules/three/src/Three.js', import.meta.url)) },
        // shadcn-vue 约定的 @/ 别名（jsconfig.json 同步）；只匹配 '@/...'，不影响 @vue/* 等 scoped 包
        { find: /^@\//, replacement: fileURLToPath(new URL('./src/', import.meta.url)) },
      ],
    },
    server: {
      host: true,
      proxy: target ? { '/api': { target, changeOrigin: true } } : undefined,
    },
    build: {
      chunkSizeWarningLimit: 1200,
      rollupOptions: {
        output: {
          manualChunks: (id) => {
            if (id.includes('node_modules/echarts') || id.includes('node_modules/zrender')) return 'echarts'
            if (/node_modules\/(@vue|vue|vue-router)\//.test(id)) return 'vue' // 框架单独一包：长期缓存，index.html 里 modulepreload
            return undefined
          },
        },
      },
    },
  }
})
