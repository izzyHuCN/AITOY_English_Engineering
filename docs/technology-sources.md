# 技术出处与复现入口

项目为 ESP32-S3 英文离线样机。公开仓库包含研发资料和示例代码，实际模型、固件和卡包以归档资产清单及各自许可为准。

## 项目实际使用

| 模块 | 来源与固定版本 | 项目用途 |
| --- | --- | --- |
| ASR 运行时及 MMRT | [BabyTalk 原仓库](https://github.com/tlack/babytalk)、[固定源码包](https://codeload.github.com/tlack/babytalk/zip/25c9a73b1d54a48b649b781572ac37fdad761d80) | 固定 `25c9a73b1d54a48b649b781572ac37fdad761d80`。电脑端原生 DLL、板端 C 接口、CTC 转写及模型映射。源码包 SHA-256 见 [acquire.py](../computer/acquire.py)。 |
| TTS、发音、nano 音色 | [sanoTTS 原仓库](https://github.com/Ampixa/sanoTTS)、[固定源码包](https://codeload.github.com/Ampixa/sanoTTS/zip/18e26b2b365bff41d211e516b0760021451438f1)、[模型卡](https://huggingface.co/ampixa/sanoTTS) | 固定 `18e26b2b365bff41d211e516b0760021451438f1`。主线初始使用 `en_us_e12nano`，后续有 heartnano 候选。项目文档分开记录两者。 |
| ASR 训练基座 | [NVIDIA Citrinet-256 模型卡](https://huggingface.co/nvidia/stt_en_citrinet_256_ls)、[固定基座权重](https://huggingface.co/nvidia/stt_en_citrinet_256_ls/resolve/c7cdacff0262bbb2a17771d20ec9f9f3b5cff6ed/stt_en_citrinet_256_ls.nemo)、[NeMo](https://github.com/NVIDIA/NeMo) | 基座修订 `c7cdacff0262bbb2a17771d20ec9f9f3b5cff6ed`。文件 36,693,216 字节，SHA-256 `a00c8fb75a2bcc37271275293bce950863e4e069d43f6cf193d42fcf605aa21c`。 |
| 量化与导出 | [ESP-PPQ](https://github.com/espressif/esp-ppq)、[ONNX](https://onnx.ai/)、[PyTorch](https://pytorch.org/) | NeMo 权重转 ONNX，量化后转 MMRT。具体候选与输出大小见 [识别数据](speech.md)。旧批次有文件名标 int4、算子实际为 int8 的情况。 |
| 端侧工具链 | [ESP-IDF 5.5.5](https://docs.espressif.com/projects/esp-idf/en/v5.5.5/esp32s3/)、[ESP-IDF I²S](https://docs.espressif.com/projects/esp-idf/en/v5.5.5/esp32s3/api-reference/peripherals/i2s.html)、[分区表](https://docs.espressif.com/projects/esp-idf/en/v5.5.5/esp32s3/api-guides/partition-tables.html)、[esptool](https://github.com/espressif/esptool)、[ESP codec dev](https://components.espressif.com/components/espressif/esp_codec_dev) | 构建、读卡、I²S/ES8311 录放和 Flash 分区。以候选工程的 `idf_component.yml` 和分区表为准。 |
| Windows 电脑样机 | [Python Tkinter](https://docs.python.org/3/library/tkinter.html)、[llvm-mingw](https://github.com/mstorsjo/llvm-mingw/releases/tag/20261104)、[FFmpeg](https://ffmpeg.org/) | Tkinter 界面及 PowerShell 启动器，C/DLL 用固定 LLVM 构建，音频批处理用 FFmpeg。界面入口见 [电脑端说明](computer-testing.md)。 |
| G2P 与发音数据 | [Misaki](https://github.com/hexgrad/misaki)、[CMU Pronouncing Dictionary](https://github.com/cmusphinx/cmudict) | 相关发音资料按卡包和上游许可保存。真实板端合成继续用项目固定 nano 运行链。 |
| 英文训练语料 | [Ohio Child Speech Corpus（CHILDES）](https://talkbank.org/childes/access/Eng-NA/OCSC.html)、[LibriSpeech（OpenSLR 12）](https://www.openslr.org/12/)、[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)、[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | OCSC 与 LibriSpeech 用于训练和评测分组，儿童研究用数据存在非商业条款。音频从各官方渠道按许可取得。 |
| 节日、科普和故事资料 | [LOC 万圣节](https://guides.loc.gov/halloween/)、[LOC 10 月 31 日](https://www.loc.gov/item/today-in-history/october-31/)、[V&A 圣诞传统](https://www.vam.ac.uk/articles/victorian-christmas-traditions)、[NASA 蓝天](https://spaceplace.nasa.gov/blue-sky/en/)、[NASA 季节](https://spaceplace.nasa.gov/seasons/en/)、[Project Gutenberg](https://www.gutenberg.org/) | 节日和常识短答有来源。同一故事不同译本和录音分别看来源与权利。完整内部卡保留逐条来源、授权注记和文件校验清单。 |

## 做过技术调研的替代项

这些项目用于方案比较。现役模型输入、Flash 布局和测试指标以当前工程为准。

- [Oído v2 固定说明](https://github.com/lokutor-ai/oido/blob/c8d60325ba8bffd4bad65a9ac63c713ee64d1aae/README.md) 与 [Ito 固定端侧前端](https://github.com/lokutor-ai/ito/blob/d7c27659dbc5ace2f338b18e0db5fb88fd8ba838/esp32/FRONTEND.md)
- [Conformer-STT-S3](https://github.com/lspr98/conformer-stt-s3) 与 [NVIDIA Conformer CTC Small](https://huggingface.co/nvidia/stt_en_conformer_ctc_small)
- [Ivy／esp_ai 内存预算](https://github.com/iamankushpandit/esp_ai/blob/35b2b77088a511a9fdaf3ee5f06ac7ed7bd069cc/docs/MEMORY_BUDGET.md)、[Whistle-ESP32](https://github.com/andrisgauracs/whistle-esp32)、[PicoTTS ESP-IDF](https://github.com/DiUS/esp-picotts)、[Leokani ESP-IDF](https://github.com/Milliwatt-Labs/leokani-esp-idf)
- [Espressif MultiNet](https://docs.espressif.com/projects/esp-sr/en/latest/esp32s3/speech_command_recognition/README.html) 用于少量固定控制命令的对照。

