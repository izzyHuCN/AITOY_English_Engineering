# 英文工程进展 · English engineering update

**014 技术复核 · Batch 014 technical update**　[外部只需录音 / Recording only](../START_HERE.md)

新旧录音配对后，两次新录音实验均命中 32/40，旧录音对照分别 30/40 和 28/40，冻结 X1 为 26/40。实测 011 首录回归，两个新模型分别 91/100 和 90/100。40 句来自同一录音场次，两个种子复用同一留出集，仍不代表独立千句成绩。
Both paired treatments reached 32/40, versus controls at 30 and 28, and an initial 26. Prior first-take regression scored 91 and 90 out of 100. Same-session results do not establish generalization to other speakers.

单句 C++ 解码在 200 和 98 两组保留排序结果，PC 估算解码核心含词典等约 160 KB。板端整镜像链接、算子和延迟仍需验证。新增合成质量排查影响训练包，付费试验尚未放行。内部千句训练不等待外部录音。
The single-utterance decoder preserved rankings on both PC sets. Embedded linking, kernels and latency remain open. New quality flags require a clean training package before paid experiments.

## 仓库与版本 · Repository map

本仓库是二代英文版对外的单一技术入口。历史中文、混合云原型、固件归档与早期二代内容保留原权限，未经迁移。旧文档和 content/ 中的问答属此前快照，不要叠加到 corpus/base.csv。
This is the public English engineering hub. Earlier prototypes and restricted archives remain separate. Use the new corpus for collaboration. The existing firmware, computer tools, training examples and source notices retain their historical scope. No public release of personal audio, private checkpoints, keys, device identities or licensed media.

## 产品与技术 · Product and architecture

- 首阶段冻结 1,000 句，880 开场、120 追问，44 主意图加 17 追问意图。节日 312、情绪 335、科普 353。外部扩至 2,000 与内部千句实验并行。长期用相同流程扩至万句。Offline English toy for children. Keep story/music commands separate from the dialogue count. Catalog audit covered 1,500 stories and 150 music tracks. Media is excluded.
- 006–009 修正 CTC 可行性、采样覆盖和静音裁剪。010–011 固定 X1，16 kHz 单声道、40 维特征、两层卷积步幅 2/1、双向 GRU、CTC。整库按标签字符数归一化排序。保持 Nano TTS。Trim only, no padding or DC removal in the baseline. Compare stock INT8 and X1 using identical PCM. Reference text is for scoring only. Raw transcription, exact ID and semantic success are different measurements.
- 012–013 用真实录音分析场次差异。重录后的定向 200 句，X1 首选意图 132，前三 163，现有匹配命中 113，真人最终确认成功未测。原始首次为 127/200。High scores on old takes did not carry over reliably. Simple gain adjustment changed 132 to 131. Unknown-input nominations were 18/50 with the current matcher and 13/50 in an experimental variant. Keep confirmation for acoustic suggestions. Do not play media on silence or ambiguity.
- 对话恢复先听清关键词、核对否定和上文，再澄清或换话题。可以询问是否要听故事或音乐，须明确同意并确认目标后才播放。Future recovery should vary wording, avoid repetition, respect refusal and offer optional stories or music. This is a design target.

## 013 复算 · Re-evaluation

同一音频、无上文、全千句。下表按同意图同回答的首选计数，分母含拒识，未计为产品最终答对。Each column is a resequenced replay of the same audio. Aggregate intent counts only.

| 集合 / Set | X1 | E1 旧数据 / old | E2 混新 / mixed |
|---|---:|---:|---:|
| 同场留出 / within-session development | 26/40 | 29/40 | 30/40 |
| 新录音训练池 / assigned adaptation pool | 106/160 | 111/160 | 124/160 |
| 历史开发 / historical development | 89/98 | 90/98 | 91/98 |
| 首录回归 / first-take regression | 91/100 | 91/100 | 91/100 |

三份权重共 1,194 次回放。留出题的文字和旧遍已见，不是陌生说话人盲测。E2 比 E1 只多一题，访问量 4,200 对 3,400，实际抽到 159/160。另发现两条失败合成录音混入及跨集合按相同题号覆盖的统计问题。E2 is experimental. The protocol needs paired sampling and stricter admission. Deduplicate by audio, split by speaker, score by set + prompt + PCM hash. Published code illustrates the method without private weights.
 
下一步两种子，每步 9 条旧真人、8 条合成、4 条同题新旧配对，200 步，每题配对 5 次。先复核再决定 GPU。个人适配本地进行。产品目标是独立千句首轮意图至少 950，错误回答或错误确认按题去重不超过 10。Final personal targets are ≥950/1000 and ≤10 erroneous actions. Other speakers and out-of-library tests are reported separately.

## 硬件 · Hardware

ESP32-S3-WROOM-1U-N16R8，双核 240 MHz，16 MiB Flash、8 MiB PSRAM。新板录放验证，尚未通过产品固件整链验收。24 kHz 采集到 16 kHz 输入仍需实机验证。PC RTF 约 0.20–0.25，不能外推。INT4 已排除。Flash 方案 A 暂按 3 MiB 应用、10 MiB ASR 评估；不提供烧录指令。
Board bring-up is separate from product acceptance. On PC, rolling CTC blocks of 8/16 preserved the top three on 200/200 recordings. A tracked peak of 37,292 bytes for block 8 excludes the lexicon, some containers and model activations. INT8 kernels, full memory peaks, latency and TTS transitions still need device validation. The old partition B sketch overlapped by 32 KiB and must not be used.
