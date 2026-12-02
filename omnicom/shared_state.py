"""Cross-window state that every OmniCOM process has to agree on (R-346).

Two windows are **two processes** (each reserves its own ``window-<n>.ini``
slot), and a few switches are machine-wide rather than per window:

* 保持屏幕常亮 asks *this* process's thread to stop the machine idling, but
  ``SetThreadExecutionState`` is thread-scoped - so two windows each make their
  own request, and one window closing used to release *every* earlier raise.
  The user reported exactly that: "the switch must stay in sync in every
  window" (2026-11-30).
* "the plugins just appeared" (a store install, an upgrade that shipped new
  core plugins) has to refresh the tabs of windows that were already open.

Both need one shared place, and the portable folder already has one:
``omnicom-data/``.  This module owns two tiny JSON documents in it.  It is Qt
free on purpose - the CLI imports parts of it, and every window writes to it
from a timer rather than from the click path.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from typing import Any

from . import paths

#: Live keep-awake claim: ``{"pid": n, "at": epoch seconds}``.  Present only
#: while at least one window wants the screen awake.
AWAKE_NAME = "awake.json"
#: Bumped by anything that changes the plugin set on disk (store install /
#: uninstall / enable / upgrade).  A window that sees a different stamp reloads.
PLUGINS_NAME = "plugins.stamp"


def _state_dir() -> str:
    folder = os.path.join(paths.data_dir(), "state")
    os.makedirs(folder, exist_ok=True)
    return folder


def _atomic_write(path: str, data: str) -> None:
    temporary = f"{path}.{os.getpid()}.tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(data)
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(OSError):
            if os.path.exists(temporary):
                os.remove(temporary)


#: A claim older than this belongs to a window that died without cleaning up
#: (crash, task manager).  Long on purpose: the keep-awake claim is refreshed
#: every second, so this only expires genuine leftovers (R-346).
AWAKE_TTL = 90.0


def awake_claim_path() -> str:
    return os.path.join(_state_dir(), AWAKE_NAME)


def read_awake() -> dict[str, Any] | None:
    """The current claim, or ``None`` when nobody wants the screen kept on.

    Two shapes are handled: the legacy single ``{"pid", "at"}`` record and the
    ``{"claims": [{pid, at}, ...]}`` list a build with several windows writes.
    A record whose newest entry is older than :data:`AWAKE_TTL` is a window that
    died without cleaning up, so it is ignored (and, for the list shape, pruned).
    """
    try:
        with open(awake_claim_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    now = time.time()
    raw = data.get("claims")
    if isinstance(raw, list):
        live = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            with contextlib.suppress(TypeError, ValueError):
                at = float(item.get("at") or 0)
                if now - at <= AWAKE_TTL:
                    live.append({"pid": int(item.get("pid") or 0), "at": at})
        if not live:
            return None
        return {"claims": live, "at": max(item["at"] for item in live),
                "pid": live[-1]["pid"]}
    try:
        at = float(data.get("at") or 0)
    except (TypeError, ValueError):
        return None
    if now - at > AWAKE_TTL:
        return None                       # a window that died mid-claim
    data["at"] = at
    data["pid"] = int(data.get("pid") or 0)
    return data


def want_awake() -> bool:
    """True when **any** live window wants the screen awake.

    Deliberately takes no pid: the question is machine-wide ("must this process
    keep the OS request up?"), and the answer is yes as soon as one window still
    claims it.  Use :func:`holds_claim` to ask about one window.
    """
    return read_awake() is not None


def holds_claim(pid: int) -> bool:
    """True when ``pid`` itself is one of the windows asking for keep-awake."""
    data = read_awake()
    if data is None:
        return False
    claims = data.get("claims")
    if isinstance(claims, list):
        return any(item.get("pid") == int(pid) for item in claims
                   if isinstance(item, dict))
    return data.get("pid") == int(pid)


def publish_awake(pid: int, enabled: bool) -> bool:
    """Add or drop ``pid``'s keep-awake claim.  Returns True when a claim exists."""
    path = awake_claim_path()
    now = time.time()
    claims: list[dict] = []
    data = read_awake()
    if data is not None:
        raw = data.get("claims")
        entries = raw if isinstance(raw, list) else [data]
        for item in entries:
            if not isinstance(item, dict):
                continue
            with contextlib.suppress(TypeError, ValueError):
                claims.append({"pid": int(item.get("pid") or 0),
                               "at": float(item.get("at") or 0)})
    claims = [item for item in claims if item["pid"] != pid]
    if enabled:
        claims.append({"pid": pid, "at": now})
    if not claims:
        with contextlib.suppress(OSError):
            os.remove(path)
        return False
    _atomic_write(path, json.dumps({"claims": claims},
                                   ensure_ascii=False, sort_keys=True))
    return True


def awake_stamp() -> int:
    """A cheap counter that moves whenever any window's claim changes.

    The switch in every other window polls this instead of the JSON body: one
    ``(mtime, size)`` read per tick, and the file is rewritten on every change.
    """
    try:
        info = os.stat(awake_claim_path())
    except OSError:
        return 0
    return int(info.st_mtime_ns // 1_000_000)


# --------------------------------------------------------------- plugin stamp
def plugins_stamp_path() -> str:
    return os.path.join(_state_dir(), PLUGINS_NAME)


def bundle_digest() -> str:
    """One hash of ``plugins/`` in the data folder *and* in the program folder.

    Names + sizes + mtimes of every ``plugin.json``, so an install, an
    uninstall, an enable/disable and an upgrade all move it exactly once.  Used
    both as the stored stamp and as the "has anything changed" query, so it must
    stay cheap: there are two folders with a handful of manifests.
    """
    digest = hashlib.sha256()
    for root in (os.path.join(paths.data_dir(), "plugins"),
                 os.path.join(paths.resource_dir(), "plugins")):
        if not os.path.isdir(root):
            continue
        digest.update(root.encode("utf-8", "replace"))
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            manifest = os.path.join(root, name, "plugin.json")
            if not os.path.isfile(manifest):
                continue
            try:
                info = os.stat(manifest)
            except OSError:
                continue
            digest.update(f"{name}:{info.st_size}:{info.st_mtime_ns}".encode())
    return digest.hexdigest()[:16]


def read_plugins_stamp() -> str:
    try:
        with open(plugins_stamp_path(), encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def touch_plugins() -> str:
    """Record the current plugin layout; callers then broadcast the change."""
    stamp = bundle_digest()
    _atomic_write(plugins_stamp_path(), stamp)
    return stamp


def plugins_changed() -> str | None:
    """The new stamp when the plugin set differs from the stored one, else None."""
    current = bundle_digest()
    if current == read_plugins_stamp():
        return None
    return current
