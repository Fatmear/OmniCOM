"""Tiny translation layer (zh / en).

Design notes
------------
* One table, keyed by a stable dotted key; each entry is ``(中文, English)``.
* ``tr()`` is a plain function so it can be used anywhere, including plugin
  code and Qt-painted widgets.
* ``bind()`` registers a setter together with its key.  A language switch calls
  every setter with freshly translated text, which is what keeps the whole UI
  (including the log context menu) consistent without rebuilding the window.
* Untranslated keys fall back to the Chinese string, then to the key itself, so
  a missing entry is loud but never crashes.
"""

from __future__ import annotations

from collections.abc import Callable

LANGS = ("zh", "en")
LANG_NAMES = {"zh": "中文", "en": "English"}

#: ``plugin id -> {key: (zh, en)}``.  A plugin ships its own copy instead of
#: pushing it into ``_TABLE``; see :func:`register_plugin_table` (R-322).
_PLUGIN_TABLES: dict[str, dict[str, tuple[str, str]]] = {}

#: ``plugin_id -> [owner, ...]``; hosts that loaded the same plugin at once.
#: A second window loading ``terminal`` must not delete the strings the first
#: window is still drawing (2026-11-23: opening a second window blanked the
#: first one's terminal copy).  An entry is only removed when the last owner
#: lets go.
_PLUGIN_OWNERS: dict[str, list[object]] = {}

#: The object used when a caller registers without naming an owner.
_SHARED_OWNER = object()

_TABLE: dict[str, tuple[str, str]] = {
    "store.title": ("插件商店", "Plugin Store"),
    "pref.plugin_sources": ("插件仓库（每行一个地址）", "Plugin catalogs (one URL per line)"),
    "store.partial": ("已查询 {total} 个仓库，{failed} 个失败；失败仓库保留缓存", "Checked {total} catalogs; {failed} failed. Cached entries retained for failed sources"),
    "store.refresh": ("检查更新", "Check updates"),
    "store.source": ("插件库地址", "Catalog URL"),
    "store.install": ("安装", "Install"),
    "store.update": ("更新", "Update"),
    "store.uninstall": ("卸载", "Uninstall"),
    "store.enable": ("启用", "Enable"),
    "store.disable": ("禁用", "Disable"),
    "store.downgrade": ("降级安装", "Install older"),
    "store.version_pick": ("版本", "Version"),
    "store.filter": ("搜索插件", "Search plugins"),
    "store.count": ("共 {shown} / {total} 个插件", "{shown} of {total} plugins"),
    "store.empty": ("插件库里还没有插件", "The catalog is empty"),
    "store.empty_filter": ("没有匹配的插件", "No plugin matches this search"),
    "store.tag.installed": ("已安装", "installed"),
    "store.tag.installed_of": ("已安装 {version}", "installed {version}"),
    "store.tag.disabled": ("已停用", "disabled"),
    "store.tag.removed": ("已卸载", "uninstalled"),
    "store.tag.latest": ("最新", "latest"),
    "store.tag.api": ("需新版主程序", "needs newer app"),
    "store.same_tip": ("已安装这个版本，无需操作", "This version is already installed"),
    "store.no_build_tip": ("卸载时的备份已被清理，没有可安装的副本",
                           "The uninstall backup was deleted; no local copy is left to install"),
    "store.cancel": ("取消", "Cancel"),
    "store.installed": ("已安装 {current} · 最新 {latest}", "Installed {current} · Latest {latest}"),
    "store.missing": ("未安装 · 最新 {latest}", "Not installed · Latest {latest}"),
    "store.disabled_row": ("已停用 · 版本 {version}", "Disabled · version {version}"),
    "store.core_row": ("核心插件 · 版本 {version}（随程序自带）",
                       "Core plugin · version {version} (ships with the app)"),
    "store.removed_row": ("已卸载 · 最新 {latest}", "Uninstalled · latest {latest}"),
    "store.unknown": ("未知", "Unknown"),
    "store.cached": ("本地目录 / 缓存，尚未在线检查", "Local catalog / cache; not checked online yet"),
    "store.checked": ("插件库已刷新", "Catalog refreshed"),
    "store.working": ("正在处理…", "Working..."),
    "store.progress": ("已下载 {received} / {total} KB", "Downloaded {received} / {total} KB"),
    "store.done": ("操作完成", "Operation completed"),
    "store.incompatible": ("需要更新主程序", "Requires a newer application"),
    "store.confirm": ("确定卸载 {name}？插件用户数据将保留。", "Uninstall {name}? Plugin user data will be preserved."),
    "store.error": ("操作失败：{error}", "Operation failed: {error}"),
    "store.err.network": ("网络不可用或插件库尚未发布，保留本地目录，可重试", "Network unavailable or catalog not published; local catalog retained. Retry is available"),
    "store.err.catalog": ("插件目录格式无效", "Invalid catalog format"),
    "store.err.hash": ("安装包 SHA-256 不匹配，未执行安装", "Package SHA-256 mismatch; installation refused"),
    "store.err.package": ("安装包清单或版本不匹配", "Invalid package manifest or version"),
    "store.err.path": ("安装包包含不安全路径", "Package contains unsafe paths"),
    "store.err.url": ("仅允许 HTTPS、本地文件或本机测试地址", "Only HTTPS, local files or loopback test URLs are allowed"),
    "store.err.api": ("插件需要更高版本接口", "Plugin requires a newer API"),
    "store.err.size": ("安装包超过大小限制", "Package exceeds size limits"),
    "store.err.busy": ("其他窗口正在管理插件，请稍后重试", "Another window is managing plugins; retry later"),
    "store.err.cancelled": ("操作已取消", "Operation cancelled"),
    "store.err.download": ("下载不完整", "Incomplete download"),
    "store.err.internal": ("文件操作失败，请检查权限后重试", "File operation failed; check permissions and retry"),
    "store.err.core": ("核心插件随程序自带，请改用禁用/启用", "Core plugins ship with the app; use Disable/Enable instead"),
    # ---------------------------------------------------------------- window
    "app.name": ("OmniCOM", "OmniCOM"),
    "app.tagline": ("嵌入式串口调试器", "EMBEDDED SERIAL DEBUGGER"),
    "win.minimize": ("最小化", "Minimise"),
    "win.maximize": ("最大化", "Maximise"),
    "win.restore": ("还原", "Restore"),
    "win.close": ("关闭", "Close"),
    "win.sidebar": ("显示 / 隐藏右侧栏", "Show / hide the right sidebar"),
    "win.tab.terminal": ("串口日志", "Serial log"),
    "win.tab.console": ("终端模式", "Terminal"),
    "win.tab.transfer": ("文件传输", "File transfer"),
    # ------------------------------------------------------------------ rail
    "rail.connection": ("连接", "Connection"),
    "rail.port.tip": ("选择串口；已打开时切换会立即关闭旧串口并连上新串口",
                      "Pick a port. Switching while connected re-opens on the new one"),
    "rail.refresh": ("刷新串口列表", "Refresh the port list"),
    "rail.open": ("打开串口", "Open port"),
    "rail.close": ("关闭串口", "Close port"),
    "rail.cancel": ("取消重连", "Cancel reconnect"),
    "rail.autoreconnect": ("自动重连", "Auto-reconnect"),
    "rail.autoreconnect.tip": ("串口被拔出后，重新插入会自动打开（按路径或序列号识别）",
                               "Re-opens automatically after the device is plugged back in"),
    "rail.params": ("串口参数", "Port parameters"),
    "rail.baud": ("波特率", "Baud rate"),
    "rail.baud.tip": ("点一下弹出常用波特率；也可以直接输入任意数值",
                      "Click for common rates; you can still type any value"),
    "rail.databits": ("数据位", "Data bits"),
    "rail.parity": ("校验位", "Parity"),
    "rail.stopbits": ("停止位", "Stop bits"),
    "rail.flow": ("流控", "Flow control"),
    "flow.none": ("无", "None"),
    "flow.rtscts": ("硬件 (RTS/CTS)", "Hardware (RTS/CTS)"),
    "flow.xonxoff": ("软件 (XON/XOFF)", "Software (XON/XOFF)"),
    "rail.display": ("显示", "Display"),
    "rail.hex": ("HEX 显示", "HEX view"),
    "rail.hex.ascii": ("HEX 右侧显示 ASCII 列", "Show the ASCII column in HEX view"),
    "rail.hex.ascii.tip": ("打开后每行右侧追加 |.U:| 这样的可打印字符列；默认关闭",
                           "Appends a printable column such as |.U:| to each row; "
                           "off by default"),
    "rail.hex.offset": ("HEX 行首显示偏移量", "Show the byte offset in HEX view"),
    "rail.hex.offset.tip": ("打开后每行以 000000f0 这样的地址开头；默认关闭",
                            "Prefixes each row with an address such as 000000f0; "
                            "off by default"),
    "rail.ts": ("时间戳（毫秒）", "Timestamps (ms)"),
    "rail.ctrl": ("显示 \\r \\n 等控制字符", "Show \\r \\n and other control chars"),
    "rail.ctrl.tip": ("打开后把不可见字符按 \\r \\n \\0 \\xNN 显示为文本",
                      "Renders invisible characters as \\r \\n \\0 \\xNN"),
    "rail.echo": ("回显发送内容", "Echo sent data"),
    "rail.scroll": ("自动滚动到最新", "Auto-scroll to latest"),
    "rail.scroll.tip": ("滚到底部自动跟随，上滑停止；开关与当前状态同步，气泡可回到最新",
                        "Reaching the bottom resumes following; scrolling up stops it. "
                        "The switch stays in sync; the bubble returns to latest"),
    "rail.awake": ("保持屏幕常亮", "Keep screen awake"),
    "rail.awake.tip": ("打开后系统不会因空闲息屏或睡眠，适合长时间盯着串口日志；"
                       "关闭应用时自动恢复。每次启动都从「关」开始，不记忆上次状态",
                       "Stops the system from sleeping or blanking the screen "
                       "while watching a long capture. Released when the app "
                       "closes, and never remembered between runs"),
    "rail.awake.failed": ("当前系统不支持阻止息屏，开关未生效",
                          "This system refused the keep-awake request; the switch had no effect"),
    "rail.awake.policy": ("注意：这台电脑的电源设置本来就不会自动关闭显示器（Windows 或单位策略，"
                          "不是本软件改的），所以开关关着时屏幕也不会自动关",
                          "Note: this PC's power settings have no \"turn the display off\" timeout "
                          "at all (a Windows or company-policy setting, not something this app "
                          "changed), so the screen stays on even with the switch off"),
    "rail.record": ("收发记录", "Capture RX + TX"),
    "rail.window": ("窗口", "Window"),
    "rail.record.start": ("●  开始记录到文件", "●  Start capturing to a file"),
    "rail.record.stop": ("■  停止记录", "■  Stop capturing"),
    "rail.record.hint": ("与日志窗口一致，每条都带时间与收发方向。",
                         "Mirrors the log window: time and direction on every line."),
    "rail.record.clear": ("清空记录文件", "Clear capture file"),
    "rail.record.clear.tip": ("把当前记录文件清空后继续记录，不中断采集",
                              "Empty the current capture file and keep recording"),
    "rail.record.cleared": ("已清空 {name}，记录继续", "Emptied {name}; capture continues"),
    "rail.record.none": ("还没有记录文件，请先开始记录",
                         "No capture file yet - start capturing first"),
    "rail.record.size": ("{path}\n已记录 {size}",
                         "{path}\nRecorded {size}"),
    "rail.opendir": ("打开目录", "Open folder"),
    "rail.saveview": ("保存视图", "Save view"),
    # -------------------------------------------------------------- terminal
    "rail.log": ("日志", "Log"),
    "log.clear.tip": ("清空日志窗口里的内容（不影响已记录的文件）",
                      "Empty the log window (the capture file is untouched)"),
    "log.save.tip": ("把当前日志内容另存为文本文件", "Save the current log text to a file"),
    "log.clear": ("清空", "Clear"),
    "log.reflow": ("HEX 列已切换，历史按新列重排", "HEX columns changed; history re-rendered"),
    "log.save": ("保存视图", "Save view"),
    # Buttons in the rail act on the *window*, not on the capture file, so they
    # say so (R-102).  ``log.clear`` / ``log.save`` stay: the log itself prints
    # 清空 as a system line, and the log context menu uses its own keys.
    "log.clear.btn": ("清除窗口", "Clear window"),
    "log.save.btn": ("保存窗口", "Save window"),
    "log.latest": ("回到最新", "Back to latest"),
    "log.hint": ("选择串口并打开，接收的数据会实时出现在这里",
                 "Pick a port and open it - incoming data shows up here"),
    "log.trim": ("视图已隐藏较早的 {n} 行", "{n} earlier lines are hidden from the view"),
    "log.trim.status": ("视图已隐藏 {n} 行（建议开启记录到文件）",
                        "{n} lines hidden - consider capturing to a file"),
    "log.menu.copy": ("复制", "Copy"),
    "log.menu.copyall": ("复制全部", "Copy all"),
    "log.menu.selectall": ("全选", "Select all"),
    "log.menu.clear": ("清空日志", "Clear the log"),
    "log.menu.save": ("保存视图到文件…", "Save the view to a file…"),
    "log.menu.find": ("查找…", "Find…"),
    "log.menu.gotolatest": ("跳到最新", "Jump to latest"),
    "log.empty": ("当前视图为空，没有可保存的内容", "The view is empty - nothing to save"),
    "log.saved": ("已保存 {n} 行到 {name}", "Saved {n} lines to {name}"),
    "log.savefail": ("保存失败：{err}", "Save failed: {err}"),
    "log.savedialog": ("保存当前视图", "Save the current view"),
    "log.filter.all": ("所有文件 (*)", "All files (*)"),
    "log.filter.text": ("日志文件 (*.log);;文本文件 (*.txt);;所有文件 (*)",
                        "Log files (*.log);;Text files (*.txt);;All files (*)"),
    # --------------------------------------------------------------- console
    "console.title": ("终端模式", "Terminal"),
    "console.enter": ("回车发送", "Enter sends"),
    "console.clearscreen": ("清屏", "Clear screen"),
    "console.reset": ("清屏并重置终端状态", "Clear and reset the terminal"),
    "console.hint": (
        "点击终端区域后直接用键盘输入：Enter 发送回车，Ctrl+C 发送 0x03，方向键发送 ANSI 序列。"
        "复制用 Ctrl+Shift+C。",
        "Click the terminal and type: Enter sends CR, Ctrl+C sends 0x03, arrow keys send ANSI "
        "sequences. Copy with Ctrl+Shift+C."),
    "console.needport": ("请先打开串口再使用终端模式", "Open a port before using the terminal"),
    # ------------------------------------------------- optional plugin pages
    "plugin.disabled.title": ("{name}插件未启用", "The {name} plugin is disabled"),
    "plugin.disabled.hint": (
        "这两个页面已经改成独立插件。要恢复使用，请在插件列表里启用 terminal / "
        "transfer，然后重新打开窗口。",
        "These pages are plugins now. Enable terminal / transfer in the plugin list, "
        "then reopen the window."),
    "plugin.disabled.transfer": ("文件传输插件未启用", "The file-transfer plugin is disabled"),
    "plugin.auto_reloaded": ("插件列表已自动刷新（现在 {n} 个插件）",
                             "Plugin list refreshed automatically ({n} loaded)"),
    # ------------------------------------------------------------ status bar
    "status.ready": ("就绪", "Ready"),
    "status.connected": ("已连接 {port} · {baud} bps", "Connected {port} · {baud} bps"),
    "status.reconnecting": ("串口已断开，等待设备重新插入…",
                            "Port lost - waiting for the device to come back…"),
    "status.chip.ok": ("{port} 已连接", "{port} connected"),
    "status.chip.retry": ("正在重新连接…", "Reconnecting…"),
    "status.chip.error": ("连接失败", "Connection failed"),
    "status.chip.idle": ("未连接", "Not connected"),
    "status.chip.logmode": ("查看日志", "Viewing log"),
    "status.cli.busy": ("CLI", "CLI"),
    "status.cli.busy.tip": (
        "CLI 正在使用 {ports}（命令行占用该串口，界面暂时不能收发）",
        "The CLI is using {ports} (the command line holds the port, this window is idle)"),
    "status.datadir": ("记录目录 {path}", "Records {path}"),
    # ---------------------------------------------------------------- search
    "search.title": ("关键字搜索", "Search"),
    "search.placeholder": ("关键字，回车查找全部（含历史）",
                           "Keyword - press Enter to find all (history included)"),
    "search.find": ("查找全部（回车）", "Find all (Enter)"),
    "search.mode.all": ("包含全部", "Match all"),
    "search.mode.any": ("包含任一", "Match any"),
    "search.mode.tip": ("多个关键字之间的关系", "How multiple keywords combine"),
    "search.match.plain": ("普通匹配", "Plain"),
    "search.match.fuzzy": ("模糊匹配", "Fuzzy"),
    "search.match.word": ("全词匹配", "Whole word"),
    "search.match.regex": ("正则表达式", "Regex"),
    "search.case": ("区分大小写", "Match case"),
    "search.fold": ("折叠 / 展开", "Collapse / expand"),
    "search.fullscreen": ("全屏查看搜索结果", "Show results full screen"),
    "search.exitfull": ("退出全屏", "Exit full screen"),
    "search.clear": ("清空搜索结果", "Clear the results"),
    "search.latest": ("回到最新命中", "Back to newest hit"),
    "search.hint": ("输入关键字后回车，会搜索整个日志并列出所有命中行，双击可跳到原文",
                    "Press Enter to search the whole log; double-click a row to jump to it"),
    "search.hint.hits": ("双击任意一行即可跳到日志中的原文位置（Esc 退出全屏）",
                         "Double-click a row to jump to it in the log (Esc to exit)"),
    "search.hint.emptyfull": ("输入关键字后回车：搜索结果会占满整个窗口，双击可跳到日志原文（Esc 退出全屏）",
                              "Press Enter: results fill the window; double-click to jump (Esc to exit)"),
    "search.fulltitle": ("搜索结果 · 全窗口", "Search results · full window"),
    "search.badregex": ("正则表达式无效：{err}", "Invalid regular expression: {err}"),
    "search.time.on": ("只查指定时间段", "Within a time range"),
    "search.time.from": ("开始", "From"),
    "search.time.to": ("结束", "To"),
    "search.time.format": ("yyyy-MM-dd HH:mm:ss.zzz", "yyyy-MM-dd HH:mm:ss.zzz"),
    "search.time.tip": ("完整的日期+时间，跨天也不会混淆",
                        "A full date and time, so a cross-day log cannot collide"),
    "search.time.today": ("今日 00:00", "Today 00:00"),
    "search.time.buffered": ("缓冲区内全部", "Whole buffer"),
    "search.time.invert": ("开始时间晚于结束时间，请调换两端",
                           "The start is later than the end - swap the two ends"),
    "search.time.none": ("该时间段内没有收到任何数据（日志缓冲可能已被截断）",
                         "No data arrived in that range (the buffer may have been trimmed)"),
    "search.time.span": ("日志范围 {start} ~ {end}",
                         "Log spans {start} - {end}"),
    # -------------------------------------------------------------- commands
    "cmd.title": ("扩展命令", "Commands"),
    "cmd.collapse": ("折叠 / 展开", "Collapse / expand"),
    "cmd.paste": ("粘贴多行命令，自动拆分导入；# 之后是备注",
                  "Paste several lines to import them; text after # becomes the note"),
    "cmd.field": ("命令", "Command"),
    "cmd.paste.group": ("导入到分组", "Import into"),
    "cmd.paste.group.tip": ("粘贴导入的命令放进这个分组",
                            "Pasted commands are created in this group"),
    "cmd.paste.nogroup": ("不分组", "No group"),
    "cmd.batch": ("批量操作", "Batch"),
    "cmd.batch.pick": ("勾选以批量处理", "Tick to include in the batch"),
    "cmd.batch.pickgroup": ("勾选整组命令", "Tick every command in this group"),
    "cmd.batch.count": ("已选 {n} 条", "{n} selected"),
    "cmd.batch.all": ("全选", "All"),
    "cmd.batch.all.tip": ("全选当前范围内的命令", "Select every command in scope"),
    "cmd.batch.none": ("全不选", "None"),
    "cmd.batch.none.tip": ("取消所有勾选", "Clear the whole selection"),
    "cmd.batch.scope": ("范围", "Scope"),
    "cmd.batch.scope.tip": ("「全选」作用在哪个分组；勾选分组标题可同时选中多组",
                            "\u201cAll\u201d acts on this group; tick several group "
                            "headings to select more than one"),
    "cmd.batch.scope.all": ("全部命令", "All commands"),
    "cmd.batch.scope.multi": ("已选 {n} 个分组", "{n} groups"),
    "cmd.batch.exit": ("完成", "Done"),
    "cmd.batch.move": ("移动", "Move"),
    "cmd.batch.delete": ("删除", "Delete"),
    "cmd.batch.moved": ("已把 {n} 条命令移动到「{name}」",
                        "Moved {n} commands to \u201c{name}\u201d"),
    "cmd.batch.deleted": ("已删除 {n} 条命令", "Deleted {n} commands"),
    "cmd.add": ("新增命令", "New command"),
    "cmd.addgroup": ("新增分组", "New group"),
    "cmd.addtogroup": ("在此分组中新增命令", "Add a command to this group"),
    "cmd.moved": ("已移动到「{name}」", "Moved to \u201c{name}\u201d"),
    "cmd.drag.moved": ("已拖到「{name}」（{n} 条）", "Dropped {n} into \u201c{name}\u201d"),
    "cmd.drag.tip": ("按住命令可拖动，改变分组或顺序",
                     "Hold a command to drag it into another group or reorder"),
    "cmd.load.broken": ("命令库读取失败（{err}），已备份为 {backup} 并恢复默认命令",
                        "Could not read the command library ({err}). It was backed "
                        "up as {backup} and the defaults were restored"),
    "cmd.sendall": ("依次发送", "Send in order"),
    "cmd.export": ("导出", "Export"),
    "cmd.import": ("导入", "Import"),
    "cmd.send": ("发送", "Send"),
    "cmd.edit": ("编辑：行尾 / 延时 / 定时", "Edit: line end / delay / timer"),
    "cmd.delete": ("删除", "Delete"),
    "cmd.deletegroup": ("删除分组", "Delete group"),
    "cmd.enabled.tip": ("勾选后点标题栏「依次发送」按顺序发出（只对当前窗口有效，新命令默认不勾选）",
                        "Ticked commands are sent in order by the header button "
                        "(this window only; new commands start unticked)"),
    "cmd.sendall.none": ("还没有勾选任何命令，先勾选要依次发送的命令",
                         "Nothing is ticked yet — tick the commands to send"),
    "cmd.sendmode.once": ("依次发送一次（发送完就停）",
                          "Send in order once, then stop"),
    "cmd.sendmode.loop": ("循环依次发送（一直重复）",
                          "Send in order repeatedly"),
    "cmd.sendmode.stop": ("停止循环发送", "Stop repeating"),
    "cmd.sendloop.empty": ("没有勾选的命令，循环发送已停止",
                           "Nothing is ticked, so repeating stopped"),
    "cmd.sendloop.stopped": ("已停止循环发送", "Repeating stopped"),
    "cmd.note": ("备注", "Note"),
    "cmd.lineend": ("行尾", "Line end"),
    "cmd.delay": ("延时（毫秒）", "Delay (ms)"),
    "cmd.group": ("分组", "Group"),
    "cmd.ungrouped": ("未分组", "Ungrouped"),
    "cmd.group.name": ("分组名称", "Group name"),
    "cmd.group.duplicate": ("已存在名为「{name}」的分组，请使用其他名称",
                            "A group named \"{name}\" already exists. Use another name."),
    "cmd.dialog.title": ("新增命令", "New command"),
    "cmd.dialog.edittitle": ("编辑命令", "Edit command"),
    "cmd.dialog.paste": ("粘贴多行命令", "Paste several commands"),
    "cmd.dialog.cancel": ("取消", "Cancel"),
    "cmd.dialog.add": ("添加", "Add"),
    "cmd.dialog.save": ("保存", "Save"),
    "cmd.dialog.confirmimport": ("导入", "Import"),
    "cmd.dialog.export": ("导出命令", "Export commands"),
    "cmd.dialog.exportpick": ("选择要导出的命令", "Choose the commands to export"),
    "cmd.dialog.selectall": ("全选", "Select all"),
    "cmd.dialog.exportsingle": ("导出这一条", "Export this one"),
    "cmd.dialog.exportgroup": ("导出这个分组", "Export this group"),
    "cmd.exported": ("已导出 {n} 条命令到 {name}", "Exported {n} commands to {name}"),
    "cmd.imported": ("已导入 {n} 条命令", "Imported {n} commands"),
    "cmd.imported.skipped": ("已导入 {n} 条命令，跳过 {skipped} 条重复命令",
                             "Imported {n} commands, skipped {skipped} duplicate(s)"),
    "cmd.importfail": ("导入失败：{err}", "Import failed: {err}"),
    "cmd.sent": ("已发送：{text}", "Sent: {text}"),
    "cmd.group.keep": ("删除分组，保留里面的命令", "Delete the group, keep its commands"),
    "cmd.group.drop": ("删除分组和里面的命令", "Delete the group and its commands"),
    "cmd.dialog.selectnone": ("全不选", "Select none"),
    "empty.commands": ("暂无命令\n点右上角 + 新增，或用粘贴按钮批量导入",
                       "No commands yet\nUse + to add one, or paste a list"),
    "empty.search": ("尚未搜索\n输入关键字后回车", "Nothing searched yet\nType a keyword and press Enter"),
    "empty.plugins": ("还没有插件\n把插件目录复制到 plugins/ 后点「刷新插件」",
                      "No plugins yet\nCopy a plugin folder into plugins/ then Reload"),
    # --------------------------------------------------------------- plugins
    "plugin.menu": ("插件", "Plugins"),
    "plugin.reload": ("刷新插件", "Reload plugins"),
    "plugin.opendir": ("打开插件目录", "Open the plugin folder"),
    "plugin.none": ("没有可用插件", "No plugins available"),
    "plugin.none.hint": ("把插件目录复制到 plugins/ 后点「刷新插件」",
                         "Copy a plugin folder into plugins/ then hit Reload"),
    "plugin.loaded": ("已加载 {n} 个插件", "Loaded {n} plugins"),
    "plugin.failed": ("插件 {name} 加载失败：{err}", "Plugin {name} failed: {err}"),
    "plugin.reloaded": ("插件已刷新（{n} 个）", "Plugins reloaded ({n})"),
    "plugin.folder": ("插件目录", "Plugin folder"),
    # ------------------------------------------------------------ preferences
    "menu.file": ("文件", "File"),
    "menu.openlog": ("打开日志…", "Open log…"),
    "menu.openlog.failed": ("打不开日志：{err}", "Could not open the log: {err}"),
    "menu.openlog.empty": ("这个日志里没有 [OmniCOM-chart] 数据",
                          "This log contains no [OmniCOM-chart] data"),
    "menu.openlog.plain": ("已打开 {name}（没有 [OmniCOM-chart] 数据，仅查看日志）",
                          "Opened {name}; it has no [OmniCOM-chart] data, so it is view-only"),
    "menu.openlog.loaded": ("已打开 {name}（{enc}，{n} 行）",
                           "Opened {name} ({enc}, {n} lines)"),
    "menu.openlog.locked": ("日志模式：串口已禁用，关闭日志后才能再打开串口",
                            "Log mode: the serial port is disabled until the log is closed"),
    "menu.openlog.lockedshort": ("日志模式 · 串口已禁用",
                                 "Log mode · serial disabled"),
    "menu.openlog.lockedtab": ("日志模式下不可用，关闭日志后再试",
                               "Unavailable while reading a log; close it first"),
    "menu.closelog": ("关闭日志", "Close log"),
    "menu.closelog.done": ("已关闭日志，串口恢复可用",
                           "Log closed; the serial port is available again"),
    "menu.openlog.done": ("已重放 {lines} 行、{seconds:.1f} 秒的看板数据",
                          "Replayed {lines} lines ({seconds:.1f} s) of dashboard data"),
    "menu.openlog.estimated": ("日志没有可识别的时间戳，时间轴按顺序等间隔估算（{lines} 行）",
                               "No timestamp found in the log; the x-axis is evenly "
                               "estimated from line order ({lines} lines)"),
    "menu.openlog.noplugin": ("数据看板插件未启用，无法重放",
                             "The dashboard plugin is disabled, so nothing can replay it"),
    # ---- hex viewer plugin (R-303)
    "menu.settings": ("设置", "Settings"),
    "menu.preferences": ("首选项…", "Preferences…"),
    # -- software update (R-107)
    "menu.update": ("软件更新", "Software update"),
    "menu.update.new": ("软件更新  NEW", "Software update  NEW"),
    "menu.update.tip": ("有新版本可用", "A newer version is available"),
    "update.title": ("软件更新", "Software update"),
    "update.checking": ("正在检查新版本…", "Checking for updates…"),
    "update.found": ("发现新版本 {version}", "Version {version} is available"),
    "update.current": ("当前版本 {current}。更新内容：", "You have {current}. What's new:"),
    "update.latest": ("已是最新版本 {version}", "You are up to date ({version})"),
    # -- R-143: the version block and the check log
    "update.version": ("当前版本 {current}　·　最新版本 {latest}",
                       "Current {current}　·　latest {latest}"),
    "update.version.unknown": ("未知（尚未检查）", "unknown (not checked yet)"),
    "update.version.same": ("{version}（已是最新）", "{version} (up to date)"),
    "update.check.start": ("开始检查新版本 …", "Checking for updates …"),
    "update.check.busy": ("上一次检查还在进行中，等它的结果 …",
                          "A check is already running; waiting for its result …"),
    "update.check.failed": ("检查失败：{err}", "Check failed: {err}"),
    "update.check.hint": ("检查失败不影响使用：可以「重新检查」，或直接打开下载页手动下载。",
                          "A failed check blocks nothing: check again, or open the "
                          "release page and download by hand."),
    "update.check.via": ("检查完成（数据来源：{source}）", "Done (source: {source})"),
    "update.via.web": ("GitHub 发布页", "GitHub release page"),
    "update.retry": ("重新检查", "Check again"),
    "update.retry.tip": ("再向 GitHub 查询一次最新版本", "Ask GitHub for the newest version again"),
    "update.download.pct": ("已下载 {percent}%（{done} / {total}）",
                            "{percent}% downloaded ({done} / {total})"),
    "update.download.from": ("下载地址：{url}", "Downloading from {url}"),
    "update.install": ("下载并安装", "Download and install"),
    "update.cancel": ("取消", "Cancel"),
    "update.cancelling": ("正在取消…", "Cancelling…"),
    "update.cancelled": ("已取消下载，未安排安装。", "Download cancelled. No installation scheduled."),
    "update.check.web": ("读取 GitHub 发布页（releases.atom）…", "Reading GitHub release page (releases.atom)…"),
    "update.check.web.found": ("通过发布页拿到 v{version}", "Release page returned v{version}"),
    "update.check.web.failed": ("发布页：{err}", "Release page: {err}"),
    "update.check.assets": ("资产列表读取失败，沿用约定文件名（{err}）", "Asset list unavailable; using the standard filename ({err})"),
    "update.check.forbidden": ("HTTP 403 访问被拒绝", "HTTP 403 access denied"),
    "update.check.network": ("网络不通（{err}）", "Network unavailable ({err})"),
    "update.check.tls": ("HTTPS 证书校验失败（{err}）。请确认系统时间正确；若在公司网络，请让代理信任 GitHub 的根证书。",
                         "HTTPS certificate verification failed ({err}). Check the system clock; on a corporate network, make sure the proxy trusts GitHub's root certificate."),
    "update.check.no.entries": ("发布页没有版本条目", "Release feed has no entries"),
    "update.check.no.version": ("发布条目没有版本号", "Release entry has no version"),
    "update.page": ("打开下载页", "Open the release page"),
    "update.later": ("稍后再说", "Later"),
    "update.close": ("关闭", "Close"),
    "update.downloading": ("正在下载新版本…", "Downloading the new version…"),
    "update.failed": ("下载失败：{err}", "Download failed: {err}"),
    "update.staged": ("正在准备版本 {version}，需要一点时间。请保持窗口打开，准备完成后将请你确认重启。",
                      "Preparing version {version}. This may take a little time. Keep this window open; you will be asked before restarting."),
    "update.preparing.progress": ("正在准备更新文件（{done}/{total}），需要一点时间，请保持窗口打开。",
                                  "Preparing update files ({done}/{total}). This may take a little time; keep this window open."),
    "update.restart.title": ("确认重启安装", "Confirm restart to install"),
    "update.restart.confirm": ("版本 {version} 已准备好。\n安装和重新打开需要一点时间，期间会显示进度窗口。\n将关闭此安装目录的所有 OmniCOM 窗口并暂时断开串口，原有数据和设置会保留。\n现在重启并安装吗？",
                               "Version {version} is prepared.\nInstallation and reopening may take a little time; a progress window will remain visible.\nAll OmniCOM windows from this installation will close and serial connections will disconnect temporarily. Your data and settings are kept.\nRestart and install now?"),
    "update.restart.action": ("重启安装", "Restart to install"),
    "update.restart.deferred": ("尚未安装，当前程序继续运行。准备好后可点「重启安装」。",
                                "Not installed. The current app is still running. Choose Restart to install when ready."),
    "update.installing": ("正在安装 OmniCOM 并校验文件，请勿关闭此窗口。",
                          "Installing OmniCOM and verifying files. Please keep this window open."),
    "update.install.complete": ("安装完成，正在启动 OmniCOM {version}。",
                                "Installation complete. Starting OmniCOM {version}."),
    "update.success.title": ("更新成功", "Update successful"),
    "update.success": ("更新成功！\n当前版本：{version}\n原有数据和设置已保留。",
                       "Update successful!\nCurrent version: {version}\nYour data and settings have been kept."),
    "update.install.failed": ("更新未完成：{err}\n当前版本：{version}",
                              "Update did not complete: {err}\nCurrent version: {version}"),
    "update.install.closing": ("正在关闭此安装目录的所有 OmniCOM 窗口，请稍候。",
                                "Closing all OmniCOM windows from this installation. Please wait."),
    "update.install.busy": ("还有 OmniCOM 窗口没有关闭（文件正在被占用）。\n"
                            "请把**所有** OmniCOM 窗口都关掉——不只是一个——然后重新点一次更新。\n"
                            "当前版本：{version}",
                            "Another OmniCOM window is still open (its files are in use).\n"
                            "Close **every** OmniCOM window - not just one - then start the "
                            "update again.\nCurrent version: {version}"),
    "update.install.busy.dialog": ("还有 OmniCOM 窗口没有关闭，更新没有完成。\n\n"
                                   "请把所有 OmniCOM 窗口（包括后台没有最小化的）都关掉，"
                                   "然后重新更新一次。",
                                   "Some OmniCOM windows could not close. The update did not complete.\n\n"
                                   "Close all remaining OmniCOM windows and retry the update."),
    "update.version.mismatch": ("目标版本为 {expected}，实际运行版本为 {current}",
                                "Expected version {expected}, but running {current}"),
    "update.applied": ("已更新到 {version}（原有数据和设置都保留了）",
                       "Updated to {version} (your data and settings were kept)"),
    "update.local": ("从升级包更新", "Update from a package"),
    "update.local.tip": ("选择 OmniCOM-<版本>-win64.zip（离线/内网环境用）",
                         "Pick OmniCOM-<version>-win64.zip (offline / intranet use)"),
    "update.local.pick": ("选择升级包", "Choose a package"),
    "update.local.filter": ("OmniCOM 升级包 (*.zip)", "OmniCOM package (*.zip)"),
    "update.local.reading": ("正在读取升级包…", "Reading the package…"),
    "update.local.same": ("这个包就是当前版本 {version}，仍会重新安装一次。",
                          "This package is {version} - the same version you run; it will be reinstalled."),
    "update.local.older": ("将安装旧版本 {version}，原有数据和设置会保留。",
                           "Installing an older version, {version}. Your data and settings will be kept."),
    "update.local.bad": ("升级包不可用：{err}", "Unusable package: {err}"),
    "menu.exit": ("退出", "Exit"),
    "menu.help": ("帮助", "Help"),
    "menu.docs": ("文档", "Documentation"),
    "menu.about": ("关于", "About"),
    "pref.title": ("首选项", "Preferences"),
    "pref.language": ("界面语言", "Interface language"),
    "pref.language.hint": ("切换后立即生效；中文环境只显示中文，英文环境只显示英文。",
                           "Applies immediately. Chinese only shows Chinese, English only English."),
    "pref.logdir": ("日志默认保存目录", "Default capture folder"),
    "pref.logdir.hint": ("「收发记录」和接收文件的默认目录；改动后下一次开始记录生效。",
                         "Folder used by capture-to-file and received files. Takes effect the "
                         "next time you start capturing."),
    "pref.logdir.pick": ("选择目录…", "Choose folder…"),
    "pref.logdir.default": ("恢复默认", "Use default"),
    "pref.logdir.bad": ("目录不可用：{err}", "Folder unusable: {err}"),
    "pref.accent": ("主题色（纯色）", "Accent colour (solid)"),
    "pref.accent.hint": ("只改变强调色与选中高亮，页面依然是纯色背景。",
                         "Only the accent and selection tints change; the page stays a solid "
                         "colour."),
    "pref.wallpaper": ("背景壁纸", "Background wallpaper"),
    "pref.wallpaper.pick": ("选择图片…", "Choose image…"),
    "pref.wallpaper.clear": ("清除壁纸", "Clear wallpaper"),
    "pref.wallpaper.none": ("未设置（纯色背景）", "Not set (solid colour)"),
    "pref.buffer": ("日志缓冲大小", "Log buffer size"),
    "pref.font.ui": ("界面字体（日志以外）", "Interface font (everything but the log)"),
    "pref.font.ui.hint": (
        "改的是窗口里的控件、菜单和对话框文字；日志窗口用下面单独的一组",
        "Affects controls, menus and dialogs; the log has its own pair below"),
    "pref.font.log": ("日志字体（含终端）", "Log font (terminal included)"),
    "pref.font.log.hint": (
        "也可以在日志窗口里按住 Ctrl 滚动滚轮临时缩放，缩放结果会被记住",
        "You can also Ctrl+wheel inside the log; the zoom level is remembered"),
    "pref.history": ("发送历史", "Send history"),
    "pref.history.tip": (
        "发送框里按 ↑ 能回退多少条命令；超出后自动丢弃最早的",
        "How many commands ↑ walks back through; the oldest are dropped"),
    "pref.history.hint": (
        "上限 300 条。历史记录会随设置保存，清除后无法恢复",
        "Capped at 300. The list is saved with the settings; clearing cannot be "
        "undone"),
    "pref.history.clear": ("清除历史记录", "Clear history"),
    "pref.history.count": ("当前 {count} 条", "{count} stored"),
    "pref.history.unit": (" 条", ""),
    "misc.history": ("已把发送历史上限改为 {count} 条",
                     "Send history now keeps {count} commands"),
    "misc.history.cleared": ("发送历史已清除", "Send history cleared"),
    "pref.font.default": ("默认（跟随系统）", "Default (follow the system)"),
    "misc.font": ("界面字体已改为 {size} px", "Interface font is now {size} px"),
    "misc.font.log": ("日志字体已改为 {size} px", "Log font is now {size} px"),
    "pref.buffer.hint": (
        "日志最多保留这么多文字，超出后自动丢弃最早的行（保留最新的），不会卡顿；最大 500 MB。",
        "How much log text is kept. Older lines are dropped once it is full - the newest "
        "are always kept - and the limit is 500 MB."),
    "pref.buffer.tip": (
        "约等于保留的日志正文大小；行越短保留的行数越多",
        "Roughly the amount of log text kept; shorter lines keep more lines"),
    "misc.buffer": ("日志缓冲已设为 {mb} MB", "Log buffer is now {mb} MB"),
    "pref.wallpaper.hint": ("壁纸会铺满页面并加一层浅色蒙版，保证文字仍然清晰。",
                            "The image covers the page behind a light veil so text stays "
                            "readable."),
    "misc.logdir": ("记录目录已改为 {path}", "Capture folder is now {path}"),
    "misc.logdir.next": ("记录目录已改为 {path}；当前正在记录的文件仍在原目录，"
                         "下一次开始记录起生效",
                         "Capture folder is now {path}; the running capture keeps its "
                         "file, the change applies from the next capture"),
    "misc.accent": ("主题色已切换为「{name}」", "Accent changed to “{name}”"),
    "misc.wallpaper": ("壁纸已更新", "Wallpaper updated"),
    "misc.wallpaper.cleared": ("已恢复纯色背景", "Back to the solid colour"),
    # A CLI/agent request opened the port while the window owns it.  Without
    # this entry the toast showed the bare key (R-033).
    "misc.control.open": ("已按外部请求打开 {port}", "Opened {port} on an external request"),
    "pref.behaviour": ("行为", "Behaviour"),
    "pref.close": ("关闭", "Close"),
    "about.title": ("关于 OmniCOM", "About OmniCOM"),
    "about.blurb": ("一体化的嵌入式串口调试器：日志 / 终端 / X·Y·ZMODEM / 命令 / 插件。",
                    "An all-in-one embedded serial debugger: log, terminal, X/Y/ZMODEM, "
                    "commands and plugins."),
    "about.version": ("版本", "Version"),
    "about.python": ("运行环境", "Runtime"),
    "about.datadir": ("数据目录", "Data folder"),
    "about.copy": ("复制信息", "Copy info"),
    "docs.title": ("OmniCOM 使用文档", "OmniCOM documentation"),
    "docs.close": ("关闭", "Close"),
    # ------------------------------------------------------------------ misc
    "misc.yes": ("确定", "OK"),
    "misc.cancel": ("取消", "Cancel"),
    "misc.close": ("关闭", "Close"),
    "misc.delete": ("删除", "Delete"),
    "misc.rename": ("重命名", "Rename"),
    "misc.noport": ("没有可用串口", "No serial port available"),
    "misc.needport": ("请先打开串口", "Open a port first"),
    "misc.switching": ("正在切换到 {port} …", "Switching to {port} …"),
    "misc.recording": ("开始记录到 {name}", "Capturing to {name}"),
    "misc.recorded": ("已停止记录（{size}）", "Capture stopped ({size})"),
    "misc.sentfile": ("开始发送 {name}（{size}）", "Sending {name} ({size})"),
    "menu.more": ("更多", "More"),
    "menu.title": ("菜单", "Menu"),
    # ---- send bar
    "send.placeholder": (
        "输入要发送的内容，Ctrl+Enter 发送（HEX 模式用空格分隔字节，如 01 03 00 00 00 01）",
        "Type what to send, Ctrl+Enter sends (HEX mode: space-separated bytes, e.g. 01 03 00 00 00 01)"),
    "send.send": ("发送", "Send"),
    "send.eol.none": ("无行尾", "No line end"),
    "send.eol.tip": ("发送时自动追加的行尾", "Line ending appended on send"),
    "send.hex.tip": ("以 HEX 解析输入内容后发送", "Parse the input as HEX before sending"),
    "send.timed": ("定时发送", "Repeat"),
    "send.start": ("开始", "Start"),
    "send.stop": ("停止", "Stop"),
    "send.enter": ("回车发送", "Enter sends"),
    "send.enter.tip": (
        "开启后按回车直接发送（Shift+回车换行）；关闭后回车换行，用「发送」或 Ctrl+回车发送",
        "On: Enter transmits (Shift+Enter inserts a line break). Off: Enter inserts a "
        "line break, use Send or Ctrl+Enter"),
    "send.file": ("发送文件", "Send file"),
    "send.openfile": ("打开文件", "Open file"),
    "send.pickfile": ("选择要发送的文件", "Choose a file to send"),
    "send.nofile": ("请先点「打开文件」选择一个文件",
                    "Choose a file with “Open file” first"),
    "send.progress": ("{name} · {percent}%  ({sent}/{total})",
                      "{name} · {percent}%  ({sent}/{total})"),
    "send.filedone": ("文件发送完成：{name}（{size}）",
                      "File sent: {name} ({size})"),
}


def language() -> str:
    """Current language code (``zh`` or ``en``)."""
    return _state["lang"]


_state: dict[str, str] = {"lang": "zh"}

#: ``(setter, key, kwargs)``; a language switch replays all of them.
_BINDINGS: list[tuple[Callable[[str], None], str, dict]] = []


def tr(key: str, **kwargs) -> str:
    """Translate ``key``; formatting placeholders are ``{name}`` style.

    The host table is consulted first, then any table a plugin registered
    through ``api.register_text()`` (R-322).  An unknown key falls back to the
    key itself, so a missing entry is loud but never crashes.
    """
    entry = _TABLE.get(key)
    if entry is None:
        for table in _PLUGIN_TABLES.values():
            entry = table.get(key)
            if entry is not None:
                break
    if entry is None:
        text = key
    elif _state["lang"] == "zh":
        text = entry[0]
    else:
        text = entry[1]
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError):
            return text
    return text


def register_plugin_table(plugin_id: str, table: dict[str, tuple[str, str]],
                          owner=None) -> None:
    """Register (or replace) a plugin's own ``key -> (zh, en)`` table.

    ``owner`` identifies the loader (a host object).  Two windows may load the
    same plugin, so ``unregister_plugin_table`` only removes the strings once
    *every* owner has released it.
    """
    if not plugin_id or not table:
        return
    key = str(plugin_id)
    owners = _PLUGIN_OWNERS.setdefault(key, [])
    marker = owner if owner is not None else _SHARED_OWNER
    if not any(item is marker for item in owners):
        owners.append(marker)
    _PLUGIN_TABLES[key] = dict(table)


def unregister_plugin_table(plugin_id: str, owner=None) -> None:
    """Drop a plugin's table when the last owner releases it."""
    key = str(plugin_id)
    owners = _PLUGIN_OWNERS.get(key)
    if owners is None:
        _PLUGIN_TABLES.pop(key, None)
        return
    marker = owner if owner is not None else _SHARED_OWNER
    _PLUGIN_OWNERS[key] = [item for item in owners if item is not marker]
    if not _PLUGIN_OWNERS[key]:
        _PLUGIN_OWNERS.pop(key, None)
        _PLUGIN_TABLES.pop(key, None)


def plugin_text_keys(plugin_id: str) -> list[str]:
    """Keys owned by one plugin (used by the decoupling self-test)."""
    return sorted(_PLUGIN_TABLES.get(str(plugin_id), {}))


def plugin_table(plugin_id: str) -> dict[str, tuple[str, str]]:
    """A copy of one plugin's ``key -> (zh, en)`` table (read-only use)."""
    return dict(_PLUGIN_TABLES.get(str(plugin_id), {}))


def bind(setter: Callable[[str], None], key: str, **kwargs) -> Callable[[str], None]:
    """Register ``setter`` so it is re-run on every language switch."""
    _BINDINGS.append((setter, key, dict(kwargs)))
    return setter


def unbind_owner(prefix_widget) -> None:
    """Drop bindings that belong to a destroyed widget."""
    kept = []
    for setter, key, kwargs in _BINDINGS:
        owner = getattr(setter, "__self__", None)
        if owner is not None and owner is prefix_widget:
            continue
        kept.append((setter, key, kwargs))
    _BINDINGS.clear()
    _BINDINGS.extend(kept)


def set_language(lang: str) -> None:
    """Switch language and refresh every bound string."""
    if lang not in LANGS:
        lang = "zh"
    _state["lang"] = lang
    alive: list[tuple[Callable[[str], None], str, dict]] = []
    for setter, key, kwargs in _BINDINGS:
        try:
            setter(tr(key, **kwargs))
            alive.append((setter, key, kwargs))
        except RuntimeError:
            # The C++ widget behind the bound method is gone; drop it.
            continue
    _BINDINGS.clear()
    _BINDINGS.extend(alive)


def apply_language_from(value: str) -> str:
    lang = value if value in LANGS else "zh"
    set_language(lang)
    return lang
