// 把布局展开成 JSON，给 light.py 烘焙用：node scripts/pano/plan.mjs weld > /tmp/plan.json
import { expand, sectionsOf, bayZ } from '../../src/pano/shops/plan.js'
import { SHOP_PLAN } from '../../src/pano/layout/shops-demo.js'
const shop = process.argv[2]
process.stdout.write(JSON.stringify({ shop, aisles: SHOP_PLAN.shops[shop].aisles, bays: Array.from({ length: 17 }, (_, i) => bayZ(i)), sections: sectionsOf(shop).map((s) => expand(s)) }))
