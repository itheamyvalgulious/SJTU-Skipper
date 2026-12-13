"""Trusted WSL launcher. Only the isolated output folder is writable/persistent."""

import argparse
import hashlib
import os
import subprocess
from pathlib import Path

VENV = Path(
    os.environ.get(
        "LECTURE_MANIM_VENV", Path.home() / ".local/share/lecture-manim/venv"
    )
).resolve()


def sandbox(work):
    runtime = (VENV / "bin/python").resolve().parent.parent
    cmd = [
        "bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--cap-drop",
        "ALL",
    ]
    for path in [
        "/usr",
        "/bin",
        "/lib",
        "/lib64",
        "/etc/fonts",
        "/etc/texmf",
        "/var/lib/texmf",
        "/var/cache/fontconfig",
        "/etc/ld.so.cache",
        str(VENV),
        str(runtime),
    ]:
        if Path(path).exists():
            cmd += ["--ro-bind", path, path]
    alias = (VENV / "bin/python").readlink().parent.parent
    if alias != runtime:
        cmd += ["--ro-bind", str(runtime), str(alias)]
    cmd += [
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--dir",
        "/home/sandbox",
        "--bind",
        str(work),
        "/work",
        "--chdir",
        "/work",
        "--setenv",
        "HOME",
        "/home/sandbox",
        "--setenv",
        "PATH",
        str(VENV / "bin") + ":/usr/bin:/bin",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "OPENBLAS_NUM_THREADS",
        "1",
        "--setenv",
        "OMP_NUM_THREADS",
        "1",
    ]
    return cmd


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--work")
    p.add_argument("--fingerprint", action="store_true")
    p.add_argument("--preview", action="store_true")
    p.add_argument("--timeout", type=int, default=300)
    p.add_argument("--probe", action="store_true")
    args = p.parse_args()
    if not 30 <= args.timeout <= 1800:
        p.error("--timeout must be between 30 and 1800 seconds")
    if args.fingerprint:
        packages = (
            subprocess.check_output(
                [str(VENV / "bin/python"), "-m", "pip", "freeze"], text=True
            )
            if (VENV / "bin/pip").exists()
            else subprocess.check_output(
                [
                    str(VENV / "bin/python"),
                    "-c",
                    'import importlib.metadata as m; print(sorted((x.metadata["Name"],x.version) for x in m.distributions()))',
                ],
                text=True,
            )
        )
        system = subprocess.check_output(
            [
                "dpkg-query",
                "-W",
                "bubblewrap",
                "texlive-binaries",
                "dvisvgm",
                "fonts-noto-cjk",
            ],
            text=True,
        )
        print(
            hashlib.sha256(
                (packages + system + Path(__file__).read_text()).encode()
            ).hexdigest()
        )
        return
    if not args.work:
        p.error("--work required")
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    command = sandbox(work)
    if args.probe:
        probe = """import os,socket,json
from pathlib import Path
assert not Path('/mnt/c').exists()
assert not Path('/home/jifan/.ssh').exists()
assert not any('KEY' in k or 'TOKEN' in k for k in os.environ)
assert Path('/work').is_dir()
try:
 Path('/usr/sandbox-write-probe').write_text('denied')
 raise AssertionError('system writable')
except (PermissionError,OSError): pass
s=socket.socket(); s.settimeout(1)
try:
 s.connect(('1.1.1.1',443)); raise AssertionError('network accessible')
except OSError: pass
import manim,manimpango
assert 'Noto Sans CJK SC' in manimpango.list_fonts()
print(json.dumps({'sandbox':'passed','manim':manim.__version__,'font':'Noto Sans CJK SC'}))
"""
        command += [str(VENV / "bin/python"), "-c", probe]
    else:
        command += [
            str(VENV / "bin/python"),
            "-m",
            "manim",
            "-ql" if args.preview else "-qh",
            "--save_sections",
            "--disable_caching",
            "--media_dir=/work/media",
            "--resolution",
            "854,480" if args.preview else "1920,1080",
            "/work/scene.py",
            "GeneratedScene",
        ]
    # A service cgroup kills the entire render process tree at its deadline.
    command = [
        "systemd-run",
        "--user",
        "--wait",
        "--pipe",
        "--collect",
        "-p",
        "MemoryMax=2G",
        "-p",
        "MemorySwapMax=0",
        "-p",
        "TasksMax=128",
        "-p",
        "CPUQuota=200%",
        "-p",
        f"RuntimeMaxSec={args.timeout}",
        "-p",
        "LimitFSIZE=1073741824",
    ] + command
    result = subprocess.run(command, timeout=args.timeout + 30, check=False)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
