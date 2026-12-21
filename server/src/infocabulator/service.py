"""Run the server as a per-user service (M9.3): starts at login, restarts if it crashes.

macOS: a LaunchAgent in ``~/Library/LaunchAgents``; Linux: a systemd *user* unit in
``~/.config/systemd/user``. Only that one per-user file is written (no root, nothing
system-wide). The service runs this installation's ``infocab serve`` with the INFOCAB_*
settings and PATH of the shell that installed it (so llama-server is found), logging to a
rotating file in ``<data dir>/logs/server.log``.
"""

from __future__ import annotations

import os
import platform
import plistlib
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import Settings

LABEL = "com.infocabulator.server"
UNIT = "infocabulator.service"
Runner = Callable[[list[str]], subprocess.CompletedProcess]


@dataclass(frozen=True, slots=True)
class ServiceFile:
    path: Path
    content: bytes
    start: list[list[str]]  # commands that load/start it
    stop: list[list[str]]


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess:
    """Run a service-manager command; a missing tool is an empty answer, not a crash."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]} not found")


def executable() -> list[str]:
    """How to start this installation's server: the ``infocab`` script beside Python."""
    script = Path(sys.executable).with_name("infocab")
    if script.exists():
        return [str(script)]
    if found := shutil.which("infocab"):
        return [found]
    raise SystemExit("the `infocab` command isn't installed — run `make setup` first")


def _environment(settings: Settings) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.startswith("INFOCAB_")}
    env["INFOCAB_DATA_DIR"] = str(settings.data_dir)
    env["PATH"] = service_path()
    return env


def service_path() -> str:
    """A small, predictable PATH: where llama-server is (if installed), then the system's."""
    dirs = []
    if llama := shutil.which("llama-server"):
        dirs.append(str(Path(llama).parent))
    dirs += ["/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return ":".join(dict.fromkeys(dirs))


def log_path(settings: Settings) -> Path:
    return settings.data_dir / "logs" / "server.log"


def describe(settings: Settings, home: Path, system: str | None = None) -> ServiceFile:
    system = system or platform.system()
    args = [*executable(), "serve", "--log-file", str(log_path(settings))]
    if system == "Darwin":
        path = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        plist = {
            "Label": LABEL,
            "ProgramArguments": args,
            "EnvironmentVariables": _environment(settings),
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},  # restart after crashes, not after `stop`
            "ThrottleInterval": 10,
            "ProcessType": "Background",
            "StandardOutPath": str(settings.data_dir / "logs" / "launchd.out.log"),
            "StandardErrorPath": str(settings.data_dir / "logs" / "launchd.err.log"),
            "WorkingDirectory": str(settings.data_dir),
        }
        domain = f"gui/{os.getuid()}"
        return ServiceFile(
            path,
            plistlib.dumps(plist),
            start=[["launchctl", "bootstrap", domain, str(path)]],
            stop=[["launchctl", "bootout", f"{domain}/{LABEL}"]],
        )
    if system == "Linux":
        path = home / ".config" / "systemd" / "user" / UNIT
        env_lines = "\n".join(f'Environment="{k}={v}"' for k, v in _environment(settings).items())
        unit = f"""[Unit]
Description=Infocabulator server (tab and page library)
After=network.target

[Service]
ExecStart={" ".join(args)}
{env_lines}
WorkingDirectory={settings.data_dir}
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
"""
        return ServiceFile(
            path,
            unit.encode(),
            start=[
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "--now", UNIT],
            ],
            stop=[["systemctl", "--user", "disable", "--now", UNIT]],
        )
    raise SystemExit(f"service install isn't supported on {system} — run `infocab serve`")


def install(
    settings: Settings, home: Path, run: Runner = _default_runner, *, system: str | None = None
) -> list[str]:
    """Write the service file and start it. Returns what was done, for the user."""
    service = describe(settings, home, system)
    (settings.data_dir / "logs").mkdir(parents=True, exist_ok=True)
    done = []
    if service.path.exists():
        for cmd in service.stop:
            run(cmd)  # replace an older install cleanly
        done.append(f"stopped the previous service ({service.path.name})")
    service.path.parent.mkdir(parents=True, exist_ok=True)
    service.path.write_bytes(service.content)
    done.append(f"wrote {service.path}")
    for cmd in service.start:
        result = run(cmd)
        if result.returncode != 0:
            raise SystemExit(f"{' '.join(cmd)} failed: {(result.stderr or result.stdout).strip()}")
        done.append(f"ran: {' '.join(cmd)}")
    done.append(f"logs: {log_path(settings)}")
    return done


def uninstall(
    settings: Settings, home: Path, run: Runner = _default_runner, *, system: str | None = None
) -> list[str]:
    service = describe(settings, home, system)
    if not service.path.exists():
        return [f"not installed ({service.path} doesn't exist)"]
    for cmd in service.stop:
        run(cmd)
    service.path.unlink()
    return [f"stopped and removed {service.path}"]


def status(
    settings: Settings, home: Path, run: Runner = _default_runner, *, system: str | None = None
) -> tuple[bool, str]:
    """(installed, a one-line description)."""
    service = describe(settings, home, system)
    if not service.path.exists():
        return False, "not installed — `infocab service install`"
    system = system or platform.system()
    if system == "Darwin":
        result = run(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"])
        state = next(
            (
                line.strip()
                for line in result.stdout.splitlines()
                if line.strip().startswith("state =")
            ),
            "state = unknown",
        )
        return True, f"installed ({service.path}); {state}"
    if system == "Linux":
        result = run(["systemctl", "--user", "is-active", UNIT])
        return True, f"installed ({service.path}); {result.stdout.strip() or 'unknown'}"
    return True, f"installed ({service.path})"
