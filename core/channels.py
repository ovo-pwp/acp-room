"""房间与联系人框架 —— 一个进程里可以有不止一间房。

## 为什么需要这一层

改之前，"房间"是散在四处的三个东西：

    config.json 顶层 `"room": "名字"`  →  只决定 `data/<名字>/` 落在哪
    顶层 `agents`                     →  谁在场
    顶层 `cwd` / `conversation`        →  在哪儿干活、怎么发言

于是"再开一间房"这件事没有答案：改 `"room"` 会换目录，但名册、人格、预算全都跟着换，
而且得重启进程、手改 JSON。真实想要的是**同一套 agent，两种用法**——
比如「工作间」只留会改文件的两个、「评审间」四个都在且每轮必须各自表态、
「问答间」不进 cwd 也不许跑工具。这三间的差别是**房间**的差别，不是 agent 的差别。

所以把"一间房"收敛成一个值对象：`Channel`。它只描述**编排**（谁在场、在哪、额外规则、
发言口径），不碰连接、不碰进程——那些还是 `room.py` 的事。

## 三条不可省

1. **兼容优先。** 没有 `channels` 字段的旧配置必须**逐字节地**得到今天的行为，
   所以 `from_config` 在没有这一段时合成一间"继承一切"的默认房，id 取旧的 `"room"`
   （再没有就是 `main`），目录名不变、历史不搬家。
2. **名册是子集，不是新集合。** 一间房只能从顶层 `agents` 里挑人，不能凭空造 agent。
   造人的入口是 `agent_admin`（界面里加），那是全局的。这条限制让"加一个 agent"
   只需要改一处，也保证不会有一间房引用了一个不存在的 id 然后静默少一个人——
   引用不到就单独报出来（`missing_ids`）。
3. **数据目录跟着房走，且只有这一个地方算。** `Store` / `Audit` / `Attachments` /
   `Memory` 四处原本各写一次 `cfg.get("room", "main")`；漏改一处就会出现
   「对话在 A 目录、审计在 B 目录」这种事后极难拼回去的错位。

`data_dir` 单独留一个口子，是为了改名：房可以叫 `review`，而历史已经在
`data/main` 里躺着——让人先复制目录再改名，比让程序猜他要什么诚实。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 默认房的名字。**必须**和旧行为一致：`core/store.py` 那边一直是 `room or "main"`，
# 改了它，老用户的整段历史就"消失"了（文件还在，只是不读了）。
LEGACY_ID = "main"


@dataclass(frozen=True)
class Channel:
    """一间房。字段全是**声明**，没有一样是运行时状态。"""

    id: str
    name: str = ""
    #: 在场的人（顶层 agents 的 id 子集）。空元组 = 全部在场。
    agent_ids: tuple[str, ...] = ()
    #: 这房的工作目录。空串 = 继承顶层 `cwd`。相对路径由 room 按仓库根解析。
    cwd: str = ""
    #: 追加到房间规则后面的这段话。空的 = 只有通用规则。
    instructions: str = ""
    #: 只覆盖 `conversation` 里出现的那几项，其余继承顶层。
    conversation: dict[str, Any] = field(default_factory=dict)
    #: 落盘目录名。空 = 用 `id`。给"改了房名但历史在旧目录"留的口子。
    dir_name: str = ""

    @property
    def label(self) -> str:
        return self.name or self.id

    @property
    def data_dir(self) -> str:
        """这间的历史落在 `data/<这里>`。全项目只有这一处决定它。"""
        return self.dir_name or self.id

    def roster(self, all_ids: list[str] | tuple[str, ...]) -> list[str]:
        """在场的人 = 顶层名册 ∩ 本房点的名，**顺序按顶层**。

        顺序按顶层而不是按房里的写法，是因为名册顺序就是轮询模式的发言顺序：
        房只该决定"谁在场"，不该顺手改写"谁先说"。两件事混在一处，
        调发言顺序的人就去翻名册，翻完发现是被别的房影响的。
        """
        if not self.agent_ids:
            return list(all_ids)
        wanted = set(self.agent_ids)
        return [a for a in all_ids if a in wanted]

    def missing_ids(self, all_ids: list[str] | tuple[str, ...]) -> list[str]:
        """房里点了名、但顶层根本没有的 id。

        单独报出来是必需的：`roster` 会静默把它们过滤掉，症状是
        「配置里明明四个人，界面上只有三个」，而没有任何一处说过为什么。
        """
        have = set(all_ids)
        return [a for a in self.agent_ids if a not in have]

    def merged_conversation(self, defaults: dict[str, Any] | None) -> dict[str, Any]:
        out = dict(defaults or {})
        out.update(self.conversation or {})
        return out

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.label,
            "agents": list(self.agent_ids),
            "cwd": self.cwd,
            "instructions": self.instructions,
            "conversation": dict(self.conversation),
            "dir": self.data_dir,
            # 界面要能说"这房继承了几个人"，否则空 agent_ids 显示成空名册，
            # 看着像坏了。
            "inherits_all": not self.agent_ids,
        }


def from_config(cfg: dict[str, Any]) -> list[Channel]:
    """解析 `channels`，没有就合成一间继承一切的默认房。

    旧的 `"room": "名字"` 在这里被当成默认房的 id——它本来就只起这个作用。
    """
    raw = cfg.get("channels")
    if not isinstance(raw, list) or not raw:
        return [legacy(cfg)]
    out: list[Channel] = []
    seen: set[str] = set()
    for spec in raw:
        ch = _one(spec)
        if ch.id in seen:
            # 两房同 id = 同一份历史被两个名册来回写。这不是"少见"，这是手抄配置，
            # 必须当场失败而不是后写覆盖先写。
            raise ValueError(f"channels 里 id 重复：{ch.id!r}")
        seen.add(ch.id)
        out.append(ch)
    return out


def legacy(cfg: dict[str, Any]) -> Channel:
    """旧配置的那间房：什么都别改，目录沿用 `"room"`。"""
    rid = str(cfg.get("room") or LEGACY_ID)
    return Channel(id=rid, name=rid)


def find(channels: list[Channel], cid: str | None) -> Channel:
    """按 id 取一间；`cid` 为空 = 第一间（配置里写的顺序就是默认顺序）。

    取不到时报错要把现有 id 列出来：让人去翻配置，不如直接把话说完。
    """
    if not channels:
        raise ValueError("配置里没有 channels（而且默认房也没合成出来）")
    if not cid:
        return channels[0]
    for ch in channels:
        if ch.id == cid:
            return ch
    have = "、".join(c.id for c in channels)
    raise KeyError(f"没有这个房间：{cid!r}。配置里现有的是 {have}")


def _one(spec: dict[str, Any]) -> Channel:
    cid = str(spec.get("id") or "").strip()
    if not cid:
        raise ValueError(f"channels 里有一条没有 id：{spec!r}")
    return Channel(
        id=cid,
        name=str(spec.get("name") or cid),
        agent_ids=tuple(str(a) for a in (spec.get("agents") or [])),
        cwd=str(spec.get("cwd") or ""),
        instructions=str(spec.get("instructions") or ""),
        conversation=dict(spec.get("conversation") or {}),
        dir_name=str(spec.get("dir") or ""),
    )


def summary(channels: list[Channel], all_ids: list[str] | tuple[str, ...]) -> list[dict[str, Any]]:
    """给界面的那份房间列表（含名册缺失的告警，一条不漏）。

    告警放在这里而不是只在启动日志里打一行：启动日志会滚掉，而"这房少了一个人"
    是要挂在按钮上让人看见的东西。
    """
    rows = []
    for ch in channels:
        row = ch.as_dict()
        row["roster"] = ch.roster(all_ids)
        missing = ch.missing_ids(all_ids)
        row["missing_agents"] = missing
        row["warn"] = (f"名册里这些 id 在配置里不存在，本房不会有人：{'、'.join(missing)}"
                       if missing else "")
        rows.append(row)
    return rows
