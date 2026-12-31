<p align="center">
  <img src="web/crew.svg" width="270" alt="Three coding agents sharing a checklist">
</p>

<h1 align="center">ACP Room</h1>
<p align="center">
  <strong>Bring your coding agents into one room. Split the work and review the changes.</strong><br>
  Use Claude Code, Codex, Gemini CLI or other ACP clients, including multiple instances of one client.
</p>

<p align="center">
  <a href="https://github.com/ovo-pwp/acp-room/actions/workflows/tests.yml"><img src="https://github.com/ovo-pwp/acp-room/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.10%2B-4571bd" alt="Python 3.10+"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-7362ce" alt="MIT"></a>
</p>

<p align="center">
  <strong><a href="https://github.com/ovo-pwp/acp-room/archive/refs/heads/main.zip">Download source ZIP</a></strong> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="WORKSPACES.md">Worktrees (中文)</a> ·
  <a href="docs/GUIDE.en.md">User guide</a> ·
  <a href="README.md">简体中文</a>
</p>

## Quick start

[Download and extract the source](https://github.com/ovo-pwp/acp-room/archive/refs/heads/main.zip). You need **Python 3.10+** with `venv` and `pip`. On first launch the script downloads dependencies into `.venv` and opens a local web page. Keep the terminal open. If the browser does not open, follow the URL printed in the terminal.

| System | Work with real agents | Try the UI without a model account |
| --- | --- | --- |
| Windows | Double-click **启动真实房间.cmd** | Double-click **开始体验.cmd** |
| macOS / Linux | Run `bash quickstart.sh --real` in the project folder | Run `bash quickstart.sh` |

The demo uses scripted replies and forgets the conversation on exit. For **real work**, install and sign in to at least one [ACP](https://agentclientprotocol.com/)-compatible client. Configure its adapter and tool permissions. Presets using `npx` require Node.js. Your provider may charge for usage.

## Give two agents their first task

The interface is in Chinese. The labels below match the buttons in the app.

1. In a real room, open **批量加入 Agent** (add agents). Choose a trusted project folder or start with the empty `workspace/`. You can change the directory while the room has no members.
2. Choose two clients or **click the same client twice**. Check the IDs and commands, then click **测试并加入** (test and add). Add up to eight agents per batch and retry failed connections individually.
3. When both are online, open **布置作业** (assign work), choose **顺序交接** (handoff), enter the example below and click **开始作业** (start).

| Field | Example |
| --- | --- |
| Shared goal | Write a small tool that removes blank lines and verify it preserves indentation. |
| First agent | Create `clean.py` with a function `clean(text: str) -> str`. Drop whitespace-only lines. Keep indentation on other lines and join them with a newline. |
| Second agent | Read `clean.py`. Write `test_clean.py` using Python's unittest. Cover empty input, consecutive blank lines and indented text. Run the tests and report the command and result. |

Review permission requests in the conversation. Download the Markdown report from **查看结果** (results). A reply only confirms the agent responded. Check the files and run `python -m unittest test_clean` in the workspace yourself.

## Compare implementations

| Mode | Assignment | Working files |
| --- | --- | --- |
| **顺序交接** · Handoff | Each agent receives the previous result and can inspect the files | Shared folder |
| **并行分工** · Parallel | Give agents distinct tasks and agree on file ownership | Shared folder or separate Git worktrees |
| **同题多方案** · Alternatives | Two or more agents each implement the whole requirement | One Git worktree per agent |

Choose the root of a Git repository with at least one commit. Check the base commit before starting. Open **作业中心** (job center, `Ctrl / ⌘ + K`) to follow progress, then **审阅变更 → 双栏对比** to compare two diffs against the same base. Select changed lines, add feedback and click **请求修改**. Confirm the branch and recipient to send the revision request to that agent alone.

Worktrees start from the committed version. Export a patch before requesting revisions if you want a snapshot. Branches and worktrees remain on disk. The room does not merge or push automatically. [Review and recovery details in Chinese](WORKSPACES.md)

## Help and development

- **No reply?** Check that your client can access a model from the terminal, then verify its ACP command. [Setup and troubleshooting](docs/GUIDE.en.md)
- **Custom configuration** — See the [example configuration](config.example.json). Your own settings, history and working files may contain private data. Review them before sharing.
- **Contribute** — Read the [contributing guide](CONTRIBUTING.md) or [open an issue](https://github.com/ovo-pwp/acp-room/issues/new/choose). Released under the [MIT License](LICENSE).
