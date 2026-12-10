"""P1-16：GET /api/stations 顶层 energy_config 跟 ENERGY_CONFIG（看板据此显隐「用能分析」）。不连库：只测取值函数和接口文档。
连库的整条请求（开 / 关两种值）在 tests/test_energy_analysis_db.py 的 test_feature_switch。"""
import os
import unittest
from unittest import mock

from newco import api as A


class StationsEnergyConfig(unittest.TestCase):
    def test_follows_switch(self):
        with mock.patch.dict(os.environ, {"ENERGY_CONFIG": "1"}):
            self.assertIs(A._energy_config(), True)
        with mock.patch.dict(os.environ, {"ENERGY_CONFIG": "0"}):
            self.assertIs(A._energy_config(), False)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENERGY_CONFIG", None)
            self.assertIs(A._energy_config(), False)   # 缺省关

    def test_documented(self):
        self.assertIn("energy_config", A.stations.__doc__)


if __name__ == "__main__":
    unittest.main()
