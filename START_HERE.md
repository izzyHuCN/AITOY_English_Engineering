# 本轮同事只负责录音 · Recording only

**词表和英文台词已经写好，无需再找人扩词、编写问答或提交 PR。**
All lines are ready. Your only task is to organize and return natural voice recordings privately.

1. 协调员先确定 5–10 名同意参与的成人，给每人一个不同的数字编号，所有人使用相同总人数。Choose one fixed group of 5–10 consenting adults and assign each one a distinct number. Natural Chinese-accented English is welcome.
2. [下载完整 ZIP](https://github.com/izzyHuCN/AITOY_English_Engineering/archive/refs/heads/collab/english-2000.zip)，解压。Windows 安装 Python 3.10+ 和 Edge 或 Chrome。双击 **recording/start.cmd**。Download and unzip the whole project. Launch the file above. No GitHub account is needed for recording.
3. 阅读[知情说明和操作步骤](recording/README.md)，确认本人授权后输入 YES、总人数和编号。核对页面版本 **f328a3cfd0c9**。Confirm permission, group size and assigned number. Check the fingerprint before starting.
4. 先试三句回听，再按自然语速读页面上的英文。只读问题或表达，不读回复、编号和任务说明。可按每组 25–50 句分天录。Read only the displayed line. Try three first. Listen back and save. Resume another day with the same number and version.
5. 用 Export ZIP 导出，私下发送给协调员。不要发到公开仓库、AI 聊天、Issue 或 PR。Export the ZIP from your home folder under AITOY-local and transfer it privately. The latest ZIP includes earlier saved takes.

| 人数 / Speakers | 每人句数 / Per person | 独立测试编号 / Held-out speakers |
|---|---:|---|
| 5 | 920 | 5 |
| 6 | 800 | 6 |
| 7 | 714–715 | 7 |
| 8 | 650 | 7–8 |
| 9 | 600 | 8–9 |
| 10 | 560 | 9–10 |

全员共同读 200 句，其他 1,800 句由两人交叉朗读。人数中途变动请联系协调员，不要自行重编号。Each reader gets 200 shared lines plus a balanced selection. Contact the coordinator before changing the roster.

## 查看文本 · Browse the script

[完整 2,000 句 CSV](corpus/recording_2000.csv) · [JSONL](corpus/recording_2000.jsonl) · [新增 200 个意图速览](knowledge/new_intents.csv) · [录音版本说明](project/recording-release.md)

外部录音和内部千句训练并行。新增问答进入录音候选版，产品回答与商用许可由内部另行审查。The recording edition does not replace the internal benchmark or grant commercial rights.
