"""刻度云演示工具（12-05 老板会）。在能 `ssh keduyun-prod` 的电脑上跑；账号密码全从 macOS 钥匙串取，不打印。

  python3 demo.py prep                 准备：品牌 / 型号 / 设备库资产（分配给演示服务商），可重复跑
  python3 demo.py run <live|b|c> [步骤…]  用 API 走流程（自测 / 建备用站）：apply dup approve model gateway devices push finish
  python3 demo.py gw-up <live|b|c> <开通包.zip>   把开通包装进虚拟网关并上线
  python3 demo.py scene <1|2|3|recover> [live|b|c] 告警场景：1 出口压力低、2 空载、3 网关离线；recover 全部恢复
  python3 demo.py finish [live|b|c]    收尾：后台补「电表计量哪台空压机」「空压机额定参数」+ 发布孪生图（C 站不发）+ 开 AI 界面
  python3 demo.py daily [live|b|c]     出今天的日报（AI，约 1–2 分钟）；patrol = 立即 AI 巡检一次
  python3 demo.py status [live|b|c]    看站、网关、设备、最新告警

本地自测（不碰生产）：KD_BASE=http://127.0.0.1:5310 DEMO_SQL_LOCAL=1 KD_PASSWORD=… python3 demo.py …
  两个必须一起设：接口走本地栈、sql() 走本机 psql（127.0.0.1:55432）；要 ssh 服务器的步骤（gateway / gw-up / scene …）直接报错退出。
"""
from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo_data as D  # noqa: E402
import kd  # noqa: E402
from kd import ApiError, Client  # noqa: E402

SSH = "keduyun-prod"
DEMO_DIR = "/opt/newco-demo"
ADMIN = ("admin", "keduyun-admin")
CONFIG_LOCAL = "/opt/newco/config-local"    # 主机上只补不盖的配置（newco/cfglocal.py），compose 只读挂进 api / agent，重新部署不丢
LOCAL = os.environ.get("DEMO_SQL_LOCAL") == "1"
# 接口和数据库必须同一边：本地接口配生产库（或反过来）会按本地的站 id 去改生产的行
if LOCAL != (kd.BASE != kd.PROD):
    raise SystemExit("KD_BASE（本地接口）和 DEMO_SQL_LOCAL=1（本地库）要一起设或都不设")


def sh(cmd: str, input: bytes | None = None, check: bool = True) -> str:
    if LOCAL:
        raise SystemExit(f"本地自测不连服务器，这一步跳过：{cmd[:80]}")
    r = subprocess.run(["ssh", SSH, cmd], input=input, capture_output=True)
    if check and r.returncode != 0:
        raise SystemExit(f"远程命令失败（{r.returncode}）：{cmd[:120]}\n{r.stderr.decode(errors='replace')[-800:]}")
    return r.stdout.decode(errors="replace")


def sql(q: str) -> str:
    if LOCAL:   # 本地自测：本机 psql 连本地栈的库
        r = subprocess.run(["psql", "-h", "127.0.0.1", "-p", "55432", "-U", "postgres", "-d", "newco", "-v", "ON_ERROR_STOP=1", "-qAt"],
                           input=q.encode(), capture_output=True)
        if r.returncode != 0:
            raise SystemExit(f"本地 SQL 失败：{r.stderr.decode(errors='replace')[-800:]}")
        return r.stdout.decode(errors="replace")
    return sh("cd /opt/newco && docker compose exec -T db psql -U postgres -d newco -v ON_ERROR_STOP=1 -qAt", input=q.encode())


def svc(site: dict, kind: str) -> str:
    """compose 服务名：live 沿用 demo-gw / demo-sim，其余站 demo-gw-<dir> / demo-sim-<dir>。kind = gw / sim"""
    return f"demo-{kind}" if site["dir"] == "live" else f"demo-{kind}-{site['dir']}"


def admin() -> Client:
    return Client(*ADMIN)


def items(c: Client, path: str) -> list:
    out, page = [], 1
    while True:
        sep = "&" if "?" in path else "?"
        r = c.get(f"{path}{sep}page={page}&page_size=100")
        out += r["items"]
        if len(out) >= r.get("total", 0) or not r["items"]:
            return out
        page += 1


# ---------------------------------------------------------------- 准备
def prep() -> None:
    c = admin()
    brands = {b["code"]: b for b in c.get("/api/admin/models/brands")["items"]}
    for code, name, aliases in D.BRANDS:
        if code not in brands:
            brands[code] = c.post("/api/admin/models/brands", {"code": code, "name": name, "aliases": aliases})
            print("品牌", name)
    cats = {x["code"] for x in c.get("/api/admin/models/categories")["items"]}
    for code, name in D.PREP_CATEGORIES:
        if code not in cats:
            c.post("/api/admin/models/categories", {"code": code, "name": name, "group_name": "空压站", "role": "asset", "legacy_kind": "other"})
            print("类别", name)
    bcode = {b["id"]: code for code, b in brands.items()}
    models = {(bcode.get(m["brand_id"]), m["model_no"]): m for m in items(c, "/api/admin/models")}
    mids = {}
    for key, cat, brand, no, name, rated, twin in D.PREP_MODELS:
        m = models.get((brand, no))
        if not m:
            m = c.post("/api/admin/models", {"category_code": cat, "brand_id": brands[brand]["id"], "model_no": no, "name": name,
                                             "rated": rated, "twin_template": twin, "note": "12-05 演示准备"})
            print("型号", name)
        mids[key] = m["id"]
        if key == "pump_b":
            try:
                ensure_profile(c, m["id"], publish=True)
            except ApiError as e:
                print("B 站水泵点表暂未发布（平台还没有 p_suction / p_discharge 键，部署 PR #70 后再跑 prep）：", e.status)
        elif m.get("status") != "active":
            c.call("PATCH", f"/api/admin/models/{m['id']}", {"status": "active"})
    mids.update(meter=D.METER_MODEL, ai8=D.AI8_MODEL, pt2=mids["pt"])
    agents = {a["code"]: a for a in items(c, "/api/admin/agents")}
    have = {a["sn"]: a for a in items(c, "/api/admin/assets?q=-0001") + items(c, "/api/admin/assets?q=-0002")}
    for site in D.SITES.values():
        if site.get("retired"):
            continue
        new = []
        for k, sn in site["asset_sn"].items():
            if sn not in have:
                a = c.post("/api/admin/assets", {"model_id": mids[k], "sn": sn, "note": "12-05 演示"})
                new.append(a["id"])
                print("资产", sn)
        if new:
            c.post("/api/admin/assets/allocate", {"asset_ids": new, "agent_id": agents[site["agent"]]["id"], "confirm": True})
    print("prep 完成")


def ensure_profile(c: Client, model_id: int, publish: bool) -> int:
    m = c.get(f"/api/admin/models/{model_id}")
    variants = m.get("variants") or []
    v = next((x for x in variants if x.get("code") == D.LIVE_PUMP["variant"]["code"]), None)
    if v is None:
        v = c.post(f"/api/admin/models/{model_id}/variants", D.LIVE_PUMP["variant"])
    profs = [p for x in (c.get(f"/api/admin/models/{model_id}").get("variants") or []) if x["id"] == v["id"] for p in x.get("profiles") or []]
    content = json.loads(D.PUMP_PROFILE.read_text(encoding="utf-8"))
    keys = sorted(x["key"] for x in content["points"])
    pub = max((p for p in profs if p["status"] == "published"), key=lambda p: p.get("version", 0), default=None)
    if pub and sorted(x["key"] for x in (pub.get("content") or {}).get("points", [])) == keys:
        return pub["id"]
    p = c.post(f"/api/admin/models/{model_id}/profiles", {"variant_id": v["id"], "content": content, "note": "按汇川 MD520 手册整理"})
    pid = p.get("id") or p.get("profile", {}).get("id")
    if publish:
        c.post(f"/api/admin/models/profiles/{pid}/publish", {"confirm": True})
    return pid


# ---------------------------------------------------------------- 流程
def find_station(c: Client, site: dict) -> dict | None:
    for p in items(c, "/api/admin/projects"):
        if p["name"] == site["app"]["project_name"]:
            return p
    return None


def step_apply(site, st):
    ag = Client(*site["agent_login"])
    r = ag.post("/api/admin/applications", site["app"])
    st["app_id"] = r["id"]
    print("登记单", r["id"], r["status"], r.get("flags"))


def step_dup(site, st):
    d = site.get("dup")
    if not d:
        return
    ag = Client(*d["login"])
    r = ag.post("/api/admin/applications", d["app"])
    st["dup_id"] = r["id"]
    print("第二家登记", r["id"], "flags =", r.get("flags"))


def step_approve(site, st):
    c = admin()
    app_id = st.get("app_id") or next(a["id"] for a in items(c, "/api/admin/applications?status=pending")
                                      if a["project_name"] == site["app"]["project_name"])
    r = c.post(f"/api/admin/applications/{app_id}/approve", {"comment": "演示通过", "license_starts_on": D.LICENSE[0],
                                                             "license_ends_on": D.LICENSE[1], "confirm": site["app"]["project_name"]})
    print("审核通过 →", r.get("station_code"), r.get("tenant_id"))


def step_model(site, st):
    if site["dir"] != "live":
        return
    c = admin()
    brands = {b["code"]: b for b in c.get("/api/admin/models/brands")["items"]}
    lp = D.LIVE_PUMP
    m = next((x for x in items(c, "/api/admin/models?category=pump") if x["model_no"] == lp["model_no"]), None)
    if not m:
        m = c.post("/api/admin/models", {"category_code": lp["category_code"], "brand_id": brands[lp["brand"]]["id"],
                                         "model_no": lp["model_no"], "name": lp["name"], "rated": lp["rated"],
                                         "twin_template": lp["twin_template"]})
    ensure_profile(c, m["id"], publish=True)
    print("型号", lp["model_no"], "已发布")


def install_bundle(site: dict, data: bytes) -> str:
    """开通包 zip → 服务器 /opt/newco-demo/<dir>/etc（属主 10001，密码 0600），返回网关编号。明文密码不落本机磁盘、不打印。"""
    z = zipfile.ZipFile(io.BytesIO(data))
    names = set(z.namelist())
    need = {"config.yaml", "mqtt-password", "platform-pubkey"}
    if not need <= names:
        raise SystemExit(f"开通包缺文件：{sorted(need - names)}（平台管理 cloud 模式的包应含 config.yaml / mqtt-password / platform-pubkey）")
    gid = next(line.split(":", 1)[1].strip().strip('"') for line in z.read("config.yaml").decode().splitlines()
               if line.startswith("gateway_id:"))
    d = f"{DEMO_DIR}/{site['dir']}"
    sh(f"set -e; cd {DEMO_DIR}; docker compose stop {svc(site, 'gw')} >/dev/null 2>&1 || true; "
       f"rm -rf {d}/etc {d}/state; install -d -o 10001 -g 10001 {d}/etc {d}/state {d}/sim; "
       f"cd {d}/etc && python3 -c 'import io,sys,zipfile; zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())).extractall(\".\")' && "
       f"chown 10001:10001 * && chmod 600 mqtt-password && chmod 644 config.yaml platform-pubkey", input=data)
    return gid


def ensure_bus(c: Client, site: dict, gid: str) -> None:
    """虚拟网关的总线 com1（Modbus TCP → 模拟器，相当于现场的串口服务器）。界面没有「加总线」入口，这里用接口建；已有就跳过。"""
    try:
        c.post(f"/api/admin/gateways/{gid}/buses", {"code": D.BUS["code"], "driver": D.BUS["driver"],
                                                     "params": {"host": site["sim_host"], "port": D.BUS["port"], "timeout_s": D.BUS["timeout_s"]}})
        print("总线", D.BUS["code"], "已建（Modbus TCP →", site["sim_host"], "）")
    except ApiError as e:
        if e.status != 409:
            raise


def gw_up(site_key: str, zip_path: str | None = None, data: bytes | None = None) -> None:
    site = D.SITES[site_key]
    data = data if data is not None else Path(zip_path).expanduser().read_bytes()
    gid = install_bundle(site, data)
    gw, sim = svc(site, "gw"), svc(site, "sim")
    sh(f"cd {DEMO_DIR} && docker compose up -d {sim} {gw} 2>&1 | tail -2")
    print(f"虚拟网关 {gid} 已启动（{gw}），几秒内平台显示在线")
    ensure_bus(admin(), site, gid)


def step_gateway(site, st):
    c = admin()
    s = find_station(c, site)
    sn = site["asset_sn"]["gw"]
    a = next(x for x in items(c, f"/api/admin/assets?q={sn}") if x["sn"] == sn)
    g = c.post("/api/admin/gateways", {"station_id": s["id"], "asset_id": a["id"], "name": site["gateway_name"], "config_source": "db"})
    st["gid"] = g["id"]
    if LOCAL:   # 本地自测：没有虚拟网关容器，不出开通包，只建总线
        print("网关", g["id"], "（本地：不出开通包、不起虚拟网关）")
        ensure_bus(c, site, g["id"])
        return
    _, _, data = c.call("POST", f"/api/admin/gateways/{g['id']}/credentials", {"confirm_id": g["id"]}, raw=True)
    print("网关", g["id"], "开通包", len(data), "字节")
    gw_up(site["dir"], data=data)


def step_devices(site, st):
    c = admin()
    s = find_station(c, site)
    gid = st.get("gid") or next(g["id"] for g in items(c, f"/api/admin/gateways?station_id={s['id']}"))
    st["gid"] = gid
    ensure_bus(c, site, gid)
    assets = {}
    for k, sn in site["asset_sn"].items():
        assets[k] = next(x for x in items(c, f"/api/admin/assets?q={sn}") if x["sn"] == sn)
    pump = site["pump_model"] and next(x for x in items(c, "/api/admin/models?category=pump") if x["model_no"] == site["pump_model"])
    for d in D.DEVICES + site.get("extra_devices", []):
        body = {"code": d["code"], "name": d["name"]}
        if d.get("pump"):
            if not pump:   # 这个站不配水泵（C 站）
                continue
            body["customer"] = {"model_id": pump["id"], "sn": f"{site['pump_model']}-{site['dir'].upper()}-0001"}
        elif d.get("model"):
            body["model"] = extra_model(c, site, d)
        else:
            body["asset_id"] = assets[d["asset"]]["id"]
        if d.get("profile_id"):   # 型号有多种点表用法时不填会取最新发布的那版（可能是别的用法）
            body["profile_id"] = d["profile_id"]
        if d.get("unit_id"):
            body.update(gateway_id=gid, bus=D.BUS["code"], conn={"unit_id": d["unit_id"]})
        try:
            c.post(f"/api/admin/projects/{s['id']}/config-devices", body)
            print("设备", d["code"])
        except ApiError as e:
            if "already" in e.body or e.status == 409 and "位号" in e.body:
                print("设备", d["code"], "已有")
            else:
                raise


def extra_model(c: Client, site: dict, d: dict) -> dict:
    """extra_devices 的「按型号登记」：客户自有、不接网关、没有点表（冷干机 / 过滤器），SN = 型号-站-0001。"""
    _, cat, brand, no, *_ = next(m for m in D.PREP_MODELS if m[0] == d["model"])
    m = next(x for x in items(c, f"/api/admin/models?category={cat}") if x["model_no"] == no)
    return {"model_id": m["id"], "ownership": "customer", "sn": f"{no}-{site['dir'].upper()}-0001"}


def step_push(site, st, note="配入空压机、电表、压力模块等"):
    c = admin()
    gid = st.get("gid") or next(g["id"] for g in items(c, f"/api/admin/gateways?station_id={find_station(c, site)['id']}"))
    v = c.post(f"/api/admin/gateways/{gid}/configs", {"note": note})
    print("提交版本", v.get("seq"), v.get("cfg_version"), "新建" if v.get("created") else "无变化")
    r = c.post(f"/api/admin/gateways/{gid}/config-push", {"confirm": gid})
    print("下发", json.dumps(r, ensure_ascii=False)[:300])


def enable_ai_view(tenant: str, code: str) -> None:
    """看板「诊断报告」只对开了 AI 的站显示巡检 / 日报：在主机 config-local/ai-sites.yaml 里加一条（格式见 newco/cfglocal.py；
    api 按文件修改时间重读，不用重启；重新部署不丢）。patrol: false = 只开界面、不排定时巡检：平台只读账号 ai-agent
    只有 t-demo 的授权、不能跨租户授权，排了会每小时记一条「巡检失败」。日报 / 巡检用 demo.py daily / patrol 手动出。
    （以前是改 api 容器里的 agent.yaml 副本：部署后按 (租户, 站码) 判，那样加的站码算在 t-demo 名下，对演示站不再生效。）"""
    if LOCAL:
        print("本地自测：跳过 ai-sites.yaml（在服务器上）")
        return
    f = f"{CONFIG_LOCAL}/ai-sites.yaml"
    line = f"  - {{tenant: {tenant}, site: {code}, patrol: false}}"
    sh(f"set -e; mkdir -p {CONFIG_LOCAL}; [ -s {f} ] || echo 'sites:' > {f}; "
       f"grep -q 'site: {code}[,}}]' {f} || echo {shlex.quote(line)} >> {f}; chmod 644 {f}")
    print("AI 巡检 / 日报界面已对本站打开（config-local/ai-sites.yaml）：", line.strip())


def publish_twin(c: Client, sid: int, raw: dict) -> None:
    """孪生图走平台接口「导入 → 发布」进数据库（同管理平台「导入 JSON → 发布」，有版本、有审计，重新部署不丢）。
    当前发布的已经是这份内容就不再发新版本。"""
    try:
        if c.get(f"/api/admin/projects/{sid}/twin/export?source=published") == raw:
            print("孪生图：当前发布的就是这份，不变")
            return
    except ApiError as e:
        if e.status != 404:   # 404 = 还没发布过
            raise
    rev = c.get(f"/api/admin/projects/{sid}/twin")["draft_rev"]
    r = c.post(f"/api/admin/projects/{sid}/twin/import", {"draft_rev": rev, "content": raw})
    p = c.post(f"/api/admin/projects/{sid}/twin/publish", {"draft_rev": r["draft_rev"], "note": "演示站手写布局（demo.py finish）"})
    print(f"孪生图已发布：第 {p.get('seq')} 版（提醒 {r['counts']['warn']} 条）")


def finish(site_key: str) -> None:
    """后台补齐界面填不了的：电表 → 空压机计量关系、空压机额定参数、device_type；再发布孪生图（C 站不发）、开 AI 界面。只动本站的行。"""
    site = D.SITES[site_key]
    c = admin()
    s = find_station(c, site)
    if not s:
        raise SystemExit("站还没建")
    sid = int(s["id"])
    # 界面「添加设备」不能选点表用法，取的是型号最新发布的版本（8CH 会取到实验台的双通道 v2，只有出口压力且通道不同）：
    # 钉到演示用的版本；有改动就提交新版本并下发
    # 不接网关的设备（空压机本体、两个 4–20 mA 压变）界面配不进（添加设备必须选总线和从站地址），在这里用接口配入
    # C 站的冷干机 / 过滤器（extra_devices）同理，按型号登记成客户自有设备
    have = set(sql(f"SELECT code FROM device WHERE station_id = {sid};").split())
    for d in D.DEVICES + site.get("extra_devices", []):
        if d["code"] in have or d.get("unit_id") or d.get("pump"):
            continue
        body = {"code": d["code"], "name": d["name"]}
        if d.get("model"):
            body["model"] = extra_model(c, site, d)
        else:
            sn = site["asset_sn"][d["asset"]]
            body["asset_id"] = next(x for x in items(c, f"/api/admin/assets?q={sn}") if x["sn"] == sn)["id"]
        c.post(f"/api/admin/projects/{sid}/config-devices", body)
        print("配入（不接网关）", d["code"], d["name"])
    want = {d["code"]: d["profile_id"] for d in D.DEVICES if d.get("profile_id")}
    rows = [ln.split("|") for ln in sql(f"SELECT id, code, coalesce(profile_id, 0), coalesce(gateway_id, '') FROM device "
                                         f"WHERE station_id = {sid} AND status <> 'removed';").split()]
    changed, gid = [], None
    for did, code, pid, g in rows:
        gid = gid or g or None
        if code in want and int(pid) != want[code]:
            c.call("PATCH", f"/api/admin/config-devices/{did}", {"profile_id": want[code]})
            changed.append(code)
    if changed:
        print("点表用法已钉住：", "、".join(changed))
        if gid and sql(f"SELECT count(*) FROM gateway_config WHERE gateway_id = '{gid}';").strip() != "0":
            step_push(site, {"gid": gid}, note="收尾：钉住演示用点表版本")   # 已经下发过：补一版
        else:
            print("还没提交过版本：回界面点「提交版本」→「下发最新版本」即可")
    stmts = [f"BEGIN;"]
    for m, comp in D.MEASURES.items():
        stmts.append(f"UPDATE device m SET measures_device_id = cp.id FROM device cp WHERE m.station_id = {sid} AND cp.station_id = {sid} "
                     f"AND m.code = '{m}' AND cp.code = '{comp}';")
        stmts.append(f"UPDATE point p SET measures_device_id = cp.id FROM device m, device cp WHERE p.device_id = m.id AND m.station_id = {sid} "
                     f"AND cp.station_id = {sid} AND m.code = '{m}' AND cp.code = '{comp}';")
    for comp, rated in D.COMP_RATED.items():
        stmts.append(f"UPDATE device SET rated = '{json.dumps(rated)}'::jsonb WHERE station_id = {sid} AND code = '{comp}';")
    stmts.append(f"UPDATE device d SET device_type = c.code FROM device_model m JOIN device_category c ON c.code = m.category_code "
                 f"WHERE d.station_id = {sid} AND d.model_id = m.id AND d.device_type IS NULL;")
    stmts.append("COMMIT;")
    sql("\n".join(stmts))
    print("已补：电表计量关系、空压机额定参数、设备类型")
    tenant = sql(f"SELECT tenant_id FROM station WHERE id = {sid};").strip()
    twin = Path(__file__).resolve().parent / "twin" / "demo-site.json"
    # C 站不发孪生图（twin_file: False）：保持自动底图，组态编辑器从自动底图开始编
    if site.get("twin_file", True) and twin.exists():
        raw = json.loads(twin.read_text(encoding="utf-8"))
        raw["station"], raw["tenant"] = s["code"], tenant
        raw["title"] = f"{site['app']['project_name']} · 工艺流程"
        publish_twin(c, sid, raw)
    enable_ai_view(tenant, s["code"])


STEPS = {"apply": step_apply, "dup": step_dup, "approve": step_approve, "model": step_model, "gateway": step_gateway,
         "devices": step_devices, "push": step_push}


def run(site_key: str, steps: list[str]) -> None:
    site = D.SITES[site_key]
    st: dict = {}
    for name in steps or list(STEPS) + ["finish"]:
        print(f"== {name}")
        if name == "finish":
            finish(site_key)
        else:
            STEPS[name](site, st)


# ---------------------------------------------------------------- 场景
def scene(which: str, site_key: str = "live") -> None:
    sim, gw = svc(D.SITES[site_key], "sim"), svc(D.SITES[site_key], "gw")
    ex = f"cd {DEMO_DIR} && docker compose exec -T {sim} python -m newco.sim_demo fault"
    if which == "1":
        print(sh(f"{ex} pressure_low"), "→ 出口压力约 0.42 MPa，约 20–30 秒后出「出口压力低」（严重）")
    elif which == "2":
        print(sh(f"{ex} idle"), "→ 车间停用气、空压机一直卸载空转（约 12.7 kW），诊断卡空载电耗上升；AI 巡检 / 日报能看到")
    elif which == "3":
        sh(f"cd {DEMO_DIR} && docker compose stop {gw} 2>&1 | tail -1")
        print("虚拟网关已停 → 约 30–40 秒后「网关离线」（严重），网关显示离线")
    elif which == "recover":
        print(sh(f"{ex} clear"))
        sh(f"cd {DEMO_DIR} && docker compose start {gw} 2>&1 | tail -1")
        print("已恢复：故障清除、网关重新上线；告警在条件消失约 30 秒后写恢复")
    else:
        raise SystemExit("scene 1|2|3|recover")


def agent_run(kind: str, site_key: str = "live") -> None:
    """AI 巡检（patrol，立即一次）/ 日报（daily，今天到现在）。结果写库，看板「诊断报告」/ 管理平台里能看到。"""
    c = admin()
    s = find_station(c, D.SITES[site_key])
    if not s:
        raise SystemExit("站还没建")
    from datetime import datetime
    from zoneinfo import ZoneInfo
    extra = "--now" if kind == "patrol" else "--date " + datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    # agent 的 insight.tenant 写死 t-demo（结果按 租户 + 站码 定位）：临时配置文件换成本站租户，不改代码。
    # agent 的平台只读账号 ai-agent 只有 t-demo 租户的授权（跨租户授权平台不允许）：这次运行改用 admin 账号读数据。
    # 密码经 ssh 标准输入传进容器里的这一个进程（不进命令行 / 日志 / 镜像），进程结束即失效。
    tenant = sql(f"SELECT tenant_id FROM station WHERE id = {int(s['id'])};").strip()
    cfg = f"/tmp/agent-{tenant}.yaml"
    pw = subprocess.run(["security", "find-generic-password", "-s", ADMIN[1], "-w"], capture_output=True, text=True,
                        check=True).stdout.strip()
    script = (f"IFS= read -r NEWCO_API_PASSWORD; export NEWCO_API_PASSWORD NEWCO_API_USER={ADMIN[0]}; "
              f"sed 's/^  tenant: t-demo /  tenant: {tenant} /' config/agent.yaml > {cfg} && "
              f"python -m newco.agent --config {cfg} {kind} --site {s['code']} {extra}")
    out = sh(f"cd /opt/newco && docker compose exec -T agent sh -c {shlex.quote(script)} 2>&1 | tail -60",
             input=(pw + "\n").encode(), check=False)
    print(out)


def status(site_key: str = "live") -> None:
    site = D.SITES[site_key]
    c = admin()
    s = find_station(c, site)
    if not s:
        print("还没有这个站（初始状态）")
        return
    print("站", s["code"], s["name"], "在线" if s.get("online") else "离线")
    print(sh(f"cd {DEMO_DIR} && docker compose ps --format '{{{{.Service}}}} {{{{.Status}}}}'"))
    print(sql(f"SELECT a.rule, a.severity, a.started_at, a.ended_at FROM alarm a WHERE a.station_id = {int(s['id'])} ORDER BY a.id DESC LIMIT 5;"))


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if not a:
            print(__doc__)
        elif a[0] == "prep":
            prep()
        elif a[0] == "run":
            run(a[1], a[2:])
        elif a[0] == "gw-up":
            gw_up(a[1], a[2])
        elif a[0] == "scene":
            scene(a[1], a[2] if len(a) > 2 else "live")
        elif a[0] == "finish":
            finish(a[1] if len(a) > 1 else "live")
        elif a[0] in ("daily", "patrol"):
            agent_run(a[0], a[1] if len(a) > 1 else "live")
        elif a[0] == "status":
            status(a[1] if len(a) > 1 else "live")
        else:
            print(__doc__)
    except ApiError as e:
        raise SystemExit(f"接口出错：{e}")
    _ = shlex, time
