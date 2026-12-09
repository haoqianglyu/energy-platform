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

    def test_bad_file_ignored_and_logged(self):
        for body in ("{not json", "[1, 2]", json.dumps({**LAYOUT, "devices": [{"id": "x", "type": "spaceship"}]})):
            self.put("twin/t-zz/st-zz-01.json", body)
            with self.assertLogs("twin", "WARNING"):
                self.assertIsNone(twin.load_layout("st-zz-01", "t-zz"), body)


class AiSitesTest(Base):
    AGENT_YAML = ROOT / "config" / "agent.yaml"

    def both(self, tenant, code):
        """api 界面开关 + agent 选站（读仓库 config/agent.yaml 再叠加）。"""
        import newco.api  # noqa: F401  先导入 api（api_ai 挂在它上面）
        from newco.api_ai import ai_enabled
        base = yaml.safe_load(self.AGENT_YAML.read_text(encoding="utf-8"))["insight"]
        ic = agent_config.load(self.AGENT_YAML).insight
        ui, scheduled = ai_enabled(base, tenant, code)
        self.assertEqual(scheduled, ui and code in ic.sites, (tenant, code))   # api 的「下次巡检」与 agent 选站一致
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
        s = Service(c, lambda: None, Store(), now=lambda: now, sleep=lambda x: None)
        with self.assertLogs("agent.service", "WARNING"):
            jobs = s.due_jobs(now)
        self.assertEqual(sorted(j[:2] for j in jobs), [("daily", "st-zz-01"), ("patrol", "st-zz-01")])


class DeployFilesTest(unittest.TestCase):
    def test_compose_mount_readonly_same_dir(self):
        svc = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]
        for name in ("api", "agent"):
            self.assertIn("./config-local:/app/config-local:ro", svc[name]["volumes"], name)
            self.assertEqual(svc[name]["environment"][cfglocal.ENV], "/app/config-local", name)

    def test_not_in_git_and_not_deleted_by_deploy(self):
        self.assertIn("/config-local/", (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())
        self.assertIn("--exclude /config-local", (ROOT / "scripts" / "deploy.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
