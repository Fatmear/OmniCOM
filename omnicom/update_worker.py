"""Standalone installer, copied outside the running bundle before launch."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path


def archive_version(archive: Path) -> str:
    with zipfile.ZipFile(archive) as handle:
        source = handle.read("omnicom/__init__.py").decode("utf-8")
    match = re.search(r"""__version__\s*=\s*["']([0-9][0-9.]*)["']""", source)
    if not match:
        raise ValueError("Missing package version")
    return match.group(1)


def write_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    os.replace(temporary, path)


INSTANCE_WAIT_SECONDS = 150


def _instance_wait_default() -> float:
    """Budget for :func:`wait_instances`.

    Preference order matters: the worker is started with ``-I`` (isolated), so
    an environment variable is not a reliable channel.  The value recorded in the
    job file by :func:`omnicom.update.launch_installer` is, because the parent
    process certainly had it.
    """
    for value in (_job_value("instance_wait"),
                  os.environ.get("OMNICOM_INSTANCE_WAIT", "")):
        text = str(value or "").strip()
        if text:
            try:
                return max(0.0, float(text))
            except ValueError:
                pass
    return INSTANCE_WAIT_SECONDS


def _job_value(key: str):
    """One field of the job file this installer was started with, or ``None``."""
    if len(sys.argv) < 2:
        return None
    try:
        with contextlib.suppress(Exception):
            return json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")).get(key)
    except Exception:
        return None
    return None
#: Top-level executables that identify another copy of this application.
_INSTANCE_EXECUTABLES = ("pythonw.exe", "python.exe")


def running_instances() -> list[int]:
    """PIDs of other processes started from **this** bundle's runtime.

    An update replaces ``runtime/*.dll`` while the old windows are still alive,
    and Windows refuses to replace a DLL that any process has mapped.  Waiting
    only for the window that clicked "install" therefore left every *other*
    window holding ``libcrypto-3.dll``, ``Qt6Core.dll`` and friends, so the copy
    failed with ``[Errno 13] Permission denied`` (L-351).

    Matching on the executable path keeps this honest: an unrelated ``python.exe``
    from the user's PATH is not ours and must never be waited for.
    """
    if sys.platform != "win32":
        return []
    runtime = None
    with contextlib.suppress(Exception):
        job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        runtime = (Path(job["target"]) / "runtime").resolve()
    if runtime is None:
        return []
    found: list[int] = []
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_ulong)]

    class ProcessEntry32(ctypes.Structure):
        _fields_ = [("dwSize", ctypes.c_ulong),
                    ("cntUsage", ctypes.c_ulong),
                    ("th32ProcessID", ctypes.c_ulong),
                    ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", ctypes.c_ulong),
                    ("cntThreads", ctypes.c_ulong),
                    ("th32ParentProcessID", ctypes.c_ulong),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", ctypes.c_ulong),
                    ("szExeFile", ctypes.c_wchar * 260)]

    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)      # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return []
    # The installer itself runs from a *copy* of the runtime (``launch_installer``
    # duplicates it into its workspace) and the restart target is this bundle, so
    # never count our own process or our parent chain: waiting for ourselves
    # would mean waiting until the timeout, every single time (L-351).
    ignored = {os.getpid(), os.getppid()}
    with contextlib.suppress(Exception):
        ignored.add(int(json.loads(
            Path(sys.argv[1]).read_text(encoding="utf-8")).get("pid") or 0))
    try:
        entry = ProcessEntry32()
        entry.dwSize = ctypes.sizeof(ProcessEntry32)
        more = kernel.Process32FirstW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
        while more:
            pid = int(entry.th32ProcessID)
            name = entry.szExeFile.lower()
            if pid and pid not in ignored and name in _INSTANCE_EXECUTABLES:
                with contextlib.suppress(Exception):
                    handle = kernel.OpenProcess(0x1000, False, pid)
                    if handle:
                        try:
                            buffer = ctypes.create_unicode_buffer(32768)
                            size = ctypes.c_ulong(32768)
                            if kernel.QueryFullProcessImageNameW(
                                    handle, 0, buffer, ctypes.byref(size)):
                                image = Path(buffer.value).resolve()
                                if image.parent.parent == runtime \
                                        or image.parent == runtime:
                                    found.append(pid)
                        finally:
                            kernel.CloseHandle(handle)
            more = kernel.Process32NextW(ctypes.c_void_p(snapshot),
                                         ctypes.byref(entry))
    finally:
        kernel.CloseHandle(ctypes.c_void_p(snapshot))
    return found


#: How long the non-modal failure box stays up before the installer exits.
MSG_BOX_MS = 8000


def close_instance_windows(pids: list[int]) -> None:
    if sys.platform != "win32" or not pids:
        return
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p,
                                      ctypes.c_ssize_t)
    user.EnumWindows.argtypes = [callback_type, ctypes.c_ssize_t]
    user.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                             ctypes.POINTER(ctypes.c_ulong)]
    user.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                 ctypes.c_size_t, ctypes.c_ssize_t]
    owned = set(pids)

    @callback_type
    def close_window(window, _parameter):
        pid = ctypes.c_ulong()
        user.GetWindowThreadProcessId(window, ctypes.byref(pid))
        if pid.value in owned:
            user.PostMessageW(window, 0x0010, 0, 0)
        return 1

    user.EnumWindows(close_window, 0)


def wait_instances(timeout: float | None = None, notice=None) -> list[int]:
    """Request normal window closure and return any processes still alive."""
    if timeout is None:
        timeout = _instance_wait_default()
    # ``caller`` in the job (the window that clicked install) is *not* waited
    # for here: it is gone by now.
    deadline = time.monotonic() + max(0.0, timeout)
    announced = False
    while True:
        busy = running_instances()
        if not busy:
            if announced and notice is not None:
                notice(False)
            return []
        if not announced and notice is not None:
            announced = True
            notice(True)
        close_instance_windows(busy)
        if time.monotonic() >= deadline:
            return busy
        time.sleep(0.5)


def locked_paths(target: Path, entries) -> list[str]:
    """Which destination files we cannot write right now (Windows DLL locks)."""
    blocked: list[str] = []
    for _path, relative, destination in entries:
        if not destination.exists():
            continue
        try:
            descriptor = os.open(destination, os.O_WRONLY)
        except OSError:
            blocked.append(str(relative))
        else:
            os.close(descriptor)
    return blocked


def busy_error(blocked: list[str]) -> str:
    """One sentence a user can act on, instead of a bare ``Errno 13``."""
    sample = blocked[0] if blocked else "runtime"
    return ("close_windows:" + sample)


def prepare_files(source: Path, target: Path, progress=None):
    """Copy candidates and recovery files without modifying the live bundle."""
    source, target = source.resolve(), target.resolve()
    if source == target or source in target.parents:
        raise ValueError("Invalid update source")
    missing_core = {
        name for name in ("terminal", "transfer")
        if not (target / "plugins" / name).exists()
    }
    entries = []
    for base, folders, files in os.walk(source):
        folders[:] = [
            name for name in folders if name.lower() != "omnicom-data"
        ]
        for name in files:
            path = Path(base) / name
            relative = path.relative_to(source)
            destination = target / relative
            if path.is_symlink() or any(
                parent.is_symlink() for parent in path.parents
            ):
                raise ValueError(f"Refusing symbolic link: {path}")
            if target not in destination.resolve().parents:
                raise ValueError(f"Unsafe destination: {destination}")
            if relative.parts[0].lower() == "plugins" and (
                    len(relative.parts) < 3
                    or relative.parts[1] not in missing_core):
                continue
            entries.append((path, relative, destination))
    work = Path(tempfile.mkdtemp(prefix=".omnicom-update-", dir=target))
    try:
        for index, (path, relative, destination) in enumerate(entries, 1):
            fresh, backup = work / "new" / relative, work / "old" / relative
            fresh.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, fresh)
            if destination.exists():
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, backup)
            with path.open("rb") as original, fresh.open("rb") as candidate:
                if (hashlib.file_digest(original, "sha256").digest()
                        != hashlib.file_digest(candidate, "sha256").digest()):
                    raise OSError(f"Prepared file verification failed: {relative}")
            if progress is not None:
                progress(index, len(entries))
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return entries, work


def apply_files(source: Path, target: Path, prepared=None, progress=None) -> list[str]:
    """Commit a prepared update after the old process has released its files."""
    entries, work = prepared or prepare_files(source, target)
    committed = []
    rollback_failed = False
    try:
        for _path, _relative, destination in entries:
            if destination.exists():
                descriptor = os.open(destination, os.O_WRONLY)
                os.close(descriptor)
        try:
            for index, (_path, relative, destination) in enumerate(entries, 1):
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(work / "new" / relative, destination)
                committed.append((relative, destination))
                if progress is not None:
                    progress(index, len(entries) * 2)
            for index, (path, relative, destination) in enumerate(entries, 1):
                with (
                    path.open("rb") as original,
                    destination.open("rb") as installed,
                ):
                    if (
                        hashlib.file_digest(original, "sha256").digest()
                        != hashlib.file_digest(installed, "sha256").digest()
                    ):
                        raise OSError(
                            f"Update verification failed: {relative}"
                        )
                if progress is not None:
                    progress(len(entries) + index, len(entries) * 2)
        except BaseException:
            for relative, destination in reversed(committed):
                try:
                    backup = work / "old" / relative
                    if backup.exists():
                        os.replace(backup, destination)
                    else:
                        destination.unlink()
                except OSError:
                    rollback_failed = True
            if rollback_failed:
                raise OSError(
                    f"Rollback incomplete; recovery files retained at {work}"
                ) from None
            raise
    finally:
        if not rollback_failed:
            shutil.rmtree(work, ignore_errors=True)
    return [str(relative) for _path, relative, _destination in entries]


def parent_handle(pid: int):
    if sys.platform != "win32":
        return os.pidfd_open(pid)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def wait_parent(handle, timeout: int = 120000) -> None:
    if sys.platform != "win32":
        import select

        try:
            if not select.select([handle], [], [], timeout / 1000)[0]:
                raise TimeoutError("The old application did not exit")
        finally:
            os.close(handle)
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    try:
        status = kernel.WaitForSingleObject(handle, timeout)
        if status != 0:
            raise TimeoutError(f"The old application did not exit: {status}")
    finally:
        kernel.CloseHandle(handle)


def launch(command: list[str], cwd: str) -> None:
    subprocess.Popen(
        command,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=(0x08000000 if sys.platform == "win32" else 0),
    )


def finish_job(job: dict, handle, prepared, *, restart: bool = True,
               progress=None, notice=None) -> int:
    source, target = Path(job["source"]), Path(job["target"])
    marker, result_path = Path(job["marker"]), Path(job["result"])
    try:
        wait_parent(handle)
    except Exception as error:
        write_json(
            result_path,
            {"ok": False, "error": str(error), "version": job["version"]},
        )
        mark_failed(marker, source, error)
        shutil.rmtree(prepared[1], ignore_errors=True)
        return 1
    # The window that started the update is gone, but a *second* window keeps
    # the runtime DLLs mapped.  Waiting for them is what turns "Errno 13" into a
    # completed update (L-351); the progress dialog shows a message meanwhile.
    remaining = wait_instances(notice=notice)
    if remaining:
        error = OSError(busy_error(["runtime"]))
        write_json(
            result_path,
            {"ok": False, "error": str(error), "version": job["version"],
             "blocked": True},
        )
        mark_failed(marker, source, error)
        shutil.rmtree(prepared[1], ignore_errors=True)
        return 1
    blocked = locked_paths(target, prepared[0])
    if blocked:
        # Something outside our process list still holds the files: report the
        # first one but say what to do, never the raw WinError text.
        error = OSError(busy_error(blocked))
        write_json(
            result_path,
            {"ok": False, "error": str(error), "version": job["version"],
             "blocked": True},
        )
        mark_failed(marker, source, error)
        shutil.rmtree(prepared[1], ignore_errors=True)
        return 1
    try:
        written = apply_files(source, target, prepared, progress=progress)
        if archive_version(target / "OmniCOM.pyz") != job["version"]:
            raise ValueError("Installed version does not match")
        write_json(
            result_path,
            {"ok": True, "version": job["version"], "files": len(written),
             "ready": job.get("ready", "")},
        )
        if marker.is_file():
            pending = json.loads(marker.read_text(encoding="utf-8"))
            if Path(pending.get("source", "")).resolve() == source.resolve():
                marker.unlink()
    except Exception as error:
        write_json(
            result_path,
            {"ok": False, "error": str(error), "version": job["version"],
             "ready": job.get("ready", "")},
        )
        mark_failed(marker, source, error)
    if not marker.exists():
        with contextlib.suppress(OSError):
            shutil.rmtree(source)
    return restart_job(job) if restart else 0


def restart_job(job: dict) -> int:
    target = Path(job["target"])
    result_path = Path(job["result"])
    try:
        with zipfile.ZipFile(target / "OmniCOM.pyz") as archive:
            try:
                consumer = b"def _show_update_result(" in archive.read(
                    "omnicom/ui/__init__.py")
            except KeyError:
                consumer = False
        if not consumer:
            Path(job["result"]).unlink(missing_ok=True)
        launch(job["restart"], str(target))
    except OSError as error:
        write_json(
            result_path,
            {
                "ok": False,
                "error": f"Restart failed: {error}",
                "version": job["version"],
            },
        )
        return 1
    return 0


def run_progress(job: dict, handle, prepared) -> int:
    import threading

    from PySide6.QtCore import QObject, Qt, QTimer, Signal
    from PySide6.QtGui import QIcon, QPixmap
    from PySide6.QtWidgets import (
        QApplication,
        QDialog,
        QHBoxLayout,
        QLabel,
        QMessageBox,
        QProgressBar,
        QVBoxLayout,
    )

    class Relay(QObject):
        finished = Signal(int)
        progressed = Signal(int, int)
        waiting = Signal(bool)

    class ProgressDialog(QDialog):
        def reject(self):
            pass

        def closeEvent(self, event):
            event.ignore()

    appearance = job["progress_ui"]
    if sys.platform == "win32":
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        shell.SetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.c_wchar_p]
        shell.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
        if shell.SetCurrentProcessExplicitAppUserModelID("OmniCOM.Installer"):
            raise OSError("Could not set installer taskbar identity")
    app = QApplication([])
    app.setApplicationName("OmniCOM")
    app.setOrganizationName("OmniCOM")
    app.setStyle("Fusion")
    app.setStyleSheet(appearance["stylesheet"])
    assets = Path(job["target"]) / "assets"
    icon = QIcon(appearance.get("icon", str(assets / "omnicom.ico")))
    app.setWindowIcon(icon)
    dialog = ProgressDialog()
    dialog.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.CustomizeWindowHint
                          | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowStaysOnTopHint)
    dialog.setWindowTitle(appearance["title"])
    dialog.setWindowIcon(icon)
    dialog.resize(540, 220)
    center = appearance.get("center")
    if center:
        dialog.move(int(center[0] - 270), int(center[1] - 110))
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 20, 24, 24)
    layout.setSpacing(16)
    header = QHBoxLayout()
    header.setSpacing(14)
    logo = QLabel()
    bitmap = QPixmap(appearance.get("logo", str(assets / "omnicom.png")))
    logo.setPixmap(bitmap.scaled(52, 52, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    header.addWidget(logo)
    titles = QVBoxLayout()
    titles.setSpacing(3)
    brand = QLabel("OmniCOM")
    brand.setStyleSheet("font-size: 22px; font-weight: 650;")
    titles.addWidget(brand)
    titles.addWidget(QLabel(appearance["title"]))
    header.addLayout(titles, 1)
    layout.addLayout(header)
    label = QLabel(appearance["message"])
    label.setWordWrap(True)
    layout.addWidget(label)
    progress = QProgressBar()
    progress.setRange(0, 0)
    layout.addWidget(progress)
    events = []

    def trace(event):
        if not appearance.get("trace"):
            return
        native_icon = None
        if app.platformName() == "windows":
            user = ctypes.WinDLL("user32", use_last_error=True)
            user.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                         ctypes.c_size_t, ctypes.c_ssize_t]
            user.SendMessageW.restype = ctypes.c_ssize_t
            native_icon = bool(user.SendMessageW(int(dialog.winId()), 0x7F, 1, 0))
        events.append({"event": event, "visible": dialog.isVisible(),
                       "maximum": progress.maximum(), "value": progress.value(),
                       "icon": not dialog.windowIcon().isNull(),
                       "logo": not logo.pixmap().isNull(), "native_icon": native_icon,
                       "taskbar_window": dialog.windowType() == Qt.WindowType.Window})
        write_json(Path(appearance["trace"]), {"events": events})

    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    app.processEvents()
    if appearance.get("snapshot"):
        dialog.grab().save(appearance["snapshot"])
    trace("visible")
    print("VISIBLE", flush=True)
    sys.stdout.close()
    relay = Relay()
    waiting_seen: list[bool] = []

    def failure_text(result: dict) -> str:
        """Never show a raw WinError: say what the user has to do (L-351)."""
        if result.get("blocked") or str(result.get("error", "")).startswith(
                "close_windows"):
            return str(appearance.get("busy") or result.get("error", ""))
        return str(result.get("error", ""))

    def waiting(active: bool) -> None:
        """Progress dialog hook: ask the user to close the other windows."""
        label.setText(str(appearance.get("close_windows") or appearance["message"])
                      if active else appearance["message"])
        if active:
            progress.setRange(0, 0)
        waiting_seen.append(active)
        trace("waiting" if active else "resumed")

    def report(text: str) -> None:
        """Show a failure without blocking the installer's exit.

        ``QMessageBox.warning`` runs a modal loop: if nobody can click it (a
        headless run, a window behind the installer) the process never exits and
        the caller waits forever (that is the ``258`` timeout, L-351).  The same
        text is in ``result.json`` and the restarted app repeats it, so showing
        it non-modally for a few seconds is enough.
        """
        box = QMessageBox(QMessageBox.Icon.Warning, appearance["title"], text,
                          QMessageBox.StandardButton.Ok, dialog)
        box.setModal(False)
        box.show()
        QTimer.singleShot(MSG_BOX_MS, lambda: (box.close(), app.exit(1)))

    def finished(code):
        if code:
            result = json.loads(Path(job["result"]).read_text(encoding="utf-8"))
            report(failure_text(result))
            return
        else:
            progress.setRange(0, 100)
            progress.setValue(100)
            result = json.loads(Path(job["result"]).read_text(encoding="utf-8"))
            label.setText(appearance.get("complete", appearance["message"])
                          if result.get("ok") else appearance["message"])
            progress.repaint()
            trace("complete")
            QTimer.singleShot(0, restart)

    def restart():
        dialog.hide()
        app.processEvents()
        trace("restart")
        code = restart_job(job)
        if code:
            result = json.loads(Path(job["result"]).read_text(encoding="utf-8"))
            report(failure_text(result))
            return
        app.exit(code)

    def work():
        try:
            code = finish_job(job, handle, prepared, restart=False,
                              progress=relay.progressed.emit,
                              notice=relay.waiting.emit)
        except Exception as error:
            write_json(Path(job["result"]), {"ok": False, "error": str(error), "version": job["version"]})
            code = 1
        relay.finished.emit(code)

    def on_progress(done, total):
        progress.setRange(0, 100)
        progress.setValue(min(99, done * 99 // max(1, total)))

    relay.progressed.connect(on_progress)
    relay.waiting.connect(waiting)
    relay.finished.connect(finished)
    thread = threading.Thread(target=work, daemon=False)
    thread.start()
    exit_code = app.exec()
    thread.join()
    return exit_code


def run_job(job: dict) -> int:
    source, target = Path(job["source"]), Path(job["target"])
    if archive_version(source / "OmniCOM.pyz") != job["version"]:
        raise ValueError("Staged version does not match the requested update")
    handle = parent_handle(job["pid"])

    def progress(done, total):
        print(json.dumps({"progress": done, "total": total}), flush=True)

    prepared = prepare_files(source, target, progress)
    print("READY", flush=True)
    if job.get("wait_confirmation") and sys.stdin.readline().strip() != "INSTALL":
        shutil.rmtree(prepared[1], ignore_errors=True)
        return 0
    if job.get("progress_ui"):
        return run_progress(job, handle, prepared)
    if job.get("wait_confirmation"):
        print("VISIBLE", flush=True)
    sys.stdout.close()
    return finish_job(job, handle, prepared)


def mark_failed(marker: Path, source: Path, error: Exception) -> None:
    with contextlib.suppress(OSError, ValueError):
        pending = json.loads(marker.read_text(encoding="utf-8"))
        if Path(pending.get("source", "")).resolve() == source.resolve():
            pending["failed"] = str(error)
            write_json(marker, pending)


def main(job_path: str) -> int:
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    lock_path = Path(job["result"]).parent / "installer.lock"
    with lock_path.open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            # Another installer already holds this bundle.  Blocking here (or
            # raising an unhandled ``OSError``) means the caller waits forever
            # with nothing on screen, which is what a manual re-try looked like
            # (L-351).  Say so, write it to the result, and leave.
            error = OSError("installer_already_running")
            with contextlib.suppress(Exception):
                write_json(Path(job["result"]),
                           {"ok": False, "error": str(error),
                            "version": job.get("version", "")})
            return 1
        return run_job(job)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
