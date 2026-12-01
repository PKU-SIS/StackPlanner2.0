# 独立接手检查记录（2026-12-01）

## 代码与环境

- GitHub API 确认 `feature/report-multiturn` 的 HEAD 为 `efebbfadd777de4977875afcf8e57569c98dbadc`。本机 Git HTTPS 拉取在 TLS 阶段失败，故从该 SHA 的 GitHub 源码归档建立 `/data1/lyx/StackPlanner2.0_multiturn`，本地分支为 `feature/report-experience`。本地首个提交 `e59e72b` 是归档快照，**不是**上游提交历史；恢复远端跟踪关系前不要从它推送或计算上游 diff。
- 后端使用本目录 `backend/.venv`（`uv sync --all-packages --offline`），前端使用本目录 `frontend/node_modules`（`pnpm install --offline --frozen-lockfile`）。示例配置复制到本目录的 `config.yaml` 和 `extensions_config.json`，未复制其他 checkout 的 `.env`。两份配置都被 Git 忽略。
- 使用 `PYTHONPATH="$PWD/backend/packages/harness:$PWD/backend" backend/.venv/bin/python -c 'import deerflow.sp.report.turns.adapter as a; print(a.__file__)'` 核对，实际导入路径为 `/data1/lyx/StackPlanner2.0_multiturn/backend/packages/harness/deerflow/sp/report/turns/adapter.py`。
- 示例配置的 `models` 为空，本进程没有可用的模型凭据环境变量。真实生成与改稿未启动，没有 token 或费用记录。首次启动创建了本实例管理员，凭据仅在被 Git 忽略且权限为 0600 的 `backend/.deer-flow/local-admin.json`；请勿提交该文件或浏览器会话文件。

## 已运行的页面

在本目录执行：

```bash
GATEWAY_PORT=8201 FRONTEND_PORT=3201 NGINX_PORT=2127 ./scripts/serve.sh --dev --skip-install
```

本次独立实例入口是 `http://localhost:2127`，新会话是 `http://localhost:2127/workspace/chats/new`。若在另一台电脑上访问，需将 `localhost` 换成这台开发服务器的可达地址，并确认端口转发。Gateway 为 8201，Next.js 为 3201，Nginx 为 2127；日志在本目录 `logs/{gateway,frontend,nginx}.log`。停止时在启动终端按 Ctrl+C。端口是本次运行选择，不是项目默认值；默认入口为 2026。

浏览器实测：`/` 与 `/setup` 返回 200；创建管理员后登录进入 `/workspace/chats/new`。页面显示新聊天输入框；刷新后仍在同一新会话页面，浏览器无失败请求。页面截图为 [新会话截图](experience-20261201-workspace.png)。本次尚无报告交付，故截图不能证明生成、改稿或下载通过。

打开方式：先从 `backend/.deer-flow/local-admin.json` 读取本实例账号密码，访问 `/login` 登录，再点 **New chat**。下面两轮应在第一轮原生交付后，在同一会话勾选 **Continue this report / 继续修改这份报告** 再输入；该勾选通过消息的 `additional_kwargs.report_dialogue` 绑定已接受报告，后端入口在 `turns/adapter.py`。首轮不要勾选或导入旧报告代替新建。

1. 首轮：`docs/research-report/prompt-precision-20261125/REQUESTS.json` 中 `turn_index=1` 的完整中文题面。从零生成《企业内部审批系统采用低代码平台的效率、维护成本与退出迁移评估》。成功标志是当前会话出现原生最终报告文件和交付状态，且下载正文与当前版本一致。
2. 改稿一：同一文件 `turn_index=2`，只补【迁移演练建议】一段。检查 `退出迁移与验收` 的目标段及其他章节，记录交付版本、正文 diff 和 SHA。
3. 改稿二：同一文件 `turn_index=3`，只新增【交接复核建议】一个自然段。检查原有【迁移演练建议】和范围外正文仍在。然后刷新、重新打开该会话、下载当前 Markdown，比较下载文件 SHA 与版本终稿 SHA。

上述三轮**尚未执行**。当前缺少独立可用的模型与检索配置，以及本会话对向真实模型服务发送该报告数据的明确授权。不要把示例配置或旧 Demo 的账号当作已具备这些条件。

## UI 现状与代码位置

当前 HEAD 已有报告文件折叠 `frontend/src/components/workspace/changes/workspace-change-badge.tsx`，子任务报告卡去重在 `frontend/src/components/workspace/messages/subtask-card.tsx` 和 `message-list.tsx`，局部 Writer 面板按本轮 run 过滤在 `report-writer-pipeline.tsx` 与 `core/tasks/pipeline.ts`，运行/交付状态在 `report-status.tsx` 和 `report-dialogue.tsx`。本次未取得真实报告页面，因此没有复现“文件明细刷屏、重复卡、整篇进度、状态不清楚”中的当前缺陷，也没有改动这些组件。测试通过只能说明固定模拟场景仍满足已有行为，不能代替真实页面验收。

## 已运行的验证

- 后端 fake-model 多轮组：`test_sp_report_writer_first.py`、`test_sp_report_turns.py`、`test_sp_report_turns_graph.py`、`test_sp_report_turns_executor.py`，57 项通过，10.36 秒；实际导入路径见上。
- 前端报告状态、文件折叠、Writer 面板和绑定单测：15 项通过。`pnpm check` 通过。
- Playwright `report-dialogue.spec.ts` 与 `workspace-changes.spec.ts`：4 项模拟数据用例通过。其独立构建的测试服务器对未模拟请求尝试连接默认 8001，日志出现 `ECONNREFUSED`；这些通过结果仅限于被模拟和断言的 UI 行为。

## 后续固定用例与验收口径

已有第 3–6 轮固定题面仍取 `prompt-precision-20261125/REQUESTS.json`，不得改写首遍失败记录。每轮记录原始 query、开始/结束时间、实际 Central/Outline/Researcher/Writer 轨迹、输入/输出 token、报告版本、正文统一 diff、目标段条数、范围外正文和旧版本文件 SHA。第 5 轮必须只删除【交接复核建议】；第 6 轮仍为三条“准备/执行/交接”，且不能恢复已删除段落。同一章的非目标文字也须逐段比较。只读/整版复用需确认无 Writer/Researcher 派发。现有 `report_pilot_entry.py::inspect_turn` 对旧题第 5/6 轮使用只读/ExactReuse 预期，不能作为这组题的评判器。

复杂场景的固定输入草案（须在有真实已接受基线后记录实际结果）：

| 场景 | 固定请求核心 | 必查证据 |
| --- | --- | --- |
| 复用资料补引用 | “仅在【迁移演练建议】中相关判断后补入已保存资料的引用，不检索；其他正文原样保留。” | 来源 ID 已在旧快照中，引用确实贴近对应判断；范围外 SHA 不变 |
| 新官方资料补证 | “在退出迁移风险处补入至少两份此前未收录的官方资料并据此修改该处判断；保留其他章节。” | Researcher 实际检索、保存新来源，来源在正文被引用并支持新判断 |
| 新增独立章节 | “在退出迁移与验收之后新增独立一级章节‘实施前决策清单’，只复用已存材料；原章节文字保留。” | Outline 树新增一级节点，最终标题位置正确，旧 canonical SHA 保持 |
| 删除章节后续改稿 | “删除独立一级章节‘实施前决策清单’，不回退其他修改；下一轮仅调整结论的一段。” | 树和终稿都删章，第二轮仍以正确新版本为基线 |
| 研究后调结构 | “补充至少两份新官方材料，重组退出迁移章节以区分资料判断和实施建议；其他章节保留。” | 新来源进入正文，Outline/Researcher 按需运行，非目标章节和同章保留段保持 |

这些是待执行请求，**不是**已观察到的角色轨迹或质量结果。历史报告快照不在 Git 中；若使用已有成稿加速测试，需取得独立、经过原生绑定校验的只读基线，不能把 Markdown 复制进目录当成已导入版本。

## 当日配置续查（02:21 UTC 后）

用户随后在本目录更新了被 Git 忽略的 `config.yaml` 和 `.env`。`config.yaml` 声明模型、沙箱及工具，`$LLM_MODEL_BASIC` 等值由进程启动时从 `.env` 加载。原 Gateway 在 `.env` 创建前启动，页面请求 `/api/models` 返回 503，日志给出 `Environment variable LLM_MODEL_BASIC not found`；同一新会话已有两次 `/runs/stream` 返回 503，均未进入报告生成。

核对变量名后，配置引用的 `LLM_MODEL_BASIC`、`LLM_BASE_URL`、`LLM_API_KEY2` 在本目录 `.env` 均有非空值；没有读取或记录密钥值。将 `.env` 权限收紧为 0600，仅重启本实例 Gateway（8201），`/api/models` 随后返回 200，列出 `deepseek-v4-flash`。使用仓库 `create_chat_model` 对无报告内容的短句“请只回复：连接成功”做一次实际模型连通测试，返回“连接成功”，输入 36、输出 23、总计 59 tokens。

这份精简 `config.yaml` 起初仅有文件读写工具。报告研究在 `sp/report/hooks.py` 明确要求 `web_fetch`；已按 `config.example.yaml` 为本地配置补入默认 `web_search`（DuckDuckGo）和 `web_fetch`（Jina），`AppConfig.from_file` 验证两个工具可解析。该配置仍被 Git 忽略，网页检索与完整报告流程尚未实际调用。之前“模型配置为空”的段落只描述首次启动状态；当前模型短请求已通过。
