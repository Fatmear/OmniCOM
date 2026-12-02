# Current handoff
Updated: 2026-12-02 (source: v1.1.8 release build for user testing)

## Now

- **Objective:** ship **v1.1.8** to the user's Downloads folder for hands-on
  testing. This release carries the three 2026-11-30/12-01 fixes (big-log
  search, CLI occupancy chip, keep-awake sync + honest notice) and the core
  plugin self-repair that recovers a 1.1.5-era upgrade.
- **Version bump done everywhere the R-142 guard looks:** `__version__`,
  `docs/AI-GUIDE.md`, `tools/make_screenshots.py`, plus regenerated
  `README.md` / `README.en.md` via `tools/make_readme.py`. `CHANGELOG.md` has a
  v1.1.8 section. `--version` in `make_release.py` defaults to `__version__`.
- **Working tree:** uncommitted; verify with `git status`.

## In flight

| When | Area | What changed | Status |
| --- | --- | --- | --- |
| 12-02 | release | app **v1.1.8** 已发布（#465775716，182 MB，`sha256 606bbd9d…`），`latest=v1.1.8` | shipped 1.1.8 |
| 12-02 | release | Bumped to 1.1.8, rebuilt bundle + zip for user testing | in-progress |
| 12-01 | ui | Keep-awake shared across windows (R-346, L-348) | done |
| 12-01 | ui | Policy notice reads the active scheme, shown on switch-off only | done |
| 12-01 | plugins | Core plugins inside `OmniCOM.pyz`; startup self-repair (R-347, L-349) | done |
| 12-01 | ui | Open windows auto-refresh tabs when the plugin set changes | done |
| 11-30 | ui | Big/live-log search made interactive (R-345, L-346) | done |

## Last verified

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
- 1.1.5 victims already on disk need the **next** release to recover; nothing
  shipped can repair them retroactively.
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

1. `python .artifacts/report_context.py` - every index file inside budget.
2. `python tools/ui_selftest.py --only R-346` (22/22) and `--only R-347` (8/8).
3. `python .artifacts/probe_pyz_recover.py` - the archive still carries and can
   restore both core plugins.
