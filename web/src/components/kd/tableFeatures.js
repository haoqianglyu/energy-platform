// TanStack Table v9：按需声明表格用到的功能（没注册的会被 tree-shake 掉）。shadcn-vue data-table 文档的写法。
import {
  columnFilteringFeature, columnVisibilityFeature, rowSelectionFeature, createFilteredRowModel, createPaginatedRowModel, createSortedRowModel,
  filterFn_includesString, rowPaginationFeature, rowSortingFeature, sortFn_alphanumeric, sortFn_basic, sortFn_text, tableFeatures,
} from '@tanstack/vue-table'

export const features = tableFeatures({
  columnFilteringFeature,
  columnVisibilityFeature, // row.getVisibleCells() 需要它
  rowPaginationFeature,
  rowSortingFeature,
  rowSelectionFeature,
  filteredRowModel: createFilteredRowModel(),
  paginatedRowModel: createPaginatedRowModel(),
  sortedRowModel: createSortedRowModel(),
  filterFns: { includesString: filterFn_includesString },
  sortFns: { basic: sortFn_basic, alphanumeric: sortFn_alphanumeric, text: sortFn_text },
})
