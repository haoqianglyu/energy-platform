"""P2-28a「PROFILE_AI_IMPORT 关」基线：沿用 profile_lint_off_baseline_gen.py 的场景（新建型号、发布成功 / 原有校验不过、型号详情、
/api/admin/me，平台和服务商管理员，原始响应文本逐字比，动态字段的替换规则同那个文件），另加一条「往上传接口发
application/octet-stream」（合并前被写请求中间件 415）。基线用合并前的 origin/main（bd199b4）代码跑出来冻结；
tests/test_profile_import_db.py 用当前代码再跑一遍，要求逐字相同。重新生成（只在有意改变基线时）：

    mkdir /tmp/base && git archive bd199b4 newco config deploy | tar -x -C /tmp/base
    # 临时库按 CI 顺序 initdb（10-schema → 20-roles.sh → 30-seed → [4-9]*.sql），再：
    cd /tmp/base && <venv>/bin/python <本仓库>/tests/fixtures/profile_import_off_baseline_gen.py "<DSN>" > <本仓库>/tests/fixtures/profile_import_off_baseline.json
"""
import importlib.util
import os
import sys
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location("profile_lint_off_baseline_gen", Path(__file__).with_name("profile_lint_off_baseline_gen.py"))
lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint)
UPLOAD = "/api/admin/profile-imports?model_id=1&variant_id=1&filename=a.csv&confirm=true"
_lint_scenario = lint.scenario


def scenario(req) -> dict:
    with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}):
        out = _lint_scenario(req)
        for who in lint.WHO:
            out[f"upload_octet[{who}]"] = lint._snap(req(who, "POST", UPLOAD, content=b"key,addr\n",
                                                         headers={"Content-Type": "application/octet-stream"}))
    return out


if __name__ == "__main__":
    sys.path.insert(0, os.getcwd())   # 用当前目录（合并前代码）的 newco
    lint.scenario = scenario
    lint.main(sys.argv[1])
