# 成人真人录音 · Recording with adult volunteers

**不在 GitHub 返还语音。Never upload voices to GitHub.** Use a private, access-controlled channel agreed with the coordinator. The local tool has no upload feature.

## 协调员 · Coordinator

- 面向 5–10 名成年人，以中文为母语的英语使用者为主。自然口音即可。只录自己的声音，不录儿童、旁人或合成声音。Recruit 5–10 consenting adults, primarily Chinese speakers reading English naturally. Record only your own voice.
- 录制前私下说明项目、训练与测试用途、是否允许商用、访问人、保存期限、退出与删除渠道。分别记录同意范围。授权不明时暂停使用，禁止克隆。Privately document purpose, permitted use including any commercial use, access, retention and withdrawal. The startup confirmation does not replace permission records. No voice cloning.
- 冻结同一提交、题库版本和总人数。每人一个编号 S01–S10，禁止同一人跨编号或跨训练与测试。最后一人（8–10 人时最后两人）留作说话人测试。Freeze one commit, corpus fingerprint and roster. Keep the name-to-code mapping private. Reserve the last speaker for testing, or the last two for groups of 8–10. Check previous speaker participation privately.
- 当前版本 recording-2000-v1 固定 2,000 句。共用 200 句，其他每句分给两人，至少一人来自训练组。5 人时每人 920 句，10 人时每人 560 句。分天录，建议每次 25–50 句。All 2,000 prompts are ready for collection. New answers remain under internal review. Keep the original pilot separate. Test speakers do not necessarily read every prompt.
- 录音端只显示需要读的英文，不用写词或回答。追问也按原句读，不补前文。请先分配固定编号，人数或编号变化会改变任务。Read only the English line, including fragments. Do not add context. Changing the group size or speaker number changes assignments.

## 录音者 · Reader

1. Windows 安装 Python 3.10 或更高版本及 Edge/Chrome，下载并解压整个版本，双击 **start.cmd**。也可从仓库根目录执行 `python recording/record.py`。Windows requires Python 3.10+ and a current Edge or Chrome. Unzip the entire repository before launching.
2. 确认授权后输入 YES、总人数和本人数字编号。核对页面版本与协调员一致。服务只监听 127.0.0.1 随机端口。Confirm consent, enter the group size and your number. Verify the version shown. Allow microphone access to the local page.
3. 先试 3 句，回听有无截断、喷麦、背景人声。读英文提示，不读编号、回答。正常语速，不刻意纠正口音。Record the single displayed English line. Keep short pauses at both ends. Listen before accepting. Retry if misread. Avoid music or other voices.
4. 保存后自动下一题，重录记录单独保留。音量过低、明显削波或过短会提醒。关闭窗口后用同一编号、同一版本恢复。Saved attempts keep their own hashes. To resume, relaunch with the same settings. Close the console when finished.
5. 点击 Export ZIP。文件在用户主目录的 AITOY-local 内。ZIP 含录音和 attempts.jsonl，含重录和未采纳尝试。发送前确认同意范围，私下交付最新 ZIP，禁止公开链接。Export after each session. The archive includes retries and rejected recordings. Inspect it before private transfer. Never paste it into an AI chat.

## 接收 · Intake

只读核对版本、匿名编号、split、题号、转写、SHA-256、时长、重试序号。16 kHz mono PCM16 WAV。按 speaker + corpus + id + attempt + PCM 哈希识别记录。训练默认只用 accepted=true，质检失败留作诊断。测试保留首次失败，不以重录替换。Verify actual speech against the prompt, check duplicates and consent, keep all derivatives with the original speaker split. Report accepted, rejected, missing and retried counts separately. Do not publish identifiable per-speaker results.
