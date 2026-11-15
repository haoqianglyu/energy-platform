// TanStack Table v9：按需声明表格用到的功能（没注册的会被 tree-shake 掉）。shadcn-vue data-table 文档的写法。
import {
  columnFilteringFeature, columnVisibilityFeature, createFilteredRowModel, createPaginatedRowModel, createSortedRowModel,
  filterFn_includesString, rowPaginationFeature, rowSortingFeature, sortFn_alphanumeric, sortFn_text, tableFeatures,
} from '@tanstack/vue-table'

export const features = tableFeatures({
  columnFilteringFeature,
  columnVisibilityFeature, // row.getVisibleCells() 需要它
  rowPaginationFeature,
  rowSortingFeature,
  filteredRowModel: createFilteredRowModel(),
  paginatedRowModel: createPaginatedRowModel(),
  sortedRowModel: createSortedRowModel(),
  filterFns: { includesString: filterFn_includesString },
  sortFns: { alphanumeric: sortFn_alphanumeric, text: sortFn_text },
})
