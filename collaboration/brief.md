# 词 → 场景 → 意图 → 回答 · Words → scenes → intents → answers

> 内部编辑历史规范，1,000 条扩充已完成。外部人员只需按 [录音指南](../START_HERE.md) 操作。Internal authoring reference only. Volunteers record existing lines.

面向美国 6–9 岁儿童，兼顾其他英语地区。扩充 **1,000 条**，使用户说法总数达到 **2,000**。同义表达可以共用回答，但应增加真正不同的意图。目标约 150–250 个总意图，质量优先。
Write US English children aged 6–9 can say naturally, understandable across English-speaking regions. Add 1,000 utterances to the frozen 1,000. Aim for roughly 150–250 total intents. Reuse an answer only when it works for each wording.

| topic | 原有 / Base | 建议新增 / Suggested | 优先场景 · Priorities |
|---|---:|---:|---|
| holiday | 312 | 100 | Christmas and Halloween only · 礼物、装饰、装扮、讨糖、家庭活动 |
| life | 335 | 450 | Greetings, family, friends, school, play, bedtime, feelings, comfort, sharing, jokes, riddles · 问候、日常、情绪、鼓励、小游戏 |
| science | 353 | 450 | Animals, plants, body, food, sound, light, materials, forces, transport, technology, ecology, math, geography · 动植物、身体、食物、声光、材料、力、交通、科技、环保、数学、地理 |

科普优先补海陆、山川、地图和方向等地理概念，控制天气和天文占比。历史、人文暂缓。三个配额是建议，偏离须说明。Avoid more weather and astronomy clusters. Include geography such as maps, rivers and landforms. Defer history and humanities. Explain any quota changes.

## 第一步，扩词 · 1. Vocabulary

- [全词频](../knowledge/frequency.csv) 由问题文本生成，questions 是覆盖的问句数，occurrences 是总出现次数。仅统计英文提问，小写、去撇号，不合并词形。例：christmas 141 问，halloween 89 问，feel 65 问。These are product counts, not population estimates. Contractions lose apostrophes in counts only.
- [主题高频词](../knowledge/topics.csv)、[功能词](../knowledge/function.csv)、[关键短语](../knowledge/phrases.csv) 是历史分组筛选结果，df 按所属行范围阅读，emotion 对应 life。用例句编号回查原文。Check example IDs against the base; historical topic lists use emotion for life. Function words alone cannot select an answer.
- [意图图谱](../knowledge/intents.jsonl) 每行列 parent、ids、answer 及该意图内至少两问出现的词。示例路径 life → friend → taking turns → “Can I play too?” → 回应孩子如何加入游戏。区分 “I'm sad” 和 “My friend is sad”。Graph keywords are lexical leads, including function words. Check speaker, negation and context before assigning intent.
- 用可信的英语口语频率表或自然对话语料查词及搭配，记可查 URL、版本、口径、排名或实证例句。再说明儿童实际场景、与产品原点的距离和缺口。无证据不编数字。新词可以在现库出现零次。For each word document spoken-use evidence, the child's situation and a missing product need. Give a verifiable source and scope. A theme-specific term can be justified even if less common overall.
- [words.csv](../corpus/words.csv) 每行 W0001 起，domain 为细领域，parent_word 是已有邻近词，source 填证据网址。先交词表，审核人改 approved。Reserve non-overlapping IDs with the coordinator. Submit pending rows first.

## 第二步，写短句 · 2. Add turns

在 [additions.csv](../corpus/additions.csv) 用 V1001–V2000。word_ids 用竖线连接。一个 intent 对应同一个主题、上文和回答。独立句 parent 为空，追问 parent 填已知开场意图编号。不要依靠前一行顺序。Use stable intent IDs. New IDs may use EM-101, SC-101, CH-101 or HW-101. Only link an existing intent if its reply fits exactly. Follow-ups require an explicit parent intent.

- 短表达 1–4 词，日常 3–7，科普 4–9，最多 12。回答优先 6–14 词，简单直接，适合朗读。允许 “So scary!”、“Why?” 等自然片段，后者必须写清上文。Short fragments are welcome. Give a complete spoken reply, no stage directions.
- 不靠替换冠词、标点或同义词堆数量。每行至少补一个场景、常见说法或必要对比。Do not pad the count with cosmetic variants. Check whether the same answer still fits a nearby negative or opposite question.
- 人设用 {name}、{favorite_color} 等可替换占位符，仅放回答中。不要固定个人身份。Use replaceable persona fields in answers only. For feelings, acknowledge first, then invite a small choice. Avoid promises or diagnoses.
- 事实题给可靠原始网页，自己改写，禁止复制受限文本或角色台词。[已有来源](../knowledge/sources.md)。For factual turns cite a reliable direct page in source and write original wording. For original non-factual life turns use original.
- 旧库疑点只进 [建议表](../corpus/suggestions.csv)。Existing rows stay immutable.

| 仅供风格参考 · Style only | Answer |
|---|---|
| Can I play too? | Try asking, “Can I join the next round?” |
| I miss my friend. | Missing a friend can hurt. Want to draw them a picture? |
| What's an island? | An island is land with water all around it. |
| What's your name? | I'm {name}. What should I call you? |

这些例子未计入扩充，提交前查重核实。Examples are not approved additions.
