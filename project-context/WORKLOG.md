# Worklog (newest first, live window)

One row per meaningful step, written in the same turn as the change.
Status: `done <sha>` | `open` | `in-progress` | `reverted <sha>` | `shipped <version>`
Keep the newest ~40 rows live; move older blocks to `archive/worklog-YYYY.md`.

| When | Area | What changed | Status |
| --- | --- | --- | --- |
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
| 11-24 | chart | 修复数据来源选择框悬停背景变黑 (R-341) | done |
| 11-24 | chart | 记录 chart 1.1.5 发布结果与 BOM/CRLF 经验 (R-336) | done |
| 11-24 | docs | 记录 v1.1.7 第五次重发的资产与发布教训 | done |
| 11-24 | chart | 刷新 chart 1.1.4 目录哈希，并让发布脚本按内容判定是否重传 | done |
| 11-24 | chart | 满缓存波形抖动改用 minmax、框选整组拖动、清空数据与清空看板归位 | done |
| 11-24 | chart | 打开日志后看板错图，日志时间轴毫秒与墙钟优先级 | done |
| 11-24 | docs | 记录 1.1.7 第四次重发结果与上传中断教训 | done |
| 11-24 | store | 核心插件改为启用/禁用，修复启用无效与操作时闪现空白小窗 | done |
| 11-23 | docs | 记录 1.1.7 三次重发结果并补登记 R-301 | done |
| 11-23 | chart | 把本轮看板修复并入 1.1.7 发布说明 | done |
| 11-23 | chart | 上架看板 1.1.4（数值颜色映射灯） | done |
| 11-23 | chart | 指示灯支持数值颜色映射，修复多来源交互并重发 1.1.7 | done |
| 11-23 | docs | 完成 v1.1.7 重发核验与缺陷交接 | done |
| 11-23 | core | 修复帮助菜单显示键名与停用插件无法恢复，重发 1.1.7 | done |

Archived: nothing yet (initial rows reconstructed from `git log`, 2026-11-25).
