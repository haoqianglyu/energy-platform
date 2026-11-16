#!/usr/bin/env python3
"""从代码导出 OpenAPI 快照 docs/api/openapi.json（接口文档计划 §8 第 1 道）。

    python scripts/export-openapi.py            # 重新生成快照
    python scripts/export-openapi.py --check    # 只对比，不一致则退出码 1（CI 用）
    python scripts/export-openapi.py --audience integrator --out /tmp/x.json

不需要数据库：newco.api 的连接池是 open=False，导入模块不连库。
输出确定：键排序、缩进 2、UTF-8 原样中文、末尾换行。
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SNAPSHOT = ROOT / "docs" / "api" / "openapi.json"


def render(audience: str = "internal") -> str:
    from newco import apidoc
    from newco.api import PUBLIC_PATHS, app
    spec = apidoc.build_openapi(app, audience, public_paths=PUBLIC_PATHS)
    return json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="对比快照，不写文件")
    ap.add_argument("--audience", default="internal", choices=("internal", "integrator"))
    ap.add_argument("--out", type=Path, default=None, help="输出路径（缺省 = 内部版快照）")
    a = ap.parse_args(argv)
    out = a.out or SNAPSHOT
    text = render(a.audience)
    if a.check:
        old = out.read_text(encoding="utf-8") if out.exists() else ""
        if old == text:
            print(f"OK: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out} 与代码一致")
            return 0
        diff = difflib.unified_diff(old.splitlines(), text.splitlines(), "快照", "代码生成", lineterm="", n=2)
        sys.stdout.write("\n".join(list(diff)[:200]) + "\n")
        print(f"::error::OpenAPI 快照与代码不一致。本地运行 python scripts/export-openapi.py，把 {out} 一起提交",
              file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
