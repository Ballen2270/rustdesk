在仓库根目录用 rustdesk-mcp 环境的 Python 执行 `RUSTDESK_OCR_BACKEND=rapidocr python mcp/skills/replay_cases.py`。默认运行本目录 cases.json。也可以把自己的清单路径作为参数，截图路径相对于清单。失败会打印图片、预期和实际结果，并返回非零退出码。

添加截图后复制同活动的一条记录，填写 `image`、`skill` 和 `expect.state`。`expect` 可以增加识别结果中的字段，例如普通本的 `normal_name` 和剑会的四个 `ready` 值。普通本可用 `card_x` 指定正确“进入”按钮中心的水平比例范围。带标题栏的截图用 `rect` 填游戏内容的左、上、宽、高。可用 `size` 模拟缩放，用 `active` 回放从战斗转到结算或轮末的画面。图片回放只运行本地识别。连续画面的计数和点击确认由活动自己的状态机测试覆盖。
