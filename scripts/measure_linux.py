"""Linux only. Benchmark first-run TUI in an isolated profile with no Telegram login."""

import os
import pty
import select
import sys
import tempfile
import termios
import time
from pathlib import Path


def sample(pid: int) -> tuple[float, float]:
    # A PyInstaller one-file launch has a parent bootloader and a child process.
    children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
    ticks = pages = 0
    for proc in [pid, *children]:
        stats = Path(f"/proc/{proc}/stat").read_text().split()
        ticks += int(stats[13]) + int(stats[14])
        pages += int(stats[23])
    return ticks / os.sysconf("SC_CLK_TCK"), pages * os.sysconf("SC_PAGE_SIZE") / 2**20


def read_until(fd: int, timeout: float, marker: bytes = b"") -> bool:
    window = b""
    end = time.monotonic() + timeout
    while (remaining := end - time.monotonic()) > 0:
        if select.select([fd], [], [], remaining)[0]:
            try:
                block = os.read(fd, 65536)
            except OSError:
                break
            if not block:
                break
            window = window[-16:] + block
            if marker and marker in window:
                return True
    return False


def measure(executable: str, home: str) -> None:
    start = time.monotonic()
    pid, fd = pty.fork()
    if pid == 0:
        termios.tcsetwinsize(1, (32, 110))
        os.environ.update(
            HOME=home,
            XDG_CONFIG_HOME=home + "/cfg",
            XDG_DATA_HOME=home + "/data",
            TERM="xterm-256color",
        )
        os.environ.pop("NO_COLOR", None)
        os.execv(executable, [executable])
    try:
        if not read_until(fd, 15, b"API_ID"):
            raise RuntimeError("The first-run prompt did not appear")
        print(f"Startup to API_ID: {time.monotonic() - start:.3f} s")
        read_until(fd, 0.3)
        os.write(fd, b"\x1b")
        read_until(fd, 1)
        initial, _ = sample(pid)
        read_until(fd, 10)
        final, rss = sample(pid)
        print(f"Idle RSS sum: {rss:.1f} MiB, CPU time in 10 s: {final - initial:.2f} s")
    finally:
        os.write(fd, b"\x11")
        read_until(fd, 4)
        os.close(fd)
        if os.waitpid(pid, 0)[1]:
            raise RuntimeError("Non-zero exit status")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        measure(sys.argv[1] if len(sys.argv) > 1 else "./dist/libregram", root)
