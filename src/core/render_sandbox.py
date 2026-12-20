from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError
from pathlib import Path
from tempfile import TemporaryFile

_LOG_TAIL = 8192


def find_tool(name: str) -> Path:
    path = shutil.which(name)
    if not path:
        raise ValueError(f"Cannot find {name} on PATH.")
    # Resolve profile directories, but keep the xelatex name for format selection.
    binary = Path(path)
    return binary.parent.resolve() / binary.name


def _mount_path(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    project = Path(__file__).resolve().parents[2]
    protected = (Path.home(), Path.cwd(), project, project / "data")
    if any(directory.is_relative_to(resolved) for directory in protected):
        raise ValueError(f"Invalid sandbox mount: {path}")
    return resolved


def _runtime_mounts(roots: tuple[Path, ...]) -> list[str]:
    mounts = []
    for path in (
        "/nix/store",
        "/usr",
        "/bin",
        "/lib",
        "/lib64",
        "/etc/ld.so.cache",
        "/etc/fonts",
        # xdvipdfmx uses libpaper to resolve named sizes such as A4.
        "/etc/paperspecs",
        "/etc/texmf",
        "/var/lib/texmf",
        "/var/cache/fontconfig",
    ):
        mounts.extend(("--ro-bind-try", path, path))
    # XeTeX starts its PDF driver through /bin/sh.
    if not Path("/bin/sh").exists():
        mounts.extend(("--symlink", str(find_tool("bash")), "/bin/sh"))
    mounts.extend(("--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"))
    for root in roots:
        if not root.is_absolute():
            raise ValueError(f"Invalid runtime directory: {root}")
        mounts.extend(("--ro-bind", str(_mount_path(root)), str(root)))
    return mounts


def run_sandbox(
    argv: list[str],
    work: Path,
    *,
    timeout: float,
    file_limit: int,
    cancelled: Callable[[], bool] | None,
    roots: tuple[Path, ...] = (),
    env: Mapping[str, str] | None = None,
    address_limit: int | None = None,
) -> bytes:
    """Run one renderer and return the last 8192 bytes of stdout and stderr."""
    if cancelled is not None and cancelled():
        raise CancelledError
    executable = Path(argv[0])
    if not executable.is_absolute():
        raise ValueError("The renderer path must be absolute.")
    limits = [f"--fsize={file_limit}:{file_limit}"]
    if address_limit is not None:
        limits.append(f"--as={address_limit}:{address_limit}")
    command = [
        str(find_tool("prlimit")),
        *limits,
        "--",
        str(find_tool("bwrap")),
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        *_runtime_mounts(roots),
        "--bind",
        str(_mount_path(work)),
        "/work",
        "--chdir",
        "/work",
        "--",
        *argv,
    ]
    environment = {
        "PATH": f"{executable.parent}:/usr/bin:/bin",
        **(env or {}),
        "HOME": "/tmp",
        "XDG_CACHE_HOME": "/tmp/.cache",
        "TMPDIR": "/tmp",
    }
    # Keep the log outside the sandbox. A full pipe could block the renderer.
    with TemporaryFile() as log:
        proc = subprocess.Popen(
            command,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + timeout
            while True:
                if cancelled is not None and cancelled():
                    raise CancelledError
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                try:
                    interval = remaining if cancelled is None else min(remaining, 0.1)
                    proc.wait(timeout=interval)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            # Bubblewrap kills the PID namespace when its supervisor dies.
            if proc.returncode is None:
                proc.kill()
                proc.wait()
        log.seek(max(0, log.seek(0, 2) - _LOG_TAIL))
        tail = log.read(_LOG_TAIL)
    if proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, argv, output=tail)
    return tail
