"""install.sh 用的 config.yaml 读取 / 比较 / 合并：按 YAML 映射处理（引号、注释、键顺序都不影响），不做文本拆分。

只用标准库 + PyYAML，按脚本直接执行（python -I gwinstall_cfg.py ...），不导入 newco 包。

  get   FILE KEY              打印顶层标量（文件或键不存在 → 空行；不是合法 YAML / 不是映射 / 值不是标量 → 退出 2）
  merge NEW BACKUP OUT        BACKUP 为底稿：身份（gateway_id / site）和 mqtt 用 NEW 的，去掉 config_source / tenant，其余全保留
  keep  NEW CUR OUT KEY...    NEW 为准，NEW 和 CUR 都有的 KEY 换成 CUR 的值；NEW 没有 ntp_servers 时保留 CUR 的
  ntp   FILE                  打印 ntp_servers（一行一个；没有 → 空；格式不对 → 退出 2）
  acl-split CUR LOCAL KNOWN   mosquitto 规则：CUR 里有、KNOWN 和 LOCAL 里都没有的规则补进 LOCAL（原地改写），打印补了几条
  acl-check FILE              mosquitto 规则有没有它看不懂的行（有 → 退出 2）

OUT 先读回校验，再同目录临时文件 + rename 原子落盘（OUT 可以和 NEW 是同一个文件）。
"""
import os
import re
import sys
import tempfile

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


SITE_KEEP = ("ntp_servers",)   # 现场配置：NEW（开通包）没写、CUR 有 → 保留 CUR 的（cloud 重装不丢本机对时服务器）


def keep(new: dict, cur: dict, keys) -> dict:
    out = dict(new)
    for k in keys:
        if k in out and k in cur:
            out[k] = cur[k]
    for k in SITE_KEEP:
        if k not in out and k in cur:
            out[k] = cur[k]
    return out


def write(path: str, data: dict) -> None:
    text = ("# 边缘网关配置（install.sh 按开通包合并生成；字段说明见程序包 deploy/gateway/config.example.yaml）\n"
            + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False))
    if yaml.safe_load(text) != data:   # 写前读回：结果必须和合并出的映射完全一致
        raise CfgError(f"{path}: 生成结果读回不一致")
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix="." + os.path.basename(path) + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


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


def main(argv) -> int:
    try:
        if len(argv) == 3 and argv[0] == "get":
            print(get(argv[1], argv[2]))
        elif len(argv) == 4 and argv[0] == "merge":
            write(argv[3], merge(load(argv[1]), load(argv[2])))
        elif len(argv) == 2 and argv[0] == "ntp":
            print("\n".join(ntp_servers(argv[1])))
        elif len(argv) == 4 and argv[0] == "acl-split":
            print(acl_split_files(argv[1], [argv[3]], argv[2]))
        elif len(argv) == 2 and argv[0] == "acl-check":
            acl_check(argv[1])
        elif len(argv) >= 4 and argv[0] == "keep":
            write(argv[3], keep(load(argv[1]), load(argv[2], missing_ok=True), argv[4:]))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except CfgError as e:
        print(f"{'mosquitto 规则' if argv[0].startswith('acl') else 'config.yaml'} 处理失败：{e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
