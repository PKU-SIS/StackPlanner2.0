# 报告差异卡真实多轮检查（2026-12-08）

在自己的 checkout 用本地 Gateway 创建独立会话 `report-hardfix-20261208-9bbd9eca`。通过原生快照导入原会话前三个已接受版本，以 `REQUESTS.json` 第 4、5 轮固定请求连续改稿；没有修改原会话。第 4 轮原始输入副本在 `local-storage/runs/report-expanded-20261206/p4.txt`，第 5 轮输入来自 `docs/research-report/prompt-precision-20261125/REQUESTS.json`。原始运行结果和审计放在 `local-storage/runs/report-diff-ui-smoke-20261208/`。

| 轮次 | 原生结果 | 正文差异 | 页面检查 |
| --- | --- | --- | --- |
| t0004，精简【迁移演练建议】为三条 | accepted，13.4 秒、47,648 token；只改 n12，旧 SHA 保留 | 相对 t0003：删除 1 行、新增 5 行 | 差异卡在本轮回复下；420px 视口中差异区 330px，`scrollWidth=330`；红 1 行、绿 5 行。刷新后数值相同。 |
| t0005，只删【交接复核建议】段 | accepted，10.0 秒、50,649 token；两个版本快照均通过 `verify` | 相对 t0004：删除 2 行、新增 0 行 | 同一聊天中另有 t0005 差异卡；330px 区域的 `scrollWidth=330`，红 2 行、绿 0 行；刷新后两张卡仍在。 |

这次浏览器检查使用 Playwright 登录本地开发实例并读取真实会话页面；页面入口为 `http://123.59.6.243:2127/workspace/chats/report-hardfix-20261208-9bbd9eca`。验证的是原生交付、按轮版本绑定、颜色和窄屏换行；不把红绿行数当作报告语义质量评分。
