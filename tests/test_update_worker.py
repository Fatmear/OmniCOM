import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omnicom import i18n, update_worker

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "dist/OmniCOM/runtime/python.exe"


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
