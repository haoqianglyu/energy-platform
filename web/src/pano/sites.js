// 哪些项目有 3D 厂区（看板「全景」菜单只在这些项目下出现）。键 = 站码（/api/stations 的 code），值 = 布局名。
// 单独一个文件、不引 three：看板菜单要用它判断，不能因此把 3D 代码拉进首屏。
export const PANO_SITES = Object.freeze({
  'st-49ed6416': 'yanmar',   // 洋马农机（无锡），线上项目 291（演示服务商名下，12-18 建）
})
export const hasPano = (code) => typeof code === 'string' && Object.hasOwn(PANO_SITES, code)
