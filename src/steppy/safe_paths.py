"""Names somebody else wrote, and the paths they may become.

A results bundle, a run record and a coverage record all name files, and any of them
may come from another machine. Joined to a directory unchecked, such a name reads or
writes anywhere: ``..``, an absolute path, a drive, a link. On Windows an UNC path
(``\\\\host\\share``) also makes the machine authenticate to whoever owns the host, just
by asking whether the file exists.

So a name is checked **as text first**, before the file system is touched at all, and
then the path it makes is resolved and must still be inside its root, links followed.
The text rules are the same on every platform, so a bundle is judged the same wherever
it is read. Only the names Windows reserves for devices (``CON``, ``NUL``, ``COM1``…)
depend on it: elsewhere they are ordinary files, and a scenario may be called ``aux``.

Stdlib-only leaf: ``bundle``, ``report`` and ``coverage`` all import it.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

#: Windows opens a device for these, whatever the directory and the extension.
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9\u00b9\u00b2\u00b3])", re.IGNORECASE)

#: A control character, NUL included, is in no name a run writes.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class UnsafePath(ValueError):
    """A name that must not become a path. The message says why."""


def is_reserved(name: str) -> bool:
    """Whether Windows reads this component as a device (``nul.png`` is ``NUL``)."""
    return bool(_RESERVED.fullmatch(name.split(".", 1)[0].rstrip(" ")))


def _component_reason(part: str, windows: bool) -> Optional[str]:
    if not part:
        return "it has an empty part"
    if not part.strip(" ."):
        # ``.``, ``..``, and the spellings Windows reduces to them (``.. ``, ``...``).
        return "it has a . or .. part"
    if windows and (part[-1] in " ." or is_reserved(part)):
        return "it is a name Windows reserves"
    return None


def unsafe_reason(name: str, *, windows: Optional[bool] = None) -> Optional[str]:
    """Why a relative POSIX path must not be followed, or ``None`` when it may.

    Looks at the text only. ``windows`` defaults to the platform.
    """
    windows = os.name == "nt" if windows is None else windows
    if not isinstance(name, str) or not name:
        return "it is empty"
    if _CONTROL.search(name):
        return "it has a control character"
    if "\\" in name:
        return "it has a backslash"
    if name.startswith("/"):
        return "it is absolute"
    if ":" in name:
        # A drive (``C:/x``, ``C:x``), or a stream of another file (``a.png:b``).
        return "it has a colon"
    for part in name.split("/"):
        reason = _component_reason(part, windows)
        if reason:
            return reason
    return None


def points_outside(name: str) -> bool:
    """Whether the text of *name* itself leads out: absolute, a drive, or a ``..``.

    Narrower than :func:`unsafe_reason`, for a name nobody is about to follow: a file a
    project wrote as ``20:00:00.log`` is ordinary on the system that wrote it.
    """
    parts = name.replace("\\", "/").split("/")
    return (
        not parts[0] or bool(re.match(r"[A-Za-z]:", name)) or any(p and not p.strip(" .") and ".." in p for p in parts)
    )


def is_plain_name(name: object, *, windows: Optional[bool] = None) -> bool:
    """Whether *name* is one ordinary path component: a run id, a digest."""
    return isinstance(name, str) and "/" not in name and unsafe_reason(name, windows=windows) is None


def member_path(root: Path, name: str) -> Path:
    """The file *name* means under *root*, resolved. Raises :class:`UnsafePath`.

    The resolved path is what to open: opening ``root / name`` again would follow a
    link that changed meanwhile.
    """
    reason = unsafe_reason(name)
    if reason:
        raise UnsafePath(reason)
    try:
        base = Path(root).resolve()
        path = (base / name).resolve()
    except (OSError, RuntimeError, ValueError) as e:
        # A loop of links is a RuntimeError before Python 3.13.
        raise UnsafePath("it cannot be resolved") from e
    if not path.is_relative_to(base):
        raise UnsafePath("a link takes it outside")
    return path


class LinkGuard:
    """Refuses a path under *root* that a symlink or a junction takes outside it.

    For the readers of a project's own ``output/``, ``steppy guide`` and ``steppy
    build``: there every name is the project's, so names are not judged, but a tree
    may be an unpacked bundle from elsewhere, whose links (``step-01.png`` to
    ``~/.ssh/id_rsa``) would otherwise be read and copied into a published site.
    A link that stays inside keeps working, and so does *root* being a link itself.

    Each refused link is reported once: ``warnings`` collects the messages, and
    ``warn`` (when set) is called with each as it happens.
    """

    def __init__(self, root: Path, *, label: str, project_root: Optional[Path] = None, warn=None):
        self.root = Path(os.path.abspath(root))
        self.label = label
        self.project_root = Path(os.path.abspath(project_root)) if project_root is not None else None
        self.warn = warn
        self.warnings: list[str] = []
        self._seen: set[Path] = set()
        try:
            self._base: Optional[Path] = self.root.resolve()
        except (OSError, RuntimeError, ValueError):
            self._base = None

    def allows(self, path: Path) -> bool:
        """Whether *path* may be read. A path outside *root* is not this guard's to judge."""
        absolute = Path(os.path.abspath(path))
        if not absolute.is_relative_to(self.root):
            return True
        try:
            if self._base is not None and absolute.resolve().is_relative_to(self._base):
                return True
        except (OSError, RuntimeError, ValueError):
            pass  # A loop of links, or a name the system cannot resolve: refused.
        self._refuse(self._link_of(absolute))
        return False

    def _link_of(self, absolute: Path) -> Path:
        """The first link on the way from *root* down to *absolute*: what to name."""
        current = self.root
        for part in absolute.relative_to(self.root).parts:
            current = current / part
            try:
                if current.is_symlink() or current.is_junction():
                    return current
            except OSError:
                return current
        return absolute

    def _refuse(self, link: Path) -> None:
        if link in self._seen:
            return
        self._seen.add(link)
        base = self.project_root or self.root.parent
        name = link.relative_to(base).as_posix() if link.is_relative_to(base) else link.as_posix()
        message = f"skipped {shown(name)}: a link that leads outside {self.label}"
        self.warnings.append(message)
        if self.warn is not None:
            self.warn(message)


def output_boundary(screenshots_dir: Path, project_root: Path) -> tuple[Path, str]:
    """The directory a reader of *screenshots_dir* keeps links inside, and its name.

    The project's ``output/`` when the screenshots are under it (the default, and
    what an unpacked bundle is); else the configured directory itself, which the
    project chose and so trusts as a whole.
    """
    output = Path(os.path.abspath(Path(project_root) / "output"))
    shots = Path(os.path.abspath(screenshots_dir))
    if shots.is_relative_to(output):
        return output, "output/"
    return shots, f"{shots.name}/"


def shown(name: object, limit: int = 120) -> str:
    """*name* as it may be printed: quoted, so no control character reaches a terminal."""
    text = ascii(name)
    return text if len(text) <= limit else text[: limit - 1] + "…"
