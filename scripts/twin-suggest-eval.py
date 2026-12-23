#!/usr/bin/env python3
"""孪生图 AI 建议的评测（规划 G4 的门槛）：30 份虚构点表，标「高」的不许错，总体对 90% 以上。

用法（要能连到模型，密钥从环境变量读，不写在命令里）：
    DASHSCOPE_API_KEY=… python scripts/twin-suggest-eval.py [--out 记录.json]
镜像里没有 scripts/，密钥只在 agent 容器：先把本文件拷进容器，再带 PYTHONPATH=/app 跑（没在容器里试过）。
打印每份的对错、总体对的比例、标「高」的错几条、用了多少 token 和估算费用。没过门槛退出码 1。
过了门槛，再把 newco/twin_suggest.py 的 CONF_DOWN 改成 0（现在是 1：没评测过，整体降一级）。
站名、设备名全部虚构；对错按 score() 算：建议里的每一条和标准答案比，标准答案没有的算错（宁可不说，不许乱说）；漏说的单独数，不算错。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from newco import twin_suggest as TS   # noqa: E402

# 三种写法：规范的、简写的、只有编号的（最后一种看不出来，标准答案就是不说）
R_NAMES = ["1# 冷干机", "冷冻式干燥机", "冷干机 RD-20", "干燥机(冷冻)", "Refrigerated Dryer"]
X_NAMES = ["吸干机", "吸附式干燥机", "微热吸附干燥机", "吸附干燥器 A 塔", "Desiccant Dryer"]
F_NAMES = ["精密过滤器", "除油过滤器", "C 级过滤器", "主管路过滤器", "活性炭过滤器"]
WET, DRY, MAIN = ["储气罐压力", "湿罐压力", "1#罐压"], ["干罐压力", "干气罐压力", "干燥后储罐压力"], ["供气总管压力", "出口母管压力", "车间供气压力"]
DEW, SHOPS = ["压力露点", "出口露点", "露点温度"], ["A 车间", "二号楼", "注塑线", "喷涂车间", "包装车间"]


def cases() -> list[dict]:
    out = []
    for i in range(30):
        d, p, want = [{"code": f"c{k}", "name": f"{k}# 空压机", "type": "compressor"} for k in range(1, 2 + i % 4)], [], {"templates": {}, "points": {}}

        def dev(code, name, tpl=None, typ="other"):
            d.append({"code": code, "name": name, "type": typ})
            if tpl:
                want["templates"][code] = tpl

        def pt(code, key, name, unit, role=None, outlet=None):
            p.append({"ref": f"{code}:{key}", "device": code, "name": name, "unit": unit})
            if role:
                want["points"][f"{code}:{key}"] = (role, outlet)
        dev("ai", "压力采集模块", typ="ai_module")
        if i % 3 != 2:
            dev("d1", R_NAMES[i % 5], "dryer.refrigerated")
        if i % 2:
            dev("d2", X_NAMES[(i // 2) % 5], "dryer.adsorption")
            pt("ai", "ch9", DEW[i % 3], "℃", "dew")
        if i % 4 == 0:
            dev("f1", F_NAMES[i % 5], "filter.line")
        if i % 5 == 4:   # 名字看不出来的：不该猜
            dev("u1", f"设备 {i}")
            pt("ai", "ch7", "备用通道 7", "MPa")
        pt("ai", "ch1", WET[i % 3], "MPa", "wet_p")
        if i % 3 == 0:
            pt("ai", "ch2", DRY[i % 9 // 3], "MPa", "dry_p")
        pt("ai", "ch3", MAIN[(i // 2) % 3], "MPa", "main_p")
        pt("ai", "ch5", "环境温度", "℃")
        for k in range(i % 3):
            s = SHOPS[(i + k) % 5]
            dev(f"fm{k}", f"{s}流量计", typ="flow_meter")
            pt(f"fm{k}", "q", "瞬时流量", "m³/h", "flow", s)
        out.append({"name": f"第 {i + 1} 份", "devices": d, "points": p, "want": want})
    return out


def score(got: dict, want: dict) -> dict:
    """{right, wrong, high_wrong, missed}。出口名只要互相包含就算对（「A 车间」和「A 车间出口」）。"""
    right = wrong = high = 0
    hit = set()
    for t in got["templates"]:
        ok = want["templates"].get(t["device"]) == t["template"]
        right, wrong, high = right + ok, wrong + (not ok), high + (not ok and t["conf"] == "high")
        hit |= {t["device"]} if ok else set()
    for x in got["points"]:
        w = want["points"].get(x["ref"])
        ok = bool(w) and w[0] == x["role"] and (w[1] is None or w[1] in x.get("outlet", "") or x.get("outlet", "") in w[1])
        right, wrong, high = right + ok, wrong + (not ok), high + (not ok and x["conf"] == "high")
        hit |= {x["ref"]} if ok else set()
    return {"right": right, "wrong": wrong, "high_wrong": high, "missed": len(want["templates"]) + len(want["points"]) - len(hit)}


def passed(total: dict) -> bool:
    n = total["right"] + total["wrong"]
    return total["high_wrong"] == 0 and n > 0 and total["right"] / n >= 0.9


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    from newco.agent.config import load
    from newco.agent import twinq
    from newco.agent.insight import cost_cny
    from newco.agent.llm import ModelError, OpenAICompatModel
    cfg = load()
    model = OpenAICompatModel(twinq.model_cfg(cfg.model))
    total, tokens, cost, log = {"right": 0, "wrong": 0, "high_wrong": 0, "missed": 0}, 0, 0.0, []
    failed = 0
    for c in cases():
        inp, back = TS.build_input(c["devices"], c["points"], [])
        try:
            r = model.complete(TS.messages(inp), None, timeout_s=60)
        except ModelError as e:   # 一份没答上不丢前面的；没答上的不算过
            failed += 1
            log.append({"name": c["name"], "error": type(e).__name__})
            print(c["name"], "没答上：", type(e).__name__)
            continue
        got = TS.clean(TS.parse(r.content) or {}, inp, back, down=0)   # 评测看模型原来的把握，不降级
        s = score(got, c["want"])
        tokens, cost = tokens + int(r.usage.get("total_tokens") or 0), cost + cost_cny(r.usage, cfg.insight)
        for k in total:
            total[k] += s[k]
        log.append({"name": c["name"], "score": s, "reply": r.content})
        print(c["name"], s)
    n, ok = total["right"] + total["wrong"], passed(total) and not failed
    print(f"合计：对 {total['right']} / {n}（{total['right'] / max(n, 1):.0%}），标「高」的错 {total['high_wrong']}，漏 {total['missed']}；{tokens} token，约 {cost:.3f} 元；{'过' if ok else '没过'}门槛" + (f"；{failed} 份没答上，要重跑" if failed else ""))
    if a.out:
        Path(a.out).write_text(json.dumps({"model": model.name, "total": total, "tokens": tokens, "cost_cny": round(cost, 4), "cases": log}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
