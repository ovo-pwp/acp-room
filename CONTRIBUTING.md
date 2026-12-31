# 参与开发

[项目首页](README.md) · [使用与配置手册](docs/GUIDE.md) · [English guide](docs/GUIDE.en.md) · [独立工作树与审阅](WORKSPACES.md)

任务与交接逻辑位于 `core/jobs.py`，批量接入由 `core/agent_admin.py` 处理，独立 Git 工作树由 `core/worktrees.py` 管理。请使用临时目录和模拟进程做回归测试，避免触发已有配置中的真实客户端。

## 环境

Python 3.10+ 用于服务和 Python 测试。前端测试使用 Node.js 22+。验证独立工作树还需要安装 Git。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

Windows PowerShell 可用 `python -m venv .venv` 创建环境，然后运行 `.\.venv\Scripts\Activate.ps1` 和 `python -m pip install -r requirements-dev.txt`。

执行 `python demo.py` 可打开本地临时演示服务。需要使用真实助手时，请单独选择可信的项目目录，并参考[手册中的快速开始](docs/GUIDE.md#快速开始)。首次快速启动会自动创建空名册，无需先复制示例配置。

---

## 一条硬规则：`core/` 不许 import 宿主

`tests/test_architecture.py` 扫描核心模块的导入关系。将发言顺序、上下文组装、权限决策和回复检查等逻辑留在可单测的模块中，使用明确的接口与宿主通信。

### 加了新的 `core/` 模块怎么办

在 `tests/test_architecture.py` 的模块清单中明确归类，遗漏会使测试失败。

- `PURE` 模块不导入 `room`、`server` 或其他 ACP 传输实现。这个分类按导入关系划分，模块仍可包含文件操作或本地 Git 调用。
- `ALLOWED` 用于有具体理由的例外，例如 `agent_admin.py` 和 `config_opts.py` 复用 ACP 客户端。请写明原因。

### 如果一条测试开始需要 mock ACP

先检查业务规则能否抽成独立函数。房间与核心模块的交互可用假房间或最小接口验证，协议行为可用本仓库的 `tests/stub_acp_agent.py` 验证。常用的测试入口包括以下文件。

| 文件 | 做什么 |
|---|---|
| `test_room_seams.py` | 接缝：room 把什么交给了 core。定义了共用的假房间 |
| `test_room_pacing.py` | 耗时记账、墙钟预算、同批并行、按家超时 |
| `test_audit.py` | 审计字段 |
| `test_agent_memory.py` | 记忆写回 |
| `test_jobs.py` | 作业校验、交接和结果处理 |
| `web_jobs.test.cjs` | 作业表单、模式切换、重复提交和跨房状态 |
| `web_review.test.cjs` | 差异展示、批注和返修请求 |

使用 `Room.__new__(Room)` 创建测试替身时，需要手动提供被测方法使用的属性。修改 `Room.__init__` 后若多项测试同时出现 `AttributeError`，先核对替身是否同步更新。

## 测试

在已激活的虚拟环境中运行以下命令。

```bash
python -m pytest
python scripts/smoke-demo.py
python scripts/smoke-team.py
python scripts/smoke-worktrees.py
node --test tests/web_*.test.cjs
node scripts/check-links.mjs
```

- Python 测试也可用 `bash test.sh` 或 Windows 的 `.\test.ps1`。单文件示例为 `bash test.sh tests/test_policy.py -v`。
- 本地模拟 ACP 进程用于会话恢复、演示、共享目录协作和独立工作树验证。测试不应启动真实助手或访问付费模型。进行端到端测试时请把文件操作限定在临时项目中。
- `pytest.ini` 将项目内的弃用警告视为错误。新增回归测试时，请用测试名或 docstring 说明用户能观察到的故障。

## 提交

主题行用祈使句，正文说明为什么需要更改。以下是一个提交示例。

```
Add reply guard for gateway errors

omp returned 402/401 bodies that got recorded as normal turns. Worse, other
agents then quoted them as if they were content — the transcript showed
claude and pi debating an error message across several rounds.
```

改了行为就补测试。修了 bug 就试着写出会失败的那个用例——写不出来，说明还没定位到根因。

## 欢迎的 PR

参阅[手册中的待办方向](docs/GUIDE.md#还没做欢迎-pr)，也欢迎针对现有功能的改进。

- 在同一界面同时查看多个活动房间。
- 增加按日或按月计算的 token 预算。
- 改进窄屏操作、键盘导航和界面国际化。
- 补充有客户端版本与复现步骤的[适配器排查经验](docs/GUIDE.md#各家-cli-的坑实测)。
- 改进 `scripts/` 里的离线验收工具。

请保留前端无需构建的使用方式。涉及执行顺序的变更应说明适用的模式和依赖关系。

## 两条别踩的设计红线

**1. 保留前后依赖。** 自由发言的下一步要能看到前一步的提交结果。对应测试是 `tests/test_room_seams.py::test_自由发言默认串行而不是并行`。同一消息同时点名多位成员时，`TurnBatch` 可并行执行。固定轮询受 `parallel_turns` 控制。作业按选择的模式执行，顺序交接必须等前一步完成，并行分工和同题多方案可以独立执行。

**2. 被拦下的内容不进转录。** 空正文、网关错误、traceback 都不该写进 `turns.jsonl`。
一旦进去，它就会被别的 agent 当成「某个人说过的话」反复引用。
状态用 `wait` / `empty` / `blocked` 区分，审计里留痕，转录里不留。

---

## 报 Bug

请附操作系统、Python 版本、客户端名称和版本、脱敏后的启动命令与复现步骤。必要时附上 `data/<room>/audit.jsonl` 的相关几行或启动错误。界面问题请注明窗口尺寸和浏览器，截图请先脱敏。

**不要附上完整配置、令牌、登录链接、个人目录和项目内容。** 提交前请检查命令参数、环境变量、客户端输出、网关错误和截图。

## For non-Chinese contributors

See the [English guide](docs/GUIDE.en.md) for setup, job modes and troubleshooting.

1. Classify each new core module in `tests/test_architecture.py` as `PURE` or `ALLOWED`. Explain any required exception.
2. Use local stubs for ACP protocol tests. Keep tests independent of real clients, paid models and private configuration.
3. Run `python -m pytest`, the relevant smoke tests and `node --test tests/web_*.test.cjs`. Check documentation with `node scripts/check-links.mjs`.
4. Preserve the order of dependent steps in free conversation and sequential handoff. Independent mention batches, parallel assignments and alternative implementations may run concurrently.
5. Keep blocked replies out of the transcript. Remove credentials and private project data from bug reports. Issues in English are welcome.
