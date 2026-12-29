---
name: rustdesk-tayin
description: 在 PC1、PC3 双队副本和捉鬼期间识别拓印弹窗，按当前字形、笔数和完成度尝试拓印。
---

# 拓印

在仓库根目录使用 RustDesk MCP 的 Python。用照片回放时传入单个游戏画面。日常开始后将运行目录传给 --run，目录内需有本轮 pc1-all.json 和 pc3-all.json。只与使用共享输入锁的副本和捉鬼进程同时运行。

```sh
python mcp/skills/rustdesk-tayin/scripts/tayin.py --image "$photo"
python mcp/skills/rustdesk-tayin/scripts/test_tayin.py "$photo"
python mcp/skills/rustdesk-tayin/scripts/tayin.py --run /private/tmp/daily25-run
```

默认观察。获准尝试时在启动命令加 --execute。配置示例见 [布局](example.json)，实际运行使用当次扫描。检测到弹窗后以设备输入锁复核板框与数字。需要支持 `drag_path` 的 MCP 和 bridge，旧版本拒绝多点输入。正式执行还需要活动框架的 `supervision` 与 `incidents` 模块。

对首帧字形提取中心线，优先每个连通区域按下一次，分叉处可沿原路折返，转角、起笔和收笔减速。仅在字形内连接补涂路线，模拟目标约 68%，中心线会完整走完。超过桥接单次点数或移动步数限制时拆笔。每笔复核剩余笔数减一，异常时额外读取一帧，不重发拖动。同一张纸不重复完全相同的路径。主笔完成后低于 60% 才补涂，达到 60% 且无明显漏笔或已无剩余笔数时尝试提交一次；提交后等待上传、服务器回应及面板消失。未达标且笔数耗尽、剩余失败机会大于一次时最多换纸一次；只剩一次失败机会时停止自动拖笔。每次弹窗只接手一次，处理失败时保留锁等待复核，直至连续两帧确认两处视觉锚点和文字均不再显示拓印。后续同窗出现新的弹窗时记录新的尝试。

在运行目录创建 tayin/STOP 或 STOP-ALL 停止。退队时退出。查看 tayin/scan-status.json 核对两台设备最近一次巡查时间、窗口数与候选，查看 tayin/设备-窗口 内的截图、events.jsonl 和 result.json。panel_gone_check_result 需要核对任务是否继续。出现 review 或识别不稳时人工检查。验证范围见 [验证记录](VALIDATION.md)。


新版框架默认使用 Apple Vision，引擎异常或未确认完整标签时回退 RapidOCRLite。旧版框架缺少后端参数时默认使用 RapidOCR。

## 主动异常上报及拓印恢复

正式 `--execute` 启动后自动监视本次运行状态，异常主动上报并调度 Codex 辅助修复。普通活动截图同步检测拓印并复用拓印 solver；失败时保留截图、笔画记录和未确认动作，停止受影响 worker 后辅助复核。观察模式不触发辅助操作。统一规则、已有进程接入及日志见 [统一启动](../STARTUP.md#主动异常上报及拓印恢复)。
