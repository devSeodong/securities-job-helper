import os
import stat

from app.services.llm import cli_path


def test_finds_cli_installed_after_app_started(tmp_path, monkeypatch):
    home = tmp_path / "home"
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    exe = bin_dir / ("claude.exe" if os.name == "nt" else "claude")
    exe.write_text("#!/bin/sh\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(cli_path.Path, "home", lambda: home)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert os.path.normcase(cli_path.which("claude")) == os.path.normcase(str(exe))
    assert str(bin_dir) in os.environ["PATH"]
