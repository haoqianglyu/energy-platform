"""P1-04 报备省市必填（规划条目 23 省市部分；第七章问题 21 按建议 A：以所选为准，记「所选与地址不一致」，跨区两个市都算）。
不碰库：dedup.city_flags 纯函数 + 提交接口在进库之前的校验（请求体缺 city_code → 422；不在字典里 → 400）。"""
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from newco import api, dedup
from newco.api import app

WUXI, SUZHOU, CHANGZHOU = "320200", "320500", "320400"


class CityFlagsTest(unittest.TestCase):
    def test_selected_wins_and_mismatch_marked(self):
        f = dedup.city_flags(WUXI, "江苏省常州市武进区 1 号", [WUXI], False)
        self.assertEqual((f["city_mismatch"], f["address_city"], f["city_source"]), (True, CHANGZHOU, "manual"))
        self.assertTrue(f["cross_region"])        # 所选无锡在区内，但地址是常州 → 两个市都算，算跨区

    def test_same_city(self):
        f = dedup.city_flags(WUXI, "江苏省无锡市新吴区长江路 7 号", [WUXI], False)
        self.assertEqual(f, {"cross_region": False, "city_source": "address", "address_city": WUXI, "city_mismatch": False})

    def test_unparsed_address_not_mismatch(self):
        f = dedup.city_flags(WUXI, "江阴市澄江街道", [WUXI], False)
        self.assertEqual((f["city_mismatch"], f["address_city"], f["city_source"], f["cross_region"]), (False, None, "manual", False))

    def test_cross_region_either_city(self):
        # 所选在区外、地址在区内：也算跨区
        self.assertTrue(dedup.city_flags(CHANGZHOU, "江苏省无锡市新吴区", [WUXI], False)["cross_region"])
        # 两个市都在区内：不算
        self.assertFalse(dedup.city_flags(SUZHOU, "江苏省无锡市新吴区", [WUXI, SUZHOU], False)["cross_region"])
        # 直营不判
        self.assertFalse(dedup.city_flags(CHANGZHOU, "江苏省无锡市新吴区", [], True)["cross_region"])


class SubmitValidationTest(unittest.TestCase):
    BODY = {"customer_name": "客户", "address": "江苏省无锡市新吴区长江路 7 号", "project_name": "一号站", "station_type": "air_compressor"}

    def post(self, body):
        user = {"id": 1, "login": "p104-admin", "display_name": "", "tenant_id": None}
        with mock.patch.object(api, "_session_user", return_value=user), \
             mock.patch.object(api.pool, "connection", side_effect=AssertionError("不该进库")):
            return TestClient(app).post("/api/admin/applications", json=body)

    def test_missing_city_code_422(self):
        r = self.post(self.BODY)                  # 旧客户端：不带 city_code
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "validation_failed")
        self.assertIn(["body", "city_code"], [x["loc"] for x in r.json()["detail"]])

    def test_city_code_must_be_in_dict(self):
        for bad in ("320000", "320214", "500200", "999900", ""):   # 省级、区县码、重庆县、不存在的码、空
            with self.subTest(bad=bad):
                r = self.post({**self.BODY, "city_code": bad})
                self.assertEqual(r.status_code, 400, r.text)
                self.assertIn("city_code", r.json()["detail"])

    def test_resolve_route_before_detail(self):
        paths = [getattr(r, "path", "") for r in app.routes]
        self.assertLess(paths.index("/api/admin/applications/resolve-city"), paths.index("/api/admin/applications/{app_id}"))


if __name__ == "__main__":
    unittest.main()
