// 全景取景的方向取舍（Twin3D bestDerivedDir 用；纯函数，单独测边界）
// 细长站在宽画框里换成「正面斜看」：换了方向镜头要近 10% 以上（= 整站显得明显更大）才换，差不多大时不换（不来回跳）
export const SWITCH_GAIN = 0.9
// dPref：按站形的方向取景时镜头到目标的距离；dOther：换方向（连整块车间墙）时的距离。恰好近 10% 不换；NaN / 无穷不换
export const shouldSwitch = (dPref, dOther) => Number.isFinite(dPref) && Number.isFinite(dOther) && dOther < dPref * SWITCH_GAIN
