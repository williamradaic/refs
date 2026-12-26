"""refs inside the desktop app (host.py): what it says instead of terminal commands."""

import subprocess
import sys
import time

from fastapi.testclient import TestClient

from refs import access, cli, host, records, service
from refs.web.app import create_app

from test_appendices import cfg  # noqa: F401

BLOCKED = [{"path": "Papers", "by": "macos", "why": "Operation not permitted"}]


def test_the_command_is_named_when_there_is_no_app(cfg, monkeypatch):
    monkeypatch.delenv("REFS_APP", raising=False)
    assert access.program().rpartition("/")[2].startswith("python")
    assert "refs service restart" in access.advice(BLOCKED)
    assert host.update() == "`uv tool upgrade refs`"
    assert "data-host" not in TestClient(create_app()).get("/").text


def test_the_app_is_named_instead_of_its_python(cfg, monkeypatch):
    monkeypatch.setenv("REFS_APP", "/Applications/Some App.app")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("nothing to install")))
    assert access.program() == "/Applications/Some App.app"           # what macOS asks about
    assert access.advice(BLOCKED).endswith("add /Applications/Some App.app, then quit Some App and open it again")
    assert "Open at Login" in service.install()                       # never a second refs on the same port
    client = TestClient(create_app())
    assert 'data-host="app"' in client.get("/").text
    assert client.get("/api/onboarding").json()["service"] == "app"


def test_data_from_a_newer_refs_says_how_to_update(tmp_path, monkeypatch):
    monkeypatch.setenv("REFS_APP", "/Applications/Some App.app")
    path = tmp_path / "x.json"
    path.write_text('{"schema": 99}')
    try:
        records.write_json(path, {"a": 1})
    except records.NewerData as error:
        assert "get the newest Some App" in str(error)
    else:
        raise AssertionError("overwritten")


def test_uninstall_waits_for_the_app_to_quit_and_takes_its_data(cfg, tmp_path, monkeypatch, capsys):
    app = tmp_path / "Some App.app"
    monkeypatch.setenv("REFS_APP", str(app))
    monkeypatch.setattr(service, "port_in_use", lambda: True)
    assert cli.main(["uninstall", "--yes"]) == 1 and "Quit Some App first" in capsys.readouterr().err

    link = tmp_path / "home/.local/bin/refs"
    link.parent.mkdir(parents=True)
    link.symlink_to("/elsewhere/refs")                                # installed some other way
    assert [what for what, _ in host.leftovers()] == ["the app's window data"]
    link.unlink()
    link.symlink_to(app / "Contents/Resources/bin/refs")
    assert host.leftovers()[1] == ("the refs command", link)


def test_a_server_ends_when_the_app_that_started_it_is_gone():
    script = "import os, time; from refs import host; print(os.getpid(), flush=True); host.stop_with(os.getppid()); time.sleep(30)"
    parent = subprocess.Popen([sys.executable, "-c", "import subprocess, sys; subprocess.run([sys.executable, '-c', sys.argv[1]])", script],
                              stdout=subprocess.PIPE, text=True)
    child = int(parent.stdout.readline())
    parent.kill()
    parent.wait()
    began = time.monotonic()
    parent.stdout.read()                                              # returns once the child is gone too
    if time.monotonic() - began > 15:
        raise AssertionError(f"{child} went on")
