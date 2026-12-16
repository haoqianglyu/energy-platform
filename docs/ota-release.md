# 网关程序发布手册

发一个版本分五步：改版本号 → 打标签 → 等 CI 打包 → 在自己电脑上核对并签名 → 在管理平台上传。真正升级网关是另一件事，在「网关升级」里建任务。

CI 和服务器上都没有发布私钥。就算两边都被攻破，远程升级也不会装没签过的程序。手工装机不一样：装机脚本和初始公钥不受签名保护，只能用签名前核对过的那一份（见「每次发版」第 6 步）。

## 只做一次：生成钥匙

在负责人自己的电脑上做，别人代不了。先装工具：`brew install age gh`，Python 装 `pip install -r requirements-gateway.txt`。

1. 生成主钥匙，口令按提示输两遍，不要留空：`scripts/ota-release.py keygen ~/ota-main.age`
2. 马上试一次能不能解开：`age -d ~/ota-main.age | scripts/ota-release.py pub`，公钥要和上一步打印的一样。
3. 备用钥匙同样做一遍：`scripts/ota-release.py keygen ~/ota-spare.age`，也试一次。
4. 两个 `.age` 文件拷到一只 U 盘，和电脑放在不同的地方。确认 U 盘上的能解开以后，把电脑上的 `ota-spare.age` 删掉。
5. 口令和恢复方法写在纸上，放在第三个地方，不和 U 盘放一起。
6. 在 GitHub 仓库设置里加一条标签规则：`gateway-v*` 只许管理员建和改。能推标签的人可以连工作流一起改，CI 的检查拦不住他；签名前的核对拦得住，这条是多一道。
7. 把两个**公钥**填进 `config/ota-release-keys.json`，走 PR 合并：

   ```json
   {"seq": 1, "release": ["主公钥", "备用公钥"]}
   ```

私钥不发给任何人，不放服务器、网盘、GitHub、聊天记录。`.age` 文件也不要进仓库。

公钥合并、平台部署以后，才能给真网关装带远程升级的程序：网关的初始信任就是这个文件。

## 每次发版

1. **改版本号**：`newco/gateway.py` 的 `VERSION`，走 PR 合并到 main。改了缓存库格式的，看设计文档 8.2，要分两个版本发。
2. **打标签**：

   ```bash
   git fetch origin && git tag gateway-v0.4.1 origin/main && git push origin gateway-v0.4.1
   ```

3. **等 CI**：Actions 里的「OTA release」跑完（约 10 分钟），Releases 里多一个草稿。标签不在 main 上、和 `VERSION` 对不上、检查没过的，都不会有草稿。
4. **核对并签名**：

   ```bash
   REL=$(mktemp -d) && gh release download gateway-v0.4.1 --dir "$REL" && echo "$REL"
   git fetch origin --tags && age -d ~/ota-main.age | scripts/ota-release.py sign --dir "$REL" --tag gateway-v0.4.1 \
     --rollback-floor 0.4.0 --min-from 0.4.0
   ```

   脚本先看标签是不是在 origin/main 上，再从本机 git 的同一个标签重打一遍，解开以后和 CI 的逐字节一样才签；`install.sh`、`guard.sh`、`gwinstall_cfg.py`、`ota-release-keys.json` 也和标签里的逐字节比。**报「不一样」就停下来查，不要绕过。**

   | 参数 | 怎么填 |
   |---|---|
   | `--rollback-floor` | 装了这个版本以后，网关最低还能装回哪个版本。平时照抄上一版的；某个旧版本有安全问题时，提到它上面。**只升不降，网关确认以后改不回来** |
   | `--min-from` | 不低于这个版本的网关才能直接升上来。平时照抄上一版的 |

5. **上传**：管理平台 → 网关升级 → 版本 → 上传版本，把 `release-0.4.1.json` 和两个 `.tar.gz` 一起选上。显示「可以升级」就好了。
6. **先试再铺开**：先给实验台网关升，没问题再建大范围的任务。签好的清单也挂到 Release 上再发布，留个底：

   ```bash
   gh release upload gateway-v0.4.1 "$REL/release-0.4.1.json" && gh release edit gateway-v0.4.1 --draft=false
   ```

   **现场手工装机用 `$REL` 里刚核对过的这一份，整个目录拷走，不要从 Release 重新下载**：发布以后附件仍可能被换掉。`$REL` 没了，就重新下载、再跑一遍第 4 步的 `sign`，它通过了才能用。

版本号用过就不能再用。签错了、传错了：在平台下架，改成下一个版本号重新发。

## 升级进行中要知道的

- **不要在升级进行中关网关上的远程升级开关（`ota.enabled`）。** 下载时关，约 8.5 分钟后这次升级记为失败，不是暂停；试运行时关，约 8.5 分钟后退回旧版本。要停就在平台取消任务。
- 平台的 `GATEWAY_OTA` 关掉以后不再发新指令，网关还没接的会撤回；网关已经在做的会自己走完。
- 下架一个版本会让用它的任务自动暂停，已经发出去的会接着升完。
- 试运行没过、断电、新程序起不来，网关都会自己退回旧版本，不用登录处理。

## 换钥匙、丢钥匙

| 情况 | 怎么做 |
|---|---|
| 正常换 | 先发一个过渡版本：`config/ota-release-keys.json` 里写「旧 + 新 + 备用」，`seq` 加一，用**旧**钥匙签。全部网关升到它以后，再把旧的去掉、`seq` 再加一，之后用新钥匙签。过渡版本别下架，长期离线的网关回来要先装它 |
| 主钥匙丢了或可能泄露 | 用**备用**钥匙签一个新版本：公钥里去掉主钥匙、换上新生成的，`seq` 加一，`--rollback-floor` 填这个新版本自己，尽快升完所有网关 |
| 两把都没了 | 远程没有办法。重新生成，逐台到现场执行 `install.sh --reset-ota-trust` |
