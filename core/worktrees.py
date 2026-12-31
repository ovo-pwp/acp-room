"""作业使用的本地 Git 工作树。仅创建独立分支和展示差异，不提交、合并或清理。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import uuid
from pathlib import Path


class WorkspaceError(ValueError):
    """可以在界面显示的工作树错误。"""


MAX_FILES = 80
MAX_FILE_BYTES = 512 * 1024
MAX_PATCH_BYTES = 2 * 1024 * 1024
_DIFF = ("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
         "--src-prefix=a/", "--dst-prefix=b/")


def _git(directory: Path, *args: str, allow_one=False, data=None) -> bytes:
    # 不继承调用进程的仓库/索引覆盖，不启用钩子、外部 diff 或缺失对象自动下载。
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="",
               GIT_NO_LAZY_FETCH="1", GIT_LITERAL_PATHSPECS="1", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_REPLACE_OBJECTS="1", LC_ALL="C")
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
           "-c", "core.quotePath=false", "-c", "submodule.recurse=false", *args]
    try:
        result = subprocess.run(cmd, cwd=directory, env=env, input=data or b"", timeout=60,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as exc:
        raise WorkspaceError("未找到 Git 或工作目录，请检查 Git 安装和项目路径") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorkspaceError("本地 Git 操作未完成，请检查项目目录与权限") from exc
    if result.returncode != 0 and not (allow_one and result.returncode == 1):
        raise WorkspaceError("Git 操作失败，请检查仓库、分支及 Git 版本")
    return result.stdout


def _sensitive(name: str) -> bool:
    for part in name.lower().split("/"):
        if part in (".env.example", ".env.sample", ".env.template"):
            continue
        if (part == ".env" or part.startswith(".env.") or
                part in {".ssh", ".aws", ".npmrc", ".netrc", ".git-credentials",
                         "id_rsa", "id_ed25519", "credentials.json", "secrets.json"} or
                part.endswith((".pem", ".key", ".pfx", ".p12", ".jks"))):
            return True
    return False


def _linked(path: Path) -> bool:
    # Windows 的目录联接也可以把路径重定向到工作树外。
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _repo(cwd) -> Path:
    root = Path(cwd).resolve(strict=True)
    if not root.is_dir():
        raise WorkspaceError("请先选择本地 Git 仓库的根目录")
    try:
        top = _git(root, "rev-parse", "--show-toplevel").decode().rstrip("\n")
    except WorkspaceError as exc:
        if exc.__cause__ is not None:
            raise
        raise WorkspaceError("当前目录不是可读取的本地 Git 仓库，请检查项目路径及权限") from exc
    if Path(top).resolve() != root:
        raise WorkspaceError("请选择 Git 仓库根目录，不能使用其中的子目录")
    if _git(root, "config", "--name-only", "--get-regexp",
            r"^filter\..*\.(clean|smudge|process)$", allow_one=True):
        raise WorkspaceError("此仓库配置了外部文件过滤器，暂不支持隔离执行")
    return root


def _base(root: Path) -> str:
    try:
        head = _git(root, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    except WorkspaceError as exc:
        raise WorkspaceError("请先在 Git 仓库中完成一次提交") from exc
    # 只检出已提交内容。若基准本身跟踪了私密文件或链接，不能安全复制它。
    for entry in _git(root, "ls-tree", "-rz", head).split(b"\0"):
        if entry:
            header, name = entry.split(b"\t", 1)
            if header.startswith(b"120000") or _sensitive(name.decode()):
                raise WorkspaceError("当前提交包含符号链接或敏感文件，无法创建隔离工作树")
    return head


def _pool(root: Path) -> Path:
    key = hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:16]
    parent = Path.home().resolve()
    for segment in (".acp-room", "worktrees", key):
        parent /= segment
        if os.path.lexists(parent) and _linked(parent):
            raise WorkspaceError("工作树存放目录不能是链接")
    if parent.is_relative_to(root) or root.is_relative_to(parent):
        raise WorkspaceError("工作树存放目录与项目目录不能互相嵌套")
    return parent


def inspect_repo(cwd) -> dict:
    try:
        root = _repo(cwd)
        _pool(root)
        head = _base(root)
        branch = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD", allow_one=True)
        dirty = bool(_git(root, "status", "--porcelain", "-z"))
        return dict(available=True, reason="", head=head, branch=branch.decode().strip(), dirty=dirty)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        reason = str(exc) if isinstance(exc, WorkspaceError) else "项目路径或文件名不可用"
        return dict(available=False, reason=reason, head="", branch="", dirty=False)


def create(cwd, job_id: str, aid: str, base: str) -> dict:
    """每个成员固定到审核时的同一个提交，即使主目录有尚未提交的改动。"""
    if not all(isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", s)
               for s in (job_id, aid)):
        raise WorkspaceError("作业或成员编号无效")
    try:
        root = _repo(cwd)
        if _base(root) != base:
            raise WorkspaceError("项目的 HEAD 已变化，请重新确认作业基准")
        pool = _pool(root)
        pool.mkdir(parents=True, exist_ok=True, mode=0o700)
        token = uuid.uuid4().hex[:16]
        branch = f"acp-room/{job_id[:12]}/{aid}-{token}"
        path = pool / token
        workspace = dict(path=str(path), branch=branch, base=base)
        if os.path.lexists(path):
            raise WorkspaceError("工作树路径已被占用，请重新提交")
        _git(root, "worktree", "add", "--quiet", "--no-track", "-b", branch, str(path), base)
        # 凭据放在工作树外，客户端返回的路径或被修改过的 job.json 不能单独决定读取位置。
        with (pool / f"{token}.json").open("x", encoding="utf-8") as out:
            json.dump(workspace, out)
        return workspace
    except WorkspaceError:
        raise
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        raise WorkspaceError("无法创建工作树，请检查用户目录及可用空间") from exc


def _location(cwd, workspace: dict) -> Path:
    root = _repo(cwd)
    pool = _pool(root)
    token = Path(workspace["path"]).name
    if not re.fullmatch("[0-9a-f]{16}", token):
        raise WorkspaceError("工作树编号无效")
    path, record = pool / token, pool / f"{token}.json"
    if str(path) != workspace["path"] or _linked(path) or _linked(record) or _linked(path / ".git"):
        raise WorkspaceError("工作树路径无效")
    saved = json.loads(record.read_text(encoding="utf-8"))
    if (any(saved[k] != workspace[k] for k in ("base", "branch", "path")) or
            not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", saved["base"]) or
            not re.fullmatch(r"acp-room/[\w-]{1,12}/[\w-]+-" + token, saved["branch"])):
        raise WorkspaceError("工作树记录不匹配")
    # 双向核对 Git 的登记，拒绝将 .git 文件改指其他仓库或同仓库的其他成员。
    common = root / _git(root, "rev-parse", "--git-common-dir").decode().rstrip("\n")
    admin = common / "worktrees" / token
    dotgit = path / ".git"
    if (_linked(admin.parent) or _linked(admin) or _linked(admin / "gitdir")
            or _linked(admin / "commondir") or _linked(admin / "HEAD")):
        raise WorkspaceError("工作树登记不能使用链接")
    pointer = dotgit.read_text(encoding="utf-8").rstrip("\n")
    back = (admin / "gitdir").read_text(encoding="utf-8").rstrip("\n")
    repo_dir = (admin / "commondir").read_text(encoding="utf-8").rstrip("\n")
    if (not pointer.startswith("gitdir: ") or
            Path(os.path.abspath(path / pointer[8:])) != admin or
            Path(os.path.abspath(admin / back)) != dotgit or
            Path(os.path.abspath(admin / repo_dir)) != common or
            _git(path, "symbolic-ref", "HEAD").decode().strip() != "refs/heads/" + saved["branch"] or
            Path(_git(path, "rev-parse", "--show-toplevel").decode().rstrip("\n")) != path):
        raise WorkspaceError("工作树已移动、失效或切换到其他分支")
    return path


def validate(cwd, workspace: dict) -> bool:
    try:
        _location(cwd, workspace)
        return True
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return False


def _changes(path: Path, base: str) -> dict:
    # 以已批准的提交为准，同时覆盖成员自行提交、暂存和未暂存的差异。
    raw = _git(path, *_DIFF, "--raw", "--no-abbrev", "-z", base, "--").split(b"\0")
    changes = {}
    for header, name in zip(raw[::2], raw[1::2]):
        _, mode, old, _, status = header.decode().split()
        changes[name.decode()] = (status, old, mode)
    for name in _git(path, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if name:
            text = name.decode()
            changes[text] = ("M", "", "conflict") if text in changes else ("A", "", "untracked")
    ignored = _git(path, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z")
    for name in ignored.split(b"\0"):
        if name and _sensitive(name.decode()):
            changes[name.decode()] = ("A", "", "ignored")
    return changes


def _omit_reason(path: Path, name: str, mode: str, old_size: int) -> str:
    if _sensitive(name):
        return "敏感文件"
    if mode == "conflict":
        return "已暂存删除但文件仍在，请先处理索引与工作区的冲突"
    if mode in {"120000", "160000"} or Path(name).is_absolute() or ".." in Path(name).parts:
        return "链接或子模块"
    if old_size > MAX_FILE_BYTES:
        return "原文件过大"
    for part in Path(name).parts:
        path /= part
        if not os.path.lexists(path):
            return ""
        if _linked(path):
            return "链接"
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        return "非普通文件或硬链接"
    return "文件过大" if info.st_size > MAX_FILE_BYTES else ""


def diff(cwd, workspace: dict) -> dict:
    """所有路径以仓库为基准。每项 diff 均使用 Git 自身的补丁格式，可保留空文件和行尾。"""
    try:
        path = _location(cwd, workspace)
        base = workspace["base"]
        changes = _changes(path, base)
        names = sorted(changes)[:MAX_FILES]
        truncated = len(names) < len(changes)
        old = [changes[n][1] for n in names if changes[n][1].strip("0")]
        sizes = {}
        if old:
            raw = _git(path, "cat-file", "--batch-check=%(objectsize)",
                       data=("\n".join(old) + "\n").encode())
            sizes = dict(zip(old, map(int, raw.splitlines())))
        files, total = [], 0
        for name in names:
            status, oid, mode = changes[name]
            item = dict(path=name, status=status, additions=0, deletions=0, diff="", binary=False)
            files.append(item)
            reason = _omit_reason(path, name, mode, sizes.get(oid, 0))
            if not reason:
                if mode == "untracked":
                    data = _git(path, *_DIFF, "--no-index", "--", "/dev/null", name, allow_one=True)
                else:
                    data = _git(path, *_DIFF, base, "--", name)
                if not data:
                    reason = "文件状态已变化，请刷新后重试"
                elif b"\nBinary files " in data or b"\0" in data:
                    reason = "二进制文件"
                    item["binary"] = True
                elif total + len(data) > MAX_PATCH_BYTES:
                    reason = "差异总量过大"
                else:
                    try:
                        item["diff"] = data.decode()
                    except UnicodeDecodeError:
                        reason = "非 UTF-8 文本"
                        item["binary"] = True
                    total += len(data)
                    body = data.partition(b"\n@@ ")[2]
                    item["additions"] = body.count(b"\n+")
                    item["deletions"] = body.count(b"\n-")
            if reason:
                item["omitted"] = reason
                truncated = True
        return {"files": files, "truncated": truncated}
    except WorkspaceError:
        raise
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        raise WorkspaceError("无法完整读取此工作树，请检查路径和文件状态") from exc


def patch(cwd, workspace: dict) -> bytes:
    result = diff(cwd, workspace)
    if result["truncated"]:
        reasons = {f["omitted"] for f in result["files"] if "omitted" in f}
        raise WorkspaceError("无法完整导出补丁：" + ("、".join(sorted(reasons)) or "文件数量超限"))
    return "".join(f["diff"] for f in result["files"]).encode()
