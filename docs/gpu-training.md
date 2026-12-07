# GPU 训练与模型归档

## 两次训练

- 旧 8000 批次使用 OCSC 儿童语料，保留本地下载的 `model_8000.pt` 与各次 MMRT 候选。旧文件名的 int4 标记需按算子实际格式核验。
- 混合批次从 NVIDIA Citrinet-256 基座重新训练。项目回执记录 OCSC 26,099 条和 LibriSpeech 成人 1,519 条，配比 0.6/0.4，batch 24、学习率 3e-5、seed 20261206。正式比较的检查点为 step 5500，同时保留量化输出与权重布局。
- GPU 实例曾保留过部分未下载的候选检查点；现有文件数量以大文件清单、可恢复源和实际上传回执为准。

## 输入数据与恢复

- [LibriSpeech 官方训练和验证数据](https://www.openslr.org/12/) 使用 CC BY 4.0。工程选择的 train-clean-5 和 dev-clean-2 子集另有清单和原档校验，并可通过工程备份取得。
- [Ohio Child Speech Corpus](https://talkbank.org/childes/access/Eng-NA/OCSC.html) 的 26,099 训练条来自 63 人，另有 3,150 条开发集和 2,713 条封存测试集。跑新训练时按已有说话人划分、音频格式和源文件身份重建。TalkBank 要求其媒体重分发先获贡献者许可，因此原始儿童录音和含原声的 GPU 混合语料包通过官方渠道取得。 [TalkBank 使用规则](https://talkbank.org/0share/rules.html)
- 历次模型、主机 DLL、固件和卡媒体可在工程资产归档中查找。权重若对应受限语料，沿用原许可边界。

源码与表：[混合训练](../training/finetune_mixed.py)、[基座修订](../training/base-model.json)、[模型布局](../training/mixed-model-layout.json)、[模型来源表](technology-sources.md)。

