from pilot import notify


def test_command_wraps_osascript():
    cmd = notify.command("JobSearchPilot", "9 new")
    assert cmd[:2] == ["osascript", "-e"]
    assert "display notification" in cmd[-1]
    assert "9 new" in cmd[-1]
    assert "JobSearchPilot" in cmd[-1]


def test_command_escapes_quotes_and_backslashes():
    script = notify.command("t", 'say "hi" \\ now')[-1]
    assert '\\"hi\\"' in script
    assert "\\\\" in script


def test_send_is_a_noop_off_darwin(monkeypatch):
    monkeypatch.setattr(notify.sys, "platform", "linux")
    calls = []
    monkeypatch.setattr(notify.subprocess, "run", lambda *a, **k: calls.append(a))
    assert notify.send("t", "m") is False
    assert calls == []


def test_send_runs_on_darwin(monkeypatch):
    monkeypatch.setattr(notify.sys, "platform", "darwin")
    calls = []
    monkeypatch.setattr(notify.subprocess, "run", lambda *a, **k: calls.append(a[0]))
    assert notify.send("t", "m") is True
    assert calls[0][0] == "osascript"


def test_send_swallows_failure(monkeypatch):
    monkeypatch.setattr(notify.sys, "platform", "darwin")

    def boom(*a, **k):
        raise OSError("no osascript")

    monkeypatch.setattr(notify.subprocess, "run", boom)
    assert notify.send("t", "m") is False
