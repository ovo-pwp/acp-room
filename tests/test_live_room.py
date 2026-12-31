"""使用临时房间和内存连接验证直播、重连与持久化。"""
import asyncio
import json

from room import Turn
from tests.test_room_orchestrate import build


class Socket:
    def __init__(self, updates=True):
        self.query_params = {"updates": "1"} if updates else {}
        self.messages = []

    async def send_text(self, data):
        self.messages.append(json.loads(data))


def test_state_updates_keep_legacy_clients_and_skip_transcript(tmp_path):
    room = build(tmp_path)
    room.transcript = [Turn(i, "human", "你", "旧消息" * 80, 1) for i in range(1, 501)]
    room.seq = 500
    full, small = Socket(False), Socket()
    room.sockets.update([full, small])
    asyncio.run(room.push_state())
    assert len(full.messages[0]["turns"]) == 500
    assert "turns" not in small.messages[0]
    assert small.messages[0]["count"] == 500
    assert "旧消息" not in json.dumps(small.messages[0], ensure_ascii=False)
    assert len(room.snapshot()["turns"]) == 500


def test_disconnect_while_broadcasting(tmp_path):
    room = build(tmp_path)
    other = Socket()

    class Disconnected(Socket):
        async def send_text(self, data):
            room.sockets.discard(self)
            raise ConnectionError("client left")

    room.sockets.update([other, Disconnected()])
    asyncio.run(room.broadcast({"type": "notice", "text": "hi"}))
    assert room.sockets == {other}
    assert other.messages == [{"type": "notice", "text": "hi"}]


def test_reconnect_restores_only_active_text_and_pending_cards(tmp_path):
    room = build(tmp_path)

    async def exercise():
        room.streaming["pi"] = "前半段"
        request = {"id": "perm1", "type": "permission", "agent": "pi"}
        future = asyncio.get_running_loop().create_future()
        room.perm_waiters["perm1"] = (future, request)
        snap = room.web_snapshot()
        assert snap["streaming"] == {"pi": "前半段"}
        assert snap["permissions"] == [request]
        assert "permissions" not in room.snapshot()
        assert room.resolve_permission("perm1", "__cancel__")
        assert not room.web_snapshot()["permissions"]
        await room._commit(Turn(0, "pi", "Pi", "", 1, status="wait"))
        assert not room.web_snapshot()["streaming"]
        assert not room.transcript

    asyncio.run(exercise())


def test_reload_preserves_attachments_and_skips_bad_rows(tmp_path):
    room = build(tmp_path)
    image = {"id": "abc", "name": "demo.png", "url": "/api/attachment/abc"}
    asyncio.run(room.say_human("看图", attachments=[image]))
    room.store.close()
    with room.store.turns_path.open("ab") as f:
        f.write(b'{"seq":2,"ts":"oops"}\n')
    restored = build(tmp_path)
    assert len(restored.transcript) == 1
    assert restored.transcript[0].attachments == [image]
