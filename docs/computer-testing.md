# 电脑端 Python 测试界面

- [holiday_app.py](../computer/holiday_app.py) 是节日样机 GUI，配合 [ui_interaction.py](../computer/ui_interaction.py) 与 [holiday_runtime.py](../computer/holiday_runtime.py) 处理按键和运行时状态。
- [run.ps1](../computer/run.ps1) 是历史 Windows 启动入口，支持圣诞/万圣选择及日志选项。界面早期实验另见 [demo.py](../computer/demo.py)。
- [软件引擎接口](../computer/engines.py) 和 [语音前处理](../computer/speech_pipeline.py) 用于对照 host ASR、实时 TTS 及 Windows 端音频路径。
- 还原历史界面需要与版本匹配的 014 或历史卡包、构建产物与模型。请按 [技术来源](technology-sources.md) 固定依赖，用原有测试入口复跑。研发使用从代码与数据独立备份恢复的副本，不改历史冻结。

