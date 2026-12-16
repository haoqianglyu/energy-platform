"""网关升级器测试共用：造一个假的程序包。"""
import hashlib
import io
import json
import tarfile


def info(version):
    return {"name": "newco-gateway", "version": version, "git": "0" * 40, "arch": "aarch64", "python": "3.13", "base_layout": 1,
            "buffer_format": {"writes": 1, "reads": [1]}}


def tree(version):
    f = {"bin/gateway": f"# {version}\n", "bin/ota": "#\n", "app/newco/__init__.py": "", "app/newco/gateway.py": f"VERSION = {version!r}\n",
         "deps/x.py": "x = 1\n", "META/package.json": json.dumps(info(version))}
    return {k: v.encode() for k, v in f.items()}


def with_list(files):
    return {**files, "META/files.sha256": "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in sorted(files.items())).encode()}


def make_pkg(path, files, extra=()):
    with tarfile.open(path, "w:gz") as t:
        for k, v in files.items():
            m = tarfile.TarInfo(k)
            m.size, m.mode = len(v), 0o777 if k.startswith("bin/") else 0o600
            t.addfile(m, io.BytesIO(v))
        for m in extra:
            t.addfile(m)
    return path
