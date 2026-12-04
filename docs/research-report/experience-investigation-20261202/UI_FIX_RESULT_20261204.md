# 报告页面修复与四轮回归（2026-12-04）

工作分支 `feature/report-experience`，实例入口 `http://123.59.6.243:2127`。本次只改本 checkout 的报告页面展示及只读报告状态投影；真实测试使用原先独立的结构会话 `report-structure-20261202-dc0ad7b2`，保留原有失败试次和旧版本。没有推送、合并或部署。后续排查发现本实例原先省略 `run_events`，因此使用默认内存事件存储；本 checkout 的 Git 忽略 `config.yaml` 已设为 `run_events.backend: db`，用于保留新 run 的文件变更和执行轨迹。旧 run 的内存事件已丢失，无法补回。

## 修改了什么

| 已复现现象 | 改动 | 验证 |
| --- | --- | --- |
| 首轮 `47` 个保存文件、`+16014/-0` 直接铺满聊天 | 报告文件折叠条件纳入同轮 `outputs/sp/outline/` 与 `outputs/sp/research_observation/`，但必须同时有 `outputs/report/` 或 `outputs/report_dialogue/`，避免把普通 SP 文件误当报告。卡片明确说明文件数包含版本副本，不等于正文改动处数。 | `report-dialogue.spec.ts` 用包含这两类路径的首轮样本验证默认折叠；普通代码/报告混合文件仍由 `workspace-changes.spec.ts` 验证普通预览。真实后续改稿截图显示折叠卡。 |
| 折叠文件卡相似、当前报告和正文位置难找 | `/report-dialogue` 只读投影从**已接受的当前版本**读取终稿虚拟路径，并与该版本的父版按 canonical 草稿 SHA 和章节树比较，返回改动章节名称。页底显示当前版本的准确终稿文件名、直接下载按钮和改动章节概览。失败轮仍指向旧成功版。 | 结构会话原 C5 失败后显示当前版本 5、`report-5.md`；新改稿后显示版本 6/7、`report-6.md`/`report-7.md` 和 2.2；实际点击下载 `report-7.md` SHA 与当前终稿相同。 |
| 导入基线的空聊天可能出现继承的 `Chapter writing · 11/11` | 消息列表没有当前 human 消息时把 Writer 面板的 run 过滤设为空，避免投影旧 run 的进度。 | 模拟已导入报告且消息为空的 Playwright 页面检查通过，继承节点存在于接口但面板不显示；没有再创建新的真实导入会话。 |
| 聊天尾部 `Total` 容易被理解成整轮 token | 在可见消息汇总旁明确标注“仅统计可见消息；子智能体用量见顶部统计”。 | 新两轮的页面截图可见口径提示；数据库整轮 token 仍以 run 统计为准。 |
| 折叠的报告任务组看不出实际调用了谁 | 在报告任务组摘要中按已记录的子任务显示 Writer、Outline、Researcher、GitAgent 角色；同组重复角色只显示一次。 | 模拟 Writer → Researcher 委派的 Playwright 用例通过；真实结构会话刷新后可见 Outline 和 Writer 角色摘要。 |

当前版本的“改动章节”是**节点级概览**，可说明哪节的 canonical 草稿或标题变了；它不声称给出段落级 diff。详细文件清单仍在 `View changes` 中。已有历史终稿卡继续作为旧版入口；页底按钮指向当前接受版。

## 真实多轮回归

会话：[打开测试页面](http://123.59.6.243:2127/workspace/chats/report-structure-20261202-dc0ad7b2)。测试前活动版本为 t0005/r7，对应 `report-5.md`，SHA-256 `312d4ec56652459b1206f17a635724a3a64084c3f1d8875bf69e5c197e83d8ce`。原 C5 失败轮 t0006 未进入版本 head。实际 Query、页面自动化结果和 SHA 另存于 [UI_SMOKE_RESULT.json](UI_SMOKE_RESULT.json)。

| 轮次 | 固定 Query | 实际结果 | 正文与版本核对 |
| --- | --- | --- | --- |
| 1 加一句 | 只在当前报告“维护与治理成本”2.2 的“作者判断（建议）”段落末尾，紧接现有“建议按季度复核治理能力的替代路径。”再增加一句“复核记录应注明责任人和下一次检查日期。”。其他正文、标题和引用原样保留，不检索。 | run `d4b68cfc-3cb1-4eb6-864c-332b66421fdc`，t0007/r9 accepted；页面约 10.6 秒；39,696 总 token；刷新后显示版本 6、`report-6.md`。 | r7→r9 只有 2.2 的一行增加指定句；仅 n7 canonical SHA 改。终稿 SHA `712d3006c0a6e7867718922972b2ee2885ce6df0f88c73c943ae814e6d9f2c8b`。 |
| 2 只删新增句 | 只删除上一轮新增的“复核记录应注明责任人和下一次检查日期。”这一句。保留“建议按季度复核治理能力的替代路径。”以及其他所有正文、标题和引用，不检索，不回退整个版本。 | run `af756ab4-a2f1-47a5-a4e8-9c10e2e499fa`，t0008/r10 accepted；页面约 10.5 秒；39,681 总 token；刷新后显示版本 7、`report-7.md`。 | r9→r10 只删除指定句，原有季度建议保留；仅 n7 canonical SHA 改。终稿 SHA 恢复为测试前值 `312d4ec56652459b1206f17a635724a3a64084c3f1d8875bf69e5c197e83d8ce`。这是新版本的局部删除，不是把版本 head 回退。 |
| 3 只读问答 | 只读问答：当前报告“维护与治理成本”2.2 的“作者判断（建议）”段最后一句是什么？请直接引用原文，不修改报告，不检索，不生成新版本。 | run `2b4f99f3-821d-4935-9aa6-cd9970b97e8f`，t0009 `read_only`；页面约 11.0 秒；75,971 总 token，子智能体 token 为 0。回答正确引用季度建议句。 | head/active 均保持 t0008/r10；`ReportTurnStore.verify()` 核查 t0007、t0008、t0009 有效。重新打开页面显示 `Answer archived; no new version`、版本 7、`report-7.md`。 |

前两轮均为 Central → Writer 一次，按本轮要求没有新检索；只读轮无子智能体 token。三轮均由本实例浏览器自动提交，用户本人未手动点击这三轮。测试脚本读取本地管理员凭据但没有记录或打印密码。原有用户上传 `report-1.md`、`report-2.md` 未改。

### 事件持久化补测

为核对**服务重启后的刷新**，在同一独立测试会话再提交一轮固定 Query：“只在当前报告‘维护与治理成本’2.2 的‘作者判断（建议）’段最后追加一句‘该复核记录由治理负责人归档。’。其他正文、标题和引用原样保留，不检索。”实际提交原文（中文双引号）保存在 [UI_SMOKE_RESULT.json](UI_SMOKE_RESULT.json)。run `30ec614b-6454-4004-bd36-55cabeaf23e8`、t0010/r11 accepted，页面约 13.3 秒、39,093 总 token。t0008/r10→t0010/r11 只在 2.2 增加该句，仅 n7 canonical SHA 改；新 `report-8.md` SHA-256 为 `1b49d8e851ab701f46a483f4ea05c37f0fd7fa64f14969b20ec534067c95e620`。

本地 SQLite 的该 run 保留 26 条事件，其中一条工作区变更事件。重启**本 checkout 的 Gateway** 后，`workspace-changes` 接口仍返回 `available=true`、200 条文件明细；浏览器重新打开会话，默认只显示一张 `Report files` 摘要卡，当前版本 8 和 `report-8.md` 下载入口仍在。截图：[重启后页面](ui-persistent-files-after-restart.png)。旧 run 的接口仍返回 `available=false`，原因是先前内存存储已随重载消失，而非本次 UI 折叠逻辑失效。

## 页面与测试证据

- [改稿第 1 轮刷新截图](ui-smoke-turn-1.png)、[第 2 轮刷新截图](ui-smoke-turn-2.png)、[只读后重新打开截图](ui-smoke-read-only.png)。截图环境缺中文字体，中文显示方框；英文状态、版本、文件名和文件卡仍可核对。
- [失败后修复页面截图](ui-after-structure.png)显示旧版保留且下载入口指向 `report-5.md`。实际点击当前报告按钮下载 `report-7.md`，SHA 与 r10 终稿一致。
- 后端 `test_sp_report_turns.py`：23 项通过；前端 `pnpm check` 通过，报告控件单元测试 3 项通过；Playwright `report-dialogue.spec.ts` 与 `workspace-changes.spec.ts` 合跑 6 项通过，包含空聊天继承进度和报告委派角色摘要用例。一次尝试将 mock E2E 指向有登录的真实 3201 端口，因 mock 测试没有登录而失败；改用测试配置自带的无认证服务后全部 6 项通过。另一次只读轮浏览器 `page.reload()` 等待 `load` 超时；重新打开同一页面后状态正确，未重发 Query。一次事件持久化补测在登录页等待跳转超时，未提交请求；改用同一账户通过登录 API 建立浏览器会话后只提交一次 t0010。
- 真实浏览器只读检查显示当前版本 8、`report-8.md` 下载按钮、一张默认折叠的 `Report files` 卡，并在任务组中显示 Outline 和 Writer；这次检查没有提交模型请求。

## 尚未解决的范围

正文概览只到章节/节点层级，尚无页面内逐段正文 diff。空聊天进度由模拟页面验证，真实新导入会话未补测。同一终稿重复卡、局部改稿**运行中**整篇进度、取消状态等之前未证实项目，本轮没有当作已修复。两条复杂新研究失败是 Writer 缺稿的后端任务问题，本轮没有改提示或后端执行器，也没有重新运行这些昂贵场景。既有旧 run 的工作区事件不能从原生报告文件重建为原始执行轨迹；本实例后续新 run 已启用持久化。
