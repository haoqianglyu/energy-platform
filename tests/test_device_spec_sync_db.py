"""已装设备的额定值跟着型号规格走（开关 MODEL_SPEC）：更换、移回按换上的规格重写；型号参数改了只提示，人点了才同步（99zzl）。"""
import os
import unittest
from unittest import mock

from tests.test_model_spec_api_db import DSN, SpecApiDbTest as _Base, _Db


class DeviceSpecPureTest(unittest.TestCase):
    def test_rated_problems_and_choice_field(self):
        from newco import device_spec as S
        from newco.api_admin_models import SpecField
        self.assertEqual(S.rated_problems({"rated_kw": 37, "drive": "vsd", "cooling": "风冷"}), [])
        self.assertEqual(len(S.rated_problems({"rated_kw": "37", "drive": "x"})), 2)
        for d in ([], {}, 1, ["vsd"]):                                       # 非字符串的 drive 也是 422，不是 500
            self.assertEqual(len(S.rated_problems({"drive": d})), 1, d)
        ok = {"key": "drive", "name": "驱动方式", "type": "choice", "options": [{"value": "fixed", "label": "定频"}]}
        self.assertEqual(SpecField.model_validate(ok).model_dump(exclude_none=True)["options"], ok["options"])
        for bad in ({**ok, "options": None}, {**ok, "options": []}, {**ok, "type": "text"},
                    {**ok, "options": [{"value": "a", "label": "1"}, {"value": "a", "label": "2"}]}, {**ok, "options": [{"value": " a", "label": "1"}]}, {**ok, "options": [{"value": "a ", "label": "1"}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                SpecField.model_validate(bad)


    def test_merge(self):
        from newco import device_spec as S
        rated = {"rated_kw": 37, "fad_m3min": 6.2, "role": "备用", "ct_ratio": 40, "tank_l": 300}
        seen = {"rated_kw": 37, "fad_m3min": 6.2}
        for forms in ("1", "0"):   # 现场参数留不留和表单开关无关
          with self.subTest(forms=forms), mock.patch.dict(os.environ, {"CATEGORY_FORMS": forms}):
            # 换硬件：旧硬件的参数不留，现场的留
            self.assertEqual(S.replaced(rated, {"rated_kw": 45, "ct_ratio": 100}), {"rated_kw": 45, "ct_ratio": 40, "role": "备用"})
            # 同步：规格删掉的去掉，规格没管过的留着，变比以现场的为准
            new = {"rated_kw": 45, "ct_ratio": 100}
            self.assertEqual(S.synced(rated, seen, new), {"rated_kw": 45, "role": "备用", "ct_ratio": 40, "tank_l": 300})
            self.assertEqual(S.pending(rated, seen, new), [{"key": "fad_m3min", "old": 6.2, "new": None}, {"key": "rated_kw", "old": 37, "new": 45}])
            self.assertEqual(S.pending(rated, seen, seen), [])
            self.assertEqual(S.pending({}, {"rated_kw": 37}, {"rated_kw": 37}), [])     # 老设备的额定值本来就是空的：规格没改过就不提示
            self.assertEqual(S.pending({"rated_kw": 45}, seen, {"rated_kw": 45}), [])   # 设备已经是新值
            self.assertEqual(S.pending(rated, None, new), [])
            # 现场的键：设备上没有、规格填了 → 取规格的，照样列出来给人看
            self.assertEqual(S.pending({}, {}, {"ct_ratio": 100}), [{"key": "ct_ratio", "old": None, "new": 100}])


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class DeviceSpecDbTest(_Db, unittest.TestCase):
    run_in_tx = _Base.run_in_tx

    def setUp(self):
        self.f = self.run_in_tx(on=True)
        self.cl = self.client("platform-admin")
        base = f"/api/admin/models/{self.f['m1']}/specs"
        self.h = self.cl.post(base, json={"suffix": "-H", "rated": {"rated_kw": 45, "fad_m3min": 8}}).json()["id"]
        self.base = base
        self.url = f"/api/admin/projects/{self.f['sid']}/config-devices"

    def add(self, code="zz-s1", **model):
        r = self.cl.post(self.url, json={"code": code, "name": code, "model": {"model_id": self.f["m1"], **model}})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def post(self, d, act, body, status=200):
        r = self.cl.post(f"/api/admin/config-devices/{d['id']}/{act}", json=body)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def asset_spec(self, aid):
        return self.q("SELECT spec_id FROM device_asset WHERE id = %s", aid)[0]

    def test_replace_follows_spec(self):
        d = self.add()
        self.assertEqual((d["rated"], d["spec_name"], d["spec_update"]), ({"rated_kw": 11}, "ZZB-P1", None))   # 默认规格也抄
        self.su.execute("UPDATE device SET rated = rated || '{\"role\": \"备用\"}' WHERE id = %s", (d["id"],))
        # 同型号、直接选规格：自动建台账，额定值换成新规格的，现场分工留着
        r = self.post(d, "replace", {"model": {"model_id": self.f["m1"], "spec_id": self.h}})
        self.assertEqual((r["rated"], r["spec_id"], r["spec_name"]), ({"rated_kw": 45, "fad_m3min": 8, "role": "备用"}, self.h, "ZZB-P1-H"))
        self.assertNotEqual(r["asset_id"], d["asset_id"])
        self.assertEqual(self.asset_spec(r["asset_id"]), self.h)
        ev = self.q("SELECT detail->>'replaced_by' FROM device_asset_event WHERE asset_id = %s AND action = 'replace'", d["asset_id"])[0]
        self.assertEqual(ev, str(r["asset_id"]))
        # 用闲置硬件换、台账记的是默认规格，人选了 -H：规格没变，额定值一个字不动（手工调过的也留着）
        self.su.execute("UPDATE device SET rated = rated || '{\"rated_kw\": 44}' WHERE id = %s", (d["id"],))
        r = self.post(d, "replace", {"asset_id": self.f["spare1"], "spec_id": self.h})
        self.assertEqual((r["rated"]["rated_kw"], r["spec_id"], self.asset_spec(self.f["spare1"])), (44, self.h, self.h))
        # 换成另一个型号：跟新型号的默认规格
        r = self.post(d, "replace", {"asset_id": self.f["spare2"]})
        self.assertEqual((r["rated"], r["spec_name"], r["spec_update"]), ({"rated_kw": 11, "role": "备用"}, "ZZB-P2", None))
        for body in ({}, {"asset_id": 1, "model": {"model_id": self.f["m1"]}}, {"model": {"model_id": self.f["m1"]}, "spec_id": self.h},
                     {"model": {"model_id": self.f["m2"], "spec_id": self.h}}):
            self.post(d, "replace", body, 422)

    def test_restore_follows_spec(self):
        d = self.add(spec_id=self.h)
        self.post(d, "remove", {"confirm": d["code"]})
        self.post(d, "restore", {"spec_id": self.h}, 422)                                   # 没换硬件
        r = self.post(d, "restore", {})                                                     # 原硬件装回：不变
        self.assertEqual((r["rated"], r["spec_id"], r["config_pending"]), ({"rated_kw": 45, "fad_m3min": 8}, self.h, None))
        # 原硬件报修：自动新建的台账沿用设备的规格，不是默认规格
        self.post(d, "remove", {"confirm": d["code"]})
        self.su.execute("UPDATE device_asset SET status = 'repair' WHERE id = %s", (d["asset_id"],))
        r = self.post(d, "restore", {})
        self.assertEqual((r["spec_id"], self.asset_spec(r["asset_id"])), (self.h, self.h))
        # 换一台台账是默认规格的同型号硬件：额定值跟着换
        self.post(d, "remove", {"confirm": d["code"]})
        self.su.execute("UPDATE device_asset SET status = 'repair' WHERE id = %s", (r["asset_id"],))
        r = self.post(d, "restore", {"asset_id": self.f["spare1"]})
        self.assertEqual((r["rated"], r["spec_name"]), ({"rated_kw": 11}, "ZZB-P1"))

    def test_update_prompts_then_sync(self):
        d, e = self.add(spec_id=self.h), self.add("zz-s2")
        self.assertEqual(self.cl.patch(f"{self.base}/{self.h}", json={"rated": {"rated_kw": 55}}).status_code, 200)
        rows = {x["id"]: x for x in self.cl.get(self.url).json()["items"]}
        self.assertIsNone(rows[e["id"]]["spec_update"])
        self.assertEqual(rows[d["id"]]["rated"], {"rated_kw": 45, "fad_m3min": 8})          # 不自动变
        up = rows[d["id"]]["spec_update"]
        self.assertEqual(up, {"rated": {"rated_kw": 55}, "changes": [{"key": "fad_m3min", "old": 8, "new": None}, {"key": "rated_kw", "old": 45, "new": 55}]})
        self.assertEqual(self.post(d, "sync-spec", {"rated": {"rated_kw": 50}}, 409)["code"], "state_changed")   # 看到的不是最新的
        r = self.post(d, "sync-spec", {"rated": up["rated"]})
        self.assertEqual((r["rated"], r["spec_update"]), ({"rated_kw": 55}, None))
        self.post(d, "sync-spec", {"rated": up["rated"]}, 409)
        self.assertEqual(self.q("SELECT detail->'rated_before'->>'rated_kw' FROM audit_log WHERE action = 'device_config.sync_spec' AND target_id = %s",
                                str(d["id"]))[0], "45")
        # 系列改额定参数：默认规格跟着改，挂默认规格的设备也提示
        self.cl.patch(f"/api/admin/models/{self.f['m1']}", json={"rated": {"rated_kw": 12}})
        rows = {x["id"]: x for x in self.cl.get(self.url).json()["items"]}
        self.assertEqual(rows[e["id"]]["spec_update"]["changes"], [{"key": "rated_kw", "old": 11, "new": 12}])
        # 权限：客户侧不能同步；YAML 管理的不提示、不能同步
        self.assertEqual(self.client("demo-admin").post(f"/api/admin/config-devices/{e['id']}/sync-spec", json={"rated": {}}).status_code, 403)
        self.su.execute("UPDATE device SET managed_by = 'yaml' WHERE id = %s", (e["id"],))
        self.assertIsNone({x["id"]: x for x in self.cl.get(self.url).json()["items"]}[e["id"]]["spec_update"])
        self.post(e, "sync-spec", {"rated": {"rated_kw": 12}}, 409)

    def test_variant_change_repins(self):
        """新规格指定了另一种点表用法：更换时重钉点表；移回不重钉，拒绝。"""
        from psycopg.types.json import Jsonb

        from newco import registry
        from tests.test_model_spec_api_db import import_template
        td, m1 = next(iter(import_template().values())), self.f["m1"]
        v = self.q("INSERT INTO model_variant (model_id, code) VALUES (%s, 'vz') RETURNING id", m1)[0]
        x = self.cl.post(self.base, json={"suffix": "-V", "variant_id": v}).json()["id"]
        d = self.add()
        self.post(d, "replace", {"model": {"model_id": m1, "spec_id": x}}, 422)              # 这种用法还没有点表
        p = self.q("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) VALUES (%s, %s, 1, %s, %s, "
                   "'published', now()) RETURNING id", m1, v, registry.transport_of(td), Jsonb(registry.template_content(td)))[0]
        self.assertEqual(self.post(d, "replace", {"model": {"model_id": m1, "spec_id": x}})["profile_id"], p)
        r = self.add("zz-s3")
        self.post(r, "remove", {"confirm": r["code"]})
        self.su.execute("UPDATE device_asset SET status = 'repair' WHERE id = %s", (r["asset_id"],))
        self.post(r, "restore", {"asset_id": self.f["spare1"], "spec_id": x}, 409)

    def test_old_device_without_spec_and_bad_numbers(self):
        """没记规格的老设备同规格换硬件：补上规格，额定值不动，以后提示得出更新。额定功率不是数字的规格写不到设备上。"""
        d = self.add()
        self.su.execute("UPDATE device SET spec_id = NULL WHERE id = %s", (d["id"],))
        self.su.execute("UPDATE device SET rated = '{\"rated_kw\": 10}' WHERE id = %s", (d["id"],))
        r = self.post(d, "replace", {"asset_id": self.f["spare1"]})
        self.assertEqual((r["rated"], r["spec_name"]), ({"rated_kw": 10}, "ZZB-P1"))
        self.su.execute("UPDATE model_spec SET rated = '{\"rated_kw\": null}' WHERE suffix = '' AND model_id = %s", (self.f["m1"],))
        up = self.cl.get(self.url).json()["items"][0]["spec_update"]
        self.assertEqual(up["rated"], {"rated_kw": None})
        self.assertIn("rated_kw", self.post(d, "sync-spec", {"rated": up["rated"]}, 422)["detail"])
        self.assertEqual(self.cl.post(self.url, json={"code": "zz-s9", "name": "x", "model": {"model_id": self.f["m1"]}}).status_code, 422)

    def test_save_rejects_bad_rated(self):
        """存型号 / 规格时就拦：要算数的额定参数填了非数字、驱动方式不认识（以前要到写设备时才拦）。"""
        for rated, msg in (({"rated_kw": "37kW"}, "额定功率（rated_kw）要填数字"), ({"fad_m3min": True}, "额定排气量"),
                           ({"drive": "变频"}, "驱动方式（drive）只能是")):
            with self.subTest(rated=rated):
                r = self.cl.post(self.base, json={"suffix": "-X", "rated": rated})
                self.assertEqual(r.status_code, 422, r.text); self.assertIn(msg, r.text)
                r = self.cl.patch(f"{self.base}/{self.h}", json={"rated": rated})
                self.assertEqual(r.status_code, 422, r.text)
                r = self.cl.patch(f"/api/admin/models/{self.f['m1']}", json={"rated": rated})
                self.assertEqual(r.status_code, 422, r.text)
        r = self.cl.post(self.base, json={"suffix": "-V", "rated": {"rated_kw": 45, "drive": "vsd"}})
        self.assertEqual(r.status_code, 201, r.text)

    def test_ledger_shows_spec(self):
        """开关开时设备台账、硬件详情带规格；关时没有这个键。"""
        d = self.add(spec_id=self.h)
        row = next(i for i in self.cl.get("/api/admin/devices", params={"q": "zz-s1"}).json()["items"] if i["id"] == d["id"])
        self.assertEqual(row["spec"], "ZZB-P1-H")
        aid = self.q("SELECT asset_id FROM device WHERE id = %s", d["id"])[0]
        a = self.cl.get(f"/api/admin/assets/{aid}").json()
        self.assertEqual(a["spec"], {"id": self.h, "model_no": "ZZB-P1-H"})
        self.assertIn("spec", self.cl.get("/api/admin/assets", params={"q": a["asset_code"]}).json()["items"][0])
        os.environ.pop("MODEL_SPEC")
        self.assertNotIn("spec", self.cl.get(f"/api/admin/assets/{aid}").json())
        self.assertNotIn("spec", self.cl.get("/api/admin/devices", params={"q": "zz-s1"}).json()["items"][0])

    def test_switch_off(self):
        d = self.add()
        os.environ.pop("MODEL_SPEC")
        self.post(d, "sync-spec", {"rated": {}}, 404)
        self.post(d, "replace", {"model": {"model_id": self.f["m1"]}}, 422)
        self.assertNotIn("spec_update", self.cl.get(self.url).json()["items"][0])


if __name__ == "__main__":
    unittest.main()
