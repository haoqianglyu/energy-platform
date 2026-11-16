// 组件测试（vitest + @vue/test-utils + happy-dom）。node:test 的 tests/*.test.mjs 仍由 `node --test` 跑，这里只认 *.vitest.js
import { defineConfig, mergeConfig } from 'vitest/config'
import viteConfig from './vite.config.js'

export default defineConfig((env) => mergeConfig(viteConfig(env), {
  test: { include: ['tests/**/*.vitest.js'], environment: 'happy-dom' },
}))
