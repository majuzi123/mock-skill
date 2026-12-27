"""Keep Python and its child processes on the workspace volume."""
import os
import tempfile
from pathlib import Path


def configure_temp() -> Path:
    directory = Path(__file__).resolve().parents[2] / "tmp"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise RuntimeError(f"Expected a local temporary directory at {directory}")
    # tempfile may have cached a path before this entry point ran. Set it
    # explicitly so an unwritable directory cannot fall back to the system disk.
    tempfile.tempdir = str(directory)
    for name in ("TMPDIR", "TMP", "TEMP"):
        os.environ[name] = str(directory)
    return directory
