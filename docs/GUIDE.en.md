# ACP Room user and configuration guide

[English home](../README.en.md) · [中文首页](../README.md) · [中文手册](GUIDE.md) · [Configuration example](../config.example.json) · [Contributing](../CONTRIBUTING.md)

ACP Room runs local coding assistants over the Agent Client Protocol (ACP). Each client uses its own login, model configuration and tools. The room can host a conversation, run a structured discussion or dispatch a job with a shared goal and per-member responsibilities.

The interface uses Chinese. This guide includes the labels you will see on screen. Run source commands in the project root, the directory containing `quickstart.py`.

## Quickstart

Use **启动真实房间.cmd** in the extracted Windows x64 portable build. It includes the Python runtime. From source, install Python 3.10+ with venv and pip and use `.\quickstart.cmd --real` on Windows or `bash quickstart.sh --real` on macOS and Linux. The source launcher installs dependencies into the project environment on first use.

1. Open **批量加入 Agent**. Select a shared project directory before adding the first member. Pick installed, authenticated clients or use custom ACP commands. Choose the same client twice for separate processes with distinct member IDs.
2. Check all commands, then click **测试并加入** to connect up to eight clients. Some adapters use npx and may download dependencies. Only successful additions are saved. Retry failed entries separately.
3. Open **布置作业**, enter a goal, edit responsibilities and select participants. Use **顺序交接** for ordered handoff or **并行分工** for independent tasks in different files. Click **开始作业** to dispatch.
4. Watch the room for approval requests and progress. **查看结果** opens the latest assignment report with export and reuse actions. Always verify actual files and test results. Receiving an agent response does not certify the work.

For a first job in an empty project, ask one member to write `START.md` and the next to check it and record findings in `REVIEW.md`. In a shared directory, parallel writers can overwrite each other. Give them separate files or use independent worktrees.

The real launcher creates `config.json` with an empty roster and a `workspace/` directory on first use. It keeps an existing configuration and reconnects enabled clients on subsequent starts. A stopped or interrupted job is never automatically replayed. Portable installations keep application configuration under `app/`. Share the original ZIP only.

### Startup options and troubleshooting

- The default local addresses are [the real room](http://127.0.0.1:8770/) and [the demo](http://127.0.0.1:8771/). If the preferred port is busy, the quick launcher selects a free port. Use the URL in the terminal and keep that terminal open.
- Use `--no-browser` to skip opening a browser, `--port 9000` to request another port or `--check` to prepare and check dependencies without starting a room. The source launcher may need network access to install dependencies.
- If the portable launcher cannot find Python, extract the whole ZIP, including its runtime. If the room has no members, open **加入 Agent** and check the launch commands and project path.
- To try the interface without an account, run `bash quickstart.sh` on macOS/Linux or double-click **开始体验.cmd** in the Windows source tree. The portable package provides **离线演示.cmd**. The demo uses two local processes with template responses. It cannot dispatch real jobs.

## Compare independent implementations

Open **作业中心** (Job Center) to view live member panes and the last 40 jobs. Outside an editor, Ctrl + K or ⌘ + K opens the job search. A job can include up to eight online members with a matching working directory. The goal is limited to 4,000 characters and each assignment to 2,000.

| Mode | How it works | Files |
|---|---|---|
| 顺序交接 · Handoff | Each member gets the previous results. If a step fails, later steps stop. | Shared project |
| 并行分工 · Parallel tasks | Members receive separate instructions. Successful results remain available if another task fails. | Shared project by default. Select **使用独立 Git 工作树** to isolate checkouts. |
| 同题多方案 · Alternative implementations | At least two members independently complete the same goal. | Separate worktrees based on the same Git commit |

For independent checkouts, choose the root of a trusted local Git repository with at least one commit. Check the proposed base before dispatch. Uncommitted files and local dependency directories are not copied from the original checkout. Each isolated worker starts a new ACP process and session using the client's default session configuration. Its ordinary chat session stays available.

1. In **作业中心**, open a member's **审阅变更** (Review changes). Use **双栏对比** to compare the same file in two proposals. Both sides show current changes relative to the common base. The second pane is read-only.
2. Select an added or removed line to annotate it, or write general feedback. **请求修改** shows a preview of the combined feedback, including paths and line numbers. Check the recipient and branch, then use **确认发送** to start a revision job in that member's worktree. Feedback is limited to 2,000 characters. Drafts are held in page memory and disappear on a browser reload.
3. Download the report for the recorded assignments and replies. Download a patch before requesting further changes if you need a fixed version. Historical reviews read the current files. The preview covers up to 80 files, 512 KiB per file and 2 MiB of combined diff. An omitted binary, sensitive or oversized file prevents a complete patch download.
4. Inspect every patch before sharing or applying it. Check applicability on the intended base with `git apply --check <patch-file>`. Local branches and worktrees remain on disk for review. List them with `git worktree list`. ACP Room does not automatically commit, merge, push or clean up the changes.

A separate checkout does not restrict process permissions. Configure each client accordingly. See the [workspace and review guide in Chinese](../WORKSPACES.md) for the workflow inspired by [Orca](https://github.com/stablyai/orca).

## Manual installation

Use Python 3.10 or later. Unpack the source archive and open a terminal in the folder containing `demo.py`. Install the dependencies once. The demo uses two local ACP processes with scripted replies and requires no credentials or AI clients.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe demo.py
```

**Linux and macOS**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python demo.py
```

Visit [the local demo](http://127.0.0.1:8771/). Try `@plan Should we shorten the weekly meeting?`, or select 讨论 for a structured discussion with both participants. The interface and demo replies use Chinese. Export the transcript before stopping the demo with Ctrl+C. Each demo session uses a temporary directory.

For a manually configured real room, copy [config.example.json](../config.example.json) to `config.json` if you have no existing configuration. Set `cwd` to your project, check the launch commands, sign into the required clients and disable unused entries. Adapters launched by `npx` require Node.js. Run `.\start.ps1` on Windows or `bash start.sh` on Linux and macOS. The default address is [127.0.0.1:8770](http://127.0.0.1:8770/).

The example enables Claude Code, Codex and Gemini and sets `cwd` to `.`, the application directory. Review these values before starting. An absolute project path avoids ambiguity. Relative paths resolve from the project root.

## Permissions and project access

A real client may modify files, run shell commands, contact external services and consume paid model credits. Use trusted configurations, inspect startup commands and back up any work you need to preserve. Stopping a job does not undo file changes.

The example sets `permission` to `ask`. For permission requests received via ACP, the policy determines whether to allow, reject, or ask for confirmation. Setting `deny` rejects incoming requests. Some adapters run tools directly and only report their progress. Configure permissions and sandboxing in the clients themselves.

The local server binds to `127.0.0.1` by default and has no built-in account or authentication system. **Do not expose the service directly to the internet.** Use an authenticated tunnel or proxy for remote access. Keep configuration, transcripts, exports and worktrees private.

## Where do models and API keys come from?

Configure the model and credentials in each client. ACP Room launches the configured command, and the client or provider determines model availability, billing and context limits. Test the client in its own terminal before adding it. Paths and login commands may differ by version.

| Agent | Model config lives in |
|---|---|
| Claude Code | `~/.claude/settings.json`, or `claude login` |
| Codex | `~/.codex/config.toml` |
| Gemini CLI | `~/.gemini/` |
| pi | `~/.pi/agent/models.json` + `settings.json` |
| omp | `~/.omp/agent/models.yml` + `config.yml` |
| Hermes | `%LOCALAPPDATA%\hermes\config.yaml` (Windows) |

There are three common ways to set up a client.

1. Use the client's own login or credential manager.
2. For clients supporting custom endpoints, set the provider and base URL in that client's configuration.
3. To override a process environment variable, set `env` on the corresponding member in `config.json`. Replace the illustrative URL below with an endpoint supported by the client.

```json
{ "id": "kimi", "cmd": ["kimi", "acp"], "env": { "KIMI_BASE_URL": "https://example.invalid" } }
```

**Secrets entered in `env` or a launch command are stored as plain text in `config.json`.** The file is gitignored but can still end up in a ZIP, backup or screenshot. Prefer the client's own credential storage.

### Testing an online client

A green dot indicates a successful ACP connection. It does not verify model credentials or account balance. Ask the member a short question in **聊天** (Chat), replacing the ID below with its actual ID.

```text
@codex In one line, explain what you can help with. Leave the files unchanged.
```

If there is no reply, check the local client, its authentication, account balance and endpoint. In the room, check **模型与设置** → **配置**, the health panel and the audit trail. The reply guard may suppress gateway error bodies such as an invalid key or insufficient balance. Use your own provider logs to confirm the actual upstream model when a gateway rewrites model aliases.

## Adding an agent

### Via the UI (no restart)

**加入 Agent** opens the batch form. Select a preset such as Codex, Claude Code or Gemini CLI, or enter a custom ACP command. You can select the same client more than once. The form generates a unique ID for each instance. Opening it checks for local commands. **测试并加入** starts the connection tests, up to three at a time. You can correct and retry the failed entries without resubmitting successful ones.

For a single member, expand **单独添加成员** in the sidebar. **测试连接** runs a connection test. **添加** verifies the connection, saves the configuration and starts that client. The other members keep their sessions. A newly added member starts at the end of the current chat history.

### Give it a personality

Expand **人格（可选）** to set a colour, a short role tag, a role prompt and a speaking style. The roster shared with other members includes the tag or a short excerpt of the role. Keep these fields free of private data. If no role is set, the client ID may match a built-in role. Otherwise the room supplies a generic role. The single-member form suggests an unused colour when possible.

### Client commands and troubleshooting

`cmd` must start an ACP server without an interactive terminal. These examples reflect the project's integration experience. Check the options supported by your installed client.

| Agent | cmd | Gotcha |
|---|---|---|
| Claude Code | `npx -y --package=@agentclientprotocol/claude-agent-acp -- claude-agent-acp` | `claude login` first |
| Codex | `npx -y --package=@agentclientprotocol/codex-acp -- codex-acp` | expired credentials may produce `Authentication required` |
| Gemini | `gemini --acp` | native, no npx |
| pi | `npx -y --package=pi-acp -- pi-acp` | check provider and model configuration in pi |
| omp | `omp acp` | check the active provider and its credentials |
| Hermes | `hermes acp --accept-hooks` | Check which plugins and hooks will run before accepting them. |

- **Startup blocks.** Some clients require interactive login or plugin approval. Finish that step in a terminal. Only accept hooks you have reviewed and trust.
- **Cold start times out.** The default connection probe allows 25 seconds. A first-time `npx` download can take longer. Check installation and authentication in the terminal, then retry.
- **Windows paths.** For manual configuration, supply an array with the executable and each argument in separate entries. Quote paths containing spaces when using the UI's single-line input.
- **Custom bridge.** The local examples in `demo.py` and `tests/stub_acp_agent.py` show ACP requests and streaming notifications over standard I/O. Each line carries a JSON-RPC message. Send diagnostics to standard error.

## Room configuration

The `agents` array defines the available member IDs. `channels` selects a subset for each project. The first channel is the default. Without channels, the legacy `room` field or `main` supplies the default ID. Merge the example below into an existing configuration with the named members and directories.

```json
{
  "channels": [
    { "id": "work", "name": "Implementation", "agents": ["claude", "codex"], "cwd": "src" },
    { "id": "review", "name": "Review", "agents": ["gemini"], "conversation": { "run_budget_seconds": 90 } }
  ]
}
```

An empty channel roster inherits all enabled members. Roster order follows the top-level array. Each channel can override its working directory, instructions, conversation settings and data directory. Use distinct data directories. With at least two channels, use the room selector or start a specific room with `python server.py --channel work`. Switching rooms rebuilds the active room and reconnects clients. Only one room per server process can be active. Check for drafts in other tabs before switching.

### Conversation and execution limits

| Setting | Scope |
|---|---|
| `turn_timeout` | Maximum time for a single prompt. Can be overridden per member. |
| `idle_timeout` | Time without an ACP update. Waiting for approval counts as activity. Set to 0 to disable. |
| `conversation.run_budget_seconds` | Overall time budget for the run. Set to 0 for no cap. |
| `conversation.max_requests` | Number of prompt requests, including follow-ups. Defaults to 30. |
| `conversation.max_wakes_per_agent` | How often other agents may wake one member. Direct user mentions do not consume this limit. Defaults to 3. |
| `conversation.max_executions` | Tool calls observed by the room. Defaults to 40. |

An explicit 0 disables the corresponding request, wake or execution limit. These controls do not enforce a spending cap. The room only sees the tool activity reported by the client.

## How it works

- **Free conversation.** The example configuration and the first real quickstart use `conversation.mode = "free"`. Each step records its reply before the next one builds its prompt. Multiple mentions can form a parallel batch with the same preceding context.
- **Fixed rounds.** A missing conversation mode falls back to `round`. In that mode, `parallel_turns` controls whether members run concurrently within a round. Set it to `false` for sequential turns.
- **Jobs.** The selected dispatch mode controls job execution. Handoff forwards previous results, while parallel work and alternative implementations run independently.
- **Sessions and context.** In ordinary chat the room tracks a cursor per member. It passes along recent messages from other speakers, excluding isolated job messages. The newest six pending messages are limited to 4,000 characters each. Earlier ones are shortened to 120 characters each.
- **Recovery.** The room restores its local transcript separately from the client's ACP session. It uses saved session IDs and tries `session/resume` or `session/load` when supported. Otherwise it creates a new session. The room rebuilds its message cursors on restart.
- **Response handling.** The reply guard filters recognized gateway errors, tracebacks, empty responses and other unsuitable output before it reaches the transcript. Check logs and reports for sensitive information before sharing.
- **Latency.** The **慢在哪** panel shows median and p90 timings. Compare total turn latency with time to first token. Samples below 20 are flagged as insufficient for ranking. Older messages may lack first-token timings.

### Local storage and exports

The default transcript is `data/main/turns.jsonl`. Each room keeps its audit log, session mapping and job history under its data directory. **导出对话** exports the transcript. **清空对话** archives the existing transcript and session mapping and removes the current job index. It leaves the Git worktrees on disk.

The web client connects via `/ws?updates=1`. On reconnect, it restores a snapshot, including ongoing responses and approvals. The legacy `/ws` connection still supports full snapshots. Use `GET /api/history?limit=20` for recent messages, `GET /api/state?summary=1` for a summary or `GET /api/jobs/history` for recent jobs. Specify `channel_id` on job requests if the server has multiple rooms.

## Development

After creating the virtual environment, activate it and install the development requirements. The frontend suite requires Node.js 22 or newer. The worktree smoke test uses local Git.

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
python scripts/smoke-demo.py
python scripts/smoke-team.py
python scripts/smoke-worktrees.py
node --test tests/web_*.test.cjs
node scripts/check-links.mjs
```

The Python suite can also run via `bash test.sh` or `.\test.ps1` on Windows. The smoke tests use local ACP stubs and temporary projects. No model account is required.

| Location | Responsibility |
|---|---|
| `room.py`, `server.py` | Active room, chat sessions, FastAPI and WebSocket transport |
| `core/jobs.py`, `core/worktrees.py` | Job execution, history, handoff and worktree review |
| `core/agent.py`, `core/agent_admin.py` | ACP transport, connection probes and member management |
| `core/context.py`, `core/turntaking.py` | Context assembly and speaker selection |
| `web/` | Plain JavaScript and CSS, no build step |
| `tests/`, `scripts/` | Regression suites and offline verification |

## Status

ACP Room supports multiple configured rooms, member personas, discussion stages, skills, model switching where supported, chat search, persistent history, assignment reports and independent Git worktrees. A narrow-screen layout is available.

### Known limitations

- Only one room is active per server process. Side-by-side job panes display members of the same job.
- Members running concurrently cannot read each other's uncommitted replies. In a shared project they can still overwrite each other's files.
- Some clients omit token usage. A displayed zero can mean missing data.
- CLI noise cleanup depends on specific rules in `room.py`. Check `_NOISE_RE` if a new client injects additional warnings.
- The interface and most logs are in Chinese. See the [Chinese guide](GUIDE.md) for additional implementation notes.

## Contributing

The [contribution guide](../CONTRIBUTING.md) includes an English summary. Classify each new `core/` module in `tests/test_architecture.py` and keep host dependencies out of isolated modules. Preserve the ordering of dependent conversation steps. For a bug report, include the OS, Python version, client versions and redacted launch commands. Remove secrets and private paths first.

## License

MIT. See [LICENSE](../LICENSE).
