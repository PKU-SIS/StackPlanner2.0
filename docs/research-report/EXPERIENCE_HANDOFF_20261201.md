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

## 普通非报告任务实测（02:25 UTC）

- 执行者：Codex 通过 Playwright 操作本实例真实页面；不是模拟 API。新会话输入固定原文：`帮我完整介绍python`。会话地址：`http://123.59.6.243:2127/workspace/chats/cc4fc54d-6e10-4262-aba6-8d03f7f6e11e`，run ID：`b6da64d3-b672-47a7-a954-dd56fc777666`。
- 发送后约 2.6 秒，页面跳转到该会话，显示 `RECALL_MEMORY` 步骤和 `Thinking...`；[发送后截图](experience-20261201-python-submitted.png)。浏览器请求 `/runs/stream` 返回 200。随后后端记录 `success`，创建时间 `02:25:49.361300+00:00`，更新时间 `02:26:15.159367+00:00`，约 25.8 秒。
- 再次打开同一 URL 后，页面可见完整中文答复，包括语言概念/基础、标准库和第三方库、应用、优势和局限、学习路线、词频示例代码；[刷新后截图](experience-20261201-python-final.png)。该截图的无头浏览器缺中文字形，画面中部分汉字呈方框；从 DOM 读取的正文为正常中文。页面保留用户原文和答复，没有刷新丢失。
- 后端 `/runs` 记录 `assistant_id=stackplanner`，模型调用 2 次，输入 25,239、输出 3,591、合计 28,830 tokens（页面四舍五入显示 28.8K）；其中 `lead_agent_tokens=26,014`、`subagent_tokens=2,816`。事件流实际子角色仅 `memory_recaller`；未见 Outline、Researcher、Writer。页面未显示报告状态、继续报告控件或 Writer 进度；`/report-view` 返回 `report_view=null`，`/workspace-changes` 显示 `available=false`、新增/修改/删除均为 0。这符合普通问答不生成报告文件的预期。
- 体验观察：对一条简短说明请求仍出现记忆检索步骤和约 28.8K tokens；这属于可记录的开销现象，单次试验不能据此判断回归。真实从零生成报告、连续改稿、下载的第一项核心流程仍待执行。

## 从零生成、两次改稿、刷新与下载实测（08:39–09:04 UTC）

本节更新上述“尚未执行”的阶段性状态。执行者为 Codex，经 Playwright 操作 **本实例的真实页面**；页面请求进入本地 Gateway，模型调用进入配置的 DeepSeek 官方 API。两次局部修改使用 `prompt-precision-20261125/REQUESTS.json` 的第 2、3 轮原文；首轮使用同文件第 1 轮原文。测试会话：`http://123.59.6.243:2127/workspace/chats/e3a4520f-ec82-4a92-9944-24ff8388fdda`。

页面过程截图：[首轮提交](experience-20261201-fresh-report-start.png)、[第一次改稿提交](experience-20261201-edit1-start.png)、[第二次改稿提交](experience-20261201-edit2-start.png)。这些是各轮刚提交时的运行态，最终状态以下面的交付与刷新截图为准。

首次首轮试次在另一新会话 `2cbef604-8e72-43ff-b9ce-3e3b59da6e09` 中于 08:39:30 UTC 启动，Researcher 的默认 DDGS 多站点搜索频繁超时，Jina 抓取也连续 ConnectTimeout；约 8 分 51 秒仍无可用来源，遂通过原生 cancel API 停止。该 run `4a25322e-1200-4e1e-b50e-931bd5af4c9a` 保留 `interrupted`，输入 137,090、输出 4,924、合计 142,014 tokens；角色为 Central、memory_recaller、Researcher。该次没有交付版本，不能拿它当成功首轮。修复仅在本实例被忽略的 `config.yaml`：将 DDGS 搜索后端限定为 `yandex`，网页抓取改为项目已有的 `direct_fetch`；单独工具检查得到 5 条搜索结果，并成功抓取公开网页。没有改公共执行器或默认首轮提示。新会话复测保留原题面。

| 轮次 | run / 结果 | 实际耗时 | 输入 / 输出 / 总 tokens | 原生报告与页面 |
| --- | --- | ---: | ---: | --- |
| 从零生成 | `4f0e4f01-fc3d-4f4f-a004-7224b0411784` / `success` | 572.306 秒 | 2,025,386 / 112,012 / 2,137,398 | `r1/final/report-1.md`，`delivered`；Researcher×2、Outline×3、Writer×11，另有 memory_recaller |
| 局部改稿一 | `a0d322ef-a400-4e19-8d65-170a598e0cea` / `success` | 30.591 秒 | 58,440 / 4,314 / 62,754 | `t0002` accepted，原生 `r2/final/report-2.md`；Central→Writer，无新检索 |
| 局部改稿二 | `a7f13b50-c80b-4aa1-b734-5aa2f00eaf19` / `success` | 29.111 秒 | 47,425 / 4,407 / 51,832 | `t0003` accepted，原生 `r3/final/report-3.md`；Central→Writer，无新检索 |

首轮实测页面先显示运行中，研究和 Outline 后显示 11 个 Writer 节点，最终 11/11 完成、报告状态 `delivered`；[首轮交付截图](experience-20261201-report1-delivered.png)。首轮终稿为 45,947 字节、18,897 Unicode 字符；这里的字符数不等同于严格中文“字数”验收。首次页面的文件变化区仍可看到不少 `outputs/sp/...` 明细，作为后续 UI 体验问题记录，不在本阶段按截图直接认定改稿范围。

改稿一只在“退出迁移与验收”中插入【迁移演练建议】段；改稿二只在该段之后插入【交接复核建议】段。两个版本的按行统一 diff 各只有一个插入操作、没有删除或替换，范围外行完全一致；[实际 diff](experience-20261201-report-diffs.patch)。第二段含标记共 179 字符、标记后 171 字符，落在请求的约 120–180 字范围；两段各只出现一次，没有新增标题或列表。此处只验证本轮文字与范围保持，不把报告中的来源事实视作已独立核准。

| 版本 | 最终文件 SHA-256 | 标记状态 |
| --- | --- | --- |
| `t0001` / r1 | `056722eaa4136aa7c3e755203f94b0b72e396d4ea98593d076a11316ecb9a92a` | 两个标记均无 |
| `t0002` / r2 | `509b14b467c9c720104ba29cb652c02d7a590acf445ead2ef6a22fed37aa60d8` | 演练标记一次 |
| `t0003` / r3 | `4133be62e72582413d30f54311f8b3f492effe70177b9cff8c78d76d690ff99b` | 两个标记各一次 |

修改后重新打开会话并刷新，页面仍显示报告 `delivered`、`Current version 3`、`New version delivered`；[刷新截图](experience-20261201-report3-refresh.png)。页面只有一个 `report-3.md` 最终报告卡。点击这张卡上的 **Download**，浏览器下载文件名 `report-3.md`、大小 48,427 字节，下载 SHA 与 `r3/final/report-3.md` 完全一致。下载副本放在本目录被 Git 忽略的 `backend/.deer-flow/validation-download/report-3.md`。历史 r1/r2 终稿 SHA 在第三轮后仍与表中一致，版本索引 head 为 `t0003`。

这条链路是一次搜索工具配置修复后重开新会话的复测，首遍失败已保留；它验证了当前任务的生成、两次局部修改、刷新、重开和下载，并不表示所有多轮场景或 UI 问题已通过。

## 公网登录修复（2026-12-02）

用户从 `http://123.59.6.243:2127/login` 无法登录时，服务和历史报告仍在。浏览器复现：同一管理员凭据在 `127.0.0.1:2127` 登录 API 返回 200，在公网地址点击 Sign In 只跳到 `/login?`，没有发送登录 API。公网页面的 React 没有挂载；Next.js 前端日志明确报 `Blocked cross-origin request to Next.js dev resource /_next/webpack-hmr from "123.59.6.243"`。`frontend/next.config.js` 的 `allowedDevOrigins` 只包含旧主机 `123.59.6.244`，没有当前主机。

只在 `allowedDevOrigins` 增加 `123.59.6.243`；Next.js 检测配置变化后自行重启。使用无旧会话的浏览器从公网地址重新登录，`/api/v1/auth/login/local` 返回 200，进入工作区；随后打开并刷新原报告会话，仍显示 `delivered`、`Current version 3`，没有页面脚本错误。[修复后页面](experience-20261202-public-login-fixed.png)。`pnpm check` 通过。没有新建管理员、清空数据库或重跑报告。
