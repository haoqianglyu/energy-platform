const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)
const canon = (v) => (Array.isArray(v) ? v.map(canon) : isObj(v) ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, canon(v[k])])) : v)
/** 内容一样（键的顺序不算）：没改过就不发保存请求。孪生图编辑器、规则搭建页共用 */
export const same = (a, b) => JSON.stringify(canon(a)) === JSON.stringify(canon(b))
