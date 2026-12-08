# Worklog (newest first, live window)

One row per meaningful step, written in the same turn as the change.
Status: `done <sha>` | `open` | `in-progress` | `reverted <sha>` | `shipped <version>`
Keep the newest ~40 rows live; move older blocks to `archive/worklog-YYYY.md`.

| When | Area | What changed | Status |
| --- | --- | --- | --- |
| 12-08 | ui/cli | R-357：窗口串口**关闭**时 `_owned_ports()` 也检查下拉框选中串口，CLI 占用会点亮顶部栏 `CLI` 提示条并写明串口；打开失败改报「正被命令行（CLI）使用」；切换串口立即重算提示 | in-progress |
| 12-03 | ui | R-352：关键字搜索面板启动默认折叠（44 px 标题条），首次显示时补一次侧栏重排；搜索类自测先展开再测量 | done 33661f0 |
| 12-02 | ui | R-351：计数徽章重新紧贴标题；「依次发送」右键菜单可切一次/循环，勾选当前模式，可停止循环；标题可压缩避免头部溢出 | done `fbc7d33` |
| 12-02 | ui | R-350：扩展命令勾选改为窗口内临时集合（不写 commands.json、不多窗口同步、重开未勾选）；头部粘贴图标左侧新增「依次发送」入口；标题可省略避免 8 图标溢出侧栏 | done `0bb56c6` |
| 12-02 | update | R-349：启动后台与安装前回收废弃安装器工作区（保留运行中的），成功后释放 job 记录；真实安装清理 5.2 GB（14 工作区 + 旧暂存 + zip），数据不变，selftest/GUI 31/31、单测 8/8 | done `288b6ce` |
| 12-02 | repair | D:/OmniCOM-1.1.3-win64/OmniCOM 从实际 1.1.6 恢复至可信 1.1.8 加 R-348 本地修复，16 程序文件备份替换、141 用户文件不变；包内 selftest、双语按钮、121 根随包 CA HTTPS 200 | done `09eb355` |
| 12-02 | update | R-348：重开更新界面不再被历史 pending 锁为重启，重新检查复位按钮；暂存不再依赖原始 ZIP；三项 GUI 回归 + 更新器单测 5/5、GUI R-107 31/31、ruff 通过 | done `09eb355` |
| 12-02 | release | 重发 **v1.1.8**（#465775716，191165644 B，`sha256 dbd4d7bb…`）：包内证书 240216 B / 121 根、`assets/cacert.pem` 就位，仅包内根证书也能完成 HTTPS；删除误建的空 v1.1.9，`latest` 回到 v1.1.8 | shipped 1.1.8 |
| 12-02 | release | 发布 app **v1.1.8**（Release #465775716，191154477 B，`sha256 606bbd9d…`，`latest=v1.1.8`） | shipped 1.1.8 |
| 12-02 | build | 发布前重建：本地 zip 停在「关掉常亮还弹提示」修复之前，与 HEAD 不一致；重建后包内 self‑test + 更新器验收均通过 | done |
| 12-01 | ui | 常亮开关全窗口同步：`state/awake.json` 每 pid 一份 claim（R-346 / L-348） | done |
| 12-01 | ui | 常亮提示改为「关掉开关但屏幕仍不息屏」才说明，并改写文案（R-346 / L-348） | done |
| 12-01 | build | 核心插件装入 `OmniCOM.pyz`，启动自愈修复 1.1.5 升级丢插件（R-347 / L-349） | done |
| 12-01 | ui | 其它窗口/升级改动插件集合时自动刷新页签（`state/plugins.stamp`） | done |
| 11-30 | ui | 90 MB 日志逐字搜索不再每键全量重扫；命中封顶后分帧填充（R-345 / L-346） | done |
| 11-30 | ui | 顶部栏新增 CLI 占用提示条，锁文件旁写 pid 供窗口识别（R-345 / L-347） | done |
| 11-30 | build | 修好 `acceptance_test.py` R-342 里 `str / str` 的 TypeError（验收套件此前在第一个 requirement 前就崩） | done |
| 11-27 | ui | 导入扩展命令时同样命令直接跳过（正文+HEX 为身份） | done |
| 11-27 | build | GUI 自测 quitOnLastWindowClosed 导致只跑 43/150 步却报 PASSED；已修，暴露 37 项既有失败 | open |
| 11-25 | ui | 左栏顺序对调：窗口节移到数据记录之上（清除窗口/保存日志在上，开始记录/打开目录/清空记录在下） | done |
| 11-25 | docs | Added `PRODUCT.md`: scope tables (`S-1.1`..`S-9.4`, 45 rows), 6 `OUT` rows, scope-change log | done |
| 11-25 | docs | Scope discipline written into skill + `AGENTS.md`: add a feature = new `S-` row with a criterion; cancel a feature = **delete the row** + one change-log line | done |
| 11-25 | docs | `PRODUCT.md` wired into `README` read order, report budget (200), validator, and `templates.md` | done |
| 11-25 | build | 记录 R-342 打包门禁与 1.1.7 重发 (R-342) | done |
| 11-25 | tls | 把证书校验固化为打包门禁，并写入 AGENTS 约束 (R-342) | done |
| 11-25 | power | 实测确认关闭软件后不残留常亮 (R-343) | done |
| 11-25 | tls | 随包 CA 证书，修复换机器后 HTTPS 校验失败 (R-342) | done |
| 11-24 | chart | 记录 chart 1.1.5 重发结果 (R-341) | done |
Archived: older rows in `archive/worklog-2026.md` (initial rows reconstructed from `git log`, 2026-11-25).
