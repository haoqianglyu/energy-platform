# 点表导入评测集来源（P2-29b-2，问题 N11）

`eval/` 里的文件是网上公开的厂家点表，每份配一个同名的 `.gold.json` 人工标准答案，`scripts/profile-eval.py` 用它们算各类格子的准确率。
本目录其余文件（`points.*`、`bad.xlsx`、加密 / 超页数 PDF）是 P2-28b 自己生成的抽取夹具，不属于评测集；`LICENSES/` 是进仓库文件的许可原文。

现在共 12 份：4 份许可允许转存的原件进仓库（都是 xlsx），8 份厂家版权 PDF 只提交标准答案，原件放本地。

收录口径：许可明确允许转存的，原件和标准答案都进仓库。厂家版权文件**原件不进仓库**，只提交我们自己做的标准答案
（gold 里 `"local": true`，带原件的 sha256）。要跑评测时按下面的地址下载，改成表里的文件名，放进 `local/`（已 gitignore），
再跑 `scripts/profile-eval.py --real`；没放的会跳过并列出来，内容和 sha256 对不上的会报错。

## 进仓库的（有标准答案）

| 文件 | 设备 | 厂家 / 来源 | 许可 |
|---|---|---|---|
| `eval/victron-grid.xlsx` | 电网电表（三相） | Victron Energy，[dbus_modbustcp](https://github.com/victronenergy/dbus_modbustcp) 仓库的 `CCGX-Modbus-TCP-register-list.xlsx`（提交 744e228，sha256 a72cf4a7…），节选 | MIT，全文 `LICENSES/MIT-victronenergy-dbus_modbustcp.txt` |
| `eval/victron-pvinverter.xlsx` | 光伏逆变器 | 同上 | MIT |
| `eval/victron-temperature.xlsx` | 温湿度传感器 | 同上 | MIT |
| `eval/sunspec-103.xlsx` | 三相逆变器（SunSpec 标准模型 103） | SunSpec Alliance，[sunspec/models](https://github.com/sunspec/models) 的 `models_workbook.xlsx`（提交 d11009f，sha256 e500daef…），已改动，见下 | Apache-2.0，全文 `LICENSES/Apache-2.0.txt` |

Victron 三份是原表的节选（改动过，MIT 允许）：只留「Field list」工作表的第 1–2 行（说明和表头）和 `dbus-service-name` 分别是
`com.victronenergy.grid` / `.pvinverter` / `.temperature` 的行，前 10 列单元格的值原样照抄，没改字。节选是为了一份一类设备、
真模型跑一次几毛钱以内。

`sunspec-103.xlsx` 的改动说明（Apache-2.0 第 4(b) 条）：由 SunSpec Alliance 的 `models_workbook.xlsx` 改成，**已删去其余工作表**，
只留「103」一张（单元格内容未改），文件从 505 KB 缩到 11 KB。

## 原件只放本地的（标准答案在 `eval/`）

都是厂家版权文件，页面和文件里没有允许转存的许可。首批下载于 2026-12-11，12-15 重新下载核对过 sha256；后两份下载于 2026-12-15。

| 放进 `local/` 的文件名 | 设备 | 原件 | 评的页 | 地址 |
|---|---|---|---|---|
| `eastron-sdm630mct.pdf` | 三相电表 | Eastron SDM630MCT-ML Protocol V1.2 | 1–2 | https://res.cloudinary.com/fastron-electronics/image/upload/v1625457388/Eastron%20Europe/SDM630MCT-ML_Protocol_V1.2.pdf |
| `abb-bm300.pdf` | 三相电表（中文） | ABB BM300 说明书 1SXF470007M2001 RevB | 26–28 | https://library.e.abb.com/public/57ccb939f5dc4575ae6a597c01502d21/BM300_Manual_ZH_1SXF470007M2001_RevB.pdf |
| `daikin-wme.pdf` | 离心冷机 | Daikin Applied ED 19111 | 17–18、22 | https://tahoeweb.daikinapplied.com/api/general/DownloadDocumentByName/media/ED19111.pdf |
| `vertiv-coolloop.pdf` | 螺杆冷机 | Vertiv CoolLoop 通讯点表 Rev A | 21、24 | https://www.vertiv.com/4aad3b/globalassets/shared/80340-coolloop-chiller-screw-communication-rev-a_10-25.pdf |
| `autonics-tk.pdf` | 温控器 | Autonics TK 系列通讯手册 | 25–26 | https://cdn.automationdirect.com/static/manuals/autonics/autonicstkcommunicationsmanual.pdf |
| `autonics-tm.pdf` | 多路温控器 | Autonics TM 系列通讯手册 | 40 | https://cdn.automationdirect.com/static/manuals/autonics/tmseriescommmanual.pdf |
| `seifert-rdtg2001.pdf` | 机柜空调 | Seifert RDTG2001 标准 Modbus 表 | 2 | https://cdn.automationdirect.com/static/manuals/seifertac/modbustable.pdf |
| `east-crac.pdf` | 机房空调（中文） | 易事特 Modbus 通讯协议规格书 Ver10 | 48 | https://support.sundray.com.cn/supportFile/getFile/cd79031d1ae34a51b2fc5ece5da83d1b3740 |

标准答案只评上表写的页。原文没写清的格子不评（`"*"`）。

## 试过、没收的

| 设备 | 文件 | 为什么 |
|---|---|---|
| 电表 | 正泰 DTSU666 使用说明书（PDF 113 页），https://aiot.chint.com/upload/img/2025-11/6909a503b7a95.pdf | 抽出的文字里没有寄存器表 |
| 电表 | Schneider PM5100 / PM5300 寄存器表，https://www.se.com/ww/en/faqs/FA234017 | 附件是 .xls，不在导入白名单；未下载 |
| 温控器 | Omron E5□C-T 通讯手册 H186，https://files.omron.eu/downloads/latest/manual/en/h186_e5_c-t_digital_temperature_controllers_communications_manual_en.pdf | PDF 设了权限加密，导入会拒收 |

空压机：没找到厂家自己网站上公开的 Modbus 点表，还缺这一类。
