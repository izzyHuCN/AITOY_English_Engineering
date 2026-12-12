# 从 1,000 到 2,000 · From 1,000 to 2,000

**先选词，再写句，最后录音。Choose words, write short turns, then record.**

这是离线英文玩偶的外部协作线。先读 [技术与实验记录](project/status.md)。内部仍按冻结千句独立推进，不依赖外部交付；外部结果须独立验收。
This optional contribution runs alongside the frozen 1,000-prompt ASR program. The internal team continues independently. Review precedes integration.

| 角色 · Role | 第一步 · Start | 交付 · Deliver |
|---|---|---|
| 内容负责人 · Editor | [高频词](knowledge/frequency.csv) → [主题词](knowledge/topics.csv) → [意图图谱](knowledge/intents.jsonl) | [候选词](corpus/words.csv) 和 [新增问答](corpus/additions.csv)，分两个 PR · two PRs |
| 技术同事或 AI · Engineer / agent | [AGENTS](AGENTS.md) → [扩充规则](collaboration/brief.md) | 校验结果、差异和待审事项 · validation, diff and review notes |
| 录音协调员 · Coordinator | [录音说明](recording/README.md) | 私下返还匿名 ZIP · private handoff only |
| 审核人 · Reviewer | [基准 CSV](corpus/base.csv) 或 [JSONL](corpus/base.jsonl) | 核对词频证据、意图、回答、许可和语音质量 · review evidence, intent, answers, rights and quality |

## 交付顺序 · Handoff

1. 下载本分支 ZIP 并解压，或从本分支建立个人工作分支。主干合并后从 main 开始。不要修改现有 V0001–V1000。Download this branch or create a working branch from it. Once merged, start from main. Keep the first 1,000 IDs immutable.
2. 先试做 20 个词，审核后写 30 条问答，确认风格再分批扩至新增 1,000 条。Start with 20 words, then 30 turns after review. Scale only once the style is accepted.
3. 使用 Python 3.10+ 运行下列命令，无需 GPU、依赖安装或密钥。Run from the repository root with Python 3.10+. No packages, GPU or credentials needed.

```sh
python evaluation/check.py
python evaluation/test_public.py
```

4. 仅提交词表、文本和审核说明。对照 [PR 清单](collaboration/review.md)。全部新问答批准后才运行 `python evaluation/check.py --final`。Commit text and review notes only. Use the checklist. Run the final check only when all additions are approved.
5. 固定提交和人数后统一发录音任务。仅技术试录可使用当前千句。Freeze one commit and one roster for the recording campaign. Use the current 1,000 for a pilot only.

**版本边界 · Scope**　旧版 content/、training/、computer/、firmware/ 和 docs/ 保留研究历史。协作只认 corpus/base.csv。Do not concatenate legacy data or treat archived hardware notes as current deployment instructions.
