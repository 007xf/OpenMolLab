"""Bounded engine execution without shell interpolation."""

import os
import signal
import subprocess
import tempfile
import time

from .storage import ApiError

ENGINE_OUTPUT_LIMIT = 8 * 1024 * 1024
WORKER_OUTPUT_LIMIT = 24 * 1024 * 1024


def stop_process(process, *, group: bool):
    if group and os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            # Some hosts deny probing a group whose leader already exited.
            if process.poll() is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
    elif process.poll() is None:
        if group and os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                    capture_output=True, timeout=5, check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
        if process.poll() is None:
            process.kill()
    process.wait()


def execute(args, data=None, *, timeout=30, limit=ENGINE_OUTPUT_LIMIT, monitor=None,
            group=False, combine=True, cwd=None, env=None):
    child_env = dict(os.environ if env is None else env)
    child_env.setdefault("BLAST_USAGE_REPORT", "false")
    with tempfile.TemporaryFile() as infile, tempfile.TemporaryFile() as outfile, tempfile.TemporaryFile() as errfile:
        if data is not None:
            infile.write(data.encode("utf-8"))
            infile.seek(0)
        try:
            process = subprocess.Popen(
                args, stdin=infile, stdout=outfile,
                stderr=subprocess.STDOUT if combine else errfile,
                start_new_session=group and os.name == "posix", cwd=cwd, env=child_env,
            )
        except OSError:
            raise ApiError(503, "ENGINE_UNAVAILABLE", "Could not start a required program") from None
        deadline = time.monotonic() + timeout
        try:
            while True:
                if monitor is not None:
                    monitor()
                if os.fstat(outfile.fileno()).st_size + os.fstat(errfile.fileno()).st_size > limit:
                    raise ApiError(502, "OUTPUT_LIMIT", "Program output exceeded its limit")
                if process.poll() is not None:
                    break
                if time.monotonic() >= deadline:
                    raise ApiError(504, "TIMEOUT", "Operation exceeded the execution deadline")
                time.sleep(0.025)
            if os.fstat(outfile.fileno()).st_size + os.fstat(errfile.fileno()).st_size > limit:
                raise ApiError(502, "OUTPUT_LIMIT", "Program output exceeded its limit")
            if process.returncode:
                raise ApiError(502, "ENGINE_FAILED", "A program exited unsuccessfully",
                               {"exit_code": process.returncode})
            outfile.seek(0)
            return outfile.read(limit + 1).decode("utf-8", errors="replace")
        except BaseException:
            stop_process(process, group=group)
            raise
