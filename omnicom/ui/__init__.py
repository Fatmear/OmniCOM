"""Native Qt user interface for OmniCOM."""

from __future__ import annotations

import argparse
import sys
import threading


def _console_is_ours(process_count: int, handle: int) -> bool:
    """Hide the console only when this process is its *only* client.

    A prompt that also hosts the shell (or a script runner) must keep its
    window, otherwise the terminal the user started us from would vanish.
    """
    return bool(handle) and process_count <= 1


def _hide_own_console() -> bool:
    """Hide the console window Windows gave us when the GUI was double-clicked.

    Running from source (or a console build) can attach a black ``cmd`` window to
    the process; the user asked for the window only (R-076).  A real terminal
    that hosts other processes is left untouched, so ``python run.py`` from an
    existing prompt and ``cli.cmd`` keep their output.
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetConsoleWindow()
        if not handle:
            return False
        pids = (ctypes.c_ulong * 4)()
        count = int(kernel32.GetConsoleProcessList(pids, 4))
        if not _console_is_ours(count, handle):
            return False            # a real terminal hosts us: keep it
        ctypes.windll.user32.ShowWindow(handle, 0)
        return True
    except Exception:
        return False


def _show_update_result(window, startup_error: str = "") -> None:
    from PySide6.QtWidgets import QMessageBox

    from .. import __version__, update
    from ..i18n import tr

    try:
        result = update.take_result()
    except (OSError, ValueError) as error:
        result = {"ok": False, "error": str(error)}
    if startup_error:
        result = {"ok": False, "error": startup_error}
    if result is None:
        return
    ready = str(result.get("ready") or "")
    if ready:
        from pathlib import Path

        try:
            path = Path(ready).resolve()
            if path.is_relative_to(Path(update.updates_dir()).resolve()):
                path.touch()
        except OSError:
            pass
    expected = str(result.get("version") or "")
    if result.get("ok") and expected == __version__:
        QMessageBox.information(window, tr("update.success.title"),
                                tr("update.success", version=__version__))
        return
    error = str(result.get("error") or tr("update.version.mismatch",
                                        expected=expected, current=__version__))
    if result.get("blocked") or error.startswith("close_windows"):
        # The installer could not replace runtime DLLs because another window
        # still had them open.  Telling the user "Permission denied" (what the
        # raw WinError said) never helped; the action is "close every window"
        # (L-351).
        QMessageBox.warning(window, tr("update.title"),
                            tr("update.install.busy", version=__version__))
        return
    QMessageBox.warning(window, tr("update.title"),
                        tr("update.install.failed", err=error, version=__version__))


def prepare_webengine() -> bool:
    """Make Qt safe for a ``QWebEngineView`` *before* ``QApplication`` exists.

    The rules live in :mod:`omnicom.webengine` so the CLI, the GUI self-test and
    the plugin share one implementation.  Must run before the application
    object is created; see that module for the measured reasons.
    """
    from .. import webengine

    return webengine.prepare()


def _reclaim_update_space() -> None:
    """Delete abandoned installer workspaces once the window is up (L-356).

    Each update leaves a full copy of the portable runtime behind (hundreds of
    megabytes).  There is no moment during an update where that copy can be
    removed safely, so the next launch does it - off the GUI thread, and only
    for workspaces whose launching window is gone.
    """
    from .. import update

    def work() -> None:
        try:
            update.prune_workspaces()
        except Exception:
            return                      # housekeeping must never surface

    threading.Thread(target=work, name="omnicom-update-cleanup",
                     daemon=True).start()


def run(argv: list[str] | None = None, demo: bool = False) -> int:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from .. import __version__, paths
    from .main_window import OmniWindow
    from .theme import app_stylesheet

    argv = list(sys.argv if argv is None else argv)

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    # Must precede QApplication (see prepare_webengine).
    prepare_webengine()
    app = QApplication(argv)
    if "--keep-console" not in argv:
        _hide_own_console()
    app.setApplicationName("OmniCOM")
    app.setOrganizationName("OmniCOM")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setStyleSheet(app_stylesheet())

    icon_path = paths.resource_file("assets", "omnicom.ico")
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))

    window = OmniWindow(demo=demo)
    window.show()
    # Lowest priority of anything the program does: the first release check
    # waits until the window is up and idle (R-109).
    window.schedule_update_check()
    window.raise_()
    window.activateWindow()
    _reclaim_update_space()
    QTimer.singleShot(0, lambda: _show_update_result(window))
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    # The portable runtime ships no CA store of its own; install the bundled
    # roots before anything can make an HTTPS request (R-342).
    from .. import __version__, tls

    tls.install()

    argv = list(sys.argv[1:] if argv is None else argv)
    # Agents get the JSON CLI through the very same entry point: the shipped
    # archive needs no second program to be explained to them (R-021/R-086).
    if argv and argv[0] == "cli":
        from ..cli import main as cli_main

        return cli_main(argv[1:])

    # ``shortcut`` is the other agent-friendly sub-command: the portable folder
    # ships a one-click .cmd that ends up calling this (R-097).
    if argv and argv[0] == "shortcut":
        from ..shortcut import main as shortcut_main

        return shortcut_main(argv[1:])

    parser = argparse.ArgumentParser(prog="omnicom",
                                     description="OmniCOM — All-in-One Embedded Serial Debugger")
    parser.add_argument("--demo", action="store_true",
                        help="add a virtual DEMO port (AT loopback + telemetry)")
    parser.add_argument("--selftest", action="store_true",
                        help="run a headless smoke check and exit (used to verify builds)")
    parser.add_argument("--version", action="version", version=f"OmniCOM {__version__}")
    options = parser.parse_args(argv)

    if options.selftest:
        from .smoke import run as run_smoke
        return run_smoke()

    return run([sys.argv[0]] + (["--demo"] if options.demo else []), demo=options.demo)
