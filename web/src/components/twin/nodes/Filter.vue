<script setup>
// 过滤器（界面设计 3.3）：管道从滤头穿过，滤杯挂在下面，杯里虚线表示滤芯；手机（纵向）是竖的小方块。手机合并行里是小图标
// 绑了压差（F4）：状态行换成读数；没绑的只写名字，没读到写「离线」。有告警时这一行写告警、读数看侧栏，都同单读数传感器
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { nodeProps, fitText, nameOf, unitOf, estMark, mapVal } from './common.js'

defineProps(nodeProps)
const st = (x) => (x.pv?.value != null ? `${estMark(x.pv) ? '≈' : ''}${mapVal(x.pv)} ${unitOf(x.pv)}`.trim() : undefined)
</script>

<template>
  <template v-if="x.n.mini">
    <Tile :x="x" :w="22" :h="28" :rx="6"><path d="M-6,-6h12M-6,0h12M-6,6h12" class="tw-sym thin dash" /></Tile>
    <text class="tw-mini-t" y="27" text-anchor="middle">{{ fitText(nameOf(x.dev), x.n.w) }}</text>
  </template>
  <template v-else-if="o === 'h' && x.n.c">
    <Tile :x="x" :w="40" :h="36" :rx="8"><path d="M-10,-9h20M-10,-3h20M-10,3h20M-10,9h20" class="tw-sym thin dash" /></Tile>
    <Lbl :x="x" :at="[0, 34]" :w="x.n.lw || x.n.w" :wrap="false" :st="st(x)" fit />
  </template>
  <template v-else-if="o === 'h'">
    <Tile :x="x" :w="30" :h="42" :rx="9" :cy="31" :badge="false"><path d="M-9,-11h18M-9,-4h18M-9,3h18M-9,10h18" class="tw-sym thin dash" /></Tile>
    <Tile :x="x" :w="44" :h="20" :rx="5"><path d="M-10,0h20m-5,-4l5,4l-5,4" class="tw-sym thin" :transform="x.rot === 180 ? 'scale(-1,1)' : null" /></Tile>
    <Lbl :x="x" :at="[0, 71]" :w="x.n.w" :st="st(x)" fit />
  </template>
  <template v-else>
    <Tile :x="x" :w="40" :h="56" :rx="9"><path d="M-12,-12h24M-12,-4h24M-12,4h24M-12,12h24" class="tw-sym thin dash" /></Tile>
    <Lbl :x="x" :at="[34, -4]" a="start" :w="x.n.w / 2 - 40" :st="st(x)" fit />
  </template>
</template>
