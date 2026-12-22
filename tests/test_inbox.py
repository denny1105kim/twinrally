import datetime as dt
import http.server
import json
import sys
import threading

import pytest

from twinrally.config import Role
from twinrally.deliver import NotDelivered, deliver
from twinrally.inbox import Inbox


def new(ledger, title="a task", **kw):
    kw.setdefault("owner", "builder")
    return ledger.create(title, "lead", **kw)[0]


def test_the_first_look_does_not_replay_the_past(ledger):
    for number in range(5):
        item = new(ledger, f"old {number}")
        ledger.note(item.id, "lead", "old note")
    inbox = Inbox(ledger)
    assert inbox.pull("builder") == ["5 items are ready for builder: twinrally ready --role builder"]
    assert inbox.pull("builder") == []


def test_each_role_hears_what_concerns_it_once(ledger):
    inbox = Inbox(ledger)
    inbox.pull("builder")
    item = new(ledger, "fix the parser")
    ledger.note(item.id, "lead", "please hurry")
    lines = inbox.pull("builder")
    assert len(lines) == 2 and "new item from lead" in lines[0] and "please hurry" in lines[1]
    assert inbox.pull("builder") == []
    ledger.note(item.id, "builder", "on it")
    assert inbox.pull("builder") == []  # not my own words
    assert ["on it" in line for line in inbox.pull("lead")] == [True]
    ledger.close(item.id, "builder", "Parser fixed, 12 tests pass")
    assert inbox.pull("lead")[0].startswith(f"closed: {item.id}")
    assert inbox.pull("critic") == []


def push_to_file(settings, name="builder"):
    settings["roles"][name].update(notify="file", target="out.txt")


def test_cooldown_holds_plain_lines_and_urgent_ones_carry_them(make, repo, clock):
    ledger = make(push_to_file)
    inbox, out = Inbox(ledger), repo / "out.txt"
    inbox.push()
    new(ledger, "first")
    inbox.push()
    assert "first" in out.read_text()  # nothing was sent lately: no wait
    new(ledger, "second")
    assert "wait for the cooldown" in inbox.push()[0]
    assert "second" not in out.read_text()
    new(ledger, "fire", priority=0)
    inbox.push()
    text = out.read_text()
    assert text.index("fire") < text.index("second")  # urgent first, the waiting line rides along
    new(ledger, "third")
    inbox.push()
    assert "third" not in out.read_text()
    clock.forward(minutes=11)
    inbox.push()
    assert out.read_text().count("third") == 1


def test_a_failed_delivery_loses_nothing(make, repo):
    ledger = make(lambda s: s["roles"]["builder"].update(notify="command", target=f"{sys.executable} gate.py"))
    (repo / "gate.py").write_text("raise SystemExit(1)")
    inbox = Inbox(ledger)
    inbox.push()
    new(ledger, "important")
    assert "not delivered, kept" in inbox.push()[0]
    (repo / "gate.py").write_text("import sys; open('got.txt','a').write(sys.stdin.read())")
    assert "1 lines sent" in Inbox(ledger).push()[0]
    assert "important" in (repo / "got.txt").read_text()


def test_promises_are_reminded_and_then_nagged(ledger, clock):
    inbox = Inbox(ledger)
    inbox.pull("builder")
    item = new(ledger)
    number = ledger.promise(item.id, "builder", clock() + dt.timedelta(hours=1), "numbers")
    assert not any("promise" in line for line in inbox.pull("builder"))
    clock.forward(minutes=50)
    assert "is due at" in inbox.pull("builder")[0]
    assert inbox.pull("builder") == []
    clock.forward(minutes=15)
    assert "PAST DUE" in inbox.pull("builder")[0]
    assert inbox.pull("builder") == []
    clock.forward(hours=2)
    assert "PAST DUE" in inbox.pull("builder")[0]
    ledger.keep_promise(item.id, "builder", number, "sent")
    clock.forward(hours=2)
    assert inbox.pull("builder") == []


def test_a_proof_without_a_check_reminds_its_reader(ledger, clock):
    inbox = Inbox(ledger)
    inbox.pull("builder")
    item = new(ledger)
    inbox.pull("builder")
    ledger.await_proof(item.id, "builder", clock() + dt.timedelta(hours=1), "error rate below 1 percent")
    assert inbox.pull("builder") == []
    clock.forward(hours=2)
    assert "proof read is due" in inbox.pull("builder")[0]


def test_a_broken_state_file_starts_over(ledger):
    inbox = Inbox(ledger)
    inbox.pull("builder")
    inbox.path.write_text("{ half")
    new(ledger)
    assert inbox.pull("builder")


def test_webhook_sends_json_and_hides_its_url(tmp_path, monkeypatch):
    got = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200 if self.path == "/ok" else 500)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    role = Role("lead", "lead", notify="webhook", target="HOOK")
    monkeypatch.setenv("HOOK", f"http://127.0.0.1:{server.server_port}/ok")
    deliver(role, ["one", "two"], tmp_path)
    assert got == [{"role": "lead", "text": "one\ntwo"}]
    monkeypatch.setenv("HOOK", f"http://127.0.0.1:{server.server_port}/secret-part")
    with pytest.raises(NotDelivered) as error:
        deliver(role, ["x"], tmp_path)
    assert "secret" not in str(error.value)
    server.shutdown()
    monkeypatch.setenv("HOOK", "file:///etc/hostname")
    with pytest.raises(NotDelivered, match="no http"):
        deliver(role, ["x"], tmp_path)
