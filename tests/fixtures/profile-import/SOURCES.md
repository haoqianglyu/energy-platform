# 点表导入评测集来源（P2-29b-2，问题 N11）

`eval/` 里的文件是网上公开的厂家点表，每份配一个同名的 `.gold.json` 人工标准答案，`scripts/profile-eval.py` 用它们算各类格子的准确率。
本目录其余文件（`points.*`、`bad.xlsx`、加密 / 超页数 PDF）是 P2-28b 自己生成的抽取夹具，不属于评测集。

收录口径（保守）：许可明确允许转存的才进仓库，并配标准答案；没有许可、或只写了版权的厂家文件**不进仓库、也不提交标准答案**，
只记地址，以后要量时手工下载到本地、另做标准答案。下载日期都是 2026-12-11，sha256 是当天下载的文件。

## 进仓库的（有标准答案）

| 文件 | 设备 | 厂家 / 来源 | 许可 |
|---|---|---|---|
| `eval/victron-grid.xlsx` | 电网电表（三相） | Victron Energy，[dbus_modbustcp](https://github.com/victronenergy/dbus_modbustcp) 仓库的 `CCGX-Modbus-TCP-register-list.xlsx`（提交 744e228，sha256 a72cf4a7…） | MIT，见下 |
| `eval/victron-pvinverter.xlsx` | 光伏逆变器 | 同上 | MIT |
| `eval/victron-temperature.xlsx` | 温湿度传感器 | 同上 | MIT |
| `eval/sunspec-models_workbook.xlsx` | 逆变器（SunSpec 标准模型，评第 103 号「三相逆变器」那张表） | SunSpec Alliance，[sunspec/models](https://github.com/sunspec/models) 的 `models_workbook.xlsx`（提交 d11009f，sha256 e500daef…），原样未改 | Apache-2.0（全文见 [LICENSE](https://github.com/sunspec/models/blob/master/LICENSE)） |

Victron 三份是原表的节选（改动过，MIT 允许）：只留「Field list」工作表的第 1–2 行（说明和表头）和 `dbus-service-name` 分别是
`com.victronenergy.grid` / `.pvinverter` / `.temperature` 的行，前 10 列单元格的值原样照抄，没改字。节选是为了一份一类设备、
真模型跑一次几毛钱以内。原表的许可声明：

> Copyright (c) 2014 Victron Energy BV. Permission is hereby granted, free of charge, to any person obtaining a copy of this software
> and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
> rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom
> the Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission notice shall be
> included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.

## 只记地址的（不进仓库、没有标准答案）

都是厂家版权文件，页面和文件里没有允许转存的许可。

| 设备 | 文件 | 地址 | 备注 |
|---|---|---|---|
| 电表 | Eastron SDM630MCT-ML Protocol V1.2（PDF 14 页） | https://res.cloudinary.com/fastron-electronics/image/upload/v1625457388/Eastron%20Europe/SDM630MCT-ML_Protocol_V1.2.pdf | Eastron 欧洲代理 Fastron 托管；sha256 c2acc13c… |
| 电表 | 正泰 DTSU666 使用说明书（PDF 113 页，多语种） | https://aiot.chint.com/upload/img/2025-11/6909a503b7a95.pdf | 厂家站；寄存器表在英文部分第 11–12 页；sha256 2883f07c… |
| 电表 | Schneider PM5100 / PM5300 Modbus 寄存器表 | https://www.se.com/ww/en/faqs/FA234017 （FAQ 页的附件） | 附件是 .xls（不在导入白名单，要另存成 xlsx）；未下载 |
| 冷机 | Daikin Applied ED 19111（WME 离心机 BACnet / Modbus 点表，PDF 38 页） | https://tahoeweb.daikinapplied.com/api/general/DownloadDocumentByName/media/ED19111.pdf | 厂家站；sha256 ddd21717… |
| 冷机 | Vertiv CoolLoop 螺杆冷机通讯点表（PDF 92 页、9 MB） | https://www.vertiv.com/4aad3b/globalassets/shared/80340-coolloop-chiller-screw-communication-rev-a_10-25.pdf | 厂家站；要圈页码；sha256 2194ecf2… |
| 温控器 | Autonics TK 系列通讯手册（PDF 42 页） | https://cdn.automationdirect.com/static/manuals/autonics/autonicstkcommunicationsmanual.pdf | 代理商 AutomationDirect 托管；sha256 76c23134… |
| 温控器 | Autonics TM 系列通讯手册（PDF 70 页） | https://cdn.automationdirect.com/static/manuals/autonics/tmseriescommmanual.pdf | 同上；sha256 ae011d84… |
| 温控器 | Omron E5□C-T 通讯手册 H186（PDF 186 页） | https://files.omron.eu/downloads/latest/manual/en/h186_e5_c-t_digital_temperature_controllers_communications_manual_en.pdf | 厂家站；PDF 设了权限加密，导入会按「PDF 加密」拒收 |
| 机柜空调 | Seifert RDTG2001 标准 Modbus 表（PDF 10 页） | https://cdn.automationdirect.com/static/manuals/seifertac/modbustable.pdf | AutomationDirect 托管；sha256 ffaf4a7b… |

空压机：没找到厂家自己网站上公开的 Modbus 点表（Atlas Copco、英格索兰等只见于 Scribd 和手册聚合站的转贴），首期缺这一类。
