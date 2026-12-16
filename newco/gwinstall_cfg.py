"""install.sh 用的 config.yaml 读取 / 比较 / 合并：按 YAML 映射处理（引号、注释、键顺序都不影响），不做文本拆分。

只用标准库 + PyYAML，按脚本直接执行（python -I gwinstall_cfg.py ...），不导入 newco 包。

  get   FILE KEY              打印顶层标量（文件或键不存在 → 空行；不是合法 YAML / 不是映射 / 值不是标量 → 退出 2）
  merge NEW BACKUP OUT        BACKUP 为底稿：身份（gateway_id / site）和 mqtt 用 NEW 的，去掉 config_source / tenant，其余全保留
  keep  NEW CUR OUT KEY...    NEW 为准，NEW 和 CUR 都有的 KEY 换成 CUR 的值；NEW 没有 ntp_servers 时保留 CUR 的
  same  A B                   两份的值一样（写法、注释、ota 和 ntp_servers 这两段不算）→ 打印 1
  ntp   FILE                  打印 ntp_servers（一行一个；没有 → 空；格式不对 → 退出 2）
  set   FILE KEY VALUE        改一个标量（KEY 可以是 a.b；VALUE 是 true / false 就写布尔），尽量只动那一行，注释留着
  site-copy SITE ETC [replace]  把站点文件和它用相对路径引用的点表原样拷成 ETC/site.yaml、ETC/<点表>；已有且内容不同 → 退出 2（加 replace 就备份后换）
  site-move CFG PREFIX ETC    CFG 的 site_config 在 PREFIX/app/ 里（老布局）→ 拷到 ETC 并改 CFG，打印新路径；本来就不在 → 什么都不做
  acl-split CUR LOCAL KNOWN   mosquitto 规则：CUR 里有、KNOWN 和 LOCAL 里都没有的规则补进 LOCAL（原地改写），打印补了几条
  pkg-check PKG MANIFEST KEYS [TRUST]  安装包在清单里、清单签名对（Ed25519，用 openssl 验）；信任的公钥取 TRUST（轮换过的）或 KEYS，不对 → 退出 2
  acl-check FILE              mosquitto 规则有没有它看不懂的行（有 → 退出 2）

OUT 先读回校验，再同目录临时文件 + rename 原子落盘（OUT 可以和 NEW 是同一个文件）。
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import yaml

TAKE = ("gateway_id", "site", "mqtt")   # 换成开通包的：身份 + 云端 MQTT
DROP = ("config_source", "tenant")      # 回本机模式不要的云端项


class CfgError(Exception):
    pass


def load(path: str, missing_ok: bool = False) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except FileNotFoundError:
        if missing_ok:
            return {}
        raise CfgError(f"{path} 不存在")
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise CfgError(f"{path} 读不了或不是合法 YAML：{e}")
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise CfgError(f"{path} 顶层不是 YAML 映射")
    return data


def get(path: str, key: str) -> str:
    v = load(path, missing_ok=True).get(key)
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        raise CfgError(f"{path}: {key} 不是标量")
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def merge(new: dict, base: dict) -> dict:
    out = {k: v for k, v in base.items() if k not in DROP}   # 其余键（含 ntp_servers）是现场配置，按 BACKUP 保留
    for k in TAKE:
        if k in new:
            out[k] = new[k]
        else:
            out.pop(k, None)
    return out


SITE_KEEP = ("ntp_servers", "ota")   # 现场配置：NEW（开通包）没写、CUR 有 → 保留 CUR 的（cloud 重装不丢本机对时服务器）


def keep(new: dict, cur: dict, keys) -> dict:
    out = dict(new)
    for k in keys:
        if k in out and k in cur:
            out[k] = cur[k]
    for k in SITE_KEEP:
        if k not in out and k in cur:
            out[k] = cur[k]
    return out


def same(a: dict, b: dict) -> bool:
    return all(a.get(k) == b.get(k) for k in {*a, *b} - {*SITE_KEEP})


def write(path: str, data: dict) -> None:
    text = ("# 边缘网关配置（install.sh 按开通包合并生成；字段说明见程序包 deploy/gateway/config.example.yaml）\n"
            + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False))
    if yaml.safe_load(text) != data:   # 写前读回：结果必须和合并出的映射完全一致
        raise CfgError(f"{path}: 生成结果读回不一致")
    _replace(path, text.encode())


def _replace(path: str, data: bytes) -> None:
    """同目录临时文件 + 改名。原来有的沿用权限和属主，没有的跟着目录的组（服务要读得了）。"""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix="." + os.path.basename(path) + ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            if os.geteuid() == 0:
                st = os.stat(path) if os.path.exists(path) else None
                os.fchown(f.fileno(), st.st_uid if st else 0, st.st_gid if st else os.stat(d).st_gid)
                os.fchmod(f.fileno(), st.st_mode & 0o777 if st else 0o640)
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def set_key(path: str, key: str, value: str) -> None:
    old = load(path)
    v = {"true": True, "false": False}.get(value, value)
    top, _, sub = key.partition(".")
    if sub:
        was = old.get(top)
        if was is not None and not isinstance(was, dict):
            raise CfgError(f"{path}: {top} 不是映射")
        want = {**old, top: {**(was or {}), sub: v}}
    else:
        want = {**old, top: v}
    if want == old:
        return
    text, js = _read(path), json.dumps(v, ensure_ascii=False)
    if not sub:
        new = re.sub(rf"^{re.escape(top)} *:.*$", lambda m: f"{top}: {js}", text, flags=re.M)
    elif top in old:
        new = re.sub(rf"^({re.escape(top)} *:.*\n(?:(?: .*)?\n)*? +){re.escape(sub)} *:[^#\n]*", lambda m: f"{m[1]}{sub}: {js}  ", text, flags=re.M)
    else:
        new = text.rstrip("\n") + f"\n{top}:\n  {sub}: {js}\n"
    try:
        same = yaml.safe_load(new) == want
    except yaml.YAMLError:
        same = False
    if same:
        _replace(path, new.encode())
    else:                       # 写法特别（带引号的键、写在一行里）：整份重写，注释会没
        write(path, want)


def site_copy(site: str, etc: str, replace: bool = False) -> None:
    files = {"site.yaml": site}
    pm = load(site).get("pointmap")
    if not isinstance(pm, str) or not pm:
        raise CfgError(f"{site} 没写 pointmap")
    if not os.path.isabs(pm):
        if os.path.normpath(pm) != pm or pm.startswith("..") or "/" in pm or pm in files:
            raise CfgError(f"{site} 的 pointmap 要和它在同一个目录：{pm}")
        files[pm] = os.path.join(os.path.dirname(site), pm)
    todo = {}
    for name, src in files.items():
        to = os.path.join(etc, name)
        try:
            with open(src, "rb") as f:
                data = f.read()
            old = None
            if os.path.exists(to):
                with open(to, "rb") as f:
                    old = f.read()
        except OSError as e:
            raise CfgError(f"{e.filename} 读不了：{e.strerror}")
        if old == data:
            continue
        if old is not None and not replace:
            raise CfgError(f"{to} 已经有了，内容和 {src} 不一样。看清楚该用哪个：把不要的那个改名后再重跑")
        todo[to] = (old, data)
    for to, (old, data) in reversed(todo.items()):       # 先点表后站点：断在中间再来一遍就行
        if old is not None:
            _replace(f"{to}.bak.{time.strftime('%Y%m%d%H%M%S')}", old)
        _replace(to, data)


def site_move(cfg: str, prefix: str, etc: str) -> str:
    c = load(cfg, missing_ok=True)
    site = c.get("site_config")
    if c.get("config_source") == "cloud" or not isinstance(site, str) or not os.path.normpath(site).startswith(os.path.join(prefix, "app") + "/"):
        return ""
    site_copy(site, etc)
    to = os.path.join(etc, "site.yaml")
    _replace(f"{cfg}.bak.{time.strftime('%Y%m%d%H%M%S')}", _read(cfg).encode())
    set_key(cfg, "site_config", to)
    return to


NTP_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.:-]{0,251}[A-Za-z0-9])?$")


def ntp_servers(path: str) -> list[str]:
    """本机 config.yaml 的 ntp_servers（可选，主机名 / IP 列表，install.sh 写进 timesyncd）。没有 = []；格式不对报错。"""
    v = load(path, missing_ok=True).get("ntp_servers")
    if v is None:
        return []
    if not isinstance(v, list) or not 1 <= len(v) <= 8 or not all(isinstance(x, str) and NTP_RE.fullmatch(x) for x in v):
        raise CfgError("ntp_servers 必须是 1–8 个主机名 / IP 的列表")
    return list(v)


ACL_USER_RE = re.compile(r"user +(.+)")
ACL_RULE_RE = re.compile(r"(topic|pattern) +(?:(readwrite|read|write|deny) +(.+)|([^ ]+))")


def _topic_ok(t: str) -> bool:
    """mosquitto 认的主题过滤器：+ 独占一级，# 独占一级且在最后。"""
    lv = t.split("/")
    return all(x == "+" or "+" not in x for x in lv) and all(x == "#" and i == len(lv) - 1 for i, x in enumerate(lv) if "#" in x)


def acl_rules(text: str) -> tuple[list[tuple[str | None, tuple, str, list[str]]], list[str]]:
    """mosquitto acl_file → ([(账号，规则，原行，紧挨在上面的注释)]，[看不懂的行])。没写在任何 user 下面的账号为 None（匿名）；
    pattern 对所有账号生效、和写在哪一段无关，也记 None。口径同 mosquitto：有一行看不懂，它整个文件都不认、起不来。
    看不懂的不是 topic / pattern（多半是 user 写错了）→ 到下一个 user 为止的 topic 不知道是谁的，也不收，免得算到上一个账号头上。"""
    out, bad, user, lost, notes = [], [], None, False, []
    for no, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip(" \t\r\v\f")        # 它只认 \n 换行、第一列的 #，行首只跳过空格（不跳 Tab、全角空格）
        if not line or line.startswith("#"):
            notes = [*notes, line] if line else []
            continue
        line = line.lstrip(" ")
        mine, notes = notes, []
        if m := ACL_USER_RE.fullmatch(line):
            user, lost = m[1], False
            continue
        m = ACL_RULE_RE.fullmatch(line)
        topic = m and (m[3] or m[4])
        if m and _topic_ok(topic) and not (lost and m[1] == "topic"):
            out.append((None if m[1] == "pattern" else user, (m[1], m[2] or "readwrite", topic), line, mine))
            continue
        bad.append(f"第 {no} 行 {line}")
        lost = lost or not line.startswith(("topic ", "pattern "))
    return out, bad


def acl_split(cur: str, known: list[str], local: str) -> tuple[str, int]:
    """CUR 里有、KNOWN 和 LOCAL 里都没有的规则补进 LOCAL。匿名规则和 pattern 放最前（后面任何 user 段都不能罩住它），其余按账号分段追加。"""
    have = {(u, r) for t in (*known, local) for u, r, _, _ in acl_rules(t)[0]}
    rules, bad = acl_rules(cur)
    for x in bad:
        print(f"mosquitto 规则里看不懂，没有保留：{x}", file=sys.stderr)
    extra: dict[str | None, list[str]] = {}
    n = 0
    for u, r, line, notes in rules:
        if (u, r) in have:
            continue
        have.add((u, r))
        extra.setdefault(u, []).extend([*notes, line])
        n += 1
    if not n:
        return local, 0
    head = "".join(x + "\n" for x in extra.pop(None, []))
    tail = "".join(f"\nuser {u}\n" + "".join(x + "\n" for x in lines) for u, lines in extra.items())
    return head + local + ("" if not local or local.endswith("\n") else "\n") + tail, n


def _read(p: str) -> str:
    try:
        with open(p, encoding="utf-8", errors="surrogateescape") as f:
            return f.read()
    except OSError as e:
        raise CfgError(f"{p} 读不了：{e}")


def acl_split_files(cur: str, known: list[str], local: str) -> int:
    text, n = acl_split(_read(cur), [_read(p) for p in known], _read(local))
    if n:
        try:
            with open(local, "w", encoding="utf-8", errors="surrogateescape") as f:
                f.write(text)
        except OSError as e:
            raise CfgError(f"{local} 写不了：{e}")
    return n


def acl_check(path: str) -> None:
    if bad := acl_rules(_read(path))[1]:
        raise CfgError(f"{path} 里有 mosquitto 看不懂的行（装上去本机 mosquitto 会起不来）：" + "；".join(bad[:5]))


def _json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError) as e:
        raise CfgError(f"{path} 读不了：{type(e).__name__}")
    if not isinstance(v, dict):
        raise CfgError(f"{path} 内容不对")
    return v


def pkg_check(pkg: str, manifest: str, keys: str, trust: str = "") -> str:
    """跑包里的代码之前的门槛：只看签名和 sha256。版本、架构、最低允许版本由包里的 ota install 再查（newco/ota/verify.py，同一种信封）。"""
    try:
        k = (_json(trust).get("keys") if trust and os.path.exists(trust) else None) or _json(keys)
        pubs = {hashlib.sha256(raw).hexdigest()[:16]: raw for raw in (base64.b64decode(x, validate=True) for x in k["release"])}
        env = _json(manifest)
        pub, text, sig = pubs.get(env["kid"]), env["payload"].encode(), base64.b64decode(env["sig"], validate=True)
        if pub is None:
            raise CfgError("清单不是本机信任的公钥签的" if pubs else "本机还没有信任任何发布公钥，正式包装不了")
        with tempfile.TemporaryDirectory() as d:
            der, msg, sf = (os.path.join(d, n) for n in ("k", "m", "s"))
            for p, b in ((der, bytes.fromhex("302a300506032b6570032100") + pub), (msg, text), (sf, sig)):
                with open(p, "wb") as f:
                    f.write(b)
            r = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-keyform", "DER", "-inkey", der, "-rawin", "-in", msg, "-sigfile", sf],
                               capture_output=True, text=True)
        if r.returncode:
            raise CfgError("清单的签名不对")
        shas = [a["sha256"] for a in json.loads(text)["artifacts"]]
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise CfgError(f"发布清单或公钥文件的格式不对：{type(e).__name__}")
    except OSError as e:
        raise CfgError(f"openssl 跑不了：{e}")
    h = hashlib.sha256()
    try:
        with open(pkg, "rb") as f:
            while b := f.read(1 << 20):
                h.update(b)
    except OSError as e:
        raise CfgError(f"{pkg} 读不了：{e}")
    if h.hexdigest() not in shas:
        raise CfgError(f"{os.path.basename(pkg)} 的 sha256 不在清单里：包不完整，或被换过内容")
    return h.hexdigest()


def main(argv) -> int:
    try:
        if len(argv) == 3 and argv[0] == "get":
            print(get(argv[1], argv[2]))
        elif len(argv) == 4 and argv[0] == "merge":
            write(argv[3], merge(load(argv[1]), load(argv[2])))
        elif len(argv) == 4 and argv[0] == "set":
            set_key(*argv[1:])
        elif len(argv) in (3, 4) and argv[0] == "site-copy" and argv[3:] in ([], ["replace"]):
            site_copy(argv[1], argv[2], bool(argv[3:]))
        elif len(argv) == 4 and argv[0] == "site-move":
            print(site_move(*argv[1:]))
        elif len(argv) == 3 and argv[0] == "same":
            print("1" if same(load(argv[1]), load(argv[2])) else "")
        elif len(argv) == 2 and argv[0] == "ntp":
            print("\n".join(ntp_servers(argv[1])))
        elif len(argv) == 4 and argv[0] == "acl-split":
            print(acl_split_files(argv[1], [argv[3]], argv[2]))
        elif len(argv) == 2 and argv[0] == "acl-check":
            acl_check(argv[1])
        elif len(argv) in (4, 5) and argv[0] == "pkg-check":
            pkg_check(*argv[1:])
        elif len(argv) >= 4 and argv[0] == "keep":
            write(argv[3], keep(load(argv[1]), load(argv[2], missing_ok=True), argv[4:]))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except CfgError as e:
        print(f"{'mosquitto 规则处理失败' if argv[0].startswith('acl') else '安装包没通过核对' if argv[0] == 'pkg-check' else 'config.yaml 处理失败'}：{e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
