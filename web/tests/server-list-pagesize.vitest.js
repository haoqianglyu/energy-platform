// useServerList 读地址栏 page_size：只认分页条的 20 / 50 / 100（和列表默认值），其他回落默认（复现 /agents?page_size=1 只显示 1 条、分页条隐藏）
import { describe, test, expect, vi } from 'vitest'
import { reactive, effectScope } from 'vue'
import { useServerList } from '../src/lib/useServerList.js'

function make(query, pageSize) {
  const route = reactive({ query })
  const router = { replace: vi.fn(async ({ query: q }) => { route.query = q }) }
  const fetch = vi.fn(async (p) => ({ items: [], page: p.page, page_size: p.page_size, total: 0 }))
  const scope = effectScope()
  const list = scope.run(() => useServerList({ fetch, url: true, router, route, ...(pageSize ? { pageSize } : {}) }))
  return { list, fetch, scope, route }
}

describe('useServerList · 地址栏 page_size', () => {
  test.each([['1', 20], ['0', 20], ['-5', 20], ['7', 20], ['99', 20], ['101', 20], ['abc', 20], ['20.5', 20], ['', 20], ['50', 50], ['100', 100], ['20', 20]])('page_size=%s → %i', async (raw, want) => {
    const { list, fetch, scope } = make({ page_size: raw })
    await list.ready
    expect(list.pageSize).toBe(want)
    expect(fetch.mock.calls[0][0].page_size).toBe(want)
    scope.stop()
  })
  test('列表默认值不在三档里（10）：地址栏写 10 照认，写 1 回落 10', async () => {
    for (const [raw, want] of [['10', 10], ['1', 10], ['50', 50]]) {
      const { list, scope } = make({ page_size: raw }, 10)
      await list.ready
      expect(list.pageSize).toBe(want)
      scope.stop()
    }
  })
  test('已打开页面后外部导航到 ?page_size=1（如手改地址栏）：同样回落 20 并按 20 请求', async () => {
    const { list, fetch, scope, route } = make({ page_size: '50' })
    await list.ready
    expect(list.pageSize).toBe(50)
    route.query = { page_size: '1' }
    await new Promise((r) => setTimeout(r, 0))
    expect(list.pageSize).toBe(20)
    expect(fetch.mock.calls.at(-1)[0].page_size).toBe(20)
    scope.stop()
  })

  test('?page_size=1 回落后把地址栏改成规范值；之后页面写 ?id= 不重置页码、不清勾选', async () => {
    const { list, fetch, scope, route } = make({ page_size: '1', keep: 'x' })
    await list.ready
    await new Promise((r) => setTimeout(r, 0))
    expect(route.query).toEqual({ keep: 'x' })   // page_size=1 被清掉，非列表参数保留
    fetch.mockImplementation(async (p) => ({ items: [{ id: 1 }], page: p.page, page_size: p.page_size, total: 100 }))
    await list.reload()
    await list.goto(3)
    list.selected = new Set([1])
    const n = fetch.mock.calls.length
    await list.setQuery({ id: 5 })
    await new Promise((r) => setTimeout(r, 0))
    expect(list.page).toBe(3)
    expect(list.selected.size).toBe(1)
    expect(fetch.mock.calls.length).toBe(n)
    expect(route.query).toEqual({ keep: 'x', page: '3', id: '5' })
    scope.stop()
  })
})
