import json
A=[]
def a(id,tpl,tag,name,ports_from_nozzles=False,**kw):
  d={"id":id,"template":tpl,"tag":tag,"name":name,**kw}
  if ports_from_nozzles: d["ports"]=list(kw["params"]["nozzles"])
  A.append(d)
a("ch1","chiller.screw","CH-1","1# 螺杆冷水机组",device="ch-1",alarm_subjects=["ch-1","meter-ch1"],derived=["cop_ch1","cond_app_ch1"],
  model="1000 kW（284 RT）· 额定输入 180 kW · 冷冻 7/12 ℃、冷却 32/37 ℃",spec="1000 kW · COP 5.56")
a("ch2","chiller.screw","CH-2","2# 螺杆冷水机组",device="ch-2",alarm_subjects=["ch-2","meter-ch2"],derived=["cop_ch2","cond_app_ch2"],
  model="1000 kW（284 RT）· 额定输入 180 kW · 冷冻 7/12 ℃、冷却 32/37 ℃",spec="1000 kW · COP 5.56")
for i in (1,2):
  a(f"chwp{i}","pump.vsd",f"CHWP-{i}",f"{i}# 冷冻水泵",device=f"chwp-{i}",model="180 m³/h × 32 m · 30 kW · 变频（压差控制，下限 42 Hz）",loop="chw")
  a(f"cwp{i}","pump.vsd",f"CWP-{i}",f"{i}# 冷却水泵",device=f"cwp-{i}",model="220 m³/h × 26 m · 30 kW · 变频（温差 5 K）",loop="cw")
  a(f"ct{i}","tower.crossflow",f"CT-{i}",f"{i}# 冷却塔",device=f"ct-{i}",alarm_subjects=[f"ct-{i}"],derived=[f"approach_ct{i}"],
    model="横流方形 250 m³/h · 风机 7.5 kW 变频 · 两塔同频",loop="cw")
a("sh","header.water","SH","分水器",model="DN500 筒体 · 冷冻水供水",alarm_subjects=["sh"],loop="chw",ports_from_nozzles=True,params={"nozzles":["in1","in2","out1","bp"],"length":3200})
a("rh","header.water","RH","集水器",model="DN500 筒体 · 冷冻水回水",loop="chw",ports_from_nozzles=True,params={"nozzles":["bp","in1","out1","out2"],"length":3200})
a("cwhs","header.water","CWS","冷却水供水母管",model="塔 → 冷却泵 → 主机（32 ℃ 侧）",loop="cw",ports_from_nozzles=True,params={"nozzles":["in1","in2","out1","out2"],"length":3600,"diameter":400})
a("cwhr","header.water","CWR","冷却水回水母管",model="主机 → 塔（37 ℃ 侧）",loop="cw",ports_from_nozzles=True,params={"nozzles":["in1","in2","out1"],"length":3000,"diameter":400})
a("cth","header.water","CTD","塔进水分配管",model="屋面 / 室外：回水立管 → 两塔布水",loop="cw",ports_from_nozzles=True,params={"nozzles":["in1","out1","out2"],"length":5000,"diameter":350,"legHeight":400})
a("zone","zone.ahu","AHU","空调末端 / 用冷区域",model="车间工艺冷却 + 办公空调（示意节点，峰值约 1700 kW）",loop="chw")
a("fmchw","flowmeter.emf","FM-1","冷冻水总管流量计",device="fm-chw",model="电磁流量计 DN250（回水总管）",alarm_subjects=["fm-chw"],loop="chw")
a("fmcw","flowmeter.emf","FM-2","冷却水总管流量计",device="fm-cw",model="电磁流量计 DN250（回水立管）",alarm_subjects=["fm-cw"],loop="cw")
a("env","weather.outdoor","TE-OUT","室外温湿度",device="env-out",model="百叶箱 · RS485 · 10 s（湿球为计算值）",derived=["t_wb"])
a("pm","panel.power","AP-CH","冷站配电柜（总进线）",device="meter-main",model="DTSU666 三相表 · 5 s")
B={
 "ch1":{"run":"ch-1:run","fault":"ch-1:fault","p_kw":"meter-ch1:p_total","rla_pct":"ch-1:rla_pct","chw_supply_c":"ch-1:chw_supply_c","chw_return_c":"ch-1:chw_return_c","cw_supply_c":"ch-1:cw_supply_c","cw_return_c":"ch-1:cw_return_c"},
 "ch2":{"run":"ch-2:run","fault":"ch-2:fault","p_kw":"meter-ch2:p_total","rla_pct":"ch-2:rla_pct","chw_supply_c":"ch-2:chw_supply_c","chw_return_c":"ch-2:chw_return_c","cw_supply_c":"ch-2:cw_supply_c","cw_return_c":"ch-2:cw_return_c"},
 "sh":{"t":{"point":"ai-chw:chw_supply_c","label":"供水温度"},"dp":"ai-chw:dp_kpa"},
 "rh":{"t":{"point":"ai-chw:chw_return_c","label":"回水温度"}},
 "cwhs":{"t":{"point":"ai-chw:cw_supply_c","label":"供水温度"}},
 "cwhr":{"t":{"point":"ai-chw:cw_return_c","label":"回水温度"}},
 "fmchw":{"flow":"fm-chw:flow_m3h"}, "fmcw":{"flow":"fm-cw:flow_m3h"},
 "env":{"temp_c":"env-out:temp_c","rh_pct":"env-out:rh_pct"},
 "pm":{"p_total":"meter-main:p_total","energy":"meter-main:energy_imp_kwh","pf_total":"meter-main:pf_total"},
}
for i in (1,2):
  for p in ("chwp","cwp"):
    B[f"{p}{i}"]={"run":f"{p}-{i}:run","fault":f"{p}-{i}:fault","freq_hz":f"{p}-{i}:freq_hz","p_kw":f"{p}-{i}:p_total"}
  B[f"ct{i}"]={"run":f"ct-{i}:run","fault":f"ct-{i}:fault","freq_hz":f"ct-{i}:freq_hz","p_kw":f"ct-{i}:p_total","t_out":f"ai-chw:tower{i}_out_c"}
P=[]
def pipe(id,fr,to,med,dn,note=None,**kw): P.append({"id":id,"from":fr,"to":to,"kind":"pipe","medium":med,"dn":dn,**({"note":note} if note else {}),**kw})
pipe("p1","rh:out1","chwp1:suction","chw_r",200); pipe("p2","rh:out2","chwp2:suction","chw_r",200)
pipe("p3","chwp1:discharge","ch1:evapIn","chw_r",150); pipe("p4","chwp2:discharge","ch2:evapIn","chw_r",150)
pipe("p5","ch1:evapOut","sh:in1","chw_s",150); pipe("p6","ch2:evapOut","sh:in2","chw_s",150)
pipe("p7","sh:out1","zone:in","chw_s",250,"冷冻水供水总管 → 末端")
pipe("p8","zone:out","fmchw:a","chw_r",250,"末端回水 → 回水总管")
pipe("p9","fmchw:b","rh:in1","chw_r",250)
pipe("p10","sh:bp","rh:bp","chw_s",100,"最小流量旁通（电动阀，常闭；一期示意不模拟）",bypass=True)
pipe("c1","cwhs:out1","cwp1:suction","cw_s",200); pipe("c2","cwhs:out2","cwp2:suction","cw_s",200)
pipe("c3","cwp1:discharge","ch1:condIn","cw_s",150); pipe("c4","cwp2:discharge","ch2:condIn","cw_s",150)
pipe("c5","ch1:condOut","cwhr:in1","cw_r",150); pipe("c6","ch2:condOut","cwhr:in2","cw_r",150)
pipe("c7","cwhr:out1","fmcw:a","cw_r",250,"冷却水回水立管 → 屋面 / 室外")
pipe("c8","fmcw:b","cth:in1","cw_r",250)
pipe("c9","cth:out1","ct1:in","cw_r",200); pipe("c10","cth:out2","ct2:in","cw_r",200)
pipe("c11","ct1:out","cwhs:in1","cw_s",200); pipe("c12","ct2:out","cwhs:in2","cw_s",200)
N={"ct1":[640,110],"ct2":[900,110],"cth":[780,30],"fmcw":[1120,110,90],"cwhs":[715,200],"cwp1":[520,250,90],"cwp2":[780,250,90],
   "cwhr":[855,300],"ch1":[560,370],"ch2":[820,370],"sh":[845,460],"chwp1":[520,505,-90],"chwp2":[780,505,-90],"rh":[765,570],
   "zone":[1275,515],"fmchw":[1130,570,180],"env":[150,96],"pm":[150,236]}
BARS={"cth":[[600,30],[960,30]],"cwhs":[[470,200],[960,200]],"cwhr":[[590,300],[1120,300]],"sh":[[590,460],[1100,460]],"rh":[[470,570],[1060,570]]}
R2={"c11":[[640,158],[640,200]],"c12":[[900,158],[900,200]],"c1":[[520,200],[520,228]],"c2":[[780,200],[780,228]],
 "c3":[[520,272],[520,318]],"c4":[[780,272],[780,318]],"c5":[[600,318],[600,300]],"c6":[[860,318],[860,300]],
 "c7":[[1120,300],[1120,126]],"c8":[[1120,94],[1120,30],[960,30]],"c9":[[640,30],[640,62]],"c10":[[900,30],[900,62]],
 "p1":[[520,570],[520,527]],"p2":[[780,570],[780,527]],"p3":[[520,483],[520,422]],"p4":[[780,483],[780,422]],
 "p5":[[600,422],[600,460]],"p6":[[860,422],[860,460]],"p7":[[1100,460],[1200,460]],"p8":[[1200,570],[1146,570]],
 "p9":[[1114,570],[1060,570]],"p10":[[1040,460],[1040,570]]}
LBL={"sh":{"at":[960,450],"anchor":"end"},"rh":{"at":[470,592],"anchor":"start"},"cwhs":{"at":[462,205],"anchor":"end"},
     "cwhr":{"at":[1132,306],"anchor":"start"},"cth":{"at":[600,20],"anchor":"start"},"fmcw":{"at":[1142,104],"anchor":"start"},
     "fmchw":{"at":[1130,600],"anchor":"middle"}}
view2d={"size":[1400,640],"nodes":N,"bars":BARS,"pipes":R2,"labels":LBL,
  "areas":[{"label":"屋面 / 室外 · 冷却塔","rect":[560,0,620,172],"labelAt":[1170,16,"end"]},{"label":"冷冻机房","rect":[440,180,720,440]}],
  "notes":[{"at":[1048,520],"text":"最小流量旁通（常闭）"}],
  "loops":[{"id":"chw","label":"冷冻水环路","medium":"chw_s","at":[40,340],"flow":"f_chw","values":[["t_chws","供水","℃",1],["t_chwr","回水","℃",1],["dt_chw","温差","K",1],["f_chw","流量","m³/h",0],["q_chw","制冷量","kW",0]]},
           {"id":"cw","label":"冷却水环路","medium":"cw_s","at":[40,500],"flow":"f_cw","values":[["t_cws","供水","℃",1],["t_cwr","回水","℃",1],["dt_cw","温差","K",1],["f_cw","流量","m³/h",0]]}]}
# 3D（mm）
place={"ch1":{"pos":[0,0]},"ch2":{"pos":[0,4200]},
 "chwp1":{"pos":[-3600,8400],"rot":90},"chwp2":{"pos":[-1600,8400],"rot":90},"cwp1":{"pos":[1600,8400],"rot":90},"cwp2":{"pos":[3600,8400],"rot":90},
 "sh":{"pos":[-6800,600],"rot":90},"rh":{"pos":[-6800,5200],"rot":90},
 "cwhs":{"pos":[6800,8200],"rot":90},"cwhr":{"pos":[6800,2400],"rot":90},
 "zone":{"pos":[-12500,2800],"rot":90},"fmchw":{"pos":[-9800,5200],"y":1100},"fmcw":{"pos":[9200,-1800],"y":1100,"rot":90},
 "ct1":{"pos":[13500,800],"rot":-90},"ct2":{"pos":[13500,7200],"rot":-90},"cth":{"pos":[17200,4000],"rot":90},
 "env":{"pos":[10200,-3600],"y":1700},"pm":{"pos":[-4200,-3400],"rot":0}}
shots=[{"id":"home","caption":"全景 · 1 号冷站：机房内 2 台螺杆冷水机组、冷冻 / 冷却水泵成排、分集水器；室外区域 2 台横流冷却塔（两塔同频）","dir":[0.35,0.62,1]},
 {"id":"chillers","title":"冷水机组","targets":["ch1","ch2"],"dir":[0.35,0.95,0.8],"caption":"冷水机组 CH-1 / CH-2：1000 kW 螺杆机 ×2（2 用 0 备，演示简化），冷冻水 7 / 12 ℃、冷却水 32 / 37 ℃"},
 {"id":"pumps","title":"水泵","targets":["chwp1","chwp2","cwp1","cwp2"],"dir":[0.15,0.7,1],"caption":"水泵成排：冷冻泵 CHWP-1/2（下限 42 Hz，部分负荷时大流量小温差）· 冷却泵 CWP-1/2（按温差 5 K 变频）"},
 {"id":"towers","title":"冷却塔","targets":["ct1","ct2","cth"],"dir":[-0.6,0.45,0.8],"caption":"冷却塔 CT-1 / CT-2：两塔同频运行，CT-2 出水比 CT-1 高约 1.6 K（近 24 h 平均；逼近度偏高：填料结垢 / 布水不均待查）"},
 {"id":"headers","title":"分集水器","targets":["sh","rh","fmchw","zone"],"dir":[0.7,0.45,0.6],"caption":"分水器 SH / 集水器 RH + 冷冻水总管流量计 FM-1 → 空调末端（示意）"}]
cfg={"schema":"newco.twin.site/2","station":"st-chiller-01","tenant":"t-demo","title":"1 号冷站 · 工艺流程",
 "note":"模拟冷站（华东一厂）：2 × 1000 kW 螺杆冷水机组、一机一泵（冷冻 / 冷却变频泵）、2 台横流冷却塔（塔水母管、两塔同频）、分集水器 + 末端示意。尺寸按常见产品，标「约」的以实物为准。",
 "caption":shots[0]["caption"],"assets":A,"bindings":B,"topology":{"pipes":P},
 "views":{"display":{"kpis":"scene"},"2d":view2d,"3d":{"units":"mm","floor":{"size":[36000,20000],"center":[3000,2600],"grid":1000},
   "rack":{"chw_s":3100,"chw_r":3500,"cw_s":3900,"cw_r":4300,"default":3000},"place":place,"shots":shots,
   "pipes":{"p10":{"y":1600},"c9":{"y":5000},"c10":{"y":5000},"c8":{"y":5000}}}}}
json.dump(cfg,open('config/twin/st-chiller-01.json','w'),ensure_ascii=False,indent=1)
