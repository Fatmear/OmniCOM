import io
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from omnicom import i18n, update_worker

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "dist/OmniCOM/runtime/python.exe"


class UpdateDialogTest(unittest.TestCase):
    app: QApplication

    @classmethod
    def setUpClass(cls):
        app = QApplication.instance() or QApplication([])
        assert isinstance(app, QApplication)
        cls.app = app

    def test_reopened_dialog_offers_download_despite_old_pending(self):
        from omnicom import update
        from omnicom.ui.update_dialog import UpdateDialog

        info = {"available": True, "version": "9.0.0",
                "asset_url": "https://example.invalid/new.zip"}
        for staged in ({"version": "1.1.6", "source": "old-stage"}, None):
            with (
                self.subTest(staged=staged),
                patch.object(update, "pending", return_value=staged),
            ):
                dialog = UpdateDialog(info=info)
                try:
                    self.assertEqual(dialog._restart_version, "")
                    self.assertEqual(dialog.btn_install.text(),
                                     i18n.tr("update.install"))
                    self.assertTrue(dialog.btn_install.isEnabled())
                finally:
                    dialog.close()

    def test_recheck_resets_deferred_install_intent(self):
        from omnicom.ui.update_dialog import UpdateDialog

        dialog = UpdateDialog(info={})
        try:
            dialog._restart_version = "1.1.6"
            dialog._on_deferred()
            self.assertEqual(dialog.btn_install.text(),
                             i18n.tr("update.restart.action"))
            with patch.object(dialog, "start_check") as check:
                dialog.recheck()
                check.assert_called_once()
            dialog.render({"available": True, "version": "9.0.0",
                           "asset_url": "https://example.invalid/new.zip"})
            self.assertEqual(dialog._restart_version, "")
            self.assertEqual(dialog.btn_install.text(),
                             i18n.tr("update.install"))
        finally:
            dialog.close()

    def test_deleted_local_zip_can_be_replaced_by_online_download(self):
        from omnicom import update
        from omnicom.ui.update_dialog import UpdateDialog

        with tempfile.TemporaryDirectory(dir=ROOT / ".artifacts") as folder:
            base = Path(folder)
            updates = base / "updates"
            updates.mkdir()
            packages = []
            for version in ("1.1.6", "9.0.0"):
                inner = io.BytesIO()
                with zipfile.ZipFile(inner, "w") as archive:
                    archive.writestr("omnicom/__init__.py",
                                     f'__version__ = "{version}"')
                package = base / f"{version}.zip"
                with zipfile.ZipFile(package, "w") as archive:
                    archive.writestr("OmniCOM/OmniCOM.pyz", inner.getvalue())
                packages.append(package)
            info = {"available": True, "version": "9.0.0",
                    "asset_url": "https://example.invalid/new.zip"}
            with patch.object(update, "updates_dir",
                              return_value=str(updates)):
                result = update.stage_local(str(packages[0]))
                packages[0].unlink()
                pending = update.pending()
                assert pending is not None
                self.assertEqual(pending["version"], "1.1.6")
                self.assertTrue(Path(result["source"]).is_dir())
                old_dialog = UpdateDialog(info=info)
                old_dialog._restart_version = "1.1.6"
                old_dialog._on_deferred()
                old_dialog.reject()
                dialog = UpdateDialog(info=info)
                staged_versions: list[str] = []
                dialog.staged.disconnect(dialog._on_staged)
                dialog.staged.connect(staged_versions.append)
                try:
                    with patch.object(
                        update, "download", return_value=str(packages[1]),
                    ) as download:
                        dialog.install()
                        thread = dialog._download_thread
                        assert thread is not None
                        thread.join(timeout=10)
                        self.assertFalse(thread.is_alive())
                        self.app.processEvents()
                        assert download.call_args is not None
                        self.assertEqual(download.call_args.args[0],
                                         info["asset_url"])
                    self.assertEqual(staged_versions, ["9.0.0"])
                    pending = update.pending()
                    assert pending is not None
                    self.assertEqual(pending["version"], "9.0.0")
                finally:
                    dialog._finish_download()
                    dialog.close()


class UpdateCleanupTest(unittest.TestCase):
    def test_prune_removes_abandoned_workspaces_only(self):
        from omnicom import update

        with tempfile.TemporaryDirectory(dir=ROOT / ".artifacts") as folder:
            base = Path(folder).resolve()
            updates = base / "updates"
            updates.mkdir()

            def workspace(name: str, age: float, pid: int = 0) -> Path:
                folder_path = updates / name
                folder_path.mkdir()
                (folder_path / "runtime").mkdir()
                (folder_path / "runtime/python.exe").write_bytes(b"copy")
                if pid is not None:
                    (folder_path / "job.json").write_text(
                        json.dumps({"pid": pid, "target": str(base)}),
                        encoding="utf-8")
                stamp = time.time() - age
                for path in (folder_path, folder_path / "job.json"):
                    if path.exists():
                        os.utime(path, (stamp, stamp))
                return folder_path

            stale = workspace("installer-stale", 2 * 60 * 60)
            fresh = workspace("installer-fresh", 5)
            with patch.object(update, "updates_dir", return_value=str(updates)):
                removed = update.prune_workspaces(
                    keep=updates / "installer-fresh")
            self.assertEqual(removed, ["installer-stale"])
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())

    def test_prune_never_removes_a_running_installer(self):
        from omnicom import update

        with tempfile.TemporaryDirectory(dir=ROOT / ".artifacts") as folder:
            updates = Path(folder) / "updates"
            updates.mkdir()
            live = updates / "installer-running"
            live.mkdir()
            (live / "job.json").write_text(
                json.dumps({"pid": os.getpid()}), encoding="utf-8")
            old = time.time() - 2 * 60 * 60
            os.utime(live / "job.json", (old, old))
            with (
                patch.object(update, "updates_dir", return_value=str(updates)),
                patch.object(update, "_alive", return_value=True),
            ):
                self.assertEqual(update.prune_workspaces(), [])
            self.assertTrue(live.exists())

    def test_successful_install_drops_job_so_the_next_launch_reclaims_it(self):
        from omnicom import update

        workspace = Path(tempfile.mkdtemp(prefix="installer-",
                                          dir=ROOT / ".artifacts"))
        try:
            (workspace / "job.json").write_text('{"pid": 1}', encoding="utf-8")
            messages = queue.Queue()
            messages.put(b"VISIBLE")
            process = _FakeProcess()
            installer = update.Installer(process, workspace, messages)
            installer.confirm()
            self.assertEqual(process.stdin.written, b"INSTALL\n")
            self.assertFalse((workspace / "job.json").exists())
        finally:
            shutil.rmtree(workspace, ignore_errors=True)


class _FakeProcess:
    """Minimal stand-in for ``subprocess.Popen`` used by ``Installer``."""

    def __init__(self) -> None:
        self.stdin = _FakeStdin()

    def poll(self):
        return 0


class _FakeStdin:
    """Collects what was written, because ``BytesIO`` refuses reads once closed."""

    def __init__(self) -> None:
        self.written = b""

    def write(self, data: bytes) -> int:
        self.written += data
        return len(data)

    def flush(self) -> None:
        return None

    def close(self) -> None:
        return None


class UpdateTextTest(unittest.TestCase):
    def test_waiting_and_failure_text_are_complete_in_both_languages(self):
        expected = {
            "update.install.closing": {
                "zh": "正在关闭此安装目录的所有 OmniCOM 窗口，请稍候。",
                "en": "Closing all OmniCOM windows from this installation. Please wait.",
            },
            "update.install.busy.dialog": {
                "zh": "还有 OmniCOM 窗口没有关闭，更新没有完成。",
                "en": "Some OmniCOM windows could not close. The update did not complete.",
            },
        }
        for key, translations in expected.items():
            with self.subTest(key=key):
                self.assertIsInstance(i18n._TABLE[key], tuple)
                self.assertEqual(len(i18n._TABLE[key]), 2)
                for language, text in translations.items():
                    with patch.dict(i18n._state, lang=language):
                        self.assertTrue(i18n.tr(key).startswith(text))


@unittest.skipUnless(sys.platform == "win32" and RUNTIME.is_file(),
                     "requires the Windows portable runtime")
class UpdateWindowsTest(unittest.TestCase):
    def test_closes_all_bundle_windows_without_closing_other_install(self):
        with tempfile.TemporaryDirectory(dir=ROOT / ".artifacts") as folder:
            base = Path(folder)
            job = base / "job.json"
            job.write_text(json.dumps({"target": str(RUNTIME.parent.parent)}),
                           encoding="utf-8")
            code = (
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "from PySide6.QtWidgets import QApplication; "
                "from omnicom.ui.main_window import OmniWindow; "
                "app=QApplication([]); "
                "window=OmniWindow(demo=True); window.show(); "
                "app.processEvents(); print('READY',flush=True); "
                "app.exec(); print('CLOSED',flush=True)"
            )
            processes = []
            logs = []
            try:
                for index, executable in enumerate((RUNTIME, RUNTIME, Path(sys.executable))):
                    env = dict(os.environ)
                    env.pop("QT_QPA_PLATFORM", None)
                    env["OMNICOM_DATA_DIR"] = str(base / f"data-{index}")
                    env["OMNICOM_SETTINGS_SUFFIX"] = "-update-windows-test"
                    log = (base / f"process-{index}.log").open("w+", encoding="utf-8")
                    logs.append(log)
                    process = subprocess.Popen(
                        [str(executable), "-B", "-X", "utf8", "-c", code, str(ROOT)],
                        env=env, stdout=subprocess.PIPE, stderr=log,
                        text=True, encoding="utf-8")
                    processes.append(process)
                    self.assertEqual(process.stdout.readline().strip(), "READY")
                with patch.object(sys, "argv", ["worker", str(job)]):
                    found = update_worker.running_instances()
                    self.assertTrue(all(process.pid in found for process in processes[:2]))
                    self.assertNotIn(processes[2].pid, found)
                    self.assertEqual(update_worker.wait_instances(timeout=30), [])
                for process in processes[:2]:
                    output, _error = process.communicate(timeout=10)
                    self.assertEqual(process.returncode, 0)
                    self.assertIn("CLOSED", output)
                self.assertIsNone(processes[2].poll())
            finally:
                for process in processes:
                    if process.poll() is None:
                        update_worker.close_instance_windows([process.pid])
                        try:
                            process.communicate(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.communicate()
                for log in logs:
                    log.close()


if __name__ == "__main__":
    unittest.main()
