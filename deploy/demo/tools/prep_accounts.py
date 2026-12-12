"""演示账号准备（只跑一次；重复跑会跳过已有的）：两家演示代理商 + 管理员。密码随机生成直接进钥匙串。"""
import secrets
import string
import subprocess
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from kd import ApiError, Client  # noqa: E402

AGENTS = [  # (code, name, region_codes, admin login, display, 钥匙串条目)
    ("demo-hz", "杭州智能节能科技（演示代理商）", ["330100"], "demo-agent", "演示代理商管理员", "keduyun-demo-agent"),
    ("demo-hz2", "浙江远航能源服务（第二代理商·演示）", ["330100"], "demo-agent2", "第二代理商管理员", "keduyun-demo-agent2"),
]


def gen() -> str:
    a = string.ascii_letters + string.digits
    return "Kd-" + "".join(secrets.choice(a) for _ in range(14))


def store(service: str, account: str, label: str, pw: str) -> None:
    subprocess.run(["security", "add-generic-password", "-U", "-a", account, "-s", service, "-l", label, "-w", pw], check=True)


def main():
    c = Client("admin", "keduyun-admin")
    users = {u["login"]: u for u in c.get("/api/admin/users?page_size=100")["items"]}
    # 平台管理员用 admin（钥匙串 keduyun-admin）：platform-admin 账号平台侧不可管理（reset-password 403）
    agents = {a["code"]: a for a in c.get("/api/admin/agents?page_size=100")["items"]}
    for code, name, regions, login, disp, svc in AGENTS:
        a = agents.get(code) or c.post("/api/admin/agents", {"code": code, "name": name, "region_codes": regions,
                                                              "contact_name": "演示", "note": "12-05 老板会演示用"})
        print("agent", a["id"], code)
        if login not in users:
            pw = gen()
            c.post(f"/api/admin/agents/{a['id']}/users", {"login": login, "display_name": disp, "password": pw})
            store(svc, login, f"刻度云演示·{disp} {login}", pw)
            print("user", login, "created")


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
