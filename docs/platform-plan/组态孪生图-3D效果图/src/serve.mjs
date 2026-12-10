// 调样页开发服务器：用 web/ 的 vite 配置（同样的 three 别名、Vue 插件），另挂一个中间件把 /__look/ 指到本目录。
// 不往 web/ 写任何文件。用法：先在 web/ 里 npm ci，再 LOOK_PORT=5291 node docs/platform-plan/组态孪生图-3D效果图/src/serve.mjs（端口默认 5291）
// 打开 http://localhost:5291/__look/look.html?s=air&t=warm&cam=home
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { readFileSync, existsSync } from 'node:fs'

const HERE = dirname(fileURLToPath(import.meta.url))
const REPO = resolve(HERE, '../../../..')
const WEB = join(REPO, 'web')
const { createServer } = await import(pathToFileURL(join(WEB, 'node_modules/vite/dist/node/index.js')).href)
const port = +(process.env.LOOK_PORT || 5291)   // shoot.mjs 也只认 LOOK_PORT
const MAIN = join(WEB, 'src/main.js')

const look = {
  name: 'twin-3d-look',
  enforce: 'pre',
  // 本目录里的裸模块名（three/addons、vue）按 web/src 的位置解析，和产品代码拿到同一份依赖
  async resolveId(id, importer) {
    if (!importer || !importer.startsWith(HERE) || id.startsWith('.') || id.startsWith('/')) return null
    return this.resolve(id, MAIN, { skipSelf: true })
  },
  configureServer(s) {
    s.middlewares.use(async (req, res, next) => {
      const u = new URL(req.url, 'http://x')
      if (!u.pathname.startsWith('/__look/')) return next()
      const rel = decodeURIComponent(u.pathname.slice('/__look/'.length))
      const f = join(HERE, rel)
      if (!f.startsWith(HERE) || !existsSync(f)) { res.statusCode = 404; return res.end('not found') }
      if (f.endsWith('.html')) {
        const html = readFileSync(f, 'utf8').replaceAll('@LOOK@', '/@fs' + HERE)
        res.setHeader('content-type', 'text/html; charset=utf-8')
        return res.end(await s.transformIndexHtml(req.url, html))
      }
      if (f.endsWith('.json')) { res.setHeader('content-type', 'application/json'); return res.end(readFileSync(f)) }
      if (f.endsWith('.png')) { res.setHeader('content-type', 'image/png'); return res.end(readFileSync(f)) }
      next()
    })
  },
}

const server = await createServer({
  configFile: join(WEB, 'vite.config.js'),
  root: WEB,
  plugins: [look],
  server: { port, strictPort: true, host: '127.0.0.1', fs: { allow: [REPO] } },
  logLevel: 'warn',
})
await server.listen()
console.log(`look server: http://127.0.0.1:${port}/__look/look.html`)
