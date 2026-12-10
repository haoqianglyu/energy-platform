<script setup>
// 多块总表（多路进线）确认框（决策记录 2026-12-10）：项目已有在用的总表时再设一块，后端回 409 multi_total_confirm，
// 这里列出现有总表位号，确认后由调用方带 confirm_multi_total 重发（energy.js 的 withMultiTotal）。全站一个，挂在 AdminLayout。
// 模态：打开时下面不模态的编辑 / 移回对话框不会被点到外面而关掉。要问时才挂上（v-if）：这样它的弹层排在 body 最后，
// 盖在已经打开的编辑 / 移回对话框上面（同是 z-50，先挂上的弹层会被后打开的对话框盖住）。
import { computed, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { DIALOG_TOUCH } from '../devcfg.js'
import { multiAsk, answerMultiTotal } from '../energy.js'

const open = computed(() => !!multiAsk.resolve)
// 确认框开着时切页面（如浏览器后退）按取消处理：否则确认后请求照样写进原来的项目，页面却已经换了、看不到结果
const route = useRoute()
if (route) watch(() => route.fullPath, () => { if (multiAsk.resolve) answerMultiTotal(false) })
</script>

<template>
  <Dialog v-if="open" :open="open" @update:open="(o) => !o && answerMultiTotal(false)">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-md', DIALOG_TOUCH]" data-testid="multi-total-confirm">
      <DialogHeader>
        <DialogTitle class="pr-8">确认多路进线</DialogTitle>
        <DialogDescription>本项目已有在用的总表。再设一块就是多块总表：总用电、全站总功率都按全部总表相加。</DialogDescription>
      </DialogHeader>
      <div class="flex flex-col gap-1.5 text-sm">
        <span class="text-muted-foreground">现有总表（{{ multiAsk.codes?.length || 0 }} 块）</span>
        <ul class="flex flex-wrap gap-1.5" data-testid="multi-total-list">
          <li v-for="c in multiAsk.codes || []" :key="c" class="max-w-full rounded-md border bg-muted/40 px-2 py-1 font-mono text-xs leading-5 [overflow-wrap:anywhere]">{{ c }}</li>
        </ul>
      </div>
      <p class="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm leading-6" data-testid="multi-total-warn">
        只在项目确实有两路以上进线（如两台变压器）时确认。这块表如果量的是某台设备或某个车间（分表），不要设成总表：总量会偏大，「分表之和超过总表」的提示也发现不了。</p>
      <DialogFooter>
        <Button variant="outline" class="max-md:h-10" data-testid="multi-total-cancel" @click="answerMultiTotal(false)">取消</Button>
        <Button class="max-md:h-10" data-testid="multi-total-ok" @click="answerMultiTotal(true)">确认，设为总表</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
