# Recording 2000 v1 · 录音版说明

[协作者只需录音](../START_HERE.md)。内部已写好词和句。文件为同一批数据的不同视图，禁止叠加入库。External volunteers only record. The following tables are alternative views, not additive datasets.

| 文件 / File | 范围 / Scope |
|---|---|
| [base.csv](../corpus/base.csv) | V0001–V1000，61 个原意图，原样保留 / unchanged benchmark |
| [words.csv](../corpus/words.csv) | W0001–W0200，200 个词与场景关联，190 个不同锚点词 / word–scene links |
| [additions.csv](../corpus/additions.csv) | V1001–V2000，各意图 5 种说法 / five phrasings per new intent |
| [new_intents.csv](../knowledge/new_intents.csv) | 新增 200 个意图，逐组代表句、回答、编号范围 / compact review sheet |
| [recording_2000.csv](../corpus/recording_2000.csv) | 2,000 条英文问答，261 个意图和 261 种回答 / full recording edition |
| [recording_2000.jsonl](../corpus/recording_2000.jsonl) | 同版机器数据，stage 区分基线与候选 / machine-readable view |

节日新增 100（圣诞 50、万圣 50），生活和情绪新增 450，科普新增 450，其中地理 60。合计分别 412、785、803。新增表达最长 10 词。候选回答中的 {name} 和 {favorite_color} 仅为可替换人设，录音人不读回答。
Added 100 holiday, 450 everyday and emotional, and 450 science lines including 60 geography lines. No new weather or astronomy block. Record prompts only.

词频参考 [FrequencyWords, 2018 English](https://github.com/hermitdave/FrequencyWords/tree/master/content/2018/en) 的英文字幕排名，原始语料取自 OpenSubtitles。200 个关联中 166 个锚点在前 5,000。字幕频率是口语近似指标，不能视为美国儿童实际词频。节日与学科词可按场景价值保留。原库 DF 为覆盖问句数。
Ranks use the 2018 English subtitle list (Hermit Dave / FrequencyWords, OpenSubtitles), a proxy for everyday language. A keyword alone is insufficient for intent classification. See [source repository and data terms](https://github.com/hermitdave/FrequencyWords).

**录音许可与产品审批分开。** 录音器固定校验完整台词表。pending 表示新增回答、来源和产品人设仍待内部复核，允许按录音版本采集问题。部分资料链接是专题索引或风格背景，不能替代逐条事实验证。禁止用新增候选扩展现有千句识别评分分母。用同一人、同一会话与派生家族隔离测试。
The recording release is separate from product approval. Some references are starting points for editorial checks. Do not train on reserved test speakers. Run `python evaluation/check.py` and `python evaluation/test_public.py`. The maintainer-only --final check should remain closed before editorial approval.
