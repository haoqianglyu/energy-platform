"""Caddyfile：两套域名并行（老 iot / controliot.cosyhome.com.cn，新 data / control.keduyun.cn）。

- 四个站点都引用同一份看板 / 管理平台 snippet（同一套后端、同样的缓存和安全头）；
- 互跳只在同一套域名之间：看板 snippet 的 /admin.html、/go/admin/* 跳到参数给的管理域名，管理 snippet 的 /go/dashboard 跳回参数给的看板域名；
- snippet 里不再直接写 {$SITE_DOMAIN} / {$ADMIN_DOMAIN}（否则新域名会跳回老域名）。
装了 caddy 时再用 caddy adapt 核对展开后每个 host 的跳转目标。
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

CADDYFILE = Path(__file__).resolve().parent.parent / "deploy" / "caddy" / "Caddyfile"


def blocks(text):
    """顶层块：{头: 正文}（按行首 '}' 结束；注释行跳过）"""
    out, head, body = {}, None, []
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        if head is None:
            if line.endswith("{") and not line.startswith(("\t", " ")):
                head, body = line[:-1].strip(), []
        elif line == "}":
            out[head] = "\n".join(body)
            head = None
        else:
            body.append(line)
    return out


class CaddyfileTest(unittest.TestCase):
    def setUp(self):
        self.b = blocks(CADDYFILE.read_text())

    def test_four_sites_share_snippets(self):
        self.assertEqual(self.b["{$SITE_DOMAIN}"].strip(), "import dashboard {$ADMIN_DOMAIN:admin.localhost}")
        self.assertEqual(self.b["{$ADMIN_DOMAIN:admin.localhost}"].strip(), "import admin {$SITE_DOMAIN}")
        self.assertEqual(self.b["{$SITE_DOMAIN_ALT:data.localhost}"].strip(), "import dashboard {$ADMIN_DOMAIN_ALT:control.localhost}")
        self.assertEqual(self.b["{$ADMIN_DOMAIN_ALT:control.localhost}"].strip(), "import admin {$SITE_DOMAIN_ALT:data.localhost}")
        # 第三套（keducloud.com.cn）
        self.assertEqual(self.b["{$SITE_DOMAIN_ALT2:data2.localhost}"].strip(), "import dashboard {$ADMIN_DOMAIN_ALT2:control2.localhost}")
        self.assertEqual(self.b["{$ADMIN_DOMAIN_ALT2:control2.localhost}"].strip(), "import admin {$SITE_DOMAIN_ALT2:data2.localhost}")

    def test_snippets_redirect_to_arg_only(self):
        for name in ("(dashboard)", "(admin)"):
            body = self.b[name]
            self.assertNotRegex(body, r"\{\$(SITE|ADMIN)_DOMAIN", name)
            self.assertIn("https://{args[0]}", body, name)
            self.assertIn("reverse_proxy api:8000", body, name)

    def test_ip_redirects_to_primary(self):
        self.assertIn("redir https://{$SITE_DOMAIN}{uri} 302", self.b["http://{$SERVER_IP}"])

    @unittest.skipUnless(shutil.which("caddy"), "本机没装 caddy：只做上面的文本检查")
    def test_adapt_redirect_targets(self):
        env = {**os.environ, "SITE_DOMAIN": "iot.cosyhome.com.cn", "ADMIN_DOMAIN": "controliot.cosyhome.com.cn",
               "SITE_DOMAIN_ALT": "data.keduyun.cn", "ADMIN_DOMAIN_ALT": "control.keduyun.cn",
               "SITE_DOMAIN_ALT2": "data.keducloud.com.cn", "ADMIN_DOMAIN_ALT2": "control.keducloud.com.cn", "SERVER_IP": "1.2.3.4"}
        r = subprocess.run(["caddy", "adapt", "--config", str(CADDYFILE), "--adapter", "caddyfile"],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        routes = json.loads(r.stdout)["apps"]["http"]["servers"]["srv0"]["routes"]
        got = {rt["match"][0]["host"][0]: sorted(set(re.findall(r"https://([a-z.]+)", json.dumps(rt)))) for rt in routes}
        self.assertEqual(got, {
            "iot.cosyhome.com.cn": ["controliot.cosyhome.com.cn"],
            "controliot.cosyhome.com.cn": ["iot.cosyhome.com.cn"],
            "data.keduyun.cn": ["control.keduyun.cn"],
            "control.keduyun.cn": ["data.keduyun.cn"],
            "data.keducloud.com.cn": ["control.keducloud.com.cn"],
            "control.keducloud.com.cn": ["data.keducloud.com.cn"],
        })

    def test_local_sites_imported_from_outside_repo(self):
        """服务器本地的独立站点：Caddyfile 引入、compose 只读挂载，目录在 /opt/newco 外面（deploy.sh 的 rsync --delete 碰不到）"""
        self.assertIn("\nimport /etc/caddy/sites/*.caddy\n", CADDYFILE.read_text())
        compose = (CADDYFILE.parents[2] / "compose.yaml").read_text()
        caddy = re.search(r"^  caddy:\n(.*?)^    mem_limit", compose, re.S | re.M).group(1)
        self.assertRegex(caddy, r"(?m)^      - /opt/caddy-sites:/etc/caddy/sites:ro\b")

    @unittest.skipUnless(shutil.which("caddy"), "本机没装 caddy：只做上面的文本检查")
    def test_local_sites_leave_existing_config_unchanged(self):
        """目录没有 / 空着：展开后的完整配置和没有 import 时一模一样；放一个站点：去掉它那一条路由后，也一模一样"""
        text = CADDYFILE.read_text()
        line = "import /etc/caddy/sites/*.caddy\n"
        self.assertEqual(text.count(line), 1)
        with tempfile.TemporaryDirectory() as d:
            sites, conf = Path(d) / "sites", Path(d) / "Caddyfile"   # 每次都用同一个文件名：file_server 会把它写进 hide

            def adapt(content):
                conf.write_text(content)
                r = subprocess.run(["caddy", "adapt", "--config", str(conf), "--adapter", "caddyfile"], capture_output=True, text=True,
                                   timeout=30, env={**os.environ, "SITE_DOMAIN": "iot.example.com", "SERVER_IP": "1.2.3.4"})
                self.assertEqual(r.returncode, 0, r.stderr)
                # groupN 是 caddy 按顺序编的号：多一个站点只会顺移，按出现顺序重排后再比（谁和谁同组仍然比得出来）
                seen = {}
                return json.loads(re.sub(r'"group(\d+)"', lambda m: '"g%d"' % seen.setdefault(m[1], len(seen)), r.stdout))

            before = adapt(text.replace(line, ""))
            self.assertEqual(len(before["apps"]["http"]["servers"]["srv0"]["routes"]), 6)
            local = text.replace(line, f"import {sites}/*.caddy\n")
            self.assertEqual(adapt(local), before, "目录不存在")
            sites.mkdir()
            self.assertEqual(adapt(local), before, "目录是空的")
            (sites / "x.caddy").write_text("other.example.com {\n\trespond ok\n}\n")
            after = adapt(local)
            routes = after["apps"]["http"]["servers"]["srv0"]["routes"]
            mine = [r for r in routes if r["match"] == [{"host": ["other.example.com"]}]]
            self.assertEqual(len(mine), 1)
            routes.remove(mine[0])
            self.assertEqual(after, before, "放了一个站点")

    def test_deploy_validates_before_migrating(self):
        """本地站点写坏了要在动库、重建容器之前停下，不能让 caddy 带着坏配置重建"""
        sh = (CADDYFILE.parents[2] / "scripts" / "deploy.sh").read_text()
        check = sh.index("caddy caddy validate --config /etc/caddy/Caddyfile")
        self.assertLess(sh.index("\ndocker compose build\n"), check)
        self.assertLess(check, sh.index("\nsh scripts/migrate.sh\n"))


if __name__ == "__main__":
    unittest.main()
