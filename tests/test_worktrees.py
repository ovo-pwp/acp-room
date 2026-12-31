"""仅使用临时 HOME 和临时 Git 仓库，验证隔离、越界拒绝和补丁可应用性。"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from core import worktrees as wt

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="需要本机 Git")


def git(repo, *args, data=b""):
    return subprocess.run(["git", *args], cwd=repo, input=data, capture_output=True,
                          check=True, timeout=30).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.upper().startswith("GIT_"):
            monkeypatch.delenv(name)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    project = tmp_path / "临时 项目"
    project.mkdir()
    git(project, "init", "-q")
    git(project, "symbolic-ref", "HEAD", "refs/heads/main")
    git(project, "config", "user.email", "test@example.invalid")
    git(project, "config", "user.name", "test")
    (project / "说明 文件.txt").write_bytes(b"before\n")
    (project / "remove").write_bytes(b"removed")
    (project / ".gitignore").write_bytes(b".env*\nignored.log\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "base")
    return project


def create(repo, aid="writer"):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    return wt.create(repo, "job-123", aid, head)


def test_isolation_keeps_dirty_worktree_index_and_local_secrets_untouched(repo):
    initial = wt.inspect_repo(repo)
    assert initial["available"] and not initial["dirty"] and initial["branch"] == "main"
    name = "说明 文件.txt"
    (repo / name).write_bytes(b"staged")
    git(repo, "add", name)
    (repo / name).write_bytes(b"private changes")
    (repo / ".env").write_bytes(b"local")
    (repo / "draft.txt").write_bytes(b"untracked")
    index = (repo / ".git/index").read_bytes()
    assert wt.inspect_repo(repo)["dirty"]
    one, two = create(repo), create(repo, "reviewer")
    assert one["branch"] != two["branch"] and one["base"] == two["base"] == initial["head"]
    for workspace in (one, two):
        root = Path(workspace["path"])
        assert root.is_relative_to(Path.home()) and not root.is_relative_to(repo)
        assert (root / name).read_bytes() == b"before\n"
        assert not (root / ".env").exists() and not (root / "draft.txt").exists()
        assert wt.validate(repo, workspace)
    (Path(one["path"]) / name).write_bytes(b"only in first")
    assert wt.patch(repo, two) == b""
    assert (repo / ".git/index").read_bytes() == index
    assert (repo / name).read_bytes() == b"private changes"
    assert git(repo, "symbolic-ref", "--short", "HEAD") == b"main\n"


def test_patch_combines_committed_staged_unstaged_and_new_utf8_files(repo):
    workspace = create(repo)
    root = Path(workspace["path"])
    (root / "remove").unlink()
    git(root, "commit", "-qam", "removed by member")
    (root / "说明 文件.txt").write_bytes(b"intermediate\n")
    (root / "staged").write_bytes(b"also new\n")
    git(root, "add", ".")
    (root / "说明 文件.txt").write_bytes(b"one\ntwo\n")
    (root / "空 文件").touch()
    (root / "新 文件.txt").write_bytes("无行尾".encode())
    (root / "ignored.log").write_bytes(b"ignore")
    before = git(root, "ls-files", "--stage", "-z")
    review = wt.diff(repo, workspace)
    assert not review["truncated"]
    files = {f["path"]: f for f in review["files"]}
    assert {k: v["status"] for k, v in files.items()} == {
        "remove": "D", "说明 文件.txt": "M", "staged": "A", "新 文件.txt": "A", "空 文件": "A"}
    changed = files["说明 文件.txt"]
    assert (changed["additions"], changed["deletions"]) == (2, 1)
    assert "-before" in changed["diff"] and "+two" in changed["diff"]
    patch = wt.patch(repo, workspace)
    assert git(root, "ls-files", "--stage", "-z") == before
    git(repo, "apply", "--check", "--index", "-", data=patch)
    git(repo, "apply", "-", data=patch)
    for name in files:
        if name == "remove":
            assert not (repo / name).exists()
        else:
            assert (repo / name).read_bytes() == (root / name).read_bytes()


def test_foreign_paths_aliases_metadata_and_branch_swaps_are_rejected(repo):
    workspace = create(repo)
    root = Path(workspace["path"])
    for value in (dict(workspace, path=str(repo)), dict(workspace, branch="main"),
                  dict(workspace, base="0" * 40), {}, None):
        assert not wt.validate(repo, value)
        with pytest.raises(wt.WorkspaceError):
            wt.diff(repo, value)
    git(root, "checkout", "--detach", "-q")
    assert not wt.validate(repo, workspace)
    git(root, "checkout", "-q", workspace["branch"])
    # Git for Windows 默认把 .git 标为隐藏文件，不能用 CREATE_ALWAYS 打开。
    with (root / ".git").open("r+b") as pointer:
        pointer.write(f"gitdir: {repo / '.git'}\n".encode())
        pointer.truncate()
    assert not wt.validate(repo, workspace)


def test_incomplete_changes_never_produce_a_partial_patch(repo, monkeypatch):
    workspace = create(repo)
    root = Path(workspace["path"])
    (root / "safe").write_bytes(b"safe\n")
    (root / "blob").write_bytes(b"\0binary-secret")
    (root / ".env.local").write_bytes(b"ignored-secret")
    (root / "keys.pem").write_bytes(b"private-key")
    (root / "large").write_bytes(b"a" * (wt.MAX_FILE_BYTES + 1))
    review = wt.diff(repo, workspace)
    files = {f["path"]: f for f in review["files"]}
    assert review["truncated"] and files["blob"]["binary"] and files["safe"]["diff"]
    for name in ("blob", ".env.local", "keys.pem", "large"):
        assert not files[name]["diff"] and files[name]["omitted"]
    with pytest.raises(wt.WorkspaceError):
        wt.patch(repo, workspace)
    monkeypatch.setattr(wt, "MAX_FILES", 1)
    assert len(wt.diff(repo, workspace)["files"]) == 1


def test_unsafe_baselines_and_arguments_are_refused(repo):
    assert not wt.inspect_repo(repo.parent)["available"]
    nested = repo / "nested"
    nested.mkdir()
    assert not wt.inspect_repo(nested)["available"]
    head = wt.inspect_repo(repo)["head"]
    for job, aid, base in (("../job", "agent", head), ("job", "a/b", head), ("job", "a", "HEAD")):
        with pytest.raises(wt.WorkspaceError):
            wt.create(repo, job, aid, base)
    (repo / ".env").write_bytes(b"test")
    git(repo, "add", "-f", ".env")
    git(repo, "commit", "-qm", "unsafe")
    assert not wt.inspect_repo(repo)["available"]
    with pytest.raises(wt.WorkspaceError):
        create(repo)


def test_linked_files_are_not_followed(repo):
    workspace = create(repo)
    root = Path(workspace["path"])
    outside = repo.parent / "outside"
    outside.write_bytes(b"never reveal")
    try:
        (root / "link").symlink_to(outside)
    except OSError:  # Windows 非开发者模式可用硬链接覆盖文件越界分支
        os.link(outside, root / "link")
    review = wt.diff(repo, workspace)
    assert review["truncated"] and "never reveal" not in str(review)
    with pytest.raises(wt.WorkspaceError):
        wt.patch(repo, workspace)


def test_index_only_removal_and_oversize_cannot_export_misleading_patches(repo, monkeypatch):
    workspace = create(repo)
    root = Path(workspace["path"])
    git(root, "rm", "--cached", "--", "remove")
    with pytest.raises(wt.WorkspaceError, match="冲突"):
        wt.patch(repo, workspace)
    git(root, "add", "remove")
    (root / "extra").write_bytes(b"addition\n")
    monkeypatch.setattr(wt, "MAX_PATCH_BYTES", 1)
    with pytest.raises(wt.WorkspaceError, match="过大"):
        wt.patch(repo, workspace)


def test_head_change_requires_confirmation_and_unborn_branch_is_unavailable(repo):
    old_head = wt.inspect_repo(repo)["head"]
    git(repo, "commit", "-q", "--allow-empty", "-m", "updated")
    with pytest.raises(wt.WorkspaceError, match="HEAD"):
        wt.create(repo, "job", "a", old_head)
    empty = repo.parent / "empty"
    empty.mkdir()
    git(empty, "init", "-q")
    info = wt.inspect_repo(empty)
    assert not info["available"] and "提交" in info["reason"]
