import { clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

/** 合并 class：clsx 处理条件 class，tailwind-merge 去掉互相冲突的 Tailwind 工具类（shadcn-vue 约定） */
export function cn(...inputs) {
  return twMerge(clsx(inputs))
}
