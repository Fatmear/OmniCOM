# Current handoff
Updated: 2026-12-02 (local v1.1.8 multiwindow updater test build)

## Now

- **Latest user constraints:** user tested the local ZIP successfully and
  approved **rebuilding, committing and re-publishing v1.1.8** (version stays
  1.1.8; do not bump to 1.1.9).
- **L-352:** earlier L-351 waited for other processes but never closed them.
  Worker now posts WM_CLOSE to windows of PIDs running from the target runtime,
  then waits for actual exit. No force-kill, no unrelated installation closure.
- **L-353:** the old waiting label was only "还" because a translation entry
  was a string rather than a `(zh, en)` tuple. Both full translations fixed;
  progress now says it is closing windows, not that installation failed.
- **Version:** restored from the premature 1.1.9 bump to 1.1.8; READMEs regenerated.
- **Working tree:** intentionally uncommitted; earlier 1.1.8 remains published.

## In flight

| When | Area | What changed | Status |
| --- | --- | --- | --- |
| 12-02 | release | app **v1.1.8** 已发布（#465775716，182 MB，`sha256 606bbd9d…`），`latest=v1.1.8` | shipped 1.1.8 |
| 12-02 | release | v1.1.8 re-published: asset sha256 dbd4d7bb…, latest restored, empty v1.1.9 removed | shipped 1.1.8 |
| 12-01 | ui | Keep-awake shared across windows (R-346, L-348) | done |
| 12-01 | ui | Policy notice reads the active scheme, shown on switch-off only | done |
| 12-01 | plugins | Core plugins inside `OmniCOM.pyz`; startup self-repair (R-347, L-349) | done |
| 12-01 | ui | Open windows auto-refresh tabs when the plugin set changes | done |
| 11-30 | ui | Big/live-log search made interactive (R-345, L-346) | done |

## Last verified

- `unittest discover -s tests -p test_update_worker.py`: 2/2 (three real GUI
  processes: two target windows exit normally, other runtime stays alive;
  full closing/failure sentences in both languages).
- GUI `--only R-107`: 31/31; `--only language`: 6/6; ruff clean.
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

1. Nothing pending for this cycle: v1.1.8 is live and `latest` points at it.
2. Before any future publish, confirm `releases/latest` has a ZIP asset - a
   cancelled upload leaves an empty release that can steal the pointer (L-354).
