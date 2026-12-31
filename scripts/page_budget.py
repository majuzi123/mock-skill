"""POSIX watchdog for a complete pipeline invocation, including external reviewers."""
import json
import os
import signal
import subprocess
import time

PARENT = 'WEBDETECTOR_PAGE_WATCHDOG'


def guarded():
    return os.environ.get(PARENT) == str(os.getppid())


def supervise(command, out, seconds):
    if not 0 < seconds <= 600:
        raise ValueError('page budget must be in (0,600]')
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    status = out / 'budget.json'

    def record(reason, code):
        row = dict(limitSeconds=seconds, elapsedSeconds=round(time.monotonic()-started,3),
                   status=reason, exitCode=code)
        status.write_text(json.dumps(row, indent=2)+'\n')
        return code

    record('running', None)
    proc = subprocess.Popen(command, start_new_session=True, env={**os.environ,PARENT:str(os.getpid())})
    grace = min(.5, seconds / 10)

    def stop():
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                break
            except PermissionError:
                # Some restricted macOS sessions deny process-group signals
                # even for a child created with start_new_session. Fall back
                # to the direct child so a timed-out model command cannot
                # survive the watchdog.
                try:
                    proc.terminate() if sig == signal.SIGTERM else proc.kill()
                except ProcessLookupError:
                    break
            if sig == signal.SIGTERM:
                time.sleep(grace)
        proc.wait()

    try:
        code = proc.wait(timeout=max(0, started + seconds - grace - time.monotonic()))
    except subprocess.TimeoutExpired:
        stop()
        return record('deadline', 124)
    except BaseException:
        stop()
        record('interrupted', None)
        raise
    return record('finished' if code == 0 else 'incomplete', code)
