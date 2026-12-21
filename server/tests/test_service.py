"""M9.3 — the per-user service: generated files, install/uninstall/status, log rotation.
Never touches the real home directory or the real launchd/systemd."""

import logging
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

from infocabulator import service
from infocabulator.config import Settings


class FakeRunner:
    def __init__(self, returncode=0, stdout=""):
        self.calls = []
        self.returncode, self.stdout = returncode, stdout

    def __call__(self, cmd):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, "")


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data")


def test_launch_agent_is_valid_and_runs_this_install(settings, tmp_path):
    s = service.describe(settings, tmp_path / "home", "Darwin")
    assert s.path == tmp_path / "home/Library/LaunchAgents/com.infocabulator.server.plist"
    plist = plistlib.loads(s.content)
    assert plist["ProgramArguments"][-3:] == [
        "serve",
        "--log-file",
        str(settings.data_dir / "logs/server.log"),
    ]
    assert plist["RunAtLoad"] and plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["EnvironmentVariables"]["INFOCAB_DATA_DIR"] == str(settings.data_dir)
    path_dirs = plist["EnvironmentVariables"]["PATH"].split(":")
    assert "/usr/bin" in path_dirs and len(path_dirs) <= 6
    if shutil.which("llama-server"):
        assert str(Path(shutil.which("llama-server")).parent) == path_dirs[0]
    if shutil.which("plutil"):
        path = tmp_path / "check.plist"
        path.write_bytes(s.content)
        assert subprocess.run(["plutil", "-lint", str(path)], capture_output=True).returncode == 0


def test_systemd_user_unit(settings, tmp_path):
    s = service.describe(settings, tmp_path / "home", "Linux")
    text = s.content.decode()
    assert s.path.name == "infocabulator.service" and ".config/systemd/user" in str(s.path)
    assert "Restart=on-failure" in text and "serve --log-file" in text
    assert ["systemctl", "--user", "enable", "--now", "infocabulator.service"] in s.start


def test_install_status_uninstall_round_trip(settings, tmp_path):
    home, run = tmp_path / "home", FakeRunner(stdout="\tstate = running\n")
    done = service.install(settings, home, run, system="Darwin")
    path = home / "Library/LaunchAgents/com.infocabulator.server.plist"
    assert path.exists() and any("bootstrap" in c for c in run.calls[-1])
    assert any("wrote" in line for line in done)
    installed, line = service.status(settings, home, run, system="Darwin")
    assert installed and "running" in line
    service.install(settings, home, run, system="Darwin")  # reinstall stops the old one first
    assert any("bootout" in c for c in run.calls[-2])
    service.uninstall(settings, home, run, system="Darwin")
    assert not path.exists()
    assert service.status(settings, home, run, system="Darwin")[0] is False


def test_install_reports_a_failing_start(settings, tmp_path):
    with pytest.raises(SystemExit, match="failed"):
        service.install(settings, tmp_path / "home", FakeRunner(returncode=5), system="Darwin")


def test_log_file_rotates(tmp_path):
    from infocabulator.cli import configure_logging

    log = tmp_path / "logs/server.log"
    configure_logging("info", log)
    handler = next(h for h in logging.getLogger().handlers if hasattr(h, "maxBytes"))
    assert handler.maxBytes == 5_000_000 and handler.backupCount == 5
    logging.getLogger("infocab.test").info("hello")
    handler.flush()
    assert "hello" in log.read_text()
    configure_logging("info")  # back to console only for other tests
    assert Path(log).exists()
