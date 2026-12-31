<p align="center">
  <img src="web/crew.svg" width="270" alt="三个编程助手一起核对任务清单">
</p>

<h1 align="center">ACP Room</h1>
<p align="center">
  <strong>让多个编程 Agent 在同一个房间分工写代码，由你审阅改动。</strong><br>
  可以混用 Claude Code、Codex、Gemini CLI，也可以启动同一客户端的多个实例。
</p>

<p align="center">
  <a href="https://github.com/ovo-pwp/acp-room/actions/workflows/tests.yml"><img src="https://github.com/ovo-pwp/acp-room/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.10%2B-4571bd" alt="Python 3.10+"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-7362ce" alt="MIT"></a>
</p>

<p align="center">
  <strong><a href="https://github.com/ovo-pwp/acp-room/archive/refs/heads/main.zip">下载源码 ZIP</a></strong> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="WORKSPACES.md">多方案审阅</a> ·
  <a href="docs/GUIDE.md">使用手册</a> ·
  <a href="README.en.md">English</a>
</p>

## 快速开始

[下载源码](https://github.com/ovo-pwp/acp-room/archive/refs/heads/main.zip)并完整解压。准备好 **Python 3.10+**、`venv` 和 `pip`。首次启动会联网安装依赖到项目下的 `.venv`，随后自动打开本机网页。保留终端窗口，浏览器未打开时访问终端显示的网址。

| 系统 | 加入真实 Agent | 先体验界面，无需模型账号 |
| --- | --- | --- |
| Windows | 双击 **启动真实房间.cmd** | 双击 **开始体验.cmd** |
| macOS / Linux | 在项目目录运行 `bash quickstart.sh --real` | 运行 `bash quickstart.sh` |

演示房间只生成模拟回复，退出后清空。**执行真实作业**需要先在本机安装、登录至少一种支持 [ACP](https://agentclientprotocol.com/) 的编程客户端，按需配置适配器和文件权限。使用 `npx` 的预设还需要 Node.js。模型调用可能消耗你的账号额度。

## 让两位 Agent 完成第一份作业

1. 在真实房间点 **批量加入 Agent**。选一个可信的项目目录，第一次也可以直接用空的 `workspace/`。工作目录只能在房间没有成员时更改。
2. 选择两个客户端，或**把同一个客户端点两次**。核对成员 ID 和启动命令，点 **测试并加入**。一次最多添加 8 位，失败的成员可以单独重试。
3. 等两位成员在线，打开 **布置作业 → 顺序交接**，把下表内容分别填入目标和分工，点 **开始作业**。

| 字段 | 可以直接试的内容 |
| --- | --- |
| 共同目标 | 写一个能去掉空行的小工具，并验证它保留了有效行的缩进。 |
| 第一位 · 实现 | 新建 `clean.py`，实现 `clean(text: str) -> str`。删除纯空白行，保留其他行的缩进，用换行符连接结果。 |
| 第二位 · 验收 | 阅读 `clean.py`，用 Python 标准库写 `test_clean.py`。覆盖空输入、连续空行和带缩进的行，运行测试，报告命令与结果。 |

在消息区检查工具审批，在 **查看结果** 下载 Markdown 报告。最后打开工作目录，自己运行一次 `python -m unittest test_clean`。成员状态「已返回」只表示收到了回复。

## 让不同方案从同一次提交出发

| 作业模式 | 谁做什么 | 文件放在哪里 |
| --- | --- | --- |
| **顺序交接** | 一人实现，下一人接收上一步的回复并检查产物 | 同一个目录 |
| **并行分工** | 多人同时做不同任务，建议提前划分文件 | 默认共享目录，可选独立 Git 工作树 |
| **同题多方案** | 至少两人各自实现完整需求，你决定采用哪份改动 | 每人一份独立的 Git 工作树 |

选择已有提交的 Git 仓库根目录，核对基线后启动「同题多方案」。在 **作业中心**（`Ctrl / ⌘ + K`）并排查看输出，打开 **审阅变更 → 双栏对比**，选中增删行写批注。点 **请求修改**，核对分支和接收人后确认发送，只有指定成员会在自己的工作树中返修。

工作树只带入已提交的版本。可以下载补丁，分支和工作树会保留，房间不会自动合并或推送。[查看审阅流程、补丁检查和恢复说明](WORKSPACES.md)

## 遇到问题

- **助手连不上或没有回复** — 先在终端确认客户端能登录并调用模型，再检查 ACP 启动命令。[各客户端排障](docs/GUIDE.md#各家-cli-的坑实测) · [模型与密钥](docs/GUIDE.md#模型和密钥从哪来-这个项目不管)
- **想换项目或自定义成员** — 查看[配置示例](config.example.json)和[完整手册](docs/GUIDE.md)。本地配置、历史和工作目录可能包含私密内容，请勿直接分享。
- **想参与开发** — 阅读[贡献指南](CONTRIBUTING.md)，或[提交问题](https://github.com/ovo-pwp/acp-room/issues/new/choose)。项目使用 [MIT 许可证](LICENSE)。
