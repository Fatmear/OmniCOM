"""Re-materialise the core plugins from the running archive (R-347).

``terminal`` and ``transfer`` are core plugins (R-293): the host has fixed tabs
for them and nothing else provides those pages.  They normally sit in
``<bundle>/plugins/<name>``, and :meth:`PluginHost.restore_core_plugins` copies
them into ``omnicom-data/plugins`` when that folder was lost.

That restore had no source of its own: it read the *bundle* folder, so an
upgrade that never wrote ``plugins/`` left it with nothing to copy from.  1.1.5's
updater did exactly that - it skipped the whole ``plugins/`` tree ("store
plugins never come from an update archive", R-174, which over-reached to the
core plugins too) - and every 1.1.5 user who upgraded had no console page, no
transfer page and an empty plugin store, with no way out (measured, L-347).

So the archive now carries them: ``tools/make_pyz.py`` copies
``plugins/{terminal,transfer}`` into the ``.pyz`` under ``_coreplugins/``, and
this module writes them back out on demand.  The archive is the one artifact
that is guaranteed to be present - it is what is running.
"""

from __future__ import annotations

import contextlib
import os
import zipfile
from pathlib import Path

#: Where ``make_pyz`` parks them inside the archive.
PAYLOAD_PREFIX = "_coreplugins/"


def _archive_path() -> str | None:
    """The ``.pyz`` this process runs from, or ``None`` from a source tree."""
    from . import paths

    return paths._archive_file()


def available() -> list[str]:
    """Core plugin ids this archive can restore (empty from a source tree)."""
    archive = _archive_path()
    if not archive:
        return []
    try:
        with zipfile.ZipFile(archive) as handle:
            names = handle.namelist()
    except (OSError, zipfile.BadZipFile):
        return []
    found = set()
    for name in names:
        if name.startswith(PAYLOAD_PREFIX) and name.endswith("/plugin.json"):
            found.add(name[len(PAYLOAD_PREFIX):-len("/plugin.json")])
    return sorted(found)


def materialize(destination_root: str, names, *, overwrite: bool = False) -> list[str]:
    """Write the bundled copies of ``names`` under ``destination_root``.

    Only plugins that are **missing** are written unless ``overwrite`` is set:
    an existing folder belongs to the user (they may have disabled it, which is
    a state, not a missing file).  Returns the ids actually restored.
    """
    archive = _archive_path()
    if not archive:
        return []
    root = Path(destination_root)
    restored: list[str] = []
    try:
        with zipfile.ZipFile(archive) as handle:
            members = handle.namelist()
            for name in names:
                folder = root / name
                if (folder / "plugin.json").is_file() and not overwrite:
                    continue
                prefix = f"{PAYLOAD_PREFIX}{name}/"
                entries = [item for item in members
                           if item.startswith(prefix) and not item.endswith("/")]
                if not entries:
                    continue
                for item in entries:
                    relative = item[len(prefix):]
                    if not relative or relative.endswith(".pyc"):
                        continue
                    parts = Path(relative).parts
                    if any(part in ("..", "") for part in parts):
                        continue
                    target = folder.joinpath(*parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(handle.read(item))
                restored.append(name)
    except (OSError, zipfile.BadZipFile):
        return restored
    return restored


def source_folders() -> list[str]:
    """Folders that hold the core plugins when running from the source tree."""
    from . import paths

    candidates = [os.path.join(paths.resource_dir(), "plugins"),
                  os.path.join(os.path.dirname(os.path.dirname(
                      os.path.abspath(__file__))), "plugins")]
    found = []
    for folder in candidates:
        if os.path.isdir(folder) and folder not in found:
            found.append(folder)
    return found


def _unused() -> None:  # pragma: no cover - keeps ``contextlib`` honest
    with contextlib.suppress(Exception):
        pass
