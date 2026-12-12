# PR 审核 · Pull request checklist

> 仅供内部维护。录音同事不提交 PR。Internal only. Recording volunteers should use [Start here](../START_HERE.md).

1. 先与协调员划分 W 或 V 编号区间，使用独立分支，外部无写权限者用 fork。只提交相关 CSV。Reserve ranges, branch or fork, and open a PR against the designated stable base. Never push directly to main.
2. 标出批次、分支基准、改动主题、领域、行数、独立意图、关联词、证据网址。Report the batch, base revision, topic/domain counts, new intents, word references and evidence links.
3. 运行 `python evaluation/check.py`。检查重号、词表引用、上下文、字数、重复问句、答案冲突。人工审核相近表达、事实来源、口语自然度、情绪安全与回答普适性。Automated checks do not verify factual truth, frequency claims or semantic fit. Review each pair aloud and check a counterexample.
4. 指定审核人确认后方可改 approved。词表先于问答。主分支只接受审核通过的 PR。A designated reviewer approves words before dialogue, then merges reviewed changes. The text validator does not enforce GitHub permissions.
5. 确认没有个人录音、声音特征、模型、ZIP、身份资料、私人路径、日志或密钥。Do not post private links, speaker identities, consent records or audio in GitHub, including issues and PRs.
6. 录音前冻结语料版本，协调员核对 2,000 行，再在私下分派编号。Freeze one approved revision and check counts before the full recording round. The external track never blocks in-house work.
