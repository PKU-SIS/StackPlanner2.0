# StackPlanner 2.0 (SP2.0)

[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](./backend/pyproject.toml)
[![Node.js](https://img.shields.io/badge/Node.js-22%2B-339933?logo=node.js&logoColor=white)](./Makefile)
[![Runtime](https://img.shields.io/badge/runtime-DeerFlow%202.0-5B5BD6)](https://github.com/bytedance/deer-flow)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

StackPlanner 2.0 is a long-horizon agent harness that combines a planning-first
CentralAgent with DeerFlow 2.0's production runtime. The CentralAgent reasons in
an action space, maintains bounded task memory, delegates tool and Skill use to
scoped sub-agents, verifies artifacts, and can reflect, backtrack, replan,
summarize, or ask for human help before finishing.

SP2.0 是基于 DeerFlow 2.0 Runtime 构建的长时任务智能体框架。它保留
StackPlanner 的中枢规划、反思回退和记忆栈设计，同时复用 DeerFlow 的
Gateway、ThreadState、Checkpoint、Artifact、Sandbox、Subagent 与 Web UI。

> [!IMPORTANT]
> This repository is a research and engineering fork built on DeerFlow 2.0. It
> excludes project data, private experiment traces and hosted model keys.
> The CollusionAudit branch contains one owner-authorized shared RAGFlow credential
> in its handoff guide and sample env; configure model providers locally.

## 围串标审核交接入口（CollusionAudit）

专用 HTML 审核入口要求主控实际发起可用的控制动作。仅返回普通文字时在当前决策内最多提醒两次。报告写入后的阶段交接单独限制在 2,048 tokens 内，遇到重复生成或截断时可凭已核验的写入回执单独重试一次。报价校验按行列识别主体，近似值及归属不清的表述记录为提示。交付失败原因可在批次 index.html、status.json 及逐项 metrics.json 中查看。

见[完整中文交接手册](docs/COLLUSION_HANDOFF.md)：独立安装、显式PDF清单、每份PDF一个MinerU知识库、持久快照、可配置并发、逐规则HTML和完整轨迹/开销。当前围串标运行仅验证Qwen3.8-27B；所有角色关闭thinking，长期召回不调用模型，Central保留原生调度。仓库不附带任何已有项目原件、解析快照、结果或轨迹。

## Why SP2.0

SP2.0 separates **decision making** from **tool execution**:

- The CentralAgent selects actions and evaluates progress, but does not directly
  search the web, run shell commands, or manipulate files.
- Researcher, Coder, Reporter, Outline, Perception, and Memory Recaller
  specialists receive bounded contexts and role-specific tools.
- Central-to-specialist delegation uses an additive internal A2A envelope for
  task context, tool boundaries, acceptance criteria, observable results, and
  artifact references. Progress and terminal events share one task ID for
  tracing; ordinary tools remain available only to scoped specialists, and
  provider-private chain-of-thought is not part of the protocol.
- The Central control plane also has a bounded model-call recovery layer: a
  stalled first perception/planning request gets one lower-budget retry and,
  once per run, a synthetic `sp_think` checkpoint. This is separate from the
  outer graph watchdog and does not change the Central/tool boundary.
- Short-term task memory stores high-value control information; large research,
  reports, code, charts, and generated files live as versioned Artifacts.
- Human feedback is pinned at critical priority and survives ordinary context
  compaction.
- Partial or blocked sub-agent results cannot silently pass as completed work.

```mermaid
flowchart TD
    U[User request] --> G[Gateway / ThreadState / Checkpointer]
    G --> C[CentralAgent]
    C --> A{SP action}
    A -->|DELEGATE| S[Scoped specialist]
    A -->|REFLECT / BACKTRACK / REPLAN| C
    A -->|SUMMARIZE| M[TaskMemoryStack]
    A -->|ASK_HUMAN| H[Interrupt and resume]
    S --> T[Tools / Skills / Sandbox]
    T --> R[Observation + Artifact + Run events]
    R --> C
    A -->|FINISH with artifact gate| F[Final response]
```

## Core Capabilities

### Action-oriented CentralAgent

The planner combines continuous reasoning with explicit control actions:
`THINK`, `DELEGATE`, `RECALL_MEMORY`, `REFLECT`, `BACKTRACK`, `REPLAN`,
`SUMMARIZE`, `ASK_HUMAN`, and `FINISH`. Schemas, idempotency keys, run-local
guards, and completion gates provide deterministic safety without reducing every
task to a rigid workflow.

### Three-layer memory

| Layer      | Purpose                                                            | Implementation                                  |
| ---------- | ------------------------------------------------------------------ | ----------------------------------------------- |
| Short-term | Current decisions, observations, corrections, and feedback         | `TaskMemoryStack` + bounded prompt context      |
| Mid-term   | Subtask state, reports, code, files, versions, and recovery points | Artifact lineage + ThreadState + Checkpointer   |
| Long-term  | Cross-thread preferences and reusable experience                   | DeerFlow Memory + explicit recall + SOUL/Skills |

The summarizer compresses selected short-term stack entries rather than the
long-term memory store. Corrections can invalidate stale conclusions, and pinned
human feedback is protected from ordinary prune/condense operations.

### Delegation and recovery

- Independent specialist tasks may run concurrently with deterministic state
  merging and live progress/token reporting.
- Tool and Skill calls remain visible in the subtask timeline.
- Search has per-turn, parallel, duplicate, and repeated-failure budgets.
- Uploaded files are preferred over redundant network retrieval.
- Incomplete specialists receive bounded corrective attempts; unresolved gaps
  are surfaced instead of looping until the graph recursion limit.

### Evidence-grounded reports

Substantial reports can use an adaptive
Perception → Outline → Research/Implementation → Reporter flow. Reporter is a
synthesis-only specialist: it consumes materialized evidence, preserves sources
and pinned feedback, exposes missing evidence, and creates complete versioned
Markdown revisions. `FINISH` requires the exact current report Artifact rather
than a research note or an unregistered filesystem path.

### Artifacts, sandbox, and multimodal delivery

Generated code, websites, charts, images, video, reports, and multi-file bundles
are retained as run Artifacts with preview/download metadata. Coder specialists
can use scoped execution tools, while host bash remains disabled by default for
untrusted local runs. PDF/image perception and generated media depend on the
configured model/provider capabilities.

The optional `/workspace/debug` page also reports the observable stop reason and
last stage/action for interrupted or stalled runs. It does not expose provider-
private hidden chain-of-thought.

### Qwen and vLLM support

The custom vLLM adapter supports Qwen reasoning controls and recovers Qwen
`<tool_call>` blocks when a vLLM deployment does not expose them through the
standard OpenAI tool-call field. Deterministic tests cover streaming and
non-streaming action parsing.

## Repository Layout

| Path                                           | Contents                                                                           |
| ---------------------------------------------- | ---------------------------------------------------------------------------------- |
| `backend/packages/harness/deerflow/sp/`        | CentralAgent, action router, handlers, memory stack, context builder, and runtime  |
| `backend/packages/harness/deerflow/subagents/` | Specialist execution, limits, progress, and result normalization                   |
| `backend/app/gateway/`                         | Authentication, threads, runs, uploads, artifacts, and LangGraph-compatible routes |
| `frontend/`                                    | Next.js workspace, task timeline, artifacts, memory, and human interaction UI      |
| `skills/public/stackplanner-*`                 | Long-task and report synthesis workflows                                           |
| `backend/tests/` and `frontend/tests/`         | Runtime, memory, artifact, UI, and regression coverage                             |

## Project Status and Boundaries

- The primary report deliverable is Markdown; PDF/Word/PPT require a separate
  conversion or generation stage.
- Reporter cannot independently browse or execute code. Upstream specialists
  must materialize the required evidence and calculations.
- Long evidence bodies are bounded and may be marked as truncated.
- Long-term memory promotion is deliberately conservative; deployments should
  review their persistence and privacy policy before enabling automatic writes.
- Model behavior remains probabilistic even when artifact and action invariants
  are enforced in code.

The rest of this README documents setup and the inherited DeerFlow runtime
features used by SP2.0.

## One-Line Agent Setup

If you use Claude Code, Codex, Cursor, Windsurf, or another coding agent, you can hand it the setup instructions in one sentence:

```text
Help me clone StackPlanner2 if needed, then bootstrap it for local development by following the Quick Start section in this README.
```

That prompt is intended for coding agents. It tells the agent to clone the repo if needed, choose Docker when available, and stop with the exact next command plus any missing config the user still needs to provide.

## Quick Start

### Configuration

1. **Clone the StackPlanner2 repository**

   ```bash
   git clone https://github.com/PKU-SIS/StackPlanner2.git
   cd StackPlanner2
   ```

2. **Run the setup wizard**

   From the project root directory (`StackPlanner2/`), run:

   ```bash
   make setup
   ```

   This launches an interactive wizard that guides you through choosing an LLM provider, optional web search, and execution/safety preferences such as sandbox mode, bash access, and file-write tools. It generates a minimal `config.yaml` and writes your keys to `.env`. Takes about 2 minutes.

   The wizard also lets you configure an optional web search provider, or skip it for now.

   Run `make doctor` at any time to verify your setup and get actionable fix hints.
   If you are opening a GitHub issue about a local setup or runtime problem, run
   `make support-bundle`. The command prints reporter next steps, writes a
   `*-issue-summary.md` file to paste into the issue, a `*-issue-draft.md` file
   for AI-assisted issue filing, and an optional evidence zip under
   `.deer-flow/support-bundles/`. If an AI assistant files the issue, start from
   the draft and replace every REQUIRED placeholder instead of inventing missing
   facts. Attach the zip only if a maintainer asks for it, or if the summary
   alone is not enough. Maintainers and AI triage tools can start with
   `triage.json`; the bundle includes redacted diagnostics and file manifests
   only, and does not include `.env`, raw conversation messages, or user file
   contents.

   > **Advanced / manual configuration**: If you prefer to edit `config.yaml` directly, run `make config` instead to copy the full template. See `config.example.yaml` for the complete reference including CLI-backed providers (Codex CLI, Claude Code OAuth), OpenRouter, Responses API, and more.

   <details>
   <summary>Manual model configuration examples</summary>

   ```yaml
   models:
     - name: gpt-4o
       display_name: GPT-4o
       use: langchain_openai:ChatOpenAI
       model: gpt-4o
       api_key: $OPENAI_API_KEY

     - name: openrouter-gemini-2.5-flash
       display_name: Gemini 2.5 Flash (OpenRouter)
       use: langchain_openai:ChatOpenAI
       model: google/gemini-2.5-flash-preview
       api_key: $OPENROUTER_API_KEY
       base_url: https://openrouter.ai/api/v1

     - name: gpt-5-responses
       display_name: GPT-5 (Responses API)
       use: langchain_openai:ChatOpenAI
       model: gpt-5
       api_key: $OPENAI_API_KEY
       use_responses_api: true
       output_version: responses/v1

     - name: qwen3-32b-vllm
       display_name: Qwen3 32B (vLLM)
       use: deerflow.models.vllm_provider:VllmChatModel
       model: Qwen/Qwen3-32B
       api_key: $VLLM_API_KEY
       base_url: http://localhost:8000/v1
       supports_thinking: true
       when_thinking_enabled:
         extra_body:
           chat_template_kwargs:
             enable_thinking: true
   ```

   OpenRouter and similar OpenAI-compatible gateways should be configured with `langchain_openai:ChatOpenAI` plus `base_url`. If you prefer a provider-specific environment variable name, point `api_key` at that variable explicitly (for example `api_key: $OPENROUTER_API_KEY`).

   To route OpenAI models through `/v1/responses`, keep using `langchain_openai:ChatOpenAI` and set `use_responses_api: true` with `output_version: responses/v1`.

   For vLLM 0.19.0, use `deerflow.models.vllm_provider:VllmChatModel`. For Qwen-style reasoning models, DeerFlow toggles reasoning with `extra_body.chat_template_kwargs.enable_thinking` and preserves vLLM's non-standard `reasoning` field across multi-turn tool-call conversations. Legacy `thinking` configs are normalized automatically for backward compatibility. Reasoning models may also require the server to be started with `--reasoning-parser ...`. If your local vLLM deployment accepts any non-empty API key, you can still set `VLLM_API_KEY` to a placeholder value.

   CLI-backed provider examples:

   ```yaml
   models:
     - name: gpt-5.4
       display_name: GPT-5.4 (Codex CLI)
       use: deerflow.models.openai_codex_provider:CodexChatModel
       model: gpt-5.4
       supports_thinking: true
       supports_reasoning_effort: true

     - name: claude-sonnet-4.6
       display_name: Claude Sonnet 4.6 (Claude Code OAuth)
       use: deerflow.models.claude_provider:ClaudeChatModel
       model: claude-sonnet-4-6
       max_tokens: 4096
       supports_thinking: true
   ```

   - Codex CLI reads `~/.codex/auth.json`
   - Claude Code accepts `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_CREDENTIALS_PATH`, or `~/.claude/.credentials.json`
   - ACP agent entries are separate from model providers — if you configure `acp_agents.codex`, point it at a Codex ACP adapter such as `npx -y @zed-industries/codex-acp`
   - On macOS, export Claude Code auth explicitly if needed:

   ```bash
   eval "$(python3 scripts/export_claude_code_oauth.py --print-export)"
   ```

   API keys can also be set manually in `.env` (recommended) or exported in your shell:

   ```bash
   OPENAI_API_KEY=your-openai-api-key
   TAVILY_API_KEY=your-tavily-api-key
   ```

   </details>

### Running the Application

#### Deployment Sizing

Use the table below as a practical starting point when choosing how to run DeerFlow:

| Deployment target                        | Starting point                    | Recommended        | Notes                                                                                                      |
| ---------------------------------------- | --------------------------------- | ------------------ | ---------------------------------------------------------------------------------------------------------- |
| Local evaluation / `make dev`            | 4 vCPU, 8 GB RAM, 20 GB free SSD  | 8 vCPU, 16 GB RAM  | Good for one developer or one light session with hosted model APIs. `2 vCPU / 4 GB` is usually not enough. |
| Docker development / `make docker-start` | 4 vCPU, 8 GB RAM, 25 GB free SSD  | 8 vCPU, 16 GB RAM  | Image builds, bind mounts, and sandbox containers need more headroom than pure local dev.                  |
| Long-running server / `make up`          | 8 vCPU, 16 GB RAM, 40 GB free SSD | 16 vCPU, 32 GB RAM | Preferred for shared use, multi-agent runs, report generation, or heavier sandbox workloads.               |

- These numbers cover DeerFlow itself. If you also host a local LLM, size that service separately.
- Linux plus Docker is the recommended deployment target for a persistent server. macOS and Windows are best treated as development or evaluation environments.
- If CPU or memory usage stays pinned, reduce concurrent runs first, then move to the next sizing tier.

#### Option 1: Docker (Recommended)

**Development** (hot-reload, source mounts):

```bash
make docker-init    # Pull sandbox image (only once or when image updates)
make docker-start   # Start services (auto-detects sandbox mode from config.yaml)
```

`make docker-start` starts `provisioner` only when `config.yaml` uses provisioner mode (`sandbox.use: deerflow.community.aio_sandbox:AioSandboxProvider` with `provisioner_url`).

Docker builds use the upstream `uv` registry by default. If you need faster mirrors in restricted networks, export `UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple` and `NPM_REGISTRY=https://registry.npmmirror.com` before running `make docker-init` or `make docker-start`.

Backend processes automatically pick up `config.yaml` changes on the next config access, so model metadata updates do not require a manual restart during development.

> [!TIP]
> On Linux, if Docker-based commands fail with `permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock`, add your user to the `docker` group and re-login before retrying. See [CONTRIBUTING.md](CONTRIBUTING.md#linux-docker-daemon-permission-denied) for the full fix.

**Production** (builds images locally, mounts runtime config and data):

```bash
make up     # Build images and start all production services
make down   # Stop and remove containers
```

Access: http://localhost:2026

For persistent deployments, configure `database.backend` as `sqlite` or
`postgres`. The selected backend is shared by the LangGraph checkpointer,
LangGraph Store, and DeerFlow application data. The deprecated `checkpointer`
section, when present, overrides the first two for backward compatibility.

The unified nginx endpoint is same-origin by default and does not emit browser CORS headers. If you run a split-origin or port-forwarded browser client, set `GATEWAY_CORS_ORIGINS` to comma-separated exact origins such as `http://localhost:3000`; the Gateway then applies the CORS allowlist and matching CSRF origin checks.

> [!IMPORTANT]
> The Gateway still owns active run tasks in process, so production defaults to a single Gateway worker (`GATEWAY_WORKERS=1`). The Redis stream bridge (`stream_bridge.type: redis`) shares SSE delivery and `Last-Event-ID` replay across workers, with a rolling retained-buffer TTL (`stream_ttl_seconds`) as a cleanup safety net. It does not make run cancellation, request de-duplication, or IM channel state fully cross-worker by itself; use single-worker Gateway or explicit sticky routing/ownership before raising `GATEWAY_WORKERS`.

See [CONTRIBUTING.md](CONTRIBUTING.md) for detailed Docker development guide.

#### Option 2: Local Development

If you prefer running services locally:

Prerequisite: complete the "Configuration" steps above first (`make setup`). `make dev` requires a valid `config.yaml` in the project root. Set `DEER_FLOW_PROJECT_ROOT` to define that root explicitly, or `DEER_FLOW_CONFIG_PATH` to point at a specific config file. Runtime state defaults to `.deer-flow` under the project root and can be moved with `DEER_FLOW_HOME`; skills default to `skills/` under the project root and can be moved with `DEER_FLOW_SKILLS_PATH`. Run `make doctor` to verify your setup before starting.
On Windows, run the local development flow from Git Bash. Native `cmd.exe` and PowerShell shells are not supported for the bash-based service scripts, and WSL is not guaranteed because some scripts rely on Git for Windows utilities such as `cygpath`.

1. **Check prerequisites**:

   ```bash
   make check  # Verifies Node.js 22+, pnpm, uv, nginx
   ```

2. **Install dependencies**:

   ```bash
   make install  # Install backend + frontend dependencies + pre-commit hooks
   ```

3. **(Optional) Pre-pull sandbox image**:

   ```bash
   # Recommended if using Docker/Container-based sandbox
   make setup-sandbox
   ```

4. **(Optional) Load sample memory data for local review**:

   ```bash
   python scripts/load_memory_sample.py
   ```

   This copies the sample fixture into the default local runtime memory file so reviewers can immediately test `Settings > Memory`.
   See [backend/docs/MEMORY_SETTINGS_REVIEW.md](backend/docs/MEMORY_SETTINGS_REVIEW.md) for the shortest review flow.

5. **Start services**:

   ```bash
   make dev
   ```

6. **Access**: http://localhost:2026

#### Startup Modes

DeerFlow runs the agent runtime inside the Gateway API. Development mode enables hot-reload; production mode uses a pre-built frontend.

|          | **Local Foreground**                         | **Local Daemon**                                             | **Docker Dev**                                      | **Docker Prod**                     |
| -------- | -------------------------------------------- | ------------------------------------------------------------ | --------------------------------------------------- | ----------------------------------- |
| **Dev**  | `./scripts/serve.sh --dev`<br/>`make dev`    | `./scripts/serve.sh --dev --daemon`<br/>`make dev-daemon`    | `./scripts/docker.sh start`<br/>`make docker-start` | —                                   |
| **Prod** | `./scripts/serve.sh --prod`<br/>`make start` | `./scripts/serve.sh --prod --daemon`<br/>`make start-daemon` | —                                                   | `./scripts/deploy.sh`<br/>`make up` |

| Action      | Local                                       | Docker Dev                                        | Docker Prod                                |
| ----------- | ------------------------------------------- | ------------------------------------------------- | ------------------------------------------ |
| **Stop**    | `./scripts/serve.sh --stop`<br/>`make stop` | `./scripts/docker.sh stop`<br/>`make docker-stop` | `./scripts/deploy.sh down`<br/>`make down` |
| **Restart** | `./scripts/serve.sh --restart [flags]`      | `./scripts/docker.sh restart`                     | —                                          |

Gateway owns `/api/langgraph/*` and translates those public LangGraph-compatible paths to its native `/api/*` routers behind nginx.

#### Docker Production Deployment

`deploy.sh` supports building and starting separately:

```bash
# One-step (build + start)
deploy.sh

# Two-step (build once, start later)
deploy.sh build              # build all images
deploy.sh start              # start pre-built images

# Stop
deploy.sh down
```

### Advanced

#### Sandbox Mode

DeerFlow supports multiple sandbox execution modes:

- **Local Execution** (runs sandbox code directly on the host machine)
- **Docker Execution** (runs sandbox code in isolated Docker containers)
- **Docker Execution with Kubernetes** (runs sandbox code in Kubernetes pods via provisioner service)

For Docker development, service startup follows `config.yaml` sandbox mode. In Local/Docker modes, `provisioner` is not started.

See the [Sandbox Configuration Guide](backend/docs/CONFIGURATION.md#sandbox) to configure your preferred mode.

#### MCP Server

DeerFlow supports configurable MCP servers and skills to extend its capabilities.
For HTTP/SSE MCP servers, OAuth token flows are supported (`client_credentials`, `refresh_token`).
For stdio MCP servers, per-tool call timeouts can be configured with `tool_call_timeout`.
See the [MCP Server Guide](backend/docs/MCP_SERVER.md) for detailed instructions.

#### IM Channels

DeerFlow supports receiving tasks from messaging apps. Channels auto-start when configured — no public IP required for any of them.

DeerFlow can also expose user-owned IM channel connections in the workspace UI. When `channel_connections` is enabled, logged-in users can bind Telegram, Slack, Discord, Feishu/Lark, DingTalk, WeChat, or WeCom from the sidebar / Settings > Channels. It reuses the existing outbound `channels.*` transports, so no public IP or provider callback URL is required. Incoming IM messages then run under the connected DeerFlow user account. See [IM Channel Connections](backend/docs/IM_CHANNEL_CONNECTIONS.md) for setup and security notes.

| Channel       | Transport                    | Difficulty |
| ------------- | ---------------------------- | ---------- |
| Telegram      | Bot API (long-polling)       | Easy       |
| Slack         | Socket Mode                  | Moderate   |
| Feishu / Lark | WebSocket                    | Moderate   |
| WeChat        | Tencent iLink (long-polling) | Moderate   |
| WeCom         | WebSocket                    | Moderate   |
| DingTalk      | Stream Push (WebSocket)      | Moderate   |

**Configuration in `config.yaml`:**

```yaml
channels:
  # LangGraph-compatible Gateway API base URL (default: http://localhost:8001/api)
  langgraph_url: http://localhost:8001/api
  # Gateway API URL (default: http://localhost:8001)
  gateway_url: http://localhost:8001

  # Optional: global session defaults for all mobile channels
  session:
    assistant_id: lead_agent # or a custom agent name; custom agents are routed via lead_agent + agent_name
    config:
      recursion_limit: 100
    context:
      thinking_enabled: true
      is_plan_mode: false
      subagent_enabled: false

  feishu:
    enabled: true
    app_id: $FEISHU_APP_ID
    app_secret: $FEISHU_APP_SECRET
    # domain: https://open.feishu.cn       # China (default)
    # domain: https://open.larksuite.com   # International

  wecom:
    enabled: true
    bot_id: $WECOM_BOT_ID
    bot_secret: $WECOM_BOT_SECRET

  slack:
    enabled: true
    bot_token: $SLACK_BOT_TOKEN # xoxb-...
    app_token: $SLACK_APP_TOKEN # xapp-... (Socket Mode)
    allowed_users: [] # empty = allow all

  telegram:
    enabled: true
    bot_token: $TELEGRAM_BOT_TOKEN
    allowed_users: [] # empty = allow all

  wechat:
    enabled: false
    bot_token: $WECHAT_BOT_TOKEN
    ilink_bot_id: $WECHAT_ILINK_BOT_ID
    qrcode_login_enabled: true # optional: allow first-time QR bootstrap when bot_token is absent
    allowed_users: [] # empty = allow all
    polling_timeout: 35
    state_dir: ./.deer-flow/wechat/state
    max_inbound_image_bytes: 20971520
    max_outbound_image_bytes: 20971520
    max_inbound_file_bytes: 52428800
    max_outbound_file_bytes: 52428800

    # Optional: per-channel / per-user session settings
    session:
      assistant_id: mobile-agent # custom agent names are also supported here
      context:
        thinking_enabled: false
      users:
        "123456789":
          assistant_id: vip-agent
          config:
            recursion_limit: 150
          context:
            thinking_enabled: true
            subagent_enabled: true

  dingtalk:
    enabled: true
    client_id: $DINGTALK_CLIENT_ID # Client ID of your DingTalk application
    client_secret: $DINGTALK_CLIENT_SECRET # Client Secret of your DingTalk application
    allowed_users: [] # empty = allow all
    card_template_id: "" # Optional: AI Card template ID for streaming typewriter effect
```

Notes:

- `assistant_id: lead_agent` calls the default LangGraph assistant directly.
- If `assistant_id` is set to a custom agent name, DeerFlow still routes through `lead_agent` and injects that value as `agent_name`, so the custom agent's SOUL/config takes effect for IM channels.
- IM channel workers call Gateway's LangGraph-compatible API internally and automatically attach process-local internal auth plus the CSRF cookie/header pair required for thread and run creation.

Set the corresponding API keys in your `.env` file:

```bash
# Telegram
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrSTUvwxYZ

# Slack
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...

# Feishu / Lark
FEISHU_APP_ID=cli_xxxx
FEISHU_APP_SECRET=your_app_secret

# WeChat iLink
WECHAT_BOT_TOKEN=your_ilink_bot_token
WECHAT_ILINK_BOT_ID=your_ilink_bot_id

# WeCom
WECOM_BOT_ID=your_bot_id
WECOM_BOT_SECRET=your_bot_secret

# DingTalk
DINGTALK_CLIENT_ID=your_client_id
DINGTALK_CLIENT_SECRET=your_client_secret
```

**Telegram Setup**

1. Chat with [@BotFather](https://t.me/BotFather), send `/newbot`, and copy the HTTP API token.
2. Set `TELEGRAM_BOT_TOKEN` in `.env` and enable the channel in `config.yaml`.

**Slack Setup**

1. Create a Slack App at [api.slack.com/apps](https://api.slack.com/apps) → Create New App → From scratch.
2. Under **OAuth & Permissions**, add Bot Token Scopes: `app_mentions:read`, `chat:write`, `im:history`, `im:read`, `im:write`, `files:write`.
3. Enable **Socket Mode** → generate an App-Level Token (`xapp-…`) with `connections:write` scope.
4. Under **Event Subscriptions**, subscribe to bot events: `app_mention`, `message.im`.
5. Set `SLACK_BOT_TOKEN` and `SLACK_APP_TOKEN` in `.env` and enable the channel in `config.yaml`.

**Feishu / Lark Setup**

1. Create an app on [Feishu Open Platform](https://open.feishu.cn/) → enable **Bot** capability.
2. Add permissions: `im:message`, `im:message.p2p_msg:readonly`, `im:resource`.
3. Under **Events**, subscribe to `im.message.receive_v1` and select **Long Connection** mode.
4. Copy the App ID and App Secret. Set `FEISHU_APP_ID` and `FEISHU_APP_SECRET` in `.env` and enable the channel in `config.yaml`.

**WeChat Setup**

1. Enable the `wechat` channel in `config.yaml`.
2. Either set `WECHAT_BOT_TOKEN` in `.env`, or set `qrcode_login_enabled: true` for first-time QR bootstrap.
3. When `bot_token` is absent and QR bootstrap is enabled, watch backend logs for the QR content returned by iLink and complete the binding flow.
4. After the QR flow succeeds, DeerFlow persists the acquired token under `state_dir` for later restarts.
5. For Docker Compose deployments, keep `state_dir` on a persistent volume so the `get_updates_buf` cursor and saved auth state survive restarts.

**WeCom Setup**

1. Create a bot on the WeCom AI Bot platform and obtain the `bot_id` and `bot_secret`.
2. Enable `channels.wecom` in `config.yaml` and fill in `bot_id` / `bot_secret`.
3. Set `WECOM_BOT_ID` and `WECOM_BOT_SECRET` in `.env`.
4. Make sure backend dependencies include `wecom-aibot-python-sdk`. The channel uses a WebSocket long connection and does not require a public callback URL.
5. The current integration supports inbound text, image, and file messages. Final images/files generated by the agent are also sent back to the WeCom conversation.

**DingTalk Setup**

1. Create a DingTalk application in the [DingTalk Developer Console](https://open.dingtalk.com/) and enable **Robot** capability.
2. Set the message receiving mode to **Stream Mode** in the robot configuration page.
3. Copy the `Client ID` and `Client Secret`, set `DINGTALK_CLIENT_ID` and `DINGTALK_CLIENT_SECRET` in `.env`, and enable the channel in `config.yaml`.
4. _(Optional)_ To enable streaming AI Card replies (typewriter effect), create an **AI Card** template on the [DingTalk Card Platform](https://open.dingtalk.com/document/dingstart/typewriter-effect-streaming-ai-card), then set `card_template_id` in `config.yaml` to the template ID. You also need to apply for the `Card.Streaming.Write` and `Card.Instance.Write` permissions.

When DeerFlow runs in Docker Compose, IM channels execute inside the `gateway` container. In that case, do not point `channels.langgraph_url` or `channels.gateway_url` at `localhost`; use container service names such as `http://gateway:8001/api` and `http://gateway:8001`, or set `DEER_FLOW_CHANNELS_LANGGRAPH_URL` and `DEER_FLOW_CHANNELS_GATEWAY_URL`.

**Commands**

Once a channel is connected, you can interact with DeerFlow directly from the chat:

| Command   | Description              |
| --------- | ------------------------ |
| `/new`    | Start a new conversation |
| `/status` | Show current thread info |
| `/models` | List available models    |
| `/memory` | View memory              |
| `/help`   | Show help                |

> Messages without a command prefix are treated as regular chat — DeerFlow creates a thread and responds conversationally.

#### Request Trace Correlation

Gateway request trace correlation is disabled by default so existing HTTP responses and log formats stay unchanged. To enable it, set:

```yaml
logging:
  enhance:
    enabled: true
    format: text
```

When enabled, every Gateway HTTP response includes `X-Trace-Id`, logs include `trace_id`, and Langfuse traces created by that request include `metadata.deerflow_trace_id` with the same value.

#### LangSmith Tracing

DeerFlow has built-in [LangSmith](https://smith.langchain.com) integration for observability. When enabled, all LLM calls, agent runs, and tool executions are traced and visible in the LangSmith dashboard.

Add the following to your `.env` file:

```bash
LANGSMITH_TRACING=true
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
LANGSMITH_API_KEY=lsv2_pt_xxxxxxxxxxxxxxxx
LANGSMITH_PROJECT=xxx
```

#### Langfuse Tracing

DeerFlow also supports [Langfuse](https://langfuse.com) observability for LangChain-compatible runs.

Add the following to your `.env` file:

```bash
LANGFUSE_TRACING=true
LANGFUSE_PUBLIC_KEY=pk-lf-xxxxxxxxxxxxxxxx
LANGFUSE_SECRET_KEY=sk-lf-xxxxxxxxxxxxxxxx
LANGFUSE_BASE_URL=https://cloud.langfuse.com
```

If you are using a self-hosted Langfuse instance, set `LANGFUSE_BASE_URL` to your deployment URL.

**Trace correlation fields.** Every agent run is annotated with Langfuse's reserved trace attributes so the Sessions and Users pages light up automatically:

- `session_id` = LangGraph `thread_id` — groups every trace of the same conversation
- `user_id` = effective user from `get_effective_user_id()` (falls back to `default` in no-auth mode)
- `trace_name` = assistant id (defaults to `lead-agent`)
- `tags` = `[env:<DEER_FLOW_ENV>, model:<model_name>]` (omitted when not set)
- `metadata.deerflow_trace_id` = DeerFlow request correlation id, matching `X-Trace-Id` when request trace correlation is enabled

These are injected into `RunnableConfig.metadata` at the graph invocation root for both the gateway path (`runtime/runs/worker.py::run_agent`) and the embedded path (`client.py::DeerFlowClient.stream`), so any LangChain-compatible callback can read them. Set `DEER_FLOW_ENV` (or `ENVIRONMENT`) to tag traces by deployment environment.

#### Using Both Providers

If both LangSmith and Langfuse are enabled, DeerFlow attaches both tracing callbacks and reports the same model activity to both systems.

If a provider is explicitly enabled but missing required credentials, or if its callback fails to initialize, DeerFlow fails fast when tracing is initialized during model creation and the error message names the provider that caused the failure.

For Docker deployments, tracing is disabled by default. Set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` in your `.env` to enable it.

## From Deep Research to Super Agent Harness

DeerFlow started as a Deep Research framework — and the community ran with it. Since launch, developers have pushed it far beyond research: building data pipelines, generating slide decks, spinning up dashboards, automating content workflows. Things we never anticipated.

That told us something important: DeerFlow wasn't just a research tool. It was a **harness** — a runtime that gives agents the infrastructure to actually get work done.

So we rebuilt it from scratch.

DeerFlow 2.0 is no longer a framework you wire together. It's a super agent harness — batteries included, fully extensible. Built on LangGraph and LangChain, it ships with everything an agent needs out of the box: a filesystem, memory, skills, sandbox-aware execution, and the ability to plan and spawn sub-agents for complex, multi-step tasks.

Use it as-is. Or tear it apart and make it yours.

## Core Features

### Skills & Tools

Skills are what make DeerFlow do _almost anything_.

A standard Agent Skill is a structured capability module — a Markdown file that defines a workflow, best practices, and references to supporting resources. DeerFlow ships with built-in skills for research, report generation, slide creation, web pages, image and video generation, and more. But the real power is extensibility: add your own skills, replace the built-in ones, or combine them into compound workflows.

Skills are loaded progressively — only when the task needs them, not all at once. This keeps the context window lean and makes DeerFlow work well even with token-sensitive models.

Users can explicitly activate an enabled skill for a single turn by starting the request with `/skill-name`, for example `/data-analysis analyze uploads/foo.csv`. DeerFlow loads that skill's `SKILL.md` as hidden current-turn context while leaving the base prompt limited to skill metadata. Slash activation respects disabled skills, custom-agent skill whitelists, and existing channel commands such as `/new` and `/help`.

When you install `.skill` archives through the Gateway, DeerFlow accepts standard optional frontmatter metadata such as `version`, `author`, and `compatibility` instead of rejecting otherwise valid external skills.

Skill installs and agent-managed skill edits run through **SkillScan**, a native deterministic safety scanner before the LLM-based skill scanner. Phase 1 runs offline with no Semgrep/OpenGrep dependency, blocks high-confidence `CRITICAL` findings such as private keys or shell execution, and passes warning findings to the LLM scanner for contextual review. Set `skill_scan.enabled: false` in `config.yaml` to disable only the deterministic analyzers; safe archive extraction and the LLM scanner still run.

Tools follow the same philosophy. DeerFlow comes with a core toolset — web search, web fetch, rendered web capture, file operations, bash execution — and supports custom tools via MCP servers and Python functions. Swap anything. Add anything.

Gateway-generated follow-up suggestions now normalize both plain-string model output and block/list-style rich content before parsing the JSON array response, so provider-specific content wrappers do not silently drop suggestions.

The Web UI composer can polish draft input before sending. The rewrite runs as a short Gateway LLM request using the `input_polish` model configuration, keeps slash skill prefixes such as `/data-analysis`, and only replaces the local draft after the user clicks the polish button; it does not create a thread run or persist a message.

Interrupted first-turn runs still persist a fallback conversation title, so stopping a streaming response does not leave the thread as "Untitled" after refresh.

In the Web UI, completed assistant turns can be branched into a new main conversation. The new thread starts from that turn's checkpoint. Because workspace files are not checkpointed, the branch only receives a best-effort copy of the current workspace when you branch from the latest turn; branching from an older turn keeps just the restored message history so the branch never inherits files that were created in a later part of the conversation.

```
# Paths inside the sandbox container
/mnt/skills/public
├── research/SKILL.md
├── report-generation/SKILL.md
├── slide-creation/SKILL.md
├── web-page/SKILL.md
└── image-generation/SKILL.md

/mnt/skills/custom
└── your-custom-skill/SKILL.md      ← yours
```

#### Claude Code Integration

The `claude-to-deerflow` skill lets you interact with a running DeerFlow instance directly from [Claude Code](https://docs.anthropic.com/en/docs/claude-code). Send research tasks, check status, manage threads — all without leaving the terminal.

**Install the skill**:

```bash
npx skills add https://github.com/bytedance/deer-flow --skill claude-to-deerflow
```

Then make sure DeerFlow is running (default at `http://localhost:2026`) and use the `/claude-to-deerflow` command in Claude Code.

**What you can do**:

- Send messages to DeerFlow and get streaming responses
- Choose execution modes: flash (fast), standard, pro (planning), ultra (sub-agents)
- Check DeerFlow health, list models/skills/agents
- Manage threads and conversation history
- Upload files for analysis

**Environment variables** (optional, for custom endpoints):

```bash
DEERFLOW_URL=http://localhost:2026            # Unified proxy base URL
DEERFLOW_GATEWAY_URL=http://localhost:2026    # Gateway API
DEERFLOW_LANGGRAPH_URL=http://localhost:2026/api/langgraph  # LangGraph API
```

See [`skills/public/claude-to-deerflow/SKILL.md`](skills/public/claude-to-deerflow/SKILL.md) for the full API reference.

### Session Goals

Use `/goal <completion condition>` to attach one active completion condition to the current thread. The goal is thread-scoped state, not a skill activation, so it stays active across turns until DeerFlow determines it has been satisfied or you clear it.

Supported commands:

```text
/goal finish the implementation and make all tests pass
/goal              # show the active goal
/goal clear        # clear it
```

After each Gateway-backed run, DeerFlow evaluates the visible conversation against the active goal with a non-thinking evaluator model. The evaluator must return a typed blocker (`missing_evidence`, `needs_user_input`, `run_failed`, `external_wait`, or `goal_not_met_yet`) plus visible evidence. DeerFlow only injects a hidden continuation when the latest assistant turn is durably checkpointed, the blocker is `goal_not_met_yet`, the thread did not change during evaluation, and the no-progress breaker has not fired. The safety cap defaults to 8 hidden continuations, and repeated identical non-progress evaluations stop after 2 attempts. `/goal clear` and any user-authored new input win over queued continuations. When the goal is satisfied, DeerFlow clears it automatically and publishes the updated thread state.

The Web UI shows the active goal above the composer. The same command is available from the TUI and supported IM channels. In the Web UI and supported IM channels, setting `/goal <completion condition>` also starts a run with the condition as the task; status and clear commands only manage goal state.

### Manual Context Compaction

Use `/compact` in the Web UI composer to summarize older context for the current thread. DeerFlow keeps the full chat visible, but future model calls use the compacted summary plus recent messages. The command is ignored when there is not enough history to compact, and it is blocked while the thread has a run in flight.

### Sub-Agents

Complex tasks rarely fit in a single pass. DeerFlow decomposes them.

The lead agent can spawn sub-agents on the fly — each with its own scoped context, tools, and termination conditions. Sub-agents run in parallel when possible, report back structured results, and the lead agent synthesizes everything into a coherent output. The subtask card streams and persists their step timeline; while a sub-agent runs `web_search` or `image_search`, the collapsed status and expanded timeline show the current query using the same safe query-only wording as a top-level tool call. When token usage tracking is enabled, completed sub-agent usage is attributed back to the dispatching step.

This is how DeerFlow handles tasks that take minutes to hours: a research task might fan out into a dozen sub-agents, each exploring a different angle, then converge into a single report — or a website — or a slide deck with generated visuals. One harness, many hands.

SP2.0's StackPlanner mode keeps the CentralAgent at the orchestration layer: it chooses actions, maintains a short-term task-memory stack, and delegates ordinary tool or skill execution to scoped sub-agents. It selects an adaptive direct, bounded-execution, or deliberate workflow instead of forcing every request through a fixed pipeline. Deliberate work can normalize a task brief, ask one consolidated clarification, create a dependency-aware outline, execute and verify specialist stages, and request human review. Independent delegations can run concurrently with deterministic state merging and live token/progress reporting; the planner must inspect sibling results before finishing. Search execution reuses identical results and has bounded parallel, per-turn, and repeated-failure budgets, while uploaded files are preferred over redundant network retrieval. Non-report specialist recovery is capped at three attempts per role and run; an exhausted recovery returns the unresolved gap instead of continuing until the graph recursion limit. When a requested downloadable artifact is still partial or blocked, a plain-text success claim is converted into a bounded recovery delegation; after the cap it is replaced with an honest incomplete result, so natural-language termination cannot bypass artifact verification. Final deliverables are not limited to reports: generated code, websites, charts, images, video, and multi-file bundles are retained as downloadable run artifacts.

StackPlanner passes authoritative pinned feedback to every specialist outside the clipped task-memory view. It also materializes bounded task-brief bodies for Outline, outline bodies for Researcher, and outline/research/perception/data/prior-report bodies for Reporter, so stage handoffs use the source content rather than only a path or summary. Reports use an evidence-grounded Markdown workflow with source preservation, tables, supplied-image reuse, explicit limitations, version lineage, and pinned human-feedback inheritance; long reports may be written directly as unique downloadable Markdown files. Code specialists default to scoped local read/write/replace/execute tools; network tools require an explicit Central delegation. The action router corrects a mistaken Researcher delegation for self-contained exact arithmetic or exhaustive assignment/combinatorial work to Coder, while external-source requests remain with Researcher. Coder writes source separately from test execution so stdout cannot overwrite the deliverable, and combinatorial enumeration uses canonical backtracking rather than factorial full permutations. When an expected output is supplied, the coder must encode it as an assertion or exact comparison that exits non-zero on failure; merely printing an example is not verification. Common interpreter labels such as `python`, `python3`, and `node` are normalized to the sandbox `bash` execution tool instead of being treated as unavailable tools. When a coding task asks for execution, tests, or verification, a `complete` claim is accepted only when the subagent trace contains a successful execution result after the latest source edit. `sp_finish` validates both the exact selected artifact and its requested family (`report` or `generated_file`) before ending a file-producing task; a completed current-run artifact is immediately routed to that terminal action. Bounded previews of structured result files (`.txt`, `.json`, `.csv`, and similar) ground the FINISH instruction, terminal memory entry, and visible response, preventing a stale CentralAgent conclusion from contradicting the generated result.

For local Qwen/vLLM deployments, `VllmChatModel` also recovers Qwen `<tool_call>` blocks returned as ordinary reasoning/content when the vLLM server has no compatible automatic tool parser. The live StackPlanner policy check can be rerun from `backend/` with `uv run python scripts/evaluate_sp_qwen_actions.py --async-mode`; add `--thinking --scenario current_information_routes_to_research` for a focused reasoning-mode check.

### Execution Debug Trace

The Web UI includes an **Execution trace** page at `/workspace/debug`. Debug mode is opt-in and applies to newly submitted queries. For each run, the page shows the user request, CentralAgent model calls and explicit SP action reasons, the task-memory context actually injected into CentralAgent, sub-agent and tool steps, middleware events, failures/retries, elapsed time, and token attribution. Running traces refresh automatically and can be filtered or exported as JSON.

The Gateway aggregates this view through `GET /api/threads/{thread_id}/runs/{run_id}/debug-trace`. Historical runs remain available at a baseline level. New debug runs preserve original sub-agent/action timestamps even when events are batch-written, so per-stage timing is not inferred from flush time. Credential-shaped fields are redacted and large details are bounded before reaching the browser. The trace is an execution audit: it includes observable model output and explicit decision records, but does not expose provider-private hidden chain-of-thought.

### Sandbox & File System

DeerFlow doesn't just _talk_ about doing things. It has its own computer.

Each task gets its own execution environment with a full filesystem view — skills, workspace, uploads, outputs. The agent reads, writes, and edits files. It can view images and, when configured safely, execute shell commands.

After each run, DeerFlow records a workspace change summary for the run-owned `workspace` and `outputs` directories. The Web UI shows a compact "files changed" badge on the assistant turn; opening it reveals created, modified, and deleted files with text diffs when safe to display. Uploads are excluded because they are user inputs, not agent-generated changes. Large, binary, or sensitive-looking files are shown as metadata only.

Artifact responses include suitable content types for inline image, video, PDF, web, and text previews, while download responses use the generated file's basename. Demo-mode artifact paths are confined to the selected thread directory.

With `AioSandboxProvider`, shell execution runs inside isolated containers. With `LocalSandboxProvider`, file tools still map to per-thread directories on the host, but host `bash` is disabled by default because it is not a secure isolation boundary. Re-enable host bash only for fully trusted local workflows. Host bash commands have a wall-clock timeout, and long-lived processes should be started in the background with output redirected to a workspace log.

This is the difference between a chatbot with tool access and an agent with an actual execution environment.

```
# Paths inside the sandbox container
/mnt/user-data/
├── uploads/          ← your files
├── workspace/        ← agents' working directory
└── outputs/          ← final deliverables
```

### Context Engineering

**Isolated Sub-Agent Context**: Each sub-agent runs in its own isolated context. This means that the sub-agent will not be able to see the context of the main agent or other sub-agents. This is important to ensure that the sub-agent is able to focus on the task at hand and not be distracted by the context of the main agent or other sub-agents.

**Summarization**: Within a session, DeerFlow manages context aggressively — summarizing completed sub-tasks, offloading intermediate results to the filesystem, compressing what's no longer immediately relevant. This lets it stay sharp across long, multi-step tasks without blowing the context window.

**Strict Tool-Call Recovery**: When a provider or middleware interrupts a tool-call loop, DeerFlow now strips provider-level raw tool-call metadata on forced-stop assistant messages and injects placeholder tool results for dangling calls before the next model invocation. This keeps OpenAI-compatible reasoning models that strictly validate `tool_call_id` sequences from failing with malformed history errors.

### Long-Term Memory

Most agents forget everything the moment a conversation ends. DeerFlow remembers.

Across sessions, DeerFlow builds a persistent memory of your profile, preferences, and accumulated knowledge. The more you use it, the better it knows you — your writing style, your technical stack, your recurring workflows. Memory is stored locally and stays under your control.

Memory updates now skip duplicate fact entries at apply time, so repeated preferences and context do not accumulate endlessly across sessions.

## Recommended Models

DeerFlow is model-agnostic — it works with any LLM that implements the OpenAI-compatible API. That said, it performs best with models that support:

- **Long context windows** (100k+ tokens) for deep research and multi-step tasks
- **Reasoning capabilities** for adaptive planning and complex decomposition
- **Multimodal inputs** for image understanding and video comprehension
- **Strong tool-use** for reliable function calling and structured outputs

## Embedded Python Client

DeerFlow can be used as an embedded Python library without running the full HTTP services. The `DeerFlowClient` provides direct in-process access to all agent and Gateway capabilities, returning the same response schemas as the HTTP Gateway API. The HTTP Gateway also exposes `DELETE /api/threads/{thread_id}` to remove DeerFlow-managed local thread data after the LangGraph thread itself has been deleted:

```python
from deerflow.client import DeerFlowClient

client = DeerFlowClient()

# Chat
response = client.chat("Analyze this paper for me", thread_id="my-thread")

# Streaming (LangGraph SSE protocol: values, messages-tuple, end)
for event in client.stream("hello"):
    if event.type == "messages-tuple" and event.data.get("type") == "ai":
        print(event.data["content"])

# Configuration & management — returns Gateway-aligned dicts
models = client.list_models()        # {"models": [...]}
skills = client.list_skills()        # {"skills": [...]}
client.update_skill("web-search", enabled=True)
client.upload_files("thread-1", ["./report.pdf"])  # {"success": True, "files": [...]}
client.set_goal("thread-1", "finish the implementation and make all tests pass")
client.get_goal("thread-1")       # {"goal": {...}} or {"goal": None}
client.clear_goal("thread-1")
```

All dict-returning methods are validated against Gateway Pydantic response models in CI (`TestGatewayConformance`), ensuring the embedded client stays in sync with the HTTP API schemas. See `backend/packages/harness/deerflow/client.py` for full API documentation.

## Scheduled Tasks

DeerFlow now includes a first-class scheduled-task MVP in the workspace.

Current MVP capabilities:

- Manage tasks at `/workspace/scheduled-tasks`
- Choose whether each scheduled task reuses a thread or creates a fresh thread per run
- Support `once` and `cron` schedules
- Run background scheduled executions as non-interactive DeerFlow runs (`ask_clarification` is not exposed there)
- Use `skip` overlap behavior for due cron executions that collide with an active run on the same reused thread
- Pause, resume, trigger, inspect history, and delete tasks
- Execute scheduled work through the normal DeerFlow run lifecycle

Current MVP limits:

- No conversation-created `schedule_task` tool yet
- No text-only notification jobs
- No channel or GitHub dispatch targets
- No `interval` schedule type in this first cut

Enable background polling with `config.yaml -> scheduler.enabled`. Manual trigger uses the same scheduled-task resource and execution path.

## Terminal Workbench (TUI)

`deerflow` is a terminal-native workbench for people who live in the shell. It runs **embedded** over `DeerFlowClient` — no Gateway, frontend, nginx, or Docker required — while honoring the same `config.yaml`, checkpointer, skills, memory, MCP, and sandbox settings as the rest of DeerFlow.

![DeerFlow TUI](docs/tui/tui-preview.svg)

```bash
uv pip install 'deerflow-harness[tui]'        # optional 'textual' dependency

deerflow                                      # launch the terminal UI (TTY required)
deerflow --continue                           # resume the most recent thread
deerflow --resume THREAD                      # resume a thread by id
deerflow --print "summarize this repo"        # headless one-shot answer to stdout
deerflow --json  "hello"                       # headless newline-delimited StreamEvents
```

A keyboard-driven chat surface with a streaming transcript (Markdown-rendered answers), compact tool-activity cards, a `/` slash-command palette, `/goal` goal management, `/model` and `/threads` pickers, input history, and `Esc` / `Ctrl+C` interrupt. Sessions opened in the TUI also appear in the Web UI sidebar — it writes the shared thread store under the local default user, so terminal and web stay in sync **without running the Gateway**.

See [backend/docs/TUI.md](backend/docs/TUI.md) for the full guide.

## Documentation

- [Contributing Guide](CONTRIBUTING.md) - Development environment setup and workflow
- [Configuration Guide](backend/docs/CONFIGURATION.md) - Setup and configuration instructions
- [Architecture Overview](backend/CLAUDE.md) - Technical architecture details
- [Backend Architecture](backend/README.md) - Backend architecture and API reference

## ⚠️ Security Notice

### Improper Deployment May Introduce Security Risks

DeerFlow has key high-privilege capabilities including **system command execution, resource operations, and business logic invocation**, and is designed by default to be **deployed in a local trusted environment (accessible only via the 127.0.0.1 loopback interface)**. If you deploy the agent in untrusted environments — such as LAN networks, public cloud servers, or other multi-endpoint accessible environments — without strict security measures, it may introduce security risks, including:

- **Unauthorized illegal invocation**: Agent functionality could be discovered by unauthorized third parties or malicious internet scanners, triggering bulk unauthorized requests that execute high-risk operations such as system commands and file read/write, potentially causing serious security consequences.
- **Compliance and legal risks**: If the agent is illegally invoked to conduct cyberattacks, data theft, or other illegal activities, it may result in legal liability and compliance risks.

### Security Recommendations

**Note: We strongly recommend deploying DeerFlow in a local trusted network environment.** If you need cross-device or cross-network deployment, you must implement strict security measures, such as:

- **IP allowlist**: Use `iptables`, or deploy hardware firewalls / switches with Access Control Lists (ACL), to **configure IP allowlist rules** and deny access from all other IP addresses.
- **Authentication gateway**: Configure a reverse proxy (e.g., nginx) and **enable strong pre-authentication**, blocking any unauthenticated access.
- **Network isolation**: Where possible, place the agent and trusted devices in the **same dedicated VLAN**, isolated from other network devices.
- **Stay updated**: Continue to follow DeerFlow's security feature updates.

## Contributing

We welcome contributions! Please see [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, workflow, and guidelines.

Regression coverage includes Docker sandbox mode detection and provisioner kubeconfig-path handling tests in `backend/tests/`.
Backend blocking-IO diagnostics are available from the repository root with
`make detect-blocking-io`: it statically scans backend business code for
blocking IO that may run on the backend event loop, prints a concise summary,
and writes complete JSON findings to `.deer-flow/blocking-io-findings.json`.
The JSON includes compact review records with `priority`, `location`,
`blocking_call`, `event_loop_exposure`, `reason`, and `code`.
Gateway artifact serving now forces active web content types (`text/html`, `application/xhtml+xml`, `image/svg+xml`) to download as attachments instead of inline rendering, reducing XSS risk for generated artifacts.

## License

This project is open source and available under the [MIT License](./LICENSE).

## Acknowledgments

DeerFlow is built upon the incredible work of the open-source community. We are deeply grateful to all the projects and contributors whose efforts have made DeerFlow possible. Truly, we stand on the shoulders of giants.

We would like to extend our sincere appreciation to the following projects for their invaluable contributions:

- **[LangChain](https://github.com/langchain-ai/langchain)**: Their exceptional framework powers our LLM interactions and chains, enabling seamless integration and functionality.
- **[LangGraph](https://github.com/langchain-ai/langgraph)**: Their innovative approach to multi-agent orchestration has been instrumental in enabling DeerFlow's sophisticated workflows.

These projects exemplify the transformative power of open-source collaboration, and we are proud to build upon their foundations.

### Key Contributors

A heartfelt thank you goes out to the core authors of `DeerFlow`, whose vision, passion, and dedication have brought this project to life:

- **[Daniel Walnut](https://github.com/hetaoBackend/)**
- **[Henry Li](https://github.com/magiccube/)**

Your unwavering commitment and expertise have been the driving force behind DeerFlow's success. We are honored to have you at the helm of this journey.

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=bytedance/deer-flow&type=Date)](https://star-history.com/#bytedance/deer-flow&Date)


## 围串标审核分支 CollusionAudit

本分支提供 M01–M15 围串标审核、原件准备、持久化 RAGFlow 映射复用及 HTML 报告交付。
安装、模型与凭据配置、项目准备和全规则运行见 [围串标审核指南](docs/COLLUSION_AUDIT.md)。
协作者可配置自己的原件目录，并通过共享映射复用胃肠镜项目已完成的 MinerU 解析。
通用规则、源码、测试和脱敏示例随分支提供。

### Isolated collusion calculation recovery

This collusion copy reads hybrid-xref originals through a document-scoped PDFMiner compatibility layer without rewriting PDFs or installed libraries. M03/M04/M07 calculation workers reuse verified source-only caches and are terminated and reaped on cancellation or their bounded calculation deadline; native SP scheduling, model budgets and JSON handling remain unchanged. See [the implementation and regression guide](docs/COLLUSION_SOURCE_CALCULATION_RECOVERY.md).

Collusion HTML evidence-grade checks accept bounded natural-language declarations such as “本项证据等级为参数响应线索” and quoted complete grade names. Changed or incomplete grades remain invalid, metadata still requires the exact rule-library value, and no model report or JSON is rewritten.

Collusion quote tools accept procurement-lot footers such as “第 (1) 采购包” and “第（1）采购包”, including equivalent full-width punctuation. Header/footer lot conflicts remain errors; original amounts, currencies and arithmetic checks are unchanged.

Collusion OCR tables with invalid span attributes are isolated from column comparisons: original cell text and MinerU snapshots remain available, warnings disclose the missing layout, and other tables continue. No geometry is guessed and no JSON is repaired.

Collusion HTML validation accepts bounded natural introductions to the unchanged literal evidence grade and treats a future request to determine whether a font prefix uses deterministic or random generation as an open question. Separate unsupported certainty or reuse-exclusion claims remain rejected; report bytes and metadata are never repaired.

### Optional general evidence-quality review (v33)

The isolated collusion adapter accepts `--general-quality` with explicit quality
controls and rule-level review. It detaches generated hierarchical chunk paths
from the immutable OCR body view, exposes source-addressed reference differences,
unit computations, price ceilings and shared-customer observations, and applies
concise rule-specific interpretation guidance. These are facts and hypotheses,
never automatic risk verdicts. Duplicate reads reuse their complete cached body;
model context retains the first identical tool body and all distinct reads. A
normal partial handoff is requested before the existing native token cap. Central
still decides all roles and steps; no JSON repair is added. Existing reports,
knowledge snapshots and default behavior are preserved.

The v33 validation also covers explicit `tool_choice=none` at normal handoff and
post-write closing, identity-field diagnostics (company/certificate differences
are not independent authorship evidence), and a concise current-source change
card beside stage opinions. Natural language introductory text before an exact
evidence grade is accepted only by this opt-in; metadata must still match the
full rule value. Model-authored reports and JSON are never repaired.

High-alignment shared wording changes now also appear as explicitly unverified
primary candidates with both bidder quotes and the selected reference quote.
This changes evidence visibility, not risk verdicts or Central scheduling.
Normal role substitutions stay in the complete supplementary data. Closing
instructions retain the literal rule grade in the final model request.

Distinct reference-clause changes retain separate preview groups, with up to six
complete bid/reference observations in Central transport. This avoids reducing
several semantically different changes to a single generic-kind example. Original
lexical counts are separated from totals including additional reference changes.


General-quality provenance checks retain lexical residual counts and original
detector labels while marking source origin unverified. M02 identity context now
uses its actual primary collection, and personal-field observations stay visible
in bounded navigation. Reference lookup preserves recall under leading list
markers. Findings and original quotes remain intact; no automatic verdict is
introduced.


Collusion general-quality follow-up v34 resumes the paused source-view and review
fixes. Full parsed-document reads and OCR receipts use the same derived body view
without editing persisted MinerU snapshots. Optional normalized image regions
render original PDF crops at higher resolution; invalid bounds fail before reads.
M03/M04/M07 calculations are attached to their actual response records, with
formulas pinned beside model handoffs. PDF dates preserve raw values and explicit
timezone offsets; absent zones are never inferred. M08/M12/M15 diagnostics
disclose detector scope and supplemental-list applicability. Source-unknown
clauses remain uncertain through handoffs; role selection stays native. Default
behavior is unchanged unless --general-quality is enabled. Tests:
backend/tests/test_collusion_resumed_quality_v34.py.

The M04 follow-up keeps bounded literal letter-shape aliases beside original
responses and pinned handoffs. Shared structure categories remain separate from
different safety clauses or scalar magnitudes; unresolved responses are not
confirmed differences. The tool does not compute a risk verdict or select roles.


Collusion general-quality follow-up v35 addresses a reproduced Reporter loop.
After a successful current-delegation HTML write and tool withdrawal, the
remaining protocol request retains the complete written HTML, successful receipt,
original delegation requirements and system constraints, while removing past
tool-call roles. Pre-projection inputs are archived in full. The trusted Alibaba
Reporter requests native JSON-object mode only for this remaining protocol step;
generation and model outputs are never repaired, filled or rewritten. Defaults
remain unchanged outside --general-quality plus Reporter delivery. In the same
opt-in mode, explicit evidence capacity/deadlines and normal budget handoff also
cover native Perception, without changing tool permissions, thinking or routing.
Regression: backend/tests/test_collusion_postwrite_projection_v35.py.

The Reporter stream recorder accepts both ordinary provider chunks and the
SDK beta JSON-mode `chunk` event wrapper. Finish reason, provider ID and usage
are read from the actual nested provider chunk; complete-looking JSON without
a real terminal marker still fails. Test: test_collusion_reporter_json_stream_v36.py.

In general-quality mode, Perception source declaration understands the actual
producer registry dictionary (source_sha256), preserving SHA checks. A local
image/candidate review without an explicit path receives one verified current
calculation source; explicit Central refs and missing requested paths stay intact.
No task_ready/result fields are filled by the host. Guidance distinguishes
unreviewed candidates from missing caller information, requests concise valid
native JSON with proper string escaping, and leaves scope depth/roles to Central.
Effective configuration uses the same evidence-role list as runtime capacity.
Regression: test_collusion_perception_scope_v37.py.


Collusion general-quality mode adds v38 delimiter source observations for M07/M08.
It compares unmatched/crossed round, square, curly, lenticular and book-title
delimiters within actual visible source units, groups by semantic position and
round/lot/bidder, and discloses identical inherited local template anomalies.
Raw characters, offsets, source positions and reference candidates are retained;
OCR, split units/pages and numbered-list explanations require original checks.
A template anomaly at another position cannot exclude the bidder observation.
Findings are candidates without risk verdicts; defaults, native scheduling, model
settings and JSON parsing are unchanged. Test: test_collusion_delimiters_v38.py.

括号比较同时保留参考源单位的其他配对观察；局部配对正常不能概括为整段正确。通用复核提示要求图片裁剪坐标为原生数组，参数错误不原样重试；这些提示只在默认关闭的 general-quality 适配中启用，不转换或修复模型JSON。


Collusion source context v39 (general-quality opt-in): current source results include
`reference_source_observations` with same-form literal/explicit-blank template
locations and `material_scope_observations` with original contract headers, parties,
projects and dates. Weak or explicitly different-purpose reference matches do not
become shared-rewrite hypotheses. Unmatched substantive clauses and historical
annexes remain available for review; source matching is not a risk verdict.
Native Central scheduling and JSON handling are unchanged. Original PDFs, MinerU
snapshots and prior deliveries are immutable. Regression: backend/tests/
test_collusion_reference_context_v39.py.


Collusion source-context v40 refines the general-quality opt-in: cropped form
openings retain their observed purpose; same-purpose public sources take priority
over a slightly closer other form. Decision source cards carry actual reference
locations/quotes through handoffs. M03 separately pins counts of bid-stated
requirements versus verified tender sources. Unknown correspondence stays unknown
in every report section; source facts never become host-assigned verdicts.
Defaults, native scheduling and JSON handling remain unchanged. Regression:
backend/tests/test_collusion_reference_scope_v40.py.


Collusion source-context v41 (general-quality opt-in) locates actual current-round/lot
tender quotes and physical pages beside M03 response records, retaining raw initial
verification flags and distinguishing later source locations. Similarity never
automatically excludes shared-response risks or changed quantities. Layout guidance
distinguishes original-page observation from correlated text extraction order;
brand claims require actual bid identity rather than shared technical prose.
No native scheduling, model budget, JSON handling, originals or prior reports change.
Regression: backend/tests/test_collusion_response_reference_v41.py.

围串标报价附表兼容：支持“采购编号”与“项目编号”及编号换行，允许旧表省略价款形式标签；仍须明确人民币/元、通过主体与采购包一致性、逐行乘积和开标总额校验。显式单价、费率或其他价款形式不按总价处理。

围串标HTML报告采用第三版七模块模板：问题摘要卡、横向证据表、解释核验矩阵、局限卡、建议清单及来源表；有招标时仅固定招标列，无招标时全部投标列滚动。无风险线索时省略摘要卡，不改变审核口径。

### M07 local self-reference drift (2026-11-25)

The opt-in general-quality M07 enrichment appends `subject_drift_findings` and
`subject_drift_observations` without rewriting prior collections. It compares
consecutive numbered prose across source pages and MinerU chunks for local A-B-A
self-reference changes, accompanying terminal punctuation, and same-scope
cross-bid alignment. Same-entity wording is not a changed legal subject or a
collusion verdict; corresponding local public-source context must be checked.
Rule inputs come from the runner `--rules` catalog (default `collusion_audit/rules.json`),
with the actual rule and task saved in each attempt `input.json`. Independent
addendum runs do not replace earlier reports or supply their conclusions.

### Lossless shared prose in quality-mode audits (2026-11-25)

M01's opt-in source-quality path preserves every pre-collapse accepted pair in
`shared_passage_members`, including source quotes and pages. Representative
candidates link to `member_offsets`; large-result navigation materializes all
members. M01/M07 expose deduplicated, paired original sentence contexts in
`shared_semantic_review_contexts`, with explicit bounded overview navigation.
These are semantic review inputs, not computed error or collusion verdicts; no
project-specific typo dictionary is used. Legacy comparison defaults are unchanged.

### Uploaded review design and image reuse (2026-11-25)

Collusion reports use the sanitized uploaded review layout with fixed chapter
navigation, two-column overview, folded evidence, and one approved local
interaction script. The validator accepts that script modulo formatting and
keeps unrelated/external scripts invalid; it does not repair model output.
M06 reuses decoded fingerprints only for the same page-independent PDF image
object within one file; all page occurrences remain, with identical comparisons.


围串标响应表配对与OCR边界

启用围串标 general_quality 时，真实表头优先于偏离关键词推断列位置；M03/M04另返回保留原文和两端来源的 alignment_review_pairs，供原表核对，不将近似要求自动视为同一要求或风险。严格配对为零不能替代对这些候选的审查。KnowledgeStore.context 在此模式下交接补充表格OCR失败提示，主MinerU快照不做修补；原PDF仍供独立核验。

适配层另外以 response_column_cautions 提示可能混入响应口吻或非标准序号的抽取记录，保留原单元格和索引供原件核对；不删除记录，也不将提示作为原文错误或风险判定。

HTML输出协议只改最终报告文件名，不改知识库分页Markdown、SKILL.md或中间证据文件的真实路径。

Local vLLM Qwen HTML runs retain streamed non-thinking Reporter delivery. The isolated local run enables exact current-tool fact references without shortening source bodies or choosing subsequent roles; it does not disable follow-up tools merely because a receipt exceeds a character threshold; cloud defaults stay unchanged.

Local-only source transport additionally factors identical long strings inside a tool receipt. Every literal remains once in that same model request; exact expansion is regression-tested, records and provenance remain distinct, and no model output is repaired.

Local vLLM continuous source windows use at most180,000 UTF-8 bytes with exact character cursors; candidate counts are not capped, remaining/oversized sources stay explicit and complete. This is local-only transfer sizing for the262144-token physical context.

The isolated local run can select NativeToolVllmChatModel with explicit streaming instead of the legacy non-stream tool fallback. Native structured tool deltas and reasoning are preserved, without JSON repair. Reporter probes require actual completed stream records. Local input transport omits only recoverable navigation indexes and full-page enumeration metadata, while retaining literal evidence, counts, missing-page notices and source-file pointers; equal whole fields reference their existing complete packet values. Pure calculation handoffs carry receipts and paths rather than repeated long excerpts.

Local Central control requests bound source-quality navigation to real counts, at most two unabridged examples and complete source paths; full source views remain unchanged for scoped analysts. Coverage/missing-page warnings stay, and Central remains responsible for every role and continuation choice. This opt-in control projection never judges risk or repairs output JSON.

本机围串标HTML交付还支持显式复用已批准模板的固定内联CSS与离线脚本：模型保留两个资源标记并生成全部正文，项目内写文件工具只展开固定资源，不改审核内容、HTML标签或阶段JSON。其他配置默认保持原方式。

本地兼容配置的记忆召回仅接收原生召回问题、完整规则、项目清单与当前任务记忆；省去取证/RAG操作及HTML撰写指导。该精简不改变记忆读写策略或思考模式，取证角色仍接收完整证据。

本地围串标运行还会对实际同一请求中的委派事实、工具回执与实时事实说明做嵌套无损去重：完全相同的值只保留一次，其余位置用明确引用；变化的证据和规则不删减。每次投影都检查可完整还原，失败则保留原文。该项不修复模型输出JSON，也不改变原生调度。

本地严格聊天模板的兼容层会将实际系统消息完整按序合并到唯一的开头系统消息，避免报告写入后的协议收尾被“System message must be at the beginning”拒绝；不提升文档或工具数据的指令权限，不改写模型输出。


Central 资源参数优先级：围串标独立运行器启用 `--central-efficiency` 时仍默认480秒/8192 tokens；显式 `--central-retry-timeout` 和 `--central-retry-max-tokens` 各自覆盖相应默认值，不能被效率模式静默重置。原生 Central 一次受控重试、首轮时限、SDK重试和角色选择保持不变。本地慢速模型可单独延长后续决策的总等待时间；HTTP/SSE无分片等待保护仍独立生效。回归：`test_collusion_central_capacity_v28.py`。


本地围串标 Reporter 读回已生成HTML时，默认关闭的局部输入兼容项可把逐字匹配当前批准模板的完整CSS/脚本替换为既有显式静态资源引用。仅处理本次输出目录HTML的实际 `read_file` 工具JSON文本，保留文件路径、页/偏移元数据、全部业务正文、表格与引文；要求展开后与原文完全相同。原件、知识库、部分读取、自定义样式、畸形工具JSON和其他角色均不改；磁盘报告和原始工具日志保留。写文件时沿用既有静态资源展开机制，不修复HTML标签、内容或阶段JSON。回归：`test_collusion_report_read_assets.py`。


默认关闭的 `--literal-report-edits` 仅在显式HTML质量与流式交付模式启用：Reporter可自主选择 `revise_html(source_path,path,replacements)` 对本次输出旧HTML执行逐字替换并创建新版本，原文件不覆盖。每项替换由模型给出old_text/new_text/expected_count；不匹配或越界就失败且不写文件，不自动猜补、不改变未选正文，不修复HTML标签或阶段JSON。空替换列表可复制当前合法报告到新契约路径。只允许当前outputs的HTML；其他角色无该工具。显式CSS/脚本标记沿用批准静态资源展开。成功返回真实创建路径与SHA，由既有预算收尾、PostWrite输入投影和原生Artifact/HTML验收继续处理；不自动判通过，Central仍自主决定是否修订及角色。回归：`test_collusion_literal_report_edits.py`。


本机围串标输入兼容模式在Coder/Researcher/Perception中也可复用已经用于Reporter的同请求委派JSON去重：只对实际当前action_id的任务帧使用 `$sp_same_request` 指向本JSON内已完整出现的相同值，要求展开后与原数据严格相等，完整规则、不同证据正文和来源身份不删减。原始消息保持不变；既有引用标记、损坏JSON及其他action直接跳过，不推测恢复。再基于实际压缩后的任务帧计算事实注释引用，避免悬空。默认关闭，仅本机实验兼容配置启用；不增工具读取限制、不修改原生调度或模型输出，不做JSON修复。回归：`test_collusion_scoped_frame_compaction.py`。


本机围串标输入兼容模式还可无损投影通过 read_file/audit_read_complete/audit_read_result 直接读回的本次计算JSONL：仅接受绑定本次运行输出路径且带 verified_current_calculation_source 回执的数据，将可严格往返的JSON行显示为结构化记录，并以既有 `$sp_input_ref` 复用同一请求前面已完整出现的相同字段。保留不同引文、每端身份、全部字符、空白及截断尾行，文件SHA/偏移/续读位置不变；无法严格还原的行保留原文字面，不推测修补。工具实际返回、磁盘文件和原始日志不改；不增加读取限制，不强制角色或步骤，不修复模型输出JSON。默认关闭，仅本机实验的显式兼容模式启用。回归：`test_collusion_source_jsonl_projection.py`。


本机围串标取证角色的可选压力精简只在既有无损处理后文本仍超过40万字符时启用：从原始请求重新投影，仅省略有真实持久化入口的较早计算快照内shared_semantic_review_contexts/common_reference_differences大型示例、索引及句子总览。保留集合真实总数、完整文件路径、规则、最新任务、已有阶段事实/反证、公共模板与历史合同来源记录、覆盖警告，以及所有本轮真实工具正文与图片；省略字段明确标注不代表零命中/未解析/已核验或排除。原始消息、文件、日志不改，可按需再读。默认关闭，局限于显式本机兼容模式的Coder/Researcher/Perception，不应用于Central/Reporter/记忆角色，不修复模型输出JSON、不指定下一角色。不明标记、无备份入口或未能减小请求时回退原输入。回归：test_collusion_priority_snapshots.py。


围串标HTML写后收尾输入投影新增默认关闭的required_metadata_fields提示接口：只在模型生成前列明原生阶段artifact_metadata必须返回的字段及其含义，不填值、不推断判读完成、不修复输出。M06显式请求visual_reviewed_candidates、ocr_reviewed_candidates、candidate_page_count，保留此前真实来源上下文，要求以已完成语义判读与输入回执核对填写；仍由原有验收检查，无任何自动通过。报告正文和原文件不改，其他规则默认行为不变。回归：test_collusion_postwrite_metadata_requirements.py。


计算JSONL原文字面投影额外启用有序映射身份检查：同内容但字段顺序不同的dict不能整块互相引用，只复用仍能保持原顺序的子值；展开后使用保序序列化再比较。解决dict相等忽略顺序导致JSONL原文字节排列变化的问题，证据值未改变，模型输出不修复。一般事实注释默认的语义引用行为不变。回归：test_collusion_source_jsonl_projection.py::test_jsonl_preserves_mapping_order_when_prior_equal_dict_uses_other_order。


围串标独立运行器新增三个默认关闭选项：`--empty-memory-recall` 通过可信执行结果钩子直接返回空长期召回（保留原生动作和事件，无模型调用）；`--all-no-thinking` 在Central、子角色及辅助模型两种参数分支均禁用思考；`--html-format-only` 只验收当前真实HTML文件的完整性与可解析性，略过额外语义、技术标识、证据等级和覆盖metadata门。规则、原文、工具、原生角色/阶段选择、阶段JSON协议和日志仍保留；不补写/修复模型JSON或HTML。`SPReportReferenceContract.format_only` 与 `SPExecutionExtensions.subagent_result_override` 均为默认关闭的可信Python接口，外部动作不能启用。仅本轮围串标配置显式启用。回归：`test_collusion_fast_delivery.py`。

仅HTML格式交付模式还关闭Reporter额外结构化阶段回复门：原生DR2适配器继续依据真实成功write_file/revise_html回执识别实际产物；不改写、补齐或伪造模型JSON。HTML不存在或格式不合格仍拒绝，取证角色仍要求完整阶段协议。用于避免已合格HTML因随后返回空JSON而再次委派。回归：test_collusion_fast_delivery.py。

格式交付合同下，有真实成功文件写入回执时，后续缺少阶段文本不再被判为“无响应”；沿用原生文件产物恢复，模型原始空回复保持不变。无写入回执、错误文件、默认模式及取证角色仍维持原有检查。

仅HTML格式模式在任务准备阶段将Reporter专属revise_html从其他角色的两份工具选择表示中移除，保留其余选择与未知工具的原生拒绝；该写入工具不再误列为只读执行能力，Reporter仍可自主使用。角色、步骤、原生权限执行与模型原始输出均不改变。回归：test_format_mode_role_allowlist_keeps_html_editing_reporter_only。

上述仅HTML格式模式的角色写入工具投影同时将write_file从非Coder/Reporter的工具选择中移除；其余工具、委派角色与阶段保持原选择，未知工具仍由原生校验拒绝。

通用围串标质量v2：代码事实general_quality_review保留合同封面溯源、原句语义复核、项目内竞争者简称语境及Decimal报价表。仅在显式general_quality开启时，报价报告增加确定性总价差/明确预算比例反馈；不自动修改HTML或JSON，不增加评审模型，不规定Central角色与步骤。新源码指纹使计算缓存失效，原件与MinerU快照不重建。测试：test_collusion_general_quality_v2.py、test_collusion_numeric_integrity_v2.py。

合同溯源忽略目录点线页码行，并支持标题与甲乙方正文分块的合同封面。纯共同句提取缓存仅由实际提取算法和输入指纹决定；合同/名称/价格增强每次按完整工具源码指纹重算，不复用旧增强结论。

Collusion general-quality model facts preserve complete shared sentences while combining repeated same-document source navigation into physical-page/channel sets. The immutable fact index and evidence collection retain exact evidence/chunk mappings; this projection does not mark semantic review as complete.

General-quality-v2 retains canonical shared sentences and source identity in model facts while deferring large redundant navigation previews to their persisted full-collection paths. Counts, deferred scope and incomplete review are explicit; original fact indexes and collections remain complete. Native role decisions and final JSON parsing are unchanged.

Collusion runs opt in to visible streaming snapshots under each attempt/model-streams. Visible text and native tool argument deltas are accumulated, redacted and atomically saved; interrupted calls keep partial snapshots without invented usage or JSON repair. Other AuditTrace callers default to capture disabled. Rule guidance distinguishes current delegation scope from the overall audit without prescribing roles or steps.

M01 navigation supports mixed paired passages and single-document observations. Participant IDs derive from real candidate/evidence fields; nullable legacy entries are resolved in memory without rewriting the persisted index, and single-source observations are excluded from two-document-pair counts and pair filters. No business verdict or model JSON is repaired.

本地围串标审核的委派上下文只携带已持久化计算的身份与路径；完整代码事实在同一模型请求中统一注入，减少长委派的重复正文。

围串标通用质量补强新增：合同措辞比较保留封面身份到逐条交接；当前全文与公开普通词频生成的共同用词候选仅供核验，不自动判风险；view_image可用quote_hint定位并放大原PDF整行，小字字形仍由模型独立读图，文本映射或OCR不作为原图结论。无历史分析输入、无JSON修复，原生调度保持。

通用质量模式现将当前委派范围及共同正文核验说明注入实际角色请求，避免基础指引被分支替换后丢失；默认未启用模式的要求保持隔离。

本地围串标通用质量兼容模式进一步复用不同工具回执中逐字相同的长字符串，保留原始回执与可逆引用；并在输入末尾重申当前原生委派任务，避免长证据掩盖目标。不同事实、标点和数字不合并，Central仍自主调度，无输出JSON修复。

本地通用质量模式的Central视图完整保留代码已选定的用词核验焦点、短原句和出处，避免再次按前两项抽样而漏交后面的真实疑点。候选仍不自动认定错字或风险，未开启该兼容项的模式保持原样。

仅HTML格式交付模式在当前合同HTML已真实创建且可解析时，不再因created_paths同时附带无扩展名或Markdown路径而整体验收误报；原始路径声明和模型输出保留，附带非HTML路径仅列入诊断。没有当前合同HTML时不启用这项兼容；缺文件和坏HTML仍然拒绝，严格模式保持原有校验。

围串标通用质量模式增加当前项目角色事实卡：只从当前招标前12页的明确采购人/代理字段及必要的持久化MinerU文本提取，附原句、页码与文档指纹，不从投标历史合同猜采购人。Central和子代理都收到角色来源，名称正确与插入句法异常分开判断；无招标或未提取时保留未知，不自动认定外部名称。默认关闭模式保持不变，角色和步骤仍由原生Central决定。


围串标原件文字提取支持合法UTF-16代理对的标准解码；遇到孤立代理码元时，保留原始码点、页码和警告，以明确的未解码字符占位继续处理。占位符不是原文错字，须结合原图或独立OCR核验。原件和MinerU快照不修改，不涉及模型JSON修复。


围串标显式HTML格式交付模式区分写文件前与写文件后的要求：避免重复取证不禁止创建当前契约报告，不能只确认收到而不写文件；只有真实写入后才进入简短收尾。原生Central仍自主选角色与步骤，文件验收与JSON协议保持原样。

围串标本机输入兼容扩展：绑定本次计算路径且完整读取的 `.json` 也可显示为无损结构化值，严格保留字段顺序与全部证据，以样式、前后空白保证逐字还原；非标准排版、重复键、截断读取不转换。当前请求重复的完整工具值可用精确后向引用复用，但已被其他引用定位的工具根保留原结构，默认通用流程关闭。原文件、原始日志、偏移和来源不改，不修复模型输出或控制原生调度。回归：test_collusion_source_json_projection.py、既有 JSONL/精确引用/委派传输测试。

报价工具通用兼容：明确标注折扣（%）的开标/明细表在项目、投标人、包号及两表折扣一致后，按百分数单独保留并输出M13百分点差异。金额总价校验不放松；参照单价×数量仅核验表内算术，不能推导实际报价总额。M14仅保留真实跨轮折扣观察并披露基数可比性待核；M15不将公共折扣计价基数升级为相同投标单价。完整原格、来源、声明单位保留，无项目硬编码。回归：test_collusion_discount_quotes.py、既有报价身份/金额/算术测试。

M12通用PDF兼容：命名导航目标无法定位页码（None、负值或单个目标解析异常）时，保留原名、未知页号及具体失败类型，不猜测页码、不丢弃后续有效导航，也不令整条结构审核中断。汇总未定位数量并明确列为覆盖缺口，不作为零异常或同源证据。原PDF及原生调度不变。回归：test_collusion_null_pdf_destination.py。

本机围串标交接提示细化（现有local_context_compat+general_quality显式模式内，默认关闭）：取证角色按原生阶段JSON交付新增判断，确认语不能替代阶段结果；合理排除项用类别、数量、依据和原件定位，不重复抄整段财务/审计、公版模板。独立新风险、反证与未决仍须完整保留，不以约800字目标删判断；完整规则、双端原文与原始工具结果不变，Reporter完整HTML预算不变，不增加JSON修复或控制Central选择。回归：test_collusion_compact_stage_handoff.py。

围串标轻量质量修正：近同段交接保留已读的独立异常；合同/共同客户来源先核章节归属；连续编号的相邻报价续表保留双端来源并提供精确行和。只增强来源事实和审核提示，不改变原生调度、JSON处理或既有报告。

M01候选证据预览现保留对应合同的原始甲乙方字段与来源页，避免把历史封面与后续条款分开判断；M13明确最大公约数不等于固定报价步长。来源字段不自动作风险结论，普通合同内容和真实异常都保留供原生智能体复核。


Explicit percentage quotation compatibility additionally preserves 下浮率(%) as reduction_percent, separate from discount_percent, without complementing values or inferring currency totals. M13 groups statistics by the actual percentage basis; M14 requires matching bases; M15 excludes shared reference bases from offered-unit-price findings. Quote-table cache version advances; original cells, identity checks and arithmetic remain. M13-M15 guidance explains the distinction without changing native scheduling or repairing model output. Regression: test_collusion_reduction_quotes.py.

The same percentage-basis exclusion applies to embedded supplemental M15 tables with explicit 折扣 or 下浮率 percent headers; original quotes and source references remain available as ambiguities instead of offered-unit-price matches. Regression: test_embedded_percentage_base_is_not_an_offered_unit_price.

M06 scan recall additionally compares derived previews at quarter-turn rotations,
normalizes margins and scale, and suppresses red ink for matching only. Original
PDFs, hashes, displayed seals and prior comparison paths remain unchanged.
Label-bound certificate numbers from original text or persisted single-page
MinerU blocks provide an independent recall path, including an explicitly marked
possible one-letter prefix loss with an identical long numeric core. These are
review candidates: full original pages, literal numbers and source quotes remain
available; layout or holder equality alone does not prove certificate identity
or collusion. Unpositioned/mixed sources and comparison caps remain explicit.

M06 also seeds original-page review when a same-family certificate has a missing
OCR permit number but both explicitly labelled holder credit code and legal
representative agree. This is a holder-based review candidate, not a certificate
identity claim; two conflicting permit numbers disable this fallback. Issuer
codes, holder names alone, and unpositioned OCR cannot establish a page pair.


分册投标预处理：`python -m app.experiments.collusion_audit.split_bids --inputs inputs.json --workspace NEW_WORKSPACE` 接受显式排序的投标分册（bid文档用parts:[{source,label},...]代替source）。PDF页面拼接为一份完整投标书，报价表仍单列；原件字节、分册顺序、页码映射和连接处渲染核验独立留存。每份正文视图PDF单独建MinerU知识库；M10/M11/M12的计算与原文工具自动路由至哈希校验的originals-manifest.json，避免将拼接程序的元数据、字体或结构当成投标特征。未启用预处理的项目沿用既有行为。

折扣报价兼容：保留“折扣／折扣率／综合折扣率”的原始表头；折扣与下浮率分开。开标表缺包号时，必须由配套明细的品目、服务名和原投标书封面共同核验范围，禁止凭目录或清单猜测。

围串标本机HTML兼容模式：Reporter对已持久化的超大初始语义候选数组使用带实际来源的撰写视图，保留阶段取证、词级异常、报价、反证和局限；取证角色仍可读取完整候选。既有文本池按原值比较以复用相同工具事实；replacement_contexts的二级examples与既有全量文件延迟读取保持一致，报价示例不删。原始结果不变，不作风险判断、不修复JSON、不改变原生角色调度。

### 围串标文本审核模式与覆盖记录

M11 按原始 PDF 返回字体流、描述符、生成信息和文件覆盖统计。参见[第五批复测说明](docs/COLLUSION_RETEST.md)。

标准入口 `collusion_audit/run_audit.py run` 默认请求 `COLLUSION_TEXT_FOCUS=1`，可用 `0` 关闭。直接启动独立工作进程时需显式设置。需使用通用质量模式、逐规则结果交付、原件及带版本的解析文本。M01、M02、M07 在没有自定义规则参数时共享文本计算，M02、M07 再共享表格及结构检测。请核对每条规则统计中的 `actual_calculation_engines` 和 `actual_code_result_delivery`，确认实际生效的模式。不要在仍有队列或旧计算进程的工作目录里热更新工具。

工具返回的 `result_navigation.first_review_locations` 按类别列出阅读起点，`review_focus` 是有上限的短摘录。序号为从零开始的组号和组内号。通过 `audit_read_result(run_id, collection="findings", offset=组号, example_offset=组内号)` 查看对应原文。低优先记录可查 `secondary_text`，与公共来源相同且未发现冲突的普通文字仅留排除统计。召回和排序有局限，工具不直接判断风险。

独立段落 `priority_passages` 只用 `offset` 和 `limit` 查询。请区分导航和实际返回的证据，不能把阅读次数当成判断进度。查看图片组中的两张图只代表本次展示范围。具体用法见[交接手册](docs/COLLUSION_HANDOFF.md)。

### 围串标专项复核

启用 COLLUSION_TEXT_FOCUS=1 并使用结构化文档时，M01、M02、M07、M08 在原始候选之外补充双端连续正文和页码，M08 仅提示共同异常标点。M06 根据同轮、同包的公共图片补充近似来源。优先复核项是待核线索，完整记录在对应计算目录的 priority_passages.jsonl 或 public_image_candidates.jsonl。近似来源不代表排除，仍应独立核查投标人添加的内容和具体材料身份。

围串标审核启用文本精简时，M01、M02、M07 的首次工具回执在现有摘要预算内并列展示多家共同异常的原句、页码及文字来源，供模型按需复核。无需新增配置或逐项回读。HTML 模式下，若原生 FINISH 已完成但图执行步数耗尽，仅在本次已验收的报告与落盘文件哈希一致且再次通过格式检查时保留交付。可在 metrics.json 的 recovered_graph_error 查看恢复记录。
