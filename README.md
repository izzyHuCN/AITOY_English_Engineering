# AITOY 二代英文玩偶

这是离线英文样机的研发交接资料。设备支持故事和音乐播放，正在验证语音点播及圣诞、万圣、科普和情绪陪伴。
目标市场为英语地区，产品面向 3–9 岁儿童。现有样机测试以 6–9 岁为主。

- [一页项目介绍](docs/project-introduction.pdf)
- [项目状态与时间线](docs/project-status.md)
- [存储、运行内存与固件](docs/storage.md)
- [识别模型对照与验收](docs/speech.md)
- [对话内容与兜底行为](docs/dialogue.md)
- [电脑端 Python 测试界面](docs/computer-testing.md) 和 [板端候选源码](firmware/)
- [技术来源、固定版本及依赖](docs/technology-sources.md)

这里提供可供评审的工程源码和对话内容。构建需补齐 ESP-IDF、原版上游依赖及项目授权的模型和媒体资源。代码用于技术研究和评审，第三方依赖仍按各自许可处理。

## 实现与训练

- [ASR 架构、关键词、打分、判中和兜底](docs/architecture.md)
- [GPU 训练、数据与模型](docs/gpu-training.md)
- [实卡读卡器校验回执](docs/card-verification.json)
- [最新硬件工程](hardware/zuixinAI机芯_2026-12-07.epro2)
- [第三方许可文件](third-party/NOTICE.md)
