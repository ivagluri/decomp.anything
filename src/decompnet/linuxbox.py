"""Optional Mac compiler container, adapted from valenvivaldi/decomp.wtf 04310cca.

Each command gets a disposable container. Only the selected Linux toolchain directories and
the current job cross the boundary. Reuse the WSL loader and staging logic for old 32-bit GCC.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from . import wsl

IMAGE = "debian:trixie-slim"


def prepare() -> None:
    """Fetch the base image at install time. A compile never pulls or builds an image."""
    if not shutil.which("docker"):
        raise RuntimeError("Install and start Docker Desktop to use the PS2 compiler on macOS.")
    try:
        result = subprocess.run(["docker", "pull", "--platform", "linux/amd64", IMAGE],
                                capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not prepare Docker for the PS2 compiler. {exc}") from exc
    if result.returncode:
        raise RuntimeError(f"Check that Docker is running. {result.stderr[-500:]}")


def run(argv: list[str], cwd: Path, timeout: float, mounts: tuple[str, ...], **stage) -> subprocess.CompletedProcess:
    work = str(cwd.resolve())
    cmd = ["docker", "run", "--rm", "-i", "--pull=never", "--platform", "linux/amd64", "--network", "none",
           "--memory", "2g", "--pids-limit", "64", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "--user", f"{os.getuid()}:{os.getgid()}", "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid,size=512m"]
    for folder in mounts:
        cmd += ["-v", f"{Path(folder).resolve()}:{folder}:ro"]
    cmd += ["-v", f"{work}:/work:rw", IMAGE, "timeout", "-k", "2", str(max(1, int(timeout))), "sh", "-s"]
    try:
        result = subprocess.run(cmd, input=wsl.script("/work", argv, **stage), capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=timeout + 15)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", "Start Docker Desktop to run the PS2 compiler.")
    if result.returncode == 124:
        raise subprocess.TimeoutExpired(cmd, timeout)
    return result
