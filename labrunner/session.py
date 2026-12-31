"""Private POSIX session storage used only by the command line client."""

import json
import os
import stat
import tempfile
from pathlib import Path

from pydantic import ValidationError

from .errors import LabError
from .models import Session


def _directory(*, create: bool = False) -> Path:
    root = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    directory = Path(root) / "labrunner"
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_mode & 0o077
        or os.name != "posix"
        or info.st_uid != os.getuid()
    ):
        raise LabError(
            "session", "A private, user-owned POSIX configuration directory is required (0700)."
        )
    return directory


def read_session() -> Session | None:
    try:
        path = _directory() / "session.json"
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                raise LabError("session", "Session file must be private and user-owned (0600).")
            return Session.model_validate_json(stream.read())
    except FileNotFoundError:
        return None
    except (OSError, ValidationError):
        raise LabError(
            "session", "Cannot read the saved session. Log in again or use --anonymous."
        ) from None


def save_session(session: Session) -> None:
    try:
        directory = _directory(create=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
            try:
                json.dump(session.for_storage(), tmp)
                tmp.flush()
                os.replace(tmp.name, directory / "session.json")
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    except OSError:
        raise LabError("session", "Unable to save the private session file.") from None


def logout() -> None:
    try:
        (_directory() / "session.json").unlink(missing_ok=True)
    except FileNotFoundError:
        return
    except OSError:
        raise LabError("session", "Cannot remove the saved session.") from None
