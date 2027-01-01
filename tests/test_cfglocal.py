"""主机本地配置叠加（newco/cfglocal.py）：孪生图只补不盖、AI 巡检额外开启的站在 api 界面开关和 agent 选站里同时生效、
路径穿越被拒、坏文件忽略并记日志；没有叠加目录 / 文件时与上线前相同；compose / deploy.sh 挂载与排除。租户 / 站码都是假的。"""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import yaml

from newco import cfglocal, twin
from newco.agent import config as agent_config
from newco.agent.config import AgentCfg, InsightCfg, LoopCfg, ModelCfg, PlatformCfg
from newco.agent.service import Service

ROOT = Path(__file__).resolve().parent.parent
LAYOUT = {"version": 1, "station": "st-zz-01", "tenant": "t-zz",
          "devices": [{"id": "c1", "type": "compressor"}, {"id": "v1", "type": "tank"}], "links": [["c1", "v1"]]}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        cfglocal._cache.clear()
        cfglocal._warned.clear()
        p = mock.patch.dict(os.environ, {cfglocal.ENV: str(self.d)})
        p.start()
        self.addCleanup(p.stop)

    def put(self, rel, text):
        f = self.d / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f


class TwinOverlayTest(Base):
    def test_off_or_missing_same_as_before(self):
        with mock.patch.dict(os.environ, {cfglocal.ENV: ""}):
            self.assertIsNone(cfglocal.twin_file("t-zz", "st-zz-01"))
            self.assertIsNone(twin.load_layout("st-zz-01", "t-zz"))
        self.assertIsNone(twin.load_layout("st-zz-01", "t-zz"))              # 开了但没文件
        self.assertIsNotNone(twin.load_layout("st-demo-01", "t-demo"))       # 仓库布局照旧

    def test_overlay_fills_and_does_not_override_repo(self):
        self.put("twin/t-zz/st-zz-01.json", json.dumps(LAYOUT))
        self.assertEqual(twin.load_layout("st-zz-01", "t-zz")["devices"][0]["id"], "c1")
        self.assertIsNone(twin.load_layout("st-zz-01", "t-other"))           # 别的租户不套用
        repo = twin.load_layout("st-demo-01", "t-demo")
        self.put("twin/t-demo/st-demo-01.json", json.dumps({**LAYOUT, "station": "st-demo-01"}))
        self.assertEqual(twin.load_layout("st-demo-01", "t-demo"), repo)    # 仓库有的以仓库为准

    def test_traversal_rejected(self):
        self.put("evil.json", json.dumps(LAYOUT))
        for t, c in (("..", "evil"), ("t-zz/..", "st-zz-01"), ("t-zz", "../evil"), ("", "st-zz-01"), (None, "st-zz-01")):
            self.assertIsNone(cfglocal.twin_file(t, c), (t, c))
        out = Path(tempfile.mkdtemp())
        (out / "st-zz-02.json").write_text(json.dumps({**LAYOUT, "station": "st-zz-02"}))
        (self.d / "twin").mkdir()
        (self.d / "twin" / "t-zz").symlink_to(out)                          # 符号链接指到目录外
        with self.assertLogs("cfglocal", "WARNING"):
            self.assertIsNone(twin.load_layout("st-zz-02", "t-zz"))
        (self.d / "twin" / "t-ok").mkdir()
        self.put("twin/evil.json", json.dumps(LAYOUT))
        for t in ("..", ".", "t-ok/.."):                                   # twin/ 已存在时，租户段的白名单仍要挡住
            self.assertIsNone(cfglocal.twin_file(t, "evil"), t)

    def test_symlink_loop_ignored(self):
        """循环符号链接（resolve 抛 RuntimeError）：当没有，记日志，api / agent 照常起来。"""
        (self.d / "twin" / "t-zz").mkdir(parents=True)
        (self.d / "twin" / "t-zz" / "st-zz-01.json").symlink_to(self.d / "twin" / "t-zz" / "st-zz-01.json")
        (self.d / "ai-sites.yaml").symlink_to(self.d / "ai-sites.yaml")
        with self.assertLogs("cfglocal", "WARNING"):
            self.assertIsNone(twin.load_layout("st-zz-01", "t-zz"))
            self.assertEqual(cfglocal.ai_sites(), [])
        ic = agent_config.load(ROOT / "config" / "agent.yaml").insight
        self.assertEqual(ic.site_tenants, {})

    def test_repo_tenant_dir_then_flat_then_overlay(self):
        """查找顺序：仓库 config/twin/<租户>/<站码>.json → 仓库 config/twin/<站码>.json → 主机叠加。"""
        repo = Path(tempfile.mkdtemp())
        one = lambda dev: json.dumps({**LAYOUT, "station": "st-zz-05", "devices": [{"id": dev, "type": "compressor"}],  # noqa: E731
                                      "links": []})
        (repo / "t-zz").mkdir()
        (repo / "t-zz" / "st-zz-05.json").write_text(one("a1"))
        (repo / "st-zz-05.json").write_text(one("b1"))
        self.put("twin/t-zz/st-zz-05.json", one("c1"))
        first = lambda: twin.load_layout("st-zz-05", "t-zz", config_dir=repo)["devices"][0]["id"]  # noqa: E731
        self.assertEqual(first(), "a1")
        (repo / "t-zz" / "st-zz-05.json").unlink()
        self.assertEqual(first(), "b1")
        (repo / "st-zz-05.json").unlink()
        self.assertEqual(first(), "c1")

    def test_bad_file_ignored_and_logged(self):
        for body in ("{not json", "[1, 2]", json.dumps({**LAYOUT, "devices": [{"id": "x", "type": "spaceship"}]})):
            self.put("twin/t-zz/st-zz-01.json", body)
            cfglocal._warned.clear()
            with self.assertLogs("cfglocal", "WARNING"):
                self.assertIsNone(twin.load_layout("st-zz-01", "t-zz"), body)

    def test_station_mismatch_logged_once(self):
        """叠加孪生文件里 station 和站码对不上（拷错文件）：不用，记一条日志，同一小时内不再记。"""
        self.put("twin/t-zz/st-zz-01.json", json.dumps({**LAYOUT, "station": "st-zz-99"}))
        with self.assertLogs("cfglocal", "WARNING") as cm:
            self.assertIsNone(twin.load_layout("st-zz-01", "t-zz"))
        self.assertIn("st-zz-99", cm.output[0])
        with self.assertNoLogs("cfglocal", "WARNING"):
            self.assertIsNone(twin.load_layout("st-zz-01", "t-zz"))

    def test_symlink_outside_warning_limited(self):
        out = Path(tempfile.mkdtemp()) / "x.yaml"
        out.write_text("sites:\n  - {tenant: t-zz, site: st-zz-01}\n")
        (self.d / "ai-sites.yaml").symlink_to(out)
        with self.assertLogs("cfglocal", "WARNING"):
            self.assertEqual(cfglocal.ai_sites(), [])
        with self.assertNoLogs("cfglocal", "WARNING"):
            self.assertEqual(cfglocal.ai_sites(), [])


class AiSitesTest(Base):
    AGENT_YAML = ROOT / "config" / "agent.yaml"

    def both(self, tenant, code):
        """api 界面开关 + agent 选站（读仓库 config/agent.yaml 再叠加）。"""
        import newco.api  # noqa: F401  先导入 api（api_ai 挂在它上面）
        from newco.api_ai import ai_enabled
        base = yaml.safe_load(self.AGENT_YAML.read_text(encoding="utf-8"))["insight"]
        ic = agent_config.load(self.AGENT_YAML).insight
        ui, scheduled = ai_enabled(base, tenant, code)
        picked = code in ic.sites and ic.site_tenants.get(code, ic.tenant) == tenant   # agent 选了这个租户的这个站
        self.assertEqual(scheduled, ui and picked, (tenant, code))           # api 的「下次巡检」与 agent 选站一致
        return ui, code in ic.sites, ic

    def test_no_file_same_as_before(self):
        base = yaml.safe_load(self.AGENT_YAML.read_text(encoding="utf-8"))["insight"]
        ui, agent, ic = self.both("t-zz", "st-zz-01")
        self.assertEqual((ui, agent), (False, False))
        self.assertEqual((ic.sites, ic.site_tenants), (base["sites"], {}))
        self.assertTrue(self.both(base["tenant"], base["sites"][0])[0])

    def test_extra_site_enabled_in_ui_and_agent(self):
        self.put("ai-sites.yaml", "sites:\n  - {tenant: t-zz, site: st-zz-01}\n  - {tenant: t-zz, site: st-zz-01}\n")
        ui, agent, ic = self.both("t-zz", "st-zz-01")
        self.assertEqual((ui, agent), (True, True))
        self.assertEqual(ic.sites.count("st-zz-01"), 1)
        self.assertEqual(ic.site_tenants, {"st-zz-01": "t-zz"})              # agent 按登记的租户找站
        self.assertFalse(self.both("t-other", "st-zz-01")[0])               # 界面开关按租户 + 站码
        base = yaml.safe_load(self.AGENT_YAML.read_text(encoding="utf-8"))["insight"]
        self.assertEqual(ic.sites, [*base["sites"], "st-zz-01"])             # 只加不减
        self.assertTrue(self.both(base["tenant"], base["sites"][0])[0])

    def test_overlay_cannot_change_base_site(self):
        """ai-sites.yaml 写到 agent.yaml 已有的站（别的租户 / patrol: false）：api 和 agent 都以仓库为准。"""
        base = yaml.safe_load(self.AGENT_YAML.read_text(encoding="utf-8"))["insight"]
        lab, t0 = base["sites"][0], base["tenant"]
        self.put("ai-sites.yaml", f"sites:\n  - {{tenant: t-zz, site: {lab}}}\n  - {{tenant: {t0}, site: {lab}, patrol: false}}\n")
        with self.assertLogs("cfglocal", "WARNING"):
            ui, agent, ic = self.both(t0, lab)
        self.assertEqual((ui, agent), (True, True))
        self.assertEqual(ic.sites, base["sites"])
        self.assertEqual(ic.site_tenants, {})
        self.assertEqual(self.both("t-zz", lab)[0], False)                  # 别的租户的同码站：界面也不开

    def test_same_code_two_tenants(self):
        """agent 按站码区分站：同一站码只能有一个租户排定时巡检，后来的排巡检条目整条忽略（api 也不开它的界面），
        只开页面的条目不受限。"""
        self.put("ai-sites.yaml", "sites:\n  - {tenant: t-a, site: st-zz-07}\n  - {tenant: t-b, site: st-zz-07}\n"
                                  "  - {tenant: t-c, site: st-zz-07, patrol: false}\n")
        with self.assertLogs("cfglocal", "WARNING") as cm:
            self.assertEqual(self.both("t-a", "st-zz-07")[:2], (True, True))
        self.assertTrue(any("t-b/st-zz-07" in x for x in cm.output), cm.output)
        self.assertEqual(self.both("t-b", "st-zz-07")[:2], (False, True))   # 站码被 t-a 选了；t-b 界面不开、不显示下次巡检
        ui, _, ic = self.both("t-c", "st-zz-07")
        self.assertTrue(ui)
        self.assertEqual(ic.site_tenants, {"st-zz-07": "t-a"})

    def test_no_overlay_other_tenant_same_code_as_base(self):
        """没有叠加文件时，别的租户里和 agent.yaml 站同码的站不开界面（以前只看站码，会显示入口和下次巡检时间）。"""
        base = yaml.safe_load(self.AGENT_YAML.read_text(encoding="utf-8"))["insight"]
        self.assertEqual(self.both("t-zz", base["sites"][0])[0], False)

    def test_defaults_same_as_agent(self):
        """agent.yaml 的 insight 没写 sites / tenant 时，api 用和 agent 一样的缺省（InsightCfg），同码叠加两边判断一致。"""
        from newco.agent.config import overlay_sites
        import newco.api  # noqa: F401
        from newco.api_ai import ai_enabled
        d = InsightCfg()
        self.put("ai-sites.yaml", f"sites:\n  - {{tenant: t-other, site: {d.sites[0]}}}\n")
        with self.assertLogs("cfglocal", "WARNING"):
            ic = overlay_sites(InsightCfg())
        self.assertEqual((ic.sites, ic.site_tenants), (d.sites, {}))
        self.assertEqual(ai_enabled({}, "t-other", d.sites[0]), (False, False))
        self.assertEqual(ai_enabled({}, d.tenant, d.sites[0]), (True, True))
        self.assertEqual(ai_enabled({"sites": []}, d.tenant, d.sites[0]), (False, False))   # 显式写空列表 = 不开

    def test_page_only_entry(self):
        """patrol: false = 只开页面、不排定时巡检：api 界面开，agent 不选它、也不把它的租户算进清理中断记录。"""
        self.put("ai-sites.yaml", "sites:\n  - {tenant: t-zz, site: st-zz-01, patrol: false}\n"
                                  "  - {tenant: t-yy, site: st-yy-01, patrol: true}\n")
        ui, agent, ic = self.both("t-zz", "st-zz-01")
        self.assertEqual((ui, agent), (True, False))
        self.assertNotIn("t-zz", ic.site_tenants.values())
        self.assertEqual(self.both("t-yy", "st-yy-01")[:2], (True, True))
        self.assertEqual(ic.site_tenants, {"st-yy-01": "t-yy"})

    def test_patrol_wrong_type_entry_ignored(self):
        """patrol 写成非布尔（"no"、0、null）：整条忽略并记日志，页面和巡检都不开（不猜意图）。"""
        for v in ('"no"', "0", "null", "[]"):
            f = self.put("ai-sites.yaml", f"sites:\n  - {{tenant: t-zz, site: st-zz-01, patrol: {v}}}\n")
            os.utime(f, ns=(1, hash(v) & 0xFFFFFFFF))
            with self.assertLogs("cfglocal", "WARNING"):
                self.assertEqual(cfglocal.ai_sites(), [], v)
            self.assertEqual(self.both("t-zz", "st-zz-01")[:2], (False, False), v)

    def test_bad_entries_and_files_ignored(self):
        self.put("ai-sites.yaml", "sites:\n  - {tenant: ../x, site: st-zz-01}\n  - st-zz-02\n  - {tenant: t-zz, site: st-zz-03}\n")
        with self.assertLogs("cfglocal", "WARNING"):
            self.assertEqual(cfglocal.ai_sites(), [("t-zz", "st-zz-03", True)])   # 缺省 patrol = true
        for body in ("sites: [", "sites: 3", "- a\n"):
            f = self.put("ai-sites.yaml", body)
            os.utime(f, ns=(1, hash(body) & 0xFFFFFFFF))                  # 换修改时间，绕过缓存
            with self.assertLogs("cfglocal", "WARNING"):
                self.assertEqual(cfglocal.ai_sites(), [], body)
            self.assertEqual(self.both("t-zz", "st-zz-01")[:2], (False, False))

    def test_unknown_site_does_not_stop_other_patrols(self):
        """叠加了库里没有的站：只跳过它，其他站照常出巡检 / 日报（以前一站查不到，整轮调度都失败）。"""
        class Store:
            def station(self, site):
                if site == "st-zz-404":
                    raise LookupError("站点 t-zz/st-zz-404 不存在")
                return 1, "t-zz", "Asia/Shanghai"

            def exists(self, site, kind, ps):
                self.station(site)
                return False
        c = AgentCfg(model=ModelCfg(), platform=PlatformCfg(), loop=LoopCfg(), sites={},
                     insight=InsightCfg(sites=["st-zz-404", "st-zz-01"]))
        now = datetime(2026, 1, 2, 10, 5, 3, tzinfo=ZoneInfo("Asia/Shanghai"))
        s = Service(c, lambda site: None, Store(), now=lambda: now, sleep=lambda x: None)
        with self.assertLogs("agent.service", "WARNING"):
            jobs = s.due_jobs(now)
        self.assertEqual(sorted(j[:2] for j in jobs), [("daily", "st-zz-01"), ("patrol", "st-zz-01")])


class FakeConn:
    def __init__(self, log):
        self.log, self.rowcount = log, 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params):
        self.log.append((sql, params))
        return self

    def fetchone(self):
        return (7, "t-zz", "Asia/Shanghai")


class StoreTenantTest(unittest.TestCase):
    """agent 的库访问：叠加站按登记的租户找站；清理中断记录覆盖叠加租户，无叠加时同上线前（只 t-demo）。"""
    def setUp(self):
        self.log = []

    def mk(self, **kw):
        from newco.agent.store import Store
        s = Store(InsightCfg(tenant="t-demo", **kw), conninfo="dbname=x")
        s._conn = lambda: FakeConn(self.log)
        return s

    def test_station_uses_registered_tenant(self):
        s = self.mk(site_tenants={"st-zz-01": "t-zz"})
        s.station("st-zz-01")
        s.station("st-lab-01")
        self.assertEqual([p for _, p in self.log], [("t-zz", "st-zz-01"), ("t-demo", "st-lab-01")])

    def test_reap_stale_tenants(self):
        """按租户清：有排巡检的站的租户（同租户里只开页面的站的遗留 running 也一起清，和上线前对默认租户的做法一样）；
        只有只开页面的站的租户不在里面。"""
        self.mk(site_tenants={"st-zz-01": "t-zz"}).reap_stale()
        self.mk().reap_stale()
        self.assertEqual([p[2] for _, p in self.log], [["t-demo", "t-zz"], ["t-demo"]])
        self.assertNotIn("station", self.log[0][0])                       # 不按站过滤


class AiSwitchTest(Base):
    """/ai/latest 的 enabled / next_patrol_at（api_ai.ai_switch）：只开页面的站不给下次巡检时间。"""
    NOW = datetime(2026, 1, 2, 10, 20, tzinfo=ZoneInfo("Asia/Shanghai"))
    CFG = {"sites": ["st-base-01"], "patrol_every_hours": 1, "patrol_minute": 5}

    def sw(self, tenant, code):
        import newco.api  # noqa: F401  先导入 api（api_ai 挂在它上面）
        from newco.api_ai import ai_switch
        return ai_switch(self.CFG, tenant, code, self.NOW)

    def test_next_patrol_only_when_scheduled(self):
        self.put("ai-sites.yaml", "sites:\n  - {tenant: t-zz, site: st-zz-01, patrol: false}\n  - {tenant: t-zz, site: st-zz-02}\n")
        nxt = "2026-01-02T11:05:00+08:00"
        self.assertEqual(self.sw("t-demo", "st-base-01"), (True, nxt))   # agent.yaml 里的站：同上线前
        self.assertEqual(self.sw("t-zz", "st-zz-01"), (True, None))      # patrol: false：页面开、无下次时间
        self.assertEqual(self.sw("t-zz", "st-zz-02"), (True, nxt))
        self.assertEqual(self.sw("t-zz", "st-zz-03"), (False, None))


class SchedulerLogTest(unittest.TestCase):
    """叠加了库里没有的站：日志按站每小时一条，_site_ok 那条带堆栈；LICENSE_ENFORCE=1 时读许可失败也按小时限流。"""
    def test_logs_limited_per_hour(self):
        class Store:
            def station(self, site):
                raise LookupError(f"站点 t-zz/{site} 不存在")
            exists = license_state = lambda self, site, *a: self.station(site)
        c = AgentCfg(model=ModelCfg(), platform=PlatformCfg(), loop=LoopCfg(), sites={},
                     insight=InsightCfg(sites=["st-zz-404"]))
        now = datetime(2026, 1, 2, 10, 5, 3, tzinfo=ZoneInfo("Asia/Shanghai"))
        s = Service(c, lambda site: None, Store(), now=lambda: now, sleep=lambda x: None)
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}), self.assertLogs("agent.service", "WARNING") as cm:
            for i in range(10):
                self.assertEqual(s.due_jobs(now.replace(minute=5 + i)), [])
        lic = [r for r in cm.records if "年费许可" in r.getMessage()]
        skip = [r for r in cm.records if "本轮跳过" in r.getMessage()]
        self.assertEqual((len(lic), len(skip)), (1, 1), [r.getMessage() for r in cm.records])
        self.assertIsNotNone(skip[0].exc_info)


class DeployFilesTest(unittest.TestCase):
    def test_compose_mount_readonly_same_dir(self):
        svc = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]
        for name in ("api", "agent"):
            self.assertIn("./config-local:/app/config-local:ro", svc[name]["volumes"], name)
            self.assertEqual(svc[name]["environment"][cfglocal.ENV], "/app/config-local", name)

    def test_not_in_git_and_not_deleted_by_deploy(self):
        self.assertIn("/config-local/", (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())
        self.assertIn("config-local", (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines())   # 不打进镜像
        dep = (ROOT / "scripts" / "deploy.sh").read_text(encoding="utf-8")
        self.assertIn("--exclude /config-local", dep)
        self.assertLess(dep.index("install -d -m 755 config-local"), dep.index("docker compose up"))   # 部署账号先建，不让 docker 建成 root


if __name__ == "__main__":
    unittest.main()
