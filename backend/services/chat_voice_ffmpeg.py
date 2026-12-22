"""录音编码、回放校验和试听共用同一进程内的 FFmpeg 配额。"""
import os
import subprocess
from threading import BoundedSemaphore
from time import monotonic


_slot = BoundedSemaphore(1)


def run(command, **options):
    if os.getenv("CHAT_VOICE_ENV") != "production":
        return subprocess.run(command, **options)
    # 在工作线程中持有配额直到子进程退出。排队不延长原有的处理时限。
    timeout = options["timeout"]
    deadline = monotonic() + timeout
    if not _slot.acquire(timeout=timeout):
        raise subprocess.TimeoutExpired(command[0], timeout)
    try:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command[0], timeout)
        options["timeout"] = remaining
        return subprocess.run(command, **options)
    finally:
        _slot.release()
