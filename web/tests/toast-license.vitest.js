// 12-04 强哥两处小改：① 报备审核通过的提示显示项目名称（没有名称才退回站码）；② 年费许可「正常」用绿色（--ui-success），不再是灰色。
import { test, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { approvedText } from '../src/admin/projects.js'
import { LIC_BADGE, LIC_DOT } from '../src/license.js'
import LicenseBadge from '../src/admin/components/LicenseBadge.vue'

test('审核通过提示：用项目名称，没有名称退回站码', () => {
  expect(approvedText({ project_name: '恒拓精密 1 号空压站', station_code: 'st-543724ea' })).toBe('已通过，已创建项目：恒拓精密 1 号空压站')
  expect(approvedText({ project_name: '', station_code: 'st-543724ea' })).toBe('已通过，已创建项目：st-543724ea')
  expect(approvedText({ station_code: 'st-543724ea' })).toBe('已通过，已创建项目：st-543724ea')
})

test('年费许可配色：正常绿、30 天内到期琥珀、宽限橙、停服 / 待归档红、内部灰', () => {
  expect(LIC_BADGE.active).toContain('--ui-success')
  expect(LIC_DOT.active).toBe('bg-[var(--ui-success)]')
  expect(LIC_BADGE.expiring).toContain('--ui-warning')
  expect(LIC_BADGE.grace).toContain('--ui-orange')
  expect(LIC_BADGE.suspended).toContain('destructive')
  expect(LIC_BADGE.archive_due).toContain('destructive')
  expect(LIC_DOT.internal).toContain('muted-foreground')
})

test('LicenseBadge：正常状态渲染成绿色徽标和绿点', () => {
  const w = mount(LicenseBadge, { props: { lic: { state: 'active', kind: 'paid', ends_on: '2027-12-03', days_left: 364 } } })
  const b = w.find('[data-lic=active]')
  expect(b.text()).toBe('正常')
  expect(b.classes().join(' ')).toContain('text-[var(--ui-success-ink)]')
  expect(b.find('span').classes()).toContain('bg-[var(--ui-success)]')
  expect(b.classes().join(' ')).not.toContain('text-foreground')
})

test('设备提示：有名称写「名称（位号）」，没有名称只写位号', async () => {
  const { devText } = await import('../src/admin/devcfg.js')
  expect(devText({ code: 'pump-1', name: '1 号水泵' })).toBe('1 号水泵（pump-1）')
  expect(devText({ code: 'pump-1', name: '' })).toBe('pump-1')
  expect(devText({ code: 'pump-1', name: 'pump-1' })).toBe('pump-1')
})
