<script setup>
// data-table 示例（shadcn-vue 文档 + TanStack Table v9）：排序、筛选、分页。后续迁移表格页时可抽到 components/。
import { FlexRender, useTable } from '@tanstack/vue-table'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { features } from './features.js'

const props = defineProps({
  columns: { type: Array, required: true },
  data: { type: Array, required: true },
  filterColumn: { type: String, default: '' },
  filterPlaceholder: { type: String, default: '筛选…' },
})

const table = useTable({
  features,
  get data() { return props.data },
  get columns() { return props.columns },
  initialState: { pagination: { pageIndex: 0, pageSize: 5 } },
})
</script>

<template>
  <div class="flex flex-col gap-3">
    <Input
      v-if="filterColumn"
      class="max-w-xs"
      :placeholder="filterPlaceholder"
      :model-value="table.getColumn(filterColumn)?.getFilterValue() ?? ''"
      @update:model-value="(v) => table.getColumn(filterColumn)?.setFilterValue(v)"
    />
    <div class="rounded-md border">
      <Table>
        <TableHeader>
          <TableRow v-for="hg in table.getHeaderGroups()" :key="hg.id">
            <TableHead v-for="header in hg.headers" :key="header.id">
              <FlexRender v-if="!header.isPlaceholder" :header="header" />
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="table.getRowModel().rows?.length">
            <TableRow v-for="row in table.getRowModel().rows" :key="row.id">
              <TableCell v-for="cell in row.getVisibleCells()" :key="cell.id">
                <FlexRender :cell="cell" />
              </TableCell>
            </TableRow>
          </template>
          <TableRow v-else>
            <TableCell :colspan="columns.length" class="h-24 text-center text-muted-foreground">无数据</TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
    <div class="flex items-center justify-end gap-2 text-sm text-muted-foreground">
      <span class="mr-auto">共 {{ table.getFilteredRowModel().rows.length }} 条</span>
      <Button variant="outline" size="sm" :disabled="!table.getCanPreviousPage()" @click="table.previousPage()">上一页</Button>
      <Button variant="outline" size="sm" :disabled="!table.getCanNextPage()" @click="table.nextPage()">下一页</Button>
    </div>
  </div>
</template>
