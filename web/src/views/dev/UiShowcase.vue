<script setup>
// /dev/ui：shadcn-vue 底座的组件陈列（仅开发环境或平台管理员可进，菜单里没有入口）。
// 只用来确认组件可用、主题 token 生效、深浅色跟随 data-theme；正式页面迁移前不要在业务页引用这里的东西。
import { h, ref } from 'vue'
import { toast } from 'vue-sonner'
import { ArrowUpDown, ChevronDown, Gauge } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Card, CardAction, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger, DialogClose } from '@/components/ui/dialog'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { Separator } from '@/components/ui/separator'
import { Skeleton } from '@/components/ui/skeleton'
import { Toaster } from '@/components/ui/sonner'
import { theme } from '../../theme.js'
import DataTable from './DataTable.vue'
import Fresh from '../../components/kd/Fresh.vue'

const t0 = Date.now()
const station = ref('lab')
const machines = [
  { id: '1#', model: 'BLT-37A', state: '加载', kw: 36.8, hours: 1820 },
  { id: '2#', model: 'BLT-37A', state: '卸载', kw: 11.2, hours: 1544 },
  { id: '3#', model: 'BLT-37A', state: '停机', kw: 0, hours: 902 },
  { id: '4#', model: 'SA-55', state: '加载', kw: 52.1, hours: 2310 },
  { id: '5#', model: 'SA-55', state: '加载', kw: 49.7, hours: 2288 },
  { id: '6#', model: 'SA-75V', state: '卸载', kw: 18.4, hours: 640 },
  { id: '7#', model: 'SA-75V', state: '停机', kw: 0, hours: 120 },
]
const stateVariant = { 加载: 'default', 卸载: 'secondary', 停机: 'outline' }
const sortHeader = (label) => ({ column }) => h(Button, { variant: 'ghost', size: 'sm', class: '-ml-3', onClick: () => column.toggleSorting(column.getIsSorted() === 'asc') }, () => [label, h(ArrowUpDown)])
const columns = [
  { accessorKey: 'id', header: '机组' },
  { accessorKey: 'model', header: '型号' },
  { accessorKey: 'state', header: '状态', cell: ({ row }) => h(Badge, { variant: stateVariant[row.original.state] }, () => row.original.state) },
  { accessorKey: 'kw', header: sortHeader('功率 kW'), cell: ({ row }) => h('span', { class: 'font-mono tabular-nums' }, row.original.kw.toFixed(1)) },
  { accessorKey: 'hours', header: sortHeader('运行小时') },
]
</script>

<template>
  <TooltipProvider>
    <main class="ui-scope bg-background text-foreground mx-auto flex w-full max-w-6xl flex-col gap-6 p-6 text-sm">
      <header class="flex items-center gap-3">
        <Gauge class="size-5 text-primary" />
        <h1 class="text-xl font-semibold">shadcn-vue 组件陈列</h1>
        <Badge variant="outline">/dev/ui</Badge>
        <span class="text-muted-foreground ml-auto">当前主题：{{ theme }}（跟随 &lt;html data-theme&gt;）</span>
      </header>

      <p class="flex flex-wrap items-center gap-4" aria-label="多久前更新">
        <Fresh v-for="a in [3, 20, 90]" :key="a" :at="t0 - a * 1000" /><Fresh missing empty="超过 1 小时没更新" /><Fresh :at="t0 - 400e3" tier="loaded" refreshable /></p>

      <section class="grid gap-6 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Button / Badge</CardTitle>
            <CardDescription>primary = 浅色 / 暖色深蓝 #082756、深色青绿 #41a99a，success = 绿</CardDescription>
          </CardHeader>
          <CardContent class="flex flex-col gap-4">
            <div class="flex flex-wrap gap-2">
              <Button>主按钮</Button>
              <Button variant="secondary">次按钮</Button>
              <Button variant="outline">描边</Button>
              <Button variant="ghost">幽灵</Button>
              <Button variant="destructive">删除</Button>
              <Button variant="link">链接</Button>
              <Button class="bg-success text-success-foreground hover:bg-success/90">确认（success）</Button>
            </div>
            <div class="flex flex-wrap gap-2">
              <Badge>默认</Badge>
              <Badge variant="secondary">次要</Badge>
              <Badge variant="outline">描边</Badge>
              <Badge variant="destructive">严重</Badge>
              <Badge class="bg-success text-success-foreground">在线</Badge>
              <Badge class="bg-accent text-accent-foreground">accent</Badge>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Input / Select / Tooltip</CardTitle>
            <CardDescription>表单控件</CardDescription>
            <CardAction><Badge variant="secondary">表单</Badge></CardAction>
          </CardHeader>
          <CardContent class="flex flex-col gap-3">
            <Input placeholder="搜索设备 / 测点" />
            <div class="flex items-center gap-2">
              <Select v-model="station">
                <SelectTrigger class="w-48"><SelectValue placeholder="选择站点" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="lab">无锡实验室</SelectItem>
                  <SelectItem value="east1">华东一厂</SelectItem>
                  <SelectItem value="east2">华东二厂</SelectItem>
                </SelectContent>
              </Select>
              <Tooltip>
                <TooltipTrigger as-child><Button variant="outline" size="sm">悬停提示</Button></TooltipTrigger>
                <TooltipContent>比功率 = 功率 / 产气量</TooltipContent>
              </Tooltip>
            </div>
          </CardContent>
          <CardFooter class="gap-2">
            <Button size="sm" @click="toast.success('已保存', { description: '阈值已更新' })">Sonner 提示</Button>
            <Button size="sm" variant="outline" @click="toast('普通消息')">普通 toast</Button>
          </CardFooter>
        </Card>
      </section>

      <section class="grid gap-6 md:grid-cols-3">
        <Card>
          <CardHeader><CardTitle>Dialog / Sheet</CardTitle></CardHeader>
          <CardContent class="flex flex-wrap gap-2">
            <Dialog>
              <DialogTrigger as-child><Button variant="outline">打开对话框</Button></DialogTrigger>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>确认告警</DialogTitle>
                  <DialogDescription>确认后告警仍保留在历史记录中。</DialogDescription>
                </DialogHeader>
                <DialogFooter>
                  <DialogClose as-child><Button variant="outline">取消</Button></DialogClose>
                  <DialogClose as-child><Button>确认</Button></DialogClose>
                </DialogFooter>
              </DialogContent>
            </Dialog>
            <Sheet>
              <SheetTrigger as-child><Button variant="outline">打开侧栏</Button></SheetTrigger>
              <SheetContent>
                <SheetHeader>
                  <SheetTitle>设备详情</SheetTitle>
                  <SheetDescription>1# 空压机 · BLT-37A</SheetDescription>
                </SheetHeader>
              </SheetContent>
            </Sheet>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>DropdownMenu</CardTitle></CardHeader>
          <CardContent>
            <DropdownMenu>
              <DropdownMenuTrigger as-child><Button variant="outline">操作 <ChevronDown /></Button></DropdownMenuTrigger>
              <DropdownMenuContent align="start">
                <DropdownMenuLabel>机组 1#</DropdownMenuLabel>
                <DropdownMenuSeparator />
                <DropdownMenuItem>查看曲线</DropdownMenuItem>
                <DropdownMenuItem>导出数据</DropdownMenuItem>
                <DropdownMenuItem variant="destructive">停用测点</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Skeleton / Separator</CardTitle></CardHeader>
          <CardContent class="flex flex-col gap-2">
            <Skeleton class="h-4 w-3/4" />
            <Skeleton class="h-4 w-1/2" />
            <Separator class="my-2" />
            <div class="flex h-5 items-center gap-3 text-muted-foreground">
              <span>实时</span><Separator orientation="vertical" /><span>历史</span><Separator orientation="vertical" /><span>告警</span>
            </div>
          </CardContent>
        </Card>
      </section>

      <Card>
        <CardHeader>
          <CardTitle>Tabs + Table（data-table：@tanstack/vue-table v9）</CardTitle>
          <CardDescription>排序（功率 / 运行小时）、按型号筛选、分页 5 条</CardDescription>
        </CardHeader>
        <CardContent>
          <Tabs default-value="table">
            <TabsList>
              <TabsTrigger value="table">机组列表</TabsTrigger>
              <TabsTrigger value="empty">空状态</TabsTrigger>
            </TabsList>
            <TabsContent value="table" class="pt-3">
              <DataTable :columns="columns" :data="machines" filter-column="model" filter-placeholder="按型号筛选…" />
            </TabsContent>
            <TabsContent value="empty" class="pt-3">
              <DataTable :columns="columns" :data="[]" />
            </TabsContent>
          </Tabs>
        </CardContent>
      </Card>
    </main>
    <Toaster :theme="theme === 'dark' ? 'dark' : 'light'" rich-colors />
  </TooltipProvider>
</template>
