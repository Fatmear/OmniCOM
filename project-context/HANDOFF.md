# Current handoff
Updated: 2026-12-08 (R-357 CLI occupancy visible while the port is closed)

## Now

- **Latest request:** 窗口串口**关闭**时 CLI 占用该口，窗口点「打开串口」只报
  「被其他程序占用」，顶部栏也不显示 `CLI` 提示。已修。
- **L-359 / R-357:** 根因是 `cli_ports()` 只遍历「已打开」的串口；串口关闭时
  `status.port/want` 为空，CLI 占用完全不可见。修法：`_owned_ports()` 追加下拉框
  选中串口，`_on_port_picked` 立即重算（不等 1.5 s 轮询），`_friendly_error` 在
  占用者是 CLI 时报「正被命令行（CLI）使用」。
- **Verified:** `ui_selftest` R-357 **9/9**、R-345 **23/23**、R-185 全通过；
  全量 A/B：改动前 858 PASS / 39 FAIL，改动后 868 PASS / **38 FAIL**（无新增，
  全是 L-345 既有问题）；`ruff` 全绿；协议自检 23/23。
- **No version bump / no release.** 只改源码与自检。

- **L-355 / R-348:** new dialogs no longer inherit restart intent from pending;
  recheck resets restart intent and button text; same-dialog defer keeps retry.
- **Recovery complete:** target was actually 1.1.6 (last successful installer
  result), not corrupt: pyz CRC and Qt imports passed. Restored 16 program files
  from verified 1.1.8 ZIP, with this local dialog fix injected into the pyz.
  141 original user/plugin files unchanged, including post-smoke comparison.
  Backup and manifest: `.artifacts/recovery-deferred-tv5wc8iw/`.
- **L-352:** earlier L-351 waited for other processes but never closed them.
  Worker now posts WM_CLOSE to windows of PIDs running from the target runtime,
  then waits for actual exit. No force-kill, no unrelated installation closure.
- **L-353:** the old waiting label was only "还" because a translation entry
  was a string rather than a `(zh, en)` tuple. Both full translations fixed;
  progress now says it is closing windows, not that installation failed.
- **Version:** remains 1.1.8. R-348 fix is committed (`09eb355`, pushed).
  Public ZIP is unchanged; only the repaired D installation has the local fix.

## In flight

| When | Area | What changed | Status |
| --- | --- | --- | --- |
| 12-02 | update | R-348 committed `09eb355`; locally deployed to the D installation, verified; no release built | done `09eb355` |
| 12-02 | release | v1.1.8 re-published: asset sha256 dbd4d7bb…, latest restored, empty v1.1.9 removed | shipped 1.1.8 |
| 12-01 | ui | Keep-awake shared across windows (R-346, L-348) | done |
| 12-01 | ui | Policy notice reads the active scheme, shown on switch-off only | done |
| 12-01 | plugins | Core plugins inside `OmniCOM.pyz`; startup self-repair (R-347, L-349) | done |
| 12-01 | ui | Open windows auto-refresh tabs when the plugin set changes | done |
| 11-30 | ui | Big/live-log search made interactive (R-345, L-346) | done |

## Last verified

- `unittest discover -s tests -p test_update_worker.py`: 5/5 (three dialog
  regressions including actual staging/deleted original ZIP/online replacement;
  three real GUI
  processes: two target windows exit normally, other runtime stays alive;
  full closing/failure sentences in both languages).
- GUI `--only R-107`: 31/31; `--only language`: 6/6; ruff clean.
- This cycle re-ran R-107 31/31, all five unit tests and full ruff.
  D runtime `OmniCOM.pyz --selftest` passed; `verify_repaired_install.py`
  checked actual pyz source, zh/en buttons and CA 121 roots / HTTPS 200 with
  bundled-only trust. Further probes use isolated data, never user preferences.
- Packaged installer acceptance passed (`.artifacts/update-selftest.json` ok=true),
  including normal closure of both windows, restart and preserved file hashes.
  Harness repair:
  valid disabled user-plugin fixture; GUI settings isolated from hash sentinels.
- Final `make_dist.py --check --zip` passed (runtime selftest, TLS, installer).
- `.artifacts/verify_test_bundle.py`: ZIP source matches, bilingual full sentences
  verified under embedded Python, HTTPS certificate validation passed.
- Delivered `C:/Users/Bob.Xian/Downloads/OmniCOM-1.1.8-win64-test.zip`.
  SHA256: `fd8eb6afab1d0b55b1370217458d6c584a518236ec82450c82b3377771395e60`.
- `ui_selftest --only R-346`: **22/22**; `--only R-062`: **14/14**;
  `--only R-347`: **8/8**; `--only R-345`: **23/23**.
- L-349 reproduced end to end: a real 1.1.5 install + its own updater + the
  1.1.7 payload wrote 638 files and **no** `plugins/`; the rebuilt archive then
  restored `terminal` + `transfer` (`probe_chain.py`, `probe_pyz_recover.py`).
- 1.1.5 is the only release that skipped `plugins/` outright (1.1.4 protected
  existing files only, 1.1.6+ ships missing core plugins).
- L-348: `PowerReadACValueIndex(None, ...)` returns 87 on this managed box; with
  the active scheme GUID it returns 0. `powercfg /q` agrees (VIDEOIDLE=0).
- `make_dist.py --check`: **SELFTEST OK**, "core plugins present", updater
  acceptance suite OK. `ruff` clean.

## Open blockers

- L-345: 37-38 pre-existing `ui_selftest` failures; A/B shows they are unrelated.
- Legacy updater copies its own worker, not the incoming ZIP's worker: placing
  this test ZIP over an old updater cannot retroactively change that installer.
  To test automatic closure, launch from the rebuilt extracted bundle.
- R-320 dashboard refresh under load; L-327 history loss; R-331 wrapped chart
  frames.

## Environment facts

- Portable runtime is CPython embeddable with `site` disabled, so a user
  `certifi` is invisible - hence `assets/cacert.pem` (R-342).
- `AGENTS.md` and `DECISIONS.md` are **CRLF**; the other `project-context/*.md`
  are **LF**. Write bytes, never `write_text`, or the whole file diffs.
- `C:` has ~0.1 GB free: build and probe workspaces must live on `E:`.
- PowerShell mangles Chinese output from child processes; judge suites by
  `N/N 项通过` and exit codes, not by reading PASS lines.
- `PortLock` writes its pid to `<port>.lock.owner`, never into the lock file:
  bytes locked by another handle cannot be read on Windows.

## Next safe check

1. R-348 local recovery complete; do not publish or commit unless requested.
  Published 1.1.8 ZIP is still `dbd4d7bb3bfa990aa3d2e3fd794e011eb45488f6e4223991c50899c30be8c7fb`.
  Implementation release commit was `8e69a2f`, record commit `e848ca3`.
2. Before any future publish, confirm `releases/latest` has a ZIP asset - a
   cancelled upload leaves an empty release that can steal the pointer (L-354).
