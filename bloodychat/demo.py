"""Loopback integration test. Start and kill a native server twice."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get('GEORDI_PORT', 21860))


@contextmanager
def serving(root):
    proc = subprocess.Popen([HERE / "bloodychat", root, str(PORT)])
    try:
        for _ in range(100):
            assert proc.poll() is None, proc.returncode
            try:
                with socket.create_connection(("127.0.0.1", PORT), timeout=1):
                    break
            except ConnectionRefusedError:
                time.sleep(.025)
        else:
            raise TimeoutError("server startup")
        yield
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def call(op, actor="ada", room="lab", expected=0, **extra):
    request = dict(op=op, actor=actor, room=room, expected=expected, **extra)
    with socket.create_connection(("127.0.0.1", PORT), timeout=5) as conn:
        conn.sendall(json.dumps(request).encode() + b"\n")
        return json.loads(conn.makefile("rb").readline())


def demo(root):
    with serving(root):
        assert call("create", room="lab.>")["status"] == "invalid"
        assert call("create") == {"status": "ok", "revision": 2}
        with socket.create_connection(("127.0.0.1", PORT), timeout=3) as idle:
            idle.sendall(b'{')
            assert call("read", "bob")["status"] == "forbidden"
            assert b'invalid' in idle.recv(1024)
        assert call("join", "bob", expected=2)["revision"] == 3
        assert call("create", room="other")["revision"] == 5
        assert call("read")["revision"] == 3

        def post(actor):
            return call("post", actor, expected=3, id="first", body="Hi from " + actor)
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(post, ["ada", "bob"]))
        assert sorted(x["status"] for x in outcomes) == ["conflict", "ok"], outcomes
        winner, loser = (["ada", "bob"] if outcomes[0]["status"] == "ok" else ["bob", "ada"])
        assert post(winner)["status"] == "duplicate"
        assert call("post", loser, expected=6, id="first", body="🩸")["revision"] == 7
        assert call("leave", "bob", expected=7)["revision"] == 8
        assert call("post", "bob", expected=7, id="late", body="late")["status"] == "conflict"
        assert call("post", "bob", expected=8, id="late", body="late")["status"] == "forbidden"
        assert call("post", expected=8, id="next", body="After the seal")["revision"] == 9
        before = call("read")
        assert before["members"] == ["ada"]
        assert [m["sequence"] for m in before["messages"]] == [6, 7, 9]
        print("Two concurrent posts, one commit and one conflict. Restarting.", flush=True)
    with serving(root):
        assert call("read") == before
        assert call("read", "bob")["status"] == "forbidden"
        assert call("post", expected=8, id="next", body="After the seal")["status"] == "duplicate"
        assert call("join", "bob", expected=9)["revision"] == 10
        assert call("read", "bob")["messages"] == before["messages"]
        assert not call("read", room="other")["messages"]
        print("Rooms, membership, messages and retry IDs survived a hard restart.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=HERE.parent / ".context") as tmp:
        demo(tmp)
