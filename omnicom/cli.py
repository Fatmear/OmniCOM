"""OmniCOM command line interface — built for AI agents and scripts.

Design rules (do not break them: agents depend on them):
1. **stdout carries exactly one JSON document** (or NDJSON for ``monitor``).
   Everything human-oriented goes to stderr, so `cmd | jq` never breaks.
2. **Every result has ``ok``** (bool) and, on failure, ``error`` (string).
   Exit code is 0 on success, 1 on failure, 2 on bad usage.
3. **No interactive prompts, no TTY requirements.** Safe to run from a tool call.
4. **``--port DEMO``** runs against the built-in virtual device, so an agent can
   exercise the whole surface with no hardware attached.
5. Units are explicit in the key name: ``*_ms`` for milliseconds, ``*_bytes`` for
   byte counts, ``*_b64`` for base64 payloads.

See ``docs/CLI.md`` for the full reference.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterable
from typing import Any

from . import __version__, control, paths
from .commands import LINE_ENDS, decode_escapes, parse_hex
from .serial_port import DEMO_PORT, PortManager, PortNotOpen, Recorder, available, list_serial_ports
from .transfer import run_transfer

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


# --------------------------------------------------------------------- output

def _utf8_streams() -> None:
    """Force UTF-8 on stdout/stderr, whatever the console code page is.

    Without this, a plain PowerShell session encoded CJK payloads as GBK and
    every Chinese string in the JSON came out as mojibake unless the caller
    happened to export ``PYTHONIOENCODING=utf-8`` - a contract that must not
    depend on the environment (L-147).
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        with contextlib.suppress(Exception):
            reconfigure(encoding="utf-8", errors="replace")


def _emit(payload: dict) -> None:
    """Write one JSON document to stdout."""
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()


def _hint(text: str) -> None:
    """Human channel (stderr) — agents may ignore it."""
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


def describe(data: bytes, limit: int = 0) -> dict:
    """Byte-safe description of a payload: length, hex, text, printable text."""
    total = len(data)
    body = data[:limit] if limit and total > limit else data
    text = body.decode("utf-8", "replace")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return {
        "bytes": total,
        "truncated": bool(limit and total > limit),
        "hex": body.hex(" "),
        "text": text,
        "escaped": text.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t"),
        "lines": lines,
        "b64": base64.b64encode(body).decode("ascii"),
    }


def fail(message: str, **extra: Any) -> int:
    # ``ok``/``error`` are written **last**: sending them first let a payload
    # that carried ``ok: True`` (send/read echo their result) override the
    # verdict, so a failed command printed ``ok:true`` with exit code 1 and
    # broke the documented contract (L-143).
    _emit({**extra, "error": str(message), "ok": False})
    return EXIT_FAIL


# --------------------------------------------------------------------- session

class PortSession:
    """Owns a port **itself**, directly through pyserial.

    Used when no window is running, or when ``--direct`` asks for exclusive
    access.  :class:`WindowSession` is the default whenever a window exists.
    """

    mode = "direct"

    def __init__(self, port: str, opts: dict, demo_hint: bool = False) -> None:
        self.port = port
        self.opts = opts
        self.buffer = bytearray()
        self.notices: list[str] = []
        self.errors: list[str] = []
        self.demo = port.upper() == DEMO_PORT
        self.manager = PortManager(self._on_event, demo=self.demo or demo_hint)
        self.recorder = Recorder(paths.logs_dir(), self._on_event)

    # -- events -------------------------------------------------------------
    def _on_event(self, event: dict) -> None:
        kind = event.get("t")
        if kind == "rx":
            data = event["d"]
            if self.recorder.active:
                self.recorder.write(data, "rx")
            self.buffer += data
        elif kind == "tx":
            if self.recorder.active:
                self.recorder.write(event.get("d") or b"", "tx")
        elif kind == "notice":
            text = event.get("text", "")
            self.notices.append(text)
            if event.get("level") == "error":
                self.errors.append(text)

    # -- lifecycle ----------------------------------------------------------
    def open(self, timeout: float = 6.0) -> None:
        if self.demo and not list_serial_ports():
            pass  # DEMO works without any physical port
        self.manager.open(self.port, self.opts)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.manager.status()
            if status.get("connected"):
                return
            if status.get("error") and not status.get("connected"):
                raise PortNotOpen(str(status["error"]))
            time.sleep(0.03)
        raise PortNotOpen(f"打开 {self.port} 超时")

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.recorder.stop(silent=True)
        self.manager.close()
        self.manager.shutdown()

    def __enter__(self) -> PortSession:
        self.open()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # -- io -----------------------------------------------------------------
    def write(self, data: bytes) -> int:
        self.manager.write(data)
        return len(data)

    def send_file(self, path: str = "", data: bytes = b"", name: str = "") -> dict:
        """Send a whole file verbatim (progress goes to whoever listens)."""
        if path and not data:
            try:
                with open(path, "rb") as handle:
                    data = handle.read()
            except OSError as exc:
                raise PortNotOpen(f"读取文件失败：{exc}") from exc
        label = name or (os.path.basename(path) if path else "file.bin")
        return self.manager.send_file(data, label)

    def transfer(self, proto: str, direction: str, name: str = "", path: str = "",
                 data: bytes = b"", save_dir: str | None = None,
                 log: Callable[[str], None] | None = None) -> dict:
        """X/Y/ZMODEM in this process (identical code to the GUI)."""
        if path and not data:
            try:
                with open(path, "rb") as handle:
                    data = handle.read()
            except OSError as exc:
                raise PortNotOpen(f"读取文件失败：{exc}") from exc
        label = name or (os.path.basename(path) if path else "file.bin")
        return run_transfer(self.manager, proto, direction, name=label, data=data,
                            log=log, save_dir=save_dir)

    def stats(self) -> dict:
        return self.manager.stats()

    # -- control lines (R-156) ----------------------------------------------
    def lines(self) -> dict:
        """Current DTR/RTS/CTS/DSR state of this session's port."""
        return self.manager.control_lines()

    def set_lines(self, patch: dict) -> dict:
        """Raise/lower DTR/RTS live; returns what was applied and the new state."""
        return self.manager.set_control_lines(patch)

    def live_opts(self) -> dict:
        """Options **currently applied to the port**, not the ones we opened with.

        ``self.opts`` is the Open-time request and never changes, so reporting it
        next to ``lines`` made ``opts.dtr`` disagree with ``lines.dtr`` right
        after ``--line-dtr on`` - two facts about the same pin, one of them
        stale (R-156).
        """
        return dict(self.manager.status().get("opts") or {})

    def take(self) -> bytes:
        data = bytes(self.buffer)
        self.buffer.clear()
        return data

    def read_for(self, duration: float, max_bytes: int = 0,
                 until: Callable[[bytes], bool] | None = None,
                 poll: float = 0.02) -> bytes:
        """Collect bytes for ``duration`` seconds (or until ``until`` is true)."""
        deadline = time.monotonic() + max(0.0, duration)
        while True:
            if until is not None and until(bytes(self.buffer)):
                break
            if max_bytes and len(self.buffer) >= max_bytes:
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(poll)
        return self.take()


class _WindowRecorder:
    """Capture control of the *window*, so a CLI run records the same file."""

    def __init__(self, session: WindowSession) -> None:
        self._session = session
        self._state: dict = {}

    def _call(self, action: str) -> dict:
        reply = self._session.request("record", action=action)
        self._state = dict(reply.get("record") or {})
        return self._state

    @property
    def active(self) -> bool:
        return bool(self._state.get("active"))

    def start(self) -> dict:
        return self._call("start")

    def stop(self) -> dict:
        return self._call("stop")

    def state(self) -> dict:
        return self._call("state")


class _WindowManager:
    """The few ``PortManager`` calls the script runner makes."""

    def __init__(self, session: WindowSession) -> None:
        self._session = session

    def update_opts(self, patch: dict) -> dict:
        reply = self._session.request("opts", opts=dict(patch or {}))
        return reply.get("opts") or {}

    def lines(self) -> dict:
        return self._session.lines()

    def set_lines(self, patch: dict) -> dict:
        return self._session.set_lines(patch)

    def stats(self) -> dict:
        return self._session.stats()

    def send_file(self, data: bytes, name: str = "file.bin", cancel=None) -> dict:
        return self._session.send_file(data=data, name=name)


class WindowSession:
    """Drive the port **through the running window** (R-112).

    Every call is a request to the window, so the traffic is the window's own:
    the log shows it, the counters count it, and the boot state is shared.  The
    CLI never touches the device, which is what removes the "port busy" failure
    the user hit when the UI already had COM1 open.
    """

    mode = "window"

    def __init__(self, port: str, opts: dict, client: control.Client,
                 endpoint: dict | None = None) -> None:
        self.port = port
        self.opts = dict(opts or {})
        self.client = client
        #: Which window this session is bound to - reported so a user can see
        #: where the traffic went when several windows are open (R-119).
        self.endpoint = dict(endpoint or client.endpoint or {})
        self.buffer = bytearray()
        self.notices: list[str] = []
        self.errors: list[str] = []
        self._seq = 0
        self._opened_here = False
        self.manager = _WindowManager(self)
        self.recorder = _WindowRecorder(self)

    def _check_binding(self, reply: dict) -> None:
        """End the session when the window no longer owns *our* port.

        A CLI that quietly kept writing after the user closed the port (or
        switched the window to another device) would be indistinguishable from
        a working one - so the binding is verified on every reply and a broken
        binding is reported as an error (R-119).
        """
        if "connected" not in reply:
            return
        if not reply.get("connected"):
            # The window closed the port (the user clicked 关闭串口, the device
            # was unplugged, or a reconnect gave up).  The CLI and the window
            # share one session, so the CLI's binding ends with it instead of
            # silently writing into nothing (R-119).
            raise PortNotOpen(f"窗口已关闭 {self.port}，CLI 绑定结束")
        owner = str(reply.get("owned") or reply.get("port") or "")
        if owner and not control.same_port(owner, self.port):
            raise PortNotOpen(f"窗口已切换到 {owner}，与 {self.port} 的绑定结束")

    # -- transport ---------------------------------------------------------
    def request(self, command: str, timeout: float = 0.0, **args: Any) -> dict:
        """One control round trip; a failure is raised as ``PortNotOpen``."""
        client = self.client
        if timeout and timeout != client.timeout:
            client = control.Client(self.client.endpoint, timeout=timeout)
        reply = client.request(command, **args)
        self._seq = int(reply.get("seq") or self._seq)
        # Check the binding *first*: "串口未打开" is what a closed port looks
        # like, and the user needs to read that the binding ended instead of a
        # generic refusal (R-119).
        self._check_binding(reply)
        if not reply.get("ok"):
            raise PortNotOpen(str(reply.get("error") or "窗口拒绝了请求"))
        return reply

    # -- lifecycle ---------------------------------------------------------
    def open(self, timeout: float = 6.0) -> None:
        reply = self.client.request("open", port=self.port, opts=self.opts,
                                    timeout=float(timeout))
        self._seq = int(reply.get("seq") or 0)
        if not reply.get("ok"):
            self.errors.append(str(reply.get("error") or ""))
            raise PortNotOpen(str(reply.get("error") or f"打开 {self.port} 失败"))
        # Only a port *this* command opened is closed on the way out: a send
        # against the user's own session must not tear their session down.
        self._opened_here = not reply.get("already")
        owner = str(reply.get("port") or "")
        if owner and not control.same_port(owner, self.port):
            raise PortNotOpen(
                f"窗口打开了 {owner}，不是 {self.port}：CLI 不会接管别人的串口")

    def close(self) -> None:
        if not self._opened_here:
            return
        self._opened_here = False
        with contextlib.suppress(control.ControlError, PortNotOpen):
            self.client.request("close", timeout=15.0)

    def __enter__(self) -> WindowSession:
        self.open()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # -- io ----------------------------------------------------------------
    def write(self, data: bytes) -> int:
        reply = self.request("send", hex=bytes(data).hex(), since=self._seq)
        self._seq = int(reply.get("seq") or self._seq)
        return int(reply.get("sent_bytes") or len(data))

    def stats(self) -> dict:
        return dict(self.request("stats").get("stats") or {})

    # -- control lines (R-156) ----------------------------------------------
    def lines(self) -> dict:
        reply = self.request("lines")
        return dict(reply.get("lines") or {})

    def set_lines(self, patch: dict) -> dict:
        reply = self.request("lines", set=dict(patch))
        return {"applied": dict(reply.get("applied") or {}),
                "lines": dict(reply.get("lines") or {}),
                "error": str(reply.get("error") or "")}

    def live_opts(self) -> dict:
        """Options currently applied by the window (see ``PortSession.live_opts``)."""
        return dict(self.state().get("opts") or {})

    def take(self) -> bytes:
        data = bytes(self.buffer)
        self.buffer.clear()
        return data

    def read_for(self, duration: float, max_bytes: int = 0,
                 until: Callable[[bytes], bool] | None = None,
                 poll: float = 0.02) -> bytes:
        """Collect bytes for ``duration`` seconds, in short window-side slices.

        Slices keep every reply cheap and let ``until`` (an arbitrary predicate
        the script supplied) be evaluated here, where the callable lives.
        """
        deadline = time.monotonic() + max(0.0, duration)
        while True:
            remaining = max(0.0, deadline - time.monotonic())
            piece = max(0.05, min(0.25, remaining)) if remaining > 0 else 0.0
            reply = self.request(
                "read", timeout=max(30.0, piece + 20.0), since=self._seq,
                duration=piece,
                max_bytes=max(0, max_bytes - len(self.buffer)))
            self._seq = int(reply.get("seq") or self._seq)
            chunk = bytes.fromhex(str(reply.get("received_hex") or ""))
            if chunk:
                self.buffer += chunk
            if until is not None and until(bytes(self.buffer)):
                break
            if max_bytes and len(self.buffer) >= max_bytes:
                break
            if time.monotonic() >= deadline:
                break
        return self.take()

    def send_file(self, path: str = "", data: bytes = b"", name: str = "") -> dict:
        args: dict = {"name": name or (os.path.basename(path) if path else "file.bin")}
        if path:
            args["path"] = path
        else:
            args["hex"] = bytes(data).hex()
        reply = self.request("send_file", timeout=900.0, **args)
        return {"bytes": int(reply.get("sent_bytes") or 0),
                "name": args["name"], "elapsed_ms": reply.get("elapsed_ms")}

    def transfer(self, proto: str, direction: str, name: str = "", path: str = "",
                 data: bytes = b"", save_dir: str | None = None,
                 log: Callable[[str], None] | None = None) -> dict:
        args: dict = {"proto": proto, "dir": direction, "name": name}
        if path:
            args["path"] = path
        elif data:
            args["hex"] = bytes(data).hex()
        if save_dir:
            args["save_dir"] = save_dir
        reply = self.request("transfer", timeout=900.0, **args)
        for line in reply.get("log") or []:
            if log is not None:
                log(str(line))
        return {"bytes": int(reply.get("bytes") or 0),
                "files": reply.get("files") or []}


# ------------------------------------------------------------------- helpers

def window_endpoint(pid: int | None = None) -> dict | None:
    """One window's endpoint (``pid``) or the primary one.

    Honours ``--direct`` and ``OMNICOM_CLI_DIRECT``: both mean "do not touch
    any window, own the port yourself".
    """
    if os.environ.get("OMNICOM_CLI_DIRECT"):
        return None
    with contextlib.suppress(Exception):
        return control.read_endpoint(pid)
    return None


def probe_endpoint(endpoint: dict, timeout: float = 6.0) -> dict | None:
    """Ask one window for its state; ``None`` when it does not answer."""
    try:
        return control.Client(endpoint, timeout=timeout).request("state")
    except control.ControlError:
        return None


#: ``pick_endpoint`` reasons.  They are used as *decisions*, not just messages:
#: "a window exists but did not answer" must never be treated like "no window",
#: or the CLI quietly opens the port behind the window's back (L-251).
REASON_NO_WINDOW = "没有正在运行的窗口"
REASON_NO_RESPONSE = "窗口没有响应"
REASON_ALL_BUSY = "所有窗口都在用别的串口"


def pick_endpoint(port: str, pid: int | None = None) -> tuple[dict | None, str]:
    """Choose the window that should serve ``port``.

    Order of preference (R-119):

    1. ``--window PID`` - the user pinned one, obey it or fail;
    2. the window that **already has this port open** - this is the whole
       point: its log, counters and settings are the ones the user is looking
       at, so the CLI must join it rather than tear it down;
    3. a window with nothing open - harmless to open the port there;
    4. otherwise ``None``: every window is busy with a *different* port,
       so the CLI takes the port itself instead of hijacking a session.

    Returns ``(endpoint, why)``; ``why`` explains a ``None`` and doubles as the
    caller's decision key (see the ``REASON_*`` constants).
    """
    if pid:
        endpoint = window_endpoint(pid)
        return (endpoint, "") if endpoint else (None, f"没有 pid={pid} 的窗口")
    items = control.endpoints()
    if not items:
        return None, REASON_NO_WINDOW
    states = []
    for endpoint in items:
        reply = probe_endpoint(endpoint)
        if reply is not None:
            states.append((endpoint, reply))
    if not states:
        # A GUI thread that is busy (a log clear, a plugin loading, a maximise)
        # does not answer ``/state`` for as long as it takes, and the old code
        # then silently fell back to direct mode: the port was opened by the CLI
        # process and the window never showed it, so the user saw a connection
        # that the window knew nothing about (L-251).  Ride out a short stall
        # before deciding, instead of guessing on the first miss.
        time.sleep(0.4)
        for endpoint in items:
            reply = probe_endpoint(endpoint, timeout=10.0)
            if reply is not None:
                states.append((endpoint, reply))
    if not states:
        return None, REASON_NO_RESPONSE
    for endpoint, reply in states:
        if reply.get("connected") and control.same_port(reply.get("port"), port):
            return endpoint, "owner"
    for endpoint, reply in states:
        if not reply.get("connected") and not reply.get("reconnecting"):
            return endpoint, "idle"
    return None, REASON_ALL_BUSY


def new_session(args, port: str, opts: dict) -> PortSession | WindowSession:
    """A session that owns the port - through the matching window when there is one.

    The routing key is the **port name**, not "the window that started first".
    With two windows on COM3 and COM5, ``--port COM5`` lands in the second one
    and its log stays clean; and because a window is never asked to reopen a
    port another window owns, no session gets torn down underneath the user
    (R-119 / R-185).

    Falling back to direct mode is only allowed when there is **no window**, or
    when every window is busy with a different port.  A window that merely did
    not answer must raise instead: opening the port in this process leaves the
    visible window showing "closed", which is exactly the bug the user
    reported (L-251).
    """
    if getattr(args, "direct", False):
        return PortSession(port, opts)
    if not port:
        return PortSession(port, opts)
    endpoint, why = pick_endpoint(port, getattr(args, "window", None))
    if endpoint is not None:
        with contextlib.suppress(control.ControlError):
            return WindowSession(port, opts, control.Client(endpoint),
                                 endpoint=endpoint)
    if why == REASON_NO_RESPONSE:
        raise PortNotOpen(
            f"窗口没有响应，无法确认它是否已打开 {port}（窗口不会同步到窗口界面）。"
            "稍后重试；确实要绕开窗口就用 --direct")
    return PortSession(port, opts)


def session_via(session) -> dict:
    """``via`` + the window that served the request, for the JSON output."""
    endpoint = getattr(session, "endpoint", None) or {}
    payload = {"via": session.mode}
    if session.mode == "window":
        payload["window_pid"] = endpoint.get("pid")
        payload["window_slot"] = endpoint.get("slot")
        payload["window_serial"] = endpoint.get("serial") or ""
    return payload


def serial_opts(args) -> dict:
    """Every serial setting the CLI can express, as one opts dict.

    ``dsrdtr`` has been part of ``DEFAULT_OPTS`` / ``_normalise`` / ``_open_now``
    all along but was never emitted here, so ``state`` reported a DSR/DTR
    handshake the caller could not actually control (L-205).  A half-wired
    option is worse than a missing one: the JSON says it is set.
    """
    dtr = bool(getattr(args, "dtr", False)) and not getattr(args, "no_dtr", False)
    rts = bool(getattr(args, "rts", False)) and not getattr(args, "no_rts", False)
    dsrdtr = bool(getattr(args, "dsrdtr", False)) \
        and not getattr(args, "no_dsrdtr", False)
    return {
        "baudrate": int(args.baud),
        "bytesize": int(args.bytesize),
        "stopbits": float(args.stopbits),
        "parity": str(args.parity).upper()[:1],
        "rtscts": args.flow == "rtscts",
        "xonxoff": args.flow == "xonxoff",
        "dsrdtr": dsrdtr,
        "dtr": dtr,
        "rts": rts,
        "autoReconnect": not args.no_auto_reconnect,
    }


#: ``--dtr on|off`` and friends.  ``store_true`` flags cannot express "turn it
#: off on an already-open port", which is the whole point of live line control.
LINE_CHOICES = ("on", "off", "1", "0", "true", "false", "high", "low")


def line_value(text: str | None) -> bool | None:
    """Parse an ``on/off``-style control-line argument (``None`` = leave alone)."""
    if text is None:
        return None
    word = str(text).strip().lower()
    if word in ("on", "1", "true", "high", "yes"):
        return True
    if word in ("off", "0", "false", "low", "no"):
        return False
    raise ValueError(f"控制线取值不合法：{text!r}（用 on / off）")


def line_patch(args) -> dict:
    """Collect the control-line changes requested on the command line."""
    patch: dict = {}
    for key in ("dtr", "rts"):
        value = line_value(getattr(args, f"line_{key}", None))
        if value is not None:
            patch[key] = value
    return patch


def payload_from_args(data: str | None, hex_data: str | None,
                      line_end: str, decode: bool = True) -> tuple[bytes, str]:
    """Build the wire payload + a human description of it."""
    if hex_data:
        parsed = parse_hex(hex_data)
        if parsed is None:
            raise ValueError(f"HEX 内容不合法：{hex_data!r}")
        return parsed, f"hex:{len(parsed)}B"
    text = data or ""
    body = decode_escapes(text) if decode else text
    ending = LINE_ENDS.get(line_end, b"")
    return body.encode("utf-8") + ending, f"text:{len(body)}B+{len(ending)}B"


#: Default granularity of a read slice.  Small enough that ``--settle`` ends
#: near the requested quiet time, large enough to keep the window channel cheap.
SLICE_S = 0.08


def collect(session, duration: float, settle: float = 0.0,
            until: Callable[[bytes], bool] | None = None,
            max_bytes: int = 0, slice_s: float = SLICE_S) -> bytes:
    """Read for up to ``duration`` seconds; ``settle`` ends early once quiet.

    A firmware command that never echoes anything (``mesh_stop``,
    ``iperf --stop``) used to burn the whole ``--wait``.  With ``--settle``
    the call returns as soon as the line has been silent for that long
    **after the first byte arrived**.  When nothing ever arrives the full
    duration is still honoured, because "no data yet" must never be
    confused with "the device has finished answering" (L-148).
    """
    buffer = bytearray()
    deadline = time.monotonic() + max(0.0, duration)
    last_data = 0.0
    while True:
        now = time.monotonic()
        if until is not None and until(bytes(buffer)):
            break
        if max_bytes and len(buffer) >= max_bytes:
            break
        if now >= deadline:
            break
        if settle and last_data and now - last_data >= settle:
            break
        piece = min(slice_s, max(0.01, deadline - now))
        if settle and last_data:
            piece = min(piece, max(0.01, settle - (now - last_data)))
        chunk = session.read_for(piece)
        if chunk:
            buffer += chunk
            last_data = time.monotonic()
    return bytes(buffer)


#: Ports are exclusive but a CLI call is short-lived, so concurrent calls for
#: the *same* port used to fight: one lost the race, or (through the window
#: channel) their traffic interleaved and each read the other's answers.  A
#: file lock turns that race into a queue (L-149).
LOCK_DIR_NAME = "locks"


def lock_path(port: str) -> str:
    """One lock file per port name, shared by every CLI process."""
    folder = os.path.join(paths.data_dir(), LOCK_DIR_NAME)
    os.makedirs(folder, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(port or "").upper())
    return os.path.join(folder, f"{safe or 'NOPORT'}.lock")


def lock_owner_path(port: str) -> str:
    """Sidecar file recording *which pid* holds the lock.

    Deliberately **not** the lock file itself: the byte-range lock protects the
    first byte, and on Windows reading bytes that another handle has locked fails
    with a sharing violation - so a pid stored there could never be read while it
    mattered (R-345).  The sidecar is only a hint for the UI; correctness never
    depends on it.
    """
    return lock_path(port) + ".owner"


def lock_owner(port: str) -> int:
    """PID recorded by whoever holds ``port``'s lock (0 = unknown)."""
    try:
        with open(lock_owner_path(port), encoding="ascii", errors="ignore") as handle:
            raw = handle.read(32)
    except OSError:
        return 0
    match = re.match(r"\s*(\d+)", raw or "")
    return int(match.group(1)) if match else 0


def lock_busy(port: str) -> bool:
    """True when **another** process currently holds ``port``'s lock.

    A non-destructive probe: the byte-range lock is taken and immediately
    released, so nothing is left behind and no waiting is needed.  Windows
    reports a held byte-range lock as a hard sharing violation and POSIX as
    ``EWOULDBLOCK``; both are OSError, i.e. "busy".
    """
    if not port:
        return False
    try:
        path = lock_path(port)
        handle = open(path, "a+")  # noqa: SIM115 - closed in finally
    except OSError:
        return False
    try:
        return not _try_lock(handle)
    finally:
        handle.close()


class PortLock:
    """Exclusive advisory lock on one serial port, with a bounded wait."""

    def __init__(self, port: str, timeout: float = 20.0) -> None:
        self.port = str(port or "")
        self.timeout = max(0.0, float(timeout))
        self._handle = None
        self.waited = 0.0

    def acquire(self) -> bool:
        """Block until the lock is ours; False when it stayed busy."""
        if not self.port:
            return True
        path = lock_path(self.port)
        started = time.monotonic()
        while True:
            try:
                # Kept open on purpose: the advisory lock lives as long as the
                # handle, and it must outlive the whole CLI call.
                handle = open(path, "a+")  # noqa: SIM115
            except OSError:
                return True          # cannot lock: never fail the call
            if _try_lock(handle):
                self._handle = handle
                self.waited = time.monotonic() - started
                # Leave our pid behind so a running window can raise its CLI
                # indicator (R-345).  Best effort in a sidecar file: a failed
                # write must never fail the call.
                with contextlib.suppress(OSError), open(
                        lock_owner_path(self.port), "w", encoding="ascii") as owner:
                    owner.write(f"{os.getpid()}\n")
                if self.waited > 0.2:
                    _hint(f"[{self.port}] 等待其它 CLI 释放串口 "
                          f"{self.waited:.1f}s")
                return True
            handle.close()
            if time.monotonic() - started >= self.timeout:
                return False
            time.sleep(0.05)

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        with contextlib.suppress(Exception):
            _unlock(handle)
        with contextlib.suppress(Exception):
            handle.close()
        # The sidecar is only meaningful while the lock is held (R-345).
        with contextlib.suppress(OSError):
            os.remove(lock_owner_path(self.port))

    def __enter__(self) -> PortLock:
        self.acquire()
        return self

    def __exit__(self, *_exc) -> None:
        self.release()


def _try_lock(handle) -> bool:
    try:
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return True
    except ImportError:
        pass
    except OSError:
        return False
    try:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except ImportError:
        return True              # no locking primitive: stay functional
    except OSError:
        return False


def _unlock(handle) -> None:
    try:
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    except ImportError:
        pass
    except OSError:
        return
    try:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except (ImportError, OSError):
        pass


def wait_until_contains(needles: Iterable[str], regex: str | None,
                        buffer: bytes) -> bool:
    text = buffer.decode("utf-8", "replace")
    if regex:
        try:
            if re.search(regex, text):
                return True
        except re.error:
            return False
    return any(needle and needle in text for needle in needles)


# ------------------------------------------------------------------- commands

def cmd_ports(args) -> int:
    ports = list_serial_ports()
    if args.demo:
        ports = [*ports, {
            "name": DEMO_PORT,
            "description": "虚拟演示串口（AT 回环 + 遥测）",
            "hwid": "DEMO\\OmniCOM",
            "vid": None, "pid": None, "serial": "DEMO-0001",
            "manufacturer": "OmniCOM", "product": "Virtual Demo Port",
        }]
    _emit({"ok": True, "count": len(ports), "ports": ports,
           "serial_available": available(), "window": _window_info()})
    return EXIT_OK


def cmd_info(args) -> int:
    import serial
    _emit({
        "ok": True,
        "name": "OmniCOM",
        "version": __version__,
        "python": sys.version.split()[0],
        "pyserial": getattr(serial, "__version__", "unknown"),
        "serial_available": available(),
        "data_dir": paths.data_dir(),
        "logs_dir": paths.logs_dir(),
        "received_dir": paths.received_dir(),
        "demo_port": DEMO_PORT,
        "platform": sys.platform,
        # When a window is running the CLI drives *its* port instead of opening
        # the device itself, so this tells an agent where its traffic will show
        # up (R-112).
        "window": _window_info(),
    })
    return EXIT_OK


def send_once(session, args, payload: bytes, kind: str, port: str,
              sample: int = 0) -> dict:
    """One send + read cycle, fully described by a single result document.

    That document is the *only* thing written to stdout, so a caller can always
    do ``json.loads(stdout)``.  Before 1.1.4 a failed ``--expect`` printed the
    result first and an error document second, which broke every JSONL reader
    with ``Extra data: line 2`` (L-150).
    """
    if args.drain_ms:
        session.read_for(args.drain_ms / 1000.0)
        session.take()
    wants = bool(args.expect or args.expect_regex)
    started = time.monotonic()
    sent = session.write(payload)
    response = collect(
        session, args.wait, settle=args.settle,
        until=(lambda buf: wait_until_contains(
            args.expect or [], args.expect_regex, buf)) if wants else None,
        max_bytes=args.max_bytes)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    stats = session.stats()
    result: dict = {
        "ok": True,
        **session_via(session),
        "port": port,
        "sent_bytes": sent,
        "sent_hex": payload.hex(" "),
        "payload_kind": kind,
        "elapsed_ms": elapsed_ms,
        "response": describe(response, limit=args.limit),
        "rx_total_bytes": stats.get("rx", 0),
        "tx_total_bytes": stats.get("tx", 0),
        "notices": session.notices,
        "silent": not response,
    }
    if sample:
        result["sample"] = sample
    if wants:
        matched = wait_until_contains(args.expect or [], args.expect_regex,
                                      response)
        result["matched"] = matched
        if not matched:
            if not response and args.ok_if_silent:
                # A command the firmware never echoes (``iperf --stop`` while
                # nothing runs) is not a failure; it is simply silent (L-148).
                result["note"] = "没有收到任何数据，按 --ok-if-silent 视为成功"
            else:
                result["ok"] = False
                result["error"] = ("等待预期内容超时" if response
                                   else "没有收到任何数据")
    return result


def parse_ports(args) -> list[str]:
    """``--ports A,B`` wins over ``--port``; both are empty-safe."""
    raw = str(getattr(args, "ports", "") or "").strip()
    if raw:
        return [item.strip() for item in raw.split(",") if item.strip()]
    return [str(getattr(args, "port", "") or "").strip()]


def cmd_send(args) -> int:
    try:
        payload, kind = payload_from_args(args.data, args.hex, args.line_end)
    except ValueError as exc:
        return fail(str(exc))
    if not payload:
        return fail("没有要发送的内容")
    ports = parse_ports(args)
    repeat = max(1, int(getattr(args, "repeat", 1) or 1))
    # A stream (>1 sample or >1 port) writes one document per sample, which is
    # the same NDJSON shape ``monitor`` already uses; a single sample stays a
    # plain one-document call so existing scripts keep working.
    stream = repeat > 1 or len(ports) > 1
    exit_code = EXIT_OK
    for port in ports:
        session = new_session(args, port, serial_opts(args))
        try:
            session.open(args.open_timeout)
            for sample in range(repeat):
                if sample:
                    time.sleep(max(0.0, float(args.interval)))
                try:
                    result = send_once(session, args, payload, kind, port,
                                       sample + 1 if stream else 0)
                except (PortNotOpen, OSError) as exc:
                    result = {"ok": False, "port": port,
                              "error": f"串口错误：{exc}"}
                _emit(result)
                if not result.get("ok"):
                    exit_code = EXIT_FAIL
                    break            # a broken port must not repeat the error
        except (PortNotOpen, OSError) as exc:
            _emit({"ok": False, "port": port, "error": f"串口错误：{exc}"})
            exit_code = EXIT_FAIL
        finally:
            session.close()
    return exit_code


def cmd_read(args) -> int:
    wants = bool(args.expect or args.expect_regex)
    session = new_session(args, args.port, serial_opts(args))
    try:
        session.open(args.open_timeout)
        if args.record:
            session.recorder.start()
        started = time.monotonic()
        data = collect(
            session, args.timeout, settle=args.settle,
            until=(lambda buf: wait_until_contains(
                args.expect or [], args.expect_regex, buf)) if wants else None,
            max_bytes=args.max_bytes)
        record_state = session.recorder.state()
        if args.record:
            session.recorder.stop()
        result: dict = {
            "ok": True,
            **session_via(session),
            "port": args.port,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "received": describe(data, limit=args.limit),
            "stats": session.stats(),
            "notices": session.notices,
            "record": record_state if args.record else None,
            "silent": not data,
        }
        if wants:
            matched = wait_until_contains(args.expect or [], args.expect_regex,
                                          data)
            result["matched"] = matched
            if not matched:
                if not data and args.ok_if_silent:
                    result["note"] = "没有收到任何数据，按 --ok-if-silent 视为成功"
                else:
                    result["ok"] = False
                    result["error"] = ("等待预期内容超时" if data
                                       else "没有收到任何数据")
        _emit(result)
        return EXIT_OK if result["ok"] else EXIT_FAIL
    except (PortNotOpen, OSError) as exc:
        return fail(f"串口错误：{exc}")
    finally:
        session.close()


def cmd_monitor(args) -> int:
    """Stream NDJSON lines while the port is open (until duration or signal)."""
    session = new_session(args, args.port, serial_opts(args))
    keywords = [k.lower() for k in (args.grep or [])]
    lines_seen = 0
    try:
        session.open(args.open_timeout)
        partial = ""
        deadline = time.monotonic() + args.duration if args.duration else None
        stopped = False
        while not stopped:
            if deadline is not None and time.monotonic() >= deadline:
                break
            chunk = session.read_for(0.1)
            if not chunk:
                continue
            text = partial + chunk.decode("utf-8", "replace")
            pieces = text.split("\n")
            partial = pieces.pop()
            for line in pieces:
                clean = line.rstrip("\r")
                if keywords and not any(word in clean.lower() for word in keywords):
                    continue
                lines_seen += 1
                _emit({"ok": True, "t_ms": int(time.time() * 1000), "dir": "rx",
                       "line": clean, "escaped": clean.replace("\r", "\\r")})
                if args.limit_lines and lines_seen >= args.limit_lines:
                    stopped = True
                    break
        if partial and not args.require_newline:
            lines_seen += 1
            _emit({"ok": True, "t_ms": int(time.time() * 1000), "dir": "rx",
                   "line": partial, "partial": True})
        _emit({"ok": True, "done": True, **session_via(session), "lines": lines_seen,
               "stats": session.stats()})
        return EXIT_OK
    except (PortNotOpen, OSError) as exc:
        return fail(f"串口错误：{exc}")
    finally:
        session.close()


def cmd_send_file(args) -> int:
    try:
        with open(args.file, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        return fail(f"读取文件失败：{exc}")
    session = new_session(args, args.port, serial_opts(args))
    try:
        session.open(args.open_timeout)
        started = time.monotonic()
        session.send_file(path=args.file)
        elapsed = max(1e-6, time.monotonic() - started)
        _emit({
            "ok": True,
            **session_via(session),
            "port": args.port,
            "file": os.path.abspath(args.file),
            "sent_bytes": len(data),
            "elapsed_ms": int(elapsed * 1000),
            "rate_bytes_per_s": int(len(data) / elapsed),
            "stats": session.stats(),
        })
        return EXIT_OK
    except (PortNotOpen, OSError) as exc:
        return fail(f"串口错误：{exc}")
    finally:
        session.close()


def cmd_transfer(args) -> int:
    data = b""
    name = args.name or "file.bin"
    if args.dir == "send":
        if not args.file:
            return fail("发送模式必须提供 --file")
        try:
            with open(args.file, "rb") as handle:
                data = handle.read()
        except OSError as exc:
            return fail(f"读取文件失败：{exc}")
        name = os.path.basename(args.file)

    session = new_session(args, args.port, serial_opts(args))
    logs: list[str] = []

    def log(text: str) -> None:
        logs.append(text)
        if args.verbose:
            _hint("  " + text)

    try:
        session.open(args.open_timeout)
        started = time.monotonic()
        result = session.transfer(args.proto, args.dir, name=name,
                                  path=args.file if args.dir == "send" else "",
                                  data=data, save_dir=args.save_dir, log=log)
        elapsed = max(1e-6, time.monotonic() - started)
        files = result.get("files") or []
        _emit({
            "ok": True,
            **session_via(session),
            "proto": args.proto.upper() + "MODEM",
            "dir": args.dir,
            "bytes": result.get("bytes", len(data)),
            "elapsed_ms": int(elapsed * 1000),
            "rate_bytes_per_s": int(result.get("bytes", len(data)) / elapsed),
            "files": files,
            "log": logs,
            "stats": session.stats(),
        })
        return EXIT_OK
    except Exception as exc:
        return fail(f"{type(exc).__name__}: {exc}", log=logs,
                    stats=session.stats())
    finally:
        session.close()


def cmd_session(args) -> int:
    """Run a scripted list of steps against one port — the main AI entry point."""
    script = _load_script(args)
    if script is None:
        return fail("无法读取脚本")

    steps = script["steps"]
    port = args.port or script.get("port")
    if not port:
        return fail("缺少 --port（或脚本里的 port）")
    opts = serial_opts(args)
    for key in ("baudrate", "bytesize", "stopbits", "parity", "dtr", "rts",
                "rtscts", "xonxoff", "dsrdtr"):
        if key in script:
            opts[key] = script[key]

    session = new_session(args, port, opts)
    results: list[dict] = []
    overall_ok = True
    try:
        session.open(args.open_timeout)
        for index, step in enumerate(steps):
            outcome = _run_step(session, step, args)
            outcome["index"] = index
            results.append(outcome)
            if not outcome.get("ok", True):
                overall_ok = False
                if not args.continue_on_error:
                    break
        _emit({
            "ok": overall_ok,
            **session_via(session),
            "port": port,
            "steps_total": len(steps),
            "steps_run": len(results),
            "results": results,
            "stats": session.stats(),
        })
        return EXIT_OK if overall_ok else EXIT_FAIL
    except (PortNotOpen, OSError) as exc:
        return fail(f"串口错误：{exc}", results=results)
    finally:
        session.close()


def _load_script(args) -> dict | None:
    raw: str
    if args.script in (None, "-"):
        raw = sys.stdin.read()
    else:
        try:
            with open(args.script, encoding="utf-8") as handle:
                raw = handle.read()
        except OSError:
            return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, list):
        return {"steps": parsed}
    if isinstance(parsed, dict):
        steps = parsed.get("steps")
        if isinstance(steps, list):
            return parsed
    return None


def _run_step(session: PortSession, step: dict, args) -> dict:
    """Execute one script step and return its JSON outcome."""
    if not isinstance(step, dict):
        return {"step": "invalid", "ok": False, "error": "步骤必须是对象"}

    if "note" in step:
        return {"step": "note", "ok": True, "note": step["note"]}

    if "delay" in step:
        seconds = float(step["delay"])
        if seconds > 10:
            seconds /= 1000.0        # tolerate ms being passed by mistake
        time.sleep(max(0.0, seconds))
        return {"step": "delay", "ok": True, "seconds": round(seconds, 3)}

    if "set" in step and isinstance(step["set"], dict):
        patch = dict(step["set"])
        session.manager.update_opts(patch)
        return {"step": "set", "ok": True, "applied": patch}

    if "line" in step and isinstance(step["line"], dict):
        # Explicit control-line verb (R-156): ``set`` reconfigures the port and
        # may reopen it for framing changes, while ``line`` only moves DTR/RTS -
        # the operation a reset sequence repeats, so it must stay cheap.
        spec = step["line"]
        unknown = sorted(key for key in spec if key not in ("dtr", "rts"))
        if unknown:
            # Filtering unknown keys silently made ``{"line": {"cts": true}}``
            # report ok with an empty patch - a typo looked like a reset.
            return {"step": "line", "ok": False,
                    "error": f"控制线只能是 dtr / rts，收到：{', '.join(unknown)}"}
        try:
            patch = {key: line_value(value) for key, value in spec.items()}
        except ValueError as exc:
            return {"step": "line", "ok": False, "error": str(exc)}
        patch = {key: value for key, value in patch.items() if value is not None}
        if not patch:
            return {"step": "line", "ok": False,
                    "error": "line 步骤缺少 dtr / rts"}
        result = session.set_lines(patch)
        outcome = {"step": "line", "ok": not result.get("error"),
                   "applied": result.get("applied") or {},
                   "lines": result.get("lines") or {}}
        if result.get("error"):
            outcome["error"] = result["error"]
        return outcome

    if "lines" in step:
        # Read-only: report what the device says about CTS/DSR right now.
        return {"step": "lines", "ok": True, "lines": session.lines()}

    if "pulse" in step and isinstance(step["pulse"], dict):
        # A reset pulse is the reason this exists: DTR low -> wait -> high,
        # answering the state after every edge so a failing edge is visible.
        spec = step["pulse"]
        key = str(spec.get("line") or "dtr").lower()
        if key not in ("dtr", "rts"):
            return {"step": "pulse", "ok": False,
                    "error": f"不支持的控制线：{key}（用 dtr / rts）"}
        low_ms = max(0.0, float(spec.get("low_ms", 120)))
        edges: list[dict] = []
        for level, wait_ms in ((False, low_ms), (True, 0.0)):
            result = session.set_lines({key: level})
            edges.append({"level": level, "lines": result.get("lines") or {}})
            if result.get("error"):
                return {"step": "pulse", "ok": False,
                        "error": result["error"], "edges": edges}
            if wait_ms:
                time.sleep(wait_ms / 1000.0)
        return {"step": "pulse", "ok": True, "line": key,
                "low_ms": low_ms, "edges": edges,
                "lines": edges[-1]["lines"]}

    if "send" in step or "send_hex" in step:
        try:
            payload, kind = payload_from_args(
                step.get("send"), step.get("send_hex"),
                step.get("line_end", "crlf"), decode=not step.get("raw", False))
        except ValueError as exc:
            return {"step": "send", "ok": False, "error": str(exc)}
        if step.get("drain_ms"):
            session.read_for(float(step["drain_ms"]) / 1000.0)
            session.take()
        sent = session.write(payload)
        response = session.read_for(
            float(step.get("wait", 0.0)),
            until=(lambda buf: wait_until_contains(step.get("expect") or [],
                                                   step.get("expect_regex"), buf))
            if (step.get("expect") or step.get("expect_regex")) else None)
        outcome = {
            "step": "send",
            "ok": True,
            "sent_bytes": sent,
            "sent_hex": payload.hex(" "),
            "payload_kind": kind,
            "response": describe(response, limit=int(step.get("limit", 0))),
        }
        if step.get("expect") or step.get("expect_regex"):
            matched = wait_until_contains(step.get("expect") or [],
                                          step.get("expect_regex"), response)
            outcome["matched"] = matched
            if not matched:
                outcome["ok"] = False
                outcome["error"] = "未收到预期内容"
        return outcome

    if "expect" in step or "expect_regex" in step:
        timeout = float(step.get("timeout", 3.0))
        found = session.read_for(
            timeout,
            until=lambda buf: wait_until_contains(step.get("expect") or [],
                                                  step.get("expect_regex"), buf))
        matched = wait_until_contains(step.get("expect") or [],
                                      step.get("expect_regex"), found)
        outcome = {
            "step": "expect",
            "ok": matched,
            "matched": matched,
            "response": describe(found, limit=int(step.get("limit", 0))),
        }
        if not matched:
            outcome["error"] = f"{timeout}s 内未收到预期内容"
        return outcome

    if "drain" in step:
        seconds = float(step["drain"])
        data = session.read_for(seconds, max_bytes=int(step.get("max_bytes", 0)))
        return {"step": "drain", "ok": True,
                "response": describe(data, limit=int(step.get("limit", 0)))}

    if "record" in step:
        if str(step["record"]).lower() in ("start", "on", "1", "true"):
            state = session.recorder.start()
        else:
            state = session.recorder.stop()
        return {"step": "record", "ok": True, "record": state}

    if "send_file" in step:
        try:
            with open(step["send_file"], "rb") as handle:
                data = handle.read()
        except OSError as exc:
            return {"step": "send_file", "ok": False, "error": str(exc)}
        session.send_file(path=step["send_file"])
        return {"step": "send_file", "ok": True, "sent_bytes": len(data)}

    if "transfer" in step and isinstance(step["transfer"], dict):
        spec = step["transfer"]
        proto = spec.get("proto", "x")
        direction = spec.get("dir", "send")
        name = spec.get("name") or "file.bin"
        data = b""
        if direction == "send":
            path = spec.get("file")
            if not path:
                return {"step": "transfer", "ok": False, "error": "缺少 file"}
            try:
                with open(path, "rb") as handle:
                    data = handle.read()
            except OSError as exc:
                return {"step": "transfer", "ok": False, "error": str(exc)}
            name = os.path.basename(path)
        logs: list[str] = []
        try:
            result = session.transfer(proto, direction, name=name,
                                      path=spec.get("file") if direction == "send" else "",
                                      data=data, save_dir=spec.get("save_dir"),
                                      log=logs.append)
        except Exception as exc:
            return {"step": "transfer", "ok": False,
                    "error": f"{type(exc).__name__}: {exc}", "log": logs}
        return {"step": "transfer", "ok": True, "result": result, "log": logs}

    if "reset_input" in step:
        session.take()
        return {"step": "reset_input", "ok": True}

    return {"step": "unknown", "ok": False,
            "error": f"无法识别的步骤：{sorted(step)}"}


# -------------------------------------------------------- window operations

def _need_window(timeout: float = 20.0, pid: int | None = None,
                 port: str = ""):
    """Return ``(client, "")`` for a running window, or ``(None, why)``.

    These commands act on the *window's* port; without a window there is no
    port to act on, because the CLI never holds one between two processes.
    With several windows open, ``port``/``pid`` decide which one: the window
    that already has the port wins, the way it does for ``send`` (R-119).
    """
    if pid or port:
        endpoint, why = pick_endpoint(port, pid)
    else:
        endpoint, why = window_endpoint(), ""
    if endpoint is None:
        return None, (why or "没有正在运行的窗口：先启动 OmniCOM，CLI 就能直接操作它的串口"
                      "（R-112）")
    try:
        return control.Client(endpoint, timeout=timeout), ""
    except control.ControlError as exc:
        return None, str(exc)


def _emit_window(reply: dict, client: control.Client | None = None,
                 keep: Iterable[str] = (), **extra: Any) -> int:
    payload = {"ok": bool(reply.get("ok")), "via": "window", **extra}
    if client is not None and client.endpoint:
        payload.setdefault("window_pid", client.endpoint.get("pid"))
        payload.setdefault("window_slot", client.endpoint.get("slot"))
    for key in ("connected", "port", "reconnecting", "error", "opts", "stats",
                "recording", "received_hex", "received_text", "received_bytes",
                "lines", "count", "blocks", "trimmed", "seq", "version"):
        if key in reply:
            payload[key] = reply[key]
    # Command-specific fields (the terminal screen, raw key echoes...) are passed
    # explicitly so the shared whitelist stays small (R-211).
    for key in keep:
        if key in reply:
            payload[key] = reply[key]
    if not reply.get("ok"):
        payload["error"] = str(reply.get("error") or "窗口拒绝了请求")
        _emit(payload)
        return EXIT_FAIL
    _emit(payload)
    return EXIT_OK


def cmd_state(args) -> int:
    client, error = _need_window(pid=getattr(args, "window", None),
                                 port=str(getattr(args, "port", None) or ""))
    if client is None:
        return fail(error)
    with contextlib.suppress(control.ControlError):
        return _emit_window(client.request("state"), client)
    return fail("窗口没有响应")


def cmd_open(args) -> int:
    client, error = _need_window(float(args.open_timeout) + 5.0,
                                 pid=getattr(args, "window", None),
                                 port=str(getattr(args, "port", None) or ""))
    if client is None:
        return fail(error)
    try:
        reply = client.request("open", port=args.port, opts=serial_opts(args),
                               timeout=args.open_timeout)
    except control.ControlError as exc:
        return fail(str(exc))
    return _emit_window(reply, client)


def cmd_close(args) -> int:
    client, error = _need_window(15.0, pid=getattr(args, "window", None),
                                 port=str(getattr(args, "port", None) or ""))
    if client is None:
        return fail(error)
    try:
        reply = client.request("close")
    except control.ControlError as exc:
        return fail(str(exc))
    return _emit_window(reply, client)


def cmd_log(args) -> int:
    client, error = _need_window(pid=getattr(args, "window", None),
                                 port=str(getattr(args, "port", None) or ""))
    if client is None:
        return fail(error)
    try:
        reply = client.request("log", limit=args.limit, grep=args.grep or "")
    except control.ControlError as exc:
        return fail(str(exc))
    return _emit_window(reply, client, lines=reply.get("lines") or [])


def cmd_stats(args) -> int:
    client, error = _need_window(pid=getattr(args, "window", None),
                                 port=str(getattr(args, "port", None) or ""))
    if client is None:
        return fail(error)
    try:
        reply = client.request("stats", reset=bool(args.reset))
    except control.ControlError as exc:
        return fail(str(exc))
    return _emit_window(reply, client)


def cmd_lines(args) -> int:
    """Read and/or drive the hardware control lines (R-156).

    Goes through the same :func:`new_session` router as ``send``, so it works in
    both modes: through the running window (the default, which also keeps the
    two DTR/RTS switches in sync) or ``--direct`` when no window is running.
    """
    port = str(args.port or "").strip()
    if not port:
        return fail("缺少 --port")
    try:
        patch = line_patch(args)
    except ValueError as exc:
        return fail(str(exc))
    session = new_session(args, port, serial_opts(args))
    try:
        session.open(args.open_timeout)
        lines = session.lines()
        applied: dict = {}
        if patch:
            result = session.set_lines(patch)
            applied = result.get("applied") or {}
            lines = result.get("lines") or lines
            if result.get("error"):
                return fail(result["error"], lines=lines, applied=applied,
                            **session_via(session))
        _emit({"ok": True, **session_via(session), "port": port,
               "lines": lines, "applied": applied,
               "opts": session.live_opts()})
        return EXIT_OK
    except (PortNotOpen, OSError) as exc:
        return fail(f"串口错误：{exc}")
    finally:
        session.close()


def cmd_reset(args) -> int:
    """Pulse DTR (or RTS) to reset a board, then report the final state.

    Boards wired like an Arduino/ESP devkit hold RESET on DTR (through a
    capacitor), so "let an agent reboot the target" is a first-class need - and
    it cannot be done with ``send``, because those bytes would land in the log as
    traffic (R-156).
    """
    port = str(args.port or "").strip()
    if not port:
        return fail("缺少 --port")
    key = str(args.line or "dtr").lower()
    if key not in ("dtr", "rts"):
        return fail(f"不支持的控制线：{key}（用 dtr / rts）")
    low_ms = max(0.0, float(args.low_ms))
    session = new_session(args, port, serial_opts(args))
    edges: list[dict] = []
    try:
        session.open(args.open_timeout)
        for level, wait_ms, label in ((False, low_ms, "low"), (True, 0.0, "high")):
            result = session.set_lines({key: level})
            if result.get("error"):
                return fail(result["error"], edges=edges,
                            **session_via(session))
            edges.append({"edge": label, "level": level,
                          "lines": result.get("lines") or {}})
            if wait_ms:
                time.sleep(wait_ms / 1000.0)
        _emit({"ok": True, **session_via(session), "port": port,
               "line": key, "low_ms": low_ms, "edges": edges,
               "lines": edges[-1]["lines"]})
        return EXIT_OK
    except (PortNotOpen, OSError) as exc:
        return fail(f"串口错误：{exc}")
    finally:
        session.close()


def cmd_screen(args) -> int:
    """Dump the device's VT100 screen as parsed text plus the cursor (R-211).

    Reads the window's always-on mirror grid rather than the log, so the answer
    reflects what the *terminal* shows - a full-screen program that repaints with
    escapes is unreadable in a line log, and the mirror keeps working while the
    user is on another page.
    """
    client, error = _need_window(pid=getattr(args, "window", None),
                                 port=str(getattr(args, "port", None) or ""))
    if client is None:
        return fail(error)
    try:
        reply = client.request("screen", scrollback=int(args.scrollback or 0))
    except control.ControlError as exc:
        return fail(str(exc))
    return _emit_window(
        reply, client,
        keep=("rows", "cols", "cursor", "cursor_visible", "screen",
              "scrollback", "scrollback_total", "text", "title"))


def cmd_keys(args) -> int:
    """Send raw terminal keystrokes - no line ending is appended (R-211).

    ``send`` is line-oriented (it appends CR/LF), which cannot drive a
    full-screen program: an arrow key must arrive as ``ESC[A`` and nothing else.
    ``--key`` takes a friendly name, ``--keys`` takes escapes, ``--hex`` raw.
    """
    if args.key:
        name = str(args.key).lower()
        if name not in KEY_SEQUENCES:
            return fail(f"不认识的按键：{name}"
                        f"（可用：{', '.join(sorted(KEY_SEQUENCES))}）")
        payload = KEY_SEQUENCES[name]
    elif args.keys is not None:
        payload = decode_escapes(str(args.keys)).encode("utf-8")
    elif args.hex is not None:
        payload = parse_hex(str(args.hex))
        if payload is None:
            return fail(f"不是合法的十六进制：{args.hex}")
    else:
        return fail("要给 --key / --keys / --hex 之一")
    if not payload:
        return fail("按键内容为空")
    client, error = _need_window(float(args.wait or 0) + 20.0,
                                 pid=getattr(args, "window", None),
                                 port=str(getattr(args, "port", None) or ""))
    if client is None:
        return fail(error)
    try:
        reply = client.request("keys", keys=payload.hex(), hex=True,
                               wait=float(args.wait or 0.0),
                               expect=args.expect or [],
                               since=int(args.since or 0))
    except control.ControlError as exc:
        return fail(str(exc))
    return _emit_window(reply, client, keep=("sent", "wait_ms", "matched"))


#: Friendly names for the keys an agent is likely to press (R-211).
KEY_SEQUENCES = {
    "up": b"\x1b[A", "down": b"\x1b[B", "right": b"\x1b[C", "left": b"\x1b[D",
    "home": b"\x1b[H", "end": b"\x1b[F",
    "pageup": b"\x1b[5~", "pagedown": b"\x1b[6~",
    "insert": b"\x1b[2~", "delete": b"\x1b[3~",
    "tab": b"\t", "backtab": b"\x1b[Z", "enter": b"\r", "esc": b"\x1b",
    "space": b" ", "backspace": b"\x7f",
    "ctrl-c": b"\x03", "ctrl-d": b"\x04", "ctrl-z": b"\x1a",
    "ctrl-l": b"\x0c", "ctrl-a": b"\x01", "ctrl-e": b"\x05",
    "f1": b"\x1bOP", "f2": b"\x1bOQ", "f3": b"\x1bOR", "f4": b"\x1bOS",
    "f5": b"\x1b[15~", "f6": b"\x1b[17~", "f7": b"\x1b[18~", "f8": b"\x1b[19~",
    "f9": b"\x1b[20~", "f10": b"\x1b[21~", "f11": b"\x1b[23~", "f12": b"\x1b[24~",
}


# ------------------------------------------------------------------ selftest

def cmd_selftest(args) -> int:
    """End-to-end check that needs no hardware.

    Two layers:
    * protocol engines proven over an in-memory loopback (real symmetry proof);
    * a live DEMO-port session proving open / send / expect / record / file send.
    """
    from .selftest import run_protocol_checks

    checks: list[dict] = []

    def record(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    # ---- layer 1: protocol engines (no port required)
    for item in run_protocol_checks():
        record("protocol: " + item["name"], item["ok"], item.get("detail"))

    # ---- layer 2: live DEMO port
    opts = {"baudrate": 115200, "bytesize": 8, "stopbits": 1, "parity": "N",
            "rtscts": False, "xonxoff": False, "dsrdtr": False,
            "dtr": True, "rts": True, "autoReconnect": True}

    session = PortSession(DEMO_PORT, opts)
    try:
        session.open()
        record("demo: 打开 DEMO 端口", session.manager.status().get("connected"))

        # -- control lines (R-156): read, drive, and prove the value stuck.
        lines = session.lines()
        record("demo: 控制线可读",
               {"dtr", "rts", "cts", "dsr"} <= set(lines),
               lines)
        record("demo: 打开时 DTR/RTS 为高",
               lines.get("dtr") is True and lines.get("rts") is True, lines)
        low = session.set_lines({"dtr": False, "rts": False})
        record("demo: 拉低 DTR+RTS",
               low["lines"].get("dtr") is False
               and low["lines"].get("rts") is False,
               low["lines"])
        high = session.set_lines({"dtr": True})
        record("demo: 只拉高 DTR，RTS 不动",
               high["lines"].get("dtr") is True
               and high["lines"].get("rts") is False,
               high["lines"])
        record("demo: 控制线不影响连通性",
               session.manager.status().get("connected") is True)
        session.set_lines({"dtr": True, "rts": True})

        session.write(b"AT\r\n")
        reply = session.read_for(1.5)
        record("demo: AT -> OK", b"OK" in reply, describe(reply)["escaped"][:80])

        session.write(b"AT+CGMR\r\n")
        reply = session.read_for(1.5)
        record("demo: AT+CGMR -> 版本号", b"DEMO" in reply, describe(reply)["escaped"][:80])

        payload = bytes(range(256)) * 8
        before = session.stats().get("tx", 0)
        session.manager.send_file(payload, "selftest.bin")
        after = session.stats().get("tx", 0)
        record("demo: 原始文件发送", after - before == len(payload),
               {"sent": after - before, "expected": len(payload)})

        session.recorder.start()
        session.read_for(1.0)
        state = session.recorder.stop()
        record("demo: 接收记录到文件", state.get("bytes", 0) > 0, state.get("path"))
    except Exception as exc:
        record("demo: 会话", False, f"{type(exc).__name__}: {exc}")
    finally:
        session.close()

    ok = all(item["ok"] for item in checks) and len(checks) >= 10
    _emit({
        "ok": ok,
        "checks": checks,
        "passed": sum(1 for item in checks if item["ok"]),
        "total": len(checks),
        "note": "协议传输由内存环回证明；DEMO 端口只验证收发/记录，不充当协议对端",
    })
    return EXIT_OK if ok else EXIT_FAIL


# ---------------------------------------------------------------------- parser

def _window_info() -> dict:
    """Where this CLI may send its traffic: every window, plus the primary.

    Each window publishes its own endpoint and the serial port it holds, so
    the caller can see exactly which window a port belongs to (R-119).
    """
    if os.environ.get("OMNICOM_CLI_DIRECT"):
        return {"running": False, "mode": "direct", "windows": []}
    items = control.endpoints()
    if not items:
        return {"running": False, "mode": "direct", "windows": []}
    first = items[0]
    return {"running": True, "mode": "window", "pid": first.get("pid"),
            "version": first.get("version"),
            "port": first.get("serial") or "",
            "windows": [{"pid": item.get("pid"), "slot": item.get("slot"),
                         "serial": item.get("serial") or "",
                         "connected": bool(item.get("connected"))}
                        for item in items]}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omnicom-cli",
        description="OmniCOM CLI — 面向 AI 的串口调试接口（stdout 只输出 JSON）",
        epilog="输出契约\n"
               "  一次调用只写一个 JSON 文档；--repeat / --ports 例外："
               "每个采样一行（NDJSON）。\n"
               "  stdout 永远是 UTF-8，可以直接 json.loads(stdout)。\n"
               "  ok 是唯一权威；退出码与它一致：0=ok，1=not ok，2=用法错误。\n"
               "  silent=true 表示这一次一个字节都没收到（不是“成功”，也不是“失败”）。\n"
               "常见做法\n"
               "  等一个固定长度的应答：--wait 2 --expect OK\n"
               "  固件不回显的命令：--wait 2 --settle 0.4\n"
               "  可能沉默也可能报错的命令：--expect OK --ok-if-silent\n"
               "  高频小查询：--repeat 50 --interval 0.2（同一进程、只开一次串口）\n"
               "  轮询多个端口：--ports COM3,COM4\n"
               "  同一端口被别的 CLI 占用时会排队，--lock-timeout 控制上限。\n"
               "示例：\n"
               "  python -m omnicom.cli ports --demo\n"
               "  python -m omnicom.cli send --port DEMO --data AT --expect OK\n"
               "  python -m omnicom.cli session --port DEMO --script steps.json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"OmniCOM CLI {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_serial(p, default_port: str | None = None) -> None:
        p.add_argument("--port", default=default_port,
                       help="串口名，如 COM3；用 DEMO 走虚拟设备")
        p.add_argument("--baud", type=int, default=115200, help="波特率（默认 115200）")
        p.add_argument("--bytesize", type=int, default=8, choices=[5, 6, 7, 8],
                       help="数据位（默认 8）")
        p.add_argument("--stopbits", default="1", choices=["1", "1.5", "2"],
                       help="停止位（默认 1）")
        p.add_argument("--parity", default="N", choices=["N", "E", "O", "M", "S"],
                       help="校验位（默认 N）")
        p.add_argument("--flow", default="none", choices=["none", "rtscts", "xonxoff"],
                       help="流控（默认 none）")
        p.add_argument("--dtr", action="store_true",
                       help="打开后拉高 DTR（默认关闭，避免复位板子）")
        p.add_argument("--rts", action="store_true",
                       help="打开后拉高 RTS（默认关闭）")
        p.add_argument("--no-dtr", action="store_true",
                       help="保持 DTR 关闭（默认行为，兼容旧脚本）")
        p.add_argument("--no-rts", action="store_true",
                       help="保持 RTS 关闭（默认行为，兼容旧脚本）")
        p.add_argument("--dsrdtr", action="store_true",
                       help="启用 DSR/DTR 硬件握手（默认关闭）")
        p.add_argument("--no-dsrdtr", action="store_true",
                       help="保持 DSR/DTR 握手关闭（默认行为）")
        p.add_argument("--line-dtr", dest="line_dtr", default=None,
                       choices=list(LINE_CHOICES), metavar="on|off",
                       help="就地拉高/拉低 DTR（不用 --dtr 那个开关）")
        p.add_argument("--line-rts", dest="line_rts", default=None,
                       choices=list(LINE_CHOICES), metavar="on|off",
                       help="就地拉高/拉低 RTS")
        p.add_argument("--no-auto-reconnect", action="store_true", help="关闭拔插自动重连")
        p.add_argument("--open-timeout", type=float, default=6.0, help="打开超时秒数")
        p.add_argument("--direct", action="store_true",
                       help="不经过运行中的窗口，自己独占串口")
        p.add_argument("--window", type=int, default=None, metavar="PID",
                       help="指定由哪个窗口执行（默认：已打开该串口的窗口，"
                            "其次是没有占用串口的窗口）")
        p.add_argument("--lock-timeout", type=float, default=20.0,
                       help="同一端口被别的 CLI 占用时最多排队多少秒（默认 20）")

    p_ports = sub.add_parser("ports", help="列出串口（JSON）")
    p_ports.add_argument("--demo", action="store_true", help="额外列出虚拟 DEMO 端口")
    p_ports.set_defaults(func=cmd_ports)

    p_info = sub.add_parser("info", help="环境与路径信息")
    p_info.set_defaults(func=cmd_info)

    p_send = sub.add_parser("send", help="发送一行/一段数据，可选等待应答")
    add_serial(p_send)
    p_send.add_argument("--data", help="要发送的文本，支持 \\r \\n \\t \\xNN 转义")
    p_send.add_argument("--hex", help="要发送的 HEX 字节，如 \"01 03 00 00 00 01\"")
    p_send.add_argument("--line-end", default="crlf", choices=list(LINE_ENDS),
                        help="追加的行尾（默认 crlf）")
    p_send.add_argument("--wait", type=float, default=0.0,
                        help="发送后读取应答的秒数（默认 0）")
    p_send.add_argument("--expect", action="append",
                        help="等待应答包含该子串，可重复；未命中则返回失败")
    p_send.add_argument("--expect-regex", help="等待应答匹配该正则")
    p_send.add_argument("--max-bytes", type=int, default=262144, help="应答读取上限")
    p_send.add_argument("--limit", type=int, default=65536,
                        help="JSON 里 text/hex 的最大字节数（0=不限）")
    p_send.add_argument("--drain-ms", type=int, default=0,
                        help="发送前先丢弃已缓存的数据（毫秒）")
    p_send.add_argument("--settle", type=float, default=0.0,
                        help="收到数据后静默这么多秒就返回，不必等满 --wait"
                             "（设备不回显的命令用）")
    p_send.add_argument("--ok-if-silent", action="store_true",
                        help="配 --expect 使用：完全没收到数据时算成功"
                             "（固件不回显也不算失败）")
    p_send.add_argument("--repeat", type=int, default=1, metavar="N",
                        help="同一进程内重复采样 N 次（NDJSON，每次一行）")
    p_send.add_argument("--interval", type=float, default=0.0,
                        help="--repeat 两次采样之间等待的秒数")
    p_send.add_argument("--ports", default="", metavar="COM1,COM2",
                        help="一次给多个端口发同样的内容（NDJSON，每个端口一行）")
    p_send.set_defaults(func=cmd_send)

    p_read = sub.add_parser("read", help="持续读取指定时长")
    add_serial(p_read)
    p_read.add_argument("--timeout", type=float, default=2.0, help="读取秒数（默认 2）")
    p_read.add_argument("--max-bytes", type=int, default=262144)
    p_read.add_argument("--expect", action="append", help="读到该子串就提前返回")
    p_read.add_argument("--expect-regex", help="读到匹配该正则就提前返回")
    p_read.add_argument("--record", action="store_true", help="同时写入记录文件")
    p_read.add_argument("--limit", type=int, default=65536)
    p_read.add_argument("--settle", type=float, default=0.0,
                        help="收到数据后静默这么多秒就返回"
                             "（不等满 --timeout）")
    p_read.add_argument("--ok-if-silent", action="store_true",
                        help="配 --expect 使用：完全没收到数据时算成功")
    p_read.set_defaults(func=cmd_read)

    def add_window(p, with_port: bool = False) -> None:
        """``--window PID`` (+ optional ``--port``) for a window-only command."""
        p.add_argument("--window", type=int, default=None, metavar="PID",
                       help="指定窗口（默认：当前串口所属的窗口，否则是最早打开的）")
        if with_port:
            p.add_argument("--port", default=None,
                           help="按串口挑窗口：哪个窗口开着这个口就发给它")

    p_state = sub.add_parser("state", help="查看窗口中串口的状态（JSON）")
    add_window(p_state, with_port=True)
    p_state.set_defaults(func=cmd_state)

    p_open = sub.add_parser("open", help="让窗口打开串口（CLI 与界面共享同一个口）")
    add_serial(p_open)
    p_open.set_defaults(func=cmd_open)

    p_close = sub.add_parser("close", help="让窗口关闭串口")
    add_window(p_close, with_port=True)
    p_close.set_defaults(func=cmd_close)

    p_log = sub.add_parser("log", help="读取窗口日志的最后若干行")
    p_log.add_argument("--limit", type=int, default=40, help="最多返回多少行（默认 40）")
    p_log.add_argument("--grep", default="", help="只返回包含该子串的行")
    add_window(p_log, with_port=True)
    p_log.set_defaults(func=cmd_log)

    p_stats = sub.add_parser("stats", help="窗口的收发字节计数")
    p_stats.add_argument("--reset", action="store_true", help="清零后再返回")
    add_window(p_stats, with_port=True)
    p_stats.set_defaults(func=cmd_stats)

    p_screen = sub.add_parser(
        "screen", help="读取设备的终端屏幕（按 VT100 解析后的字符网格 + 光标）")
    p_screen.add_argument("--scrollback", type=int, default=0,
                          help="额外返回多少行回滚历史（默认 0）")
    add_window(p_screen, with_port=True)
    p_screen.set_defaults(func=cmd_screen)

    p_keys = sub.add_parser(
        "keys", help="发送终端按键（方向键/功能键/Ctrl 组合），不追加换行")
    p_keys.add_argument("--key", default="",
                        help="按键名：up/down/tab/enter/esc/ctrl-c/f1...")
    p_keys.add_argument("--keys", default=None,
                        help="直接给转义串，如 \"\\\\x1b[A\\\\x1b[A\"")
    p_keys.add_argument("--hex", default=None, help="直接给十六进制，如 \"1b5b41\"")
    p_keys.add_argument("--wait", type=float, default=0.0,
                        help="发送后等待回显的秒数（默认 0）")
    p_keys.add_argument("--expect", action="append", default=[],
                        help="等待应答包含该子串，可重复")
    p_keys.add_argument("--since", type=int, default=0,
                        help="从该字节序号之后找应答（默认取当前序号）")
    add_window(p_keys, with_port=True)
    p_keys.set_defaults(func=cmd_keys)

    p_lines = sub.add_parser(
        "lines", help="读取/切换 DTR RTS CTS DSR 等控制线")
    add_serial(p_lines)
    p_lines.set_defaults(func=cmd_lines)

    p_reset = sub.add_parser("reset", help="拉低再拉高 DTR/RTS，复位目标板")
    add_serial(p_reset)
    p_reset.add_argument("--line", default="dtr", choices=["dtr", "rts"],
                         help="用哪根线做复位（默认 dtr）")
    p_reset.add_argument("--low-ms", type=float, default=120.0,
                         help="保持低电平的毫秒数（默认 120）")
    p_reset.set_defaults(func=cmd_reset)

    p_mon = sub.add_parser("monitor", help="按行流式输出（NDJSON）")
    add_serial(p_mon)
    p_mon.add_argument("--duration", type=float, default=5.0, help="监听秒数（默认 5）")
    p_mon.add_argument("--grep", action="append", help="只输出包含该关键字的行，可重复")
    p_mon.add_argument("--limit-lines", type=int, default=0, help="最多输出多少行")
    p_mon.add_argument("--require-newline", action="store_true",
                       help="不输出未以换行结尾的残留行")
    p_mon.set_defaults(func=cmd_monitor)

    p_sf = sub.add_parser("send-file", help="原样发送一个文件（不走协议）")
    add_serial(p_sf)
    p_sf.add_argument("--file", required=True)
    p_sf.set_defaults(func=cmd_send_file)

    p_xf = sub.add_parser("transfer", help="X/Y/ZMODEM 传输")
    add_serial(p_xf)
    p_xf.add_argument("--proto", default="x", choices=["x", "y", "z"])
    p_xf.add_argument("--dir", default="send", choices=["send", "recv"])
    p_xf.add_argument("--file", help="发送模式必填")
    p_xf.add_argument("--name", help="覆盖发送时的文件名")
    p_xf.add_argument("--save-dir", help="接收保存目录（默认 omnicom-data/received）")
    p_xf.add_argument("--verbose", action="store_true", help="协议日志打到 stderr")
    p_xf.set_defaults(func=cmd_transfer)

    p_sess = sub.add_parser("session", help="执行脚本化步骤序列（AI 主入口）")
    add_serial(p_sess)
    p_sess.add_argument("--script", default="-",
                        help="脚本 JSON 路径，- 表示从 stdin 读取")
    p_sess.add_argument("--continue-on-error", action="store_true",
                        help="某一步失败后继续执行")
    p_sess.set_defaults(func=cmd_session)

    p_st = sub.add_parser("selftest", help="无硬件自检（DEMO 端口）")
    p_st.set_defaults(func=cmd_selftest)
    return parser


#: Commands that touch a device, so they take the per-port lock (L-149).
SERIAL_COMMANDS = ("send", "read", "monitor", "send-file", "transfer")


def main(argv: list[str] | None = None) -> int:
    _utf8_streams()
    # Same trust as the GUI: the portable runtime has no CA store of its own
    # (R-342), and the CLI can reach the network for updates/plugins.
    from . import tls

    tls.install()
    parser = build_parser()
    args = parser.parse_args(argv)
    ports = [item for item in parse_ports(args) if item] \
        if args.command in SERIAL_COMMANDS else []
    if args.command == "send" and not ports:
        return fail("缺少 --port（或 --ports）")
    if args.command in SERIAL_COMMANDS and args.command != "send" and not ports:
        return fail("缺少 --port")
    if args.command in ("session",) and getattr(args, "port", None) is None:
        pass  # session may take the port from the script
    lock = None
    if len(ports) == 1:
        lock = PortLock(ports[0], getattr(args, "lock_timeout", 20.0))
        if not lock.acquire():
            return fail(f"{ports[0]} 被其它 CLI 占用超过 "
                        f"{getattr(args, 'lock_timeout', 20.0):g}s，未执行")
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return fail("用户中断")
    except PortNotOpen as exc:
        # A routing refusal ("the window exists but would not answer") is a
        # *decision*, not a crash: one clean JSON document, exit 1 (L-251).
        return fail(str(exc))
    except Exception as exc:
        return fail(f"{type(exc).__name__}: {exc}")
    finally:
        if lock is not None:
            lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
