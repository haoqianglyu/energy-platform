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


if __name__ == "__main__":
    unittest.main()
