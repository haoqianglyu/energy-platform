<script setup>
// 型号库「用电大类」页签（P1-14，规划 3.5 条目 8）：大类字典（名称、分项编码 std_code、排序、启用 / 停用）和平台预置细分。
// 全平台统一，只有平台管理员能改（接口 require_platform_admin）；服务商只读，后端只给它启用的大类。大类不新建、不删除（P1-13b）；
// 预置细分只增改、不删（没有停用列）。停用大类后已配置的电表保留原大类、标「已停用」，新配置选不到它。
import { ref, reactive, computed } from 'vue'
import { toast } from 'vue-sonner'
import { Pencil, Plus, Eye } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '../api.js'
import { me } from '../me.js'
import { ON_TONE } from '../models.js'
import { DIALOG_TOUCH } from '../devcfg.js'
import { canEditEnergyDict, energyErr } from '../energy.js'

const cats = ref(null), err = ref('')
const rw = computed(() => canEditEnergyDict(me.value))
async function load() { err.value = ''; try { cats.value = (await api.energyCategories()).items } catch (e) { err.value = energyErr(e); cats.value ||= [] } }
load()
const put = (c) => { cats.value = cats.value.map((x) => (x.code === c.code ? c : x)) }
// 停用影响全平台：先确认；启用直接做。tg.busy 期间按钮都灰，防连点（评审 r1 建议 6）
const tg = reactive({ c: null, busy: false, err: '' })
const toggle = (c) => { if (tg.busy) return; if (c.status === 'active') Object.assign(tg, { c, err: '' }); else setStatus(c, 'active') }
async function setStatus(c, status) {
  tg.busy = true; tg.err = ''
  try { put(await api.updateEnergyCategory(c.code, { status })); tg.c = null; toast.success(`大类「${c.name}」已${status === 'active' ? '启用' : '停用'}`) }
  catch (e) { if (tg.c) tg.err = energyErr(e); else toast.error(energyErr(e)) } finally { tg.busy = false }
}
// 编辑大类：名称、std_code、排序；预置细分在同一个对话框里逐条改名 / 改编码、新增
const d = reactive({ c: null, f: {}, subs: [], add: { name: '', std_code: '' }, busy: false, err: '' })
const open = (c) => Object.assign(d, { c, err: '', busy: false, f: { name: c.name, std_code: c.std_code || '', sort: c.sort }, subs: c.subitems.map((s) => ({ ...s, std_code: s.std_code || '', n0: s.name, s0: s.std_code || '' })), add: { name: '', std_code: '' } })
async function run(fn, ok) { d.busy = true; d.err = ''; try { await fn(); toast.success(ok) } catch (e) { d.err = energyErr(e) } finally { d.busy = false } }
const saveCat = () => run(async () => { const x = await api.updateEnergyCategory(d.c.code, { name: d.f.name.trim(), std_code: d.f.std_code.trim() || null, sort: +d.f.sort || 0 }); put(x); d.c = x }, '大类已保存')
const saveSub = (s) => run(async () => { const x = await api.updatePresetSubitem(s.id, { name: s.name.trim(), std_code: s.std_code.trim() || null }); Object.assign(s, { n0: x.name, s0: x.std_code || '' }); await load() }, `细分「${s.name.trim()}」已保存`)
const addSub = () => run(async () => { const x = await api.createPresetSubitem(d.c.code, { name: d.add.name.trim(), std_code: d.add.std_code.trim() || null })
  d.subs.push({ ...x, std_code: x.std_code || '', n0: x.name, s0: x.std_code || '' }); d.add = { name: '', std_code: '' }; await load() }, '已新增预置细分')
const dirty = (s) => s.name.trim() !== s.n0 || s.std_code.trim() !== s.s0
const IN = 'h-9 max-md:h-10 max-md:text-base'
</script>

<template>
  <div class="flex flex-col gap-3" data-testid="energy-dict">
    <p v-if="err" class="text-sm text-destructive">加载失败：{{ err }}</p>
    <div class="overflow-x-auto rounded-lg border max-md:hidden">
      <Table>
        <TableHeader><TableRow><TableHead class="min-w-28">大类</TableHead><TableHead>编码</TableHead><TableHead>分项编码 std_code</TableHead><TableHead class="text-right">排序</TableHead>
          <TableHead class="min-w-48">平台预置细分</TableHead><TableHead>状态</TableHead><TableHead v-if="rw" class="w-px" /></TableRow></TableHeader>
        <TableBody>
          <template v-if="!cats"><TableRow v-for="i in 4" :key="i"><TableCell :colspan="7"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="c in cats" v-else :key="c.code" :data-testid="`ecat-row-${c.code}`">
            <TableCell class="font-medium">{{ c.name }}</TableCell><TableCell class="font-mono text-xs">{{ c.code }}</TableCell>
            <TableCell class="font-mono text-xs" :class="!c.std_code && 'text-muted-foreground'">{{ c.std_code || '—' }}</TableCell>
            <TableCell class="text-right tabular-nums text-muted-foreground">{{ c.sort }}</TableCell>
            <TableCell class="whitespace-normal"><span v-if="!c.subitems.length" class="text-xs text-muted-foreground">项目自己填</span>
              <span v-else class="flex flex-wrap gap-1"><Badge v-for="s in c.subitems" :key="s.id" variant="secondary" class="font-normal">{{ s.name }}</Badge></span></TableCell>
            <TableCell><span class="ac-badge" :data-ac="ON_TONE[c.status]">{{ c.status === 'active' ? '启用' : '停用' }}</span></TableCell>
            <TableCell v-if="rw" class="whitespace-nowrap"><Button size="sm" variant="ghost" :data-testid="`ecat-edit-${c.code}`" @click="open(c)"><Pencil />编辑</Button>
              <Button size="sm" variant="ghost" :disabled="tg.busy" :data-testid="`ecat-toggle-${c.code}`" @click="toggle(c)">{{ c.status === 'active' ? '停用' : '启用' }}</Button></TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
    <!-- 手机：卡片 -->
    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="energy-dict-cards">
      <div v-for="c in cats || []" :key="c.code" class="flex flex-col gap-1.5 p-4 text-sm">
        <div class="flex items-center justify-between gap-2"><span class="font-medium">{{ c.name }} <span class="font-mono text-xs text-muted-foreground">{{ c.code }}</span></span>
          <span class="ac-badge" :data-ac="ON_TONE[c.status]">{{ c.status === 'active' ? '启用' : '停用' }}</span></div>
        <p class="text-xs text-muted-foreground">分项编码 {{ c.std_code || '—' }} · 排序 {{ c.sort }} · 预置细分 {{ c.subitems.map((s) => s.name).join('、') || '项目自己填' }}</p>
        <div v-if="rw" class="flex gap-2"><Button variant="outline" class="h-10 flex-1" :data-testid="`ecat-card-edit-${c.code}`" @click="open(c)"><Pencil />编辑</Button><Button variant="outline" class="h-10 flex-1" :disabled="tg.busy" :data-testid="`ecat-card-toggle-${c.code}`" @click="toggle(c)">{{ c.status === 'active' ? '停用' : '启用' }}</Button></div>
      </div>
    </div>
    <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><Eye v-if="!rw" class="size-3" />{{ rw
      ? '用电大类全平台统一，改了会影响所有项目的统计。分项编码对接政府或电网能耗平台时按对方编码表填，不参与计算。停用后已配置的电表保留原大类并标「已停用」，新配置选不到。'
      : '用电大类和平台预置细分由平台维护；项目自己的细分在项目的「用电分类」页签里加。' }}</p>

    <Dialog :open="!!d.c" :modal="false" @update:open="(o) => !o && !d.busy && (d.c = null)">
      <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-lg', DIALOG_TOUCH]" data-testid="ecat-dialog">
        <DialogHeader><DialogTitle>编辑大类 <span class="font-mono text-sm text-muted-foreground">{{ d.c?.code }}</span></DialogTitle><DialogDescription>编码不能改。改名称会影响所有项目的显示。</DialogDescription></DialogHeader>
        <div class="grid gap-3 sm:grid-cols-[1fr_1fr_6rem] sm:items-end">
          <label class="text-xs text-muted-foreground">名称<Input v-model="d.f.name" maxlength="40" :class="['mt-1.5', IN]" data-testid="ecat-name" /></label>
          <label class="text-xs text-muted-foreground">分项编码（可空）<Input v-model="d.f.std_code" maxlength="40" :class="['mt-1.5 font-mono', IN]" data-testid="ecat-std" /></label>
          <label class="text-xs text-muted-foreground">排序<Input v-model="d.f.sort" type="number" :class="['mt-1.5 tabular-nums', IN]" /></label>
          <Button class="max-md:h-10 sm:col-span-3 sm:w-fit" :disabled="!d.f.name.trim() || d.busy" data-testid="ecat-save" @click="saveCat">保存大类</Button>
        </div>
        <section class="flex flex-col gap-2 border-t pt-3"><h4 class="text-sm font-medium">平台预置细分 <span class="text-xs font-normal text-muted-foreground">所有项目都能选；只增改，不删</span></h4>
          <div v-for="s in d.subs" :key="s.id" class="grid grid-cols-[1fr_1fr_auto] gap-2" data-testid="ecat-sub">
            <Input v-model="s.name" maxlength="40" :class="IN" aria-label="细分名称" /><Input v-model="s.std_code" maxlength="40" placeholder="分项编码" :class="['font-mono', IN]" aria-label="分项编码" />
            <Button variant="outline" class="max-md:h-10" :disabled="!dirty(s) || !s.name.trim() || d.busy" @click="saveSub(s)">保存</Button></div>
          <div class="grid grid-cols-[1fr_1fr_auto] gap-2">
            <Input v-model="d.add.name" maxlength="40" placeholder="新细分名称" :class="IN" aria-label="新细分名称" data-testid="ecat-new-sub" /><Input v-model="d.add.std_code" maxlength="40" placeholder="分项编码" :class="['font-mono', IN]" aria-label="新细分分项编码" />
            <Button class="max-md:h-10" :disabled="!d.add.name.trim() || d.busy" data-testid="ecat-add-sub" @click="addSub"><Plus />新增</Button></div>
        </section>
        <p v-if="d.err" class="text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="ecat-error">{{ d.err }}</p>
        <DialogFooter><Button variant="ghost" class="max-md:h-10" @click="d.c = null">关闭</Button></DialogFooter>
      </DialogContent>
    </Dialog>

    <Dialog :open="!!tg.c" :modal="false" @update:open="(o) => !o && !tg.busy && (tg.c = null)">
      <DialogContent :class="['sm:max-w-md', DIALOG_TOUCH]" data-testid="ecat-off-dialog">
        <DialogHeader><DialogTitle>停用大类「{{ tg.c?.name }}」？</DialogTitle>
          <DialogDescription>全平台生效：已配置这个大类的电表保留原大类、标「已停用」，所有项目新配置都选不到它，服务商的字典里也看不到。可以再启用。</DialogDescription></DialogHeader>
        <p v-if="tg.err" class="text-sm text-destructive [overflow-wrap:anywhere]" role="alert" data-testid="ecat-off-error">{{ tg.err }}</p>
        <DialogFooter><Button variant="ghost" class="max-md:h-10" :disabled="tg.busy" @click="tg.c = null">取消</Button>
          <Button variant="destructive" class="max-md:h-10" :disabled="tg.busy" data-testid="ecat-off-ok" @click="setStatus(tg.c, 'disabled')">停用</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
