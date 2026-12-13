# AWAI 表端模型和基准

下列命令从项目根目录运行，使用 Python 3.11 或以上版本及标准库。IPA 中含模型清单和短题测试集。权重通过伴侣 App 或局域网单独传输。推理过程不使用网络。

## 获取与导入

```powershell
python models/fetch.py
python models/fetch.py qwen25
python -m unittest discover -s models -v
```

首次下载会联网访问 Hugging Face 的固定版本。下载到 `build/models/`，校验文件长度及完整 SHA-256 后才会发布成 GGUF。连接中断时可重跑同一命令续传。本机已有同名文件但校验失败时，先核对文件再另行保存，脚本不会覆盖它。

| ID | 文本权重 | 文件大小 | 说明 |
|---|---|---:|---|
| `qwen25` | [Qwen2.5 0.5B Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF) | 491.4 MB | 固定性能基线 |
| `mnn` | [MNN Pocket 0.3B Q4_1](https://huggingface.co/taobao-mnn/MNN-Pocket-0.3B-GGUF) | 191.9 MB | 量化感知训练版本，适合先试小模型 |
| `qwen3` | [Qwen3 0.6B Q4_K_M](https://huggingface.co/unsloth/Qwen3-0.6B-GGUF) | 396.7 MB | 支持深思，上下文最多 1024 |
| `qwen35-q3` | [Qwen3.5 0.8B Q3_K_M](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF) | 470.2 MB | 支持深思 |
| `qwen35-q4` | [Qwen3.5 0.8B Q4_K_M](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF) | 532.5 MB | 支持深思 |

保留模型原始文件名。将下载好的 GGUF 交给 iPhone 伴侣 App 传输，或使用项目局域网分发工具。表端将模型存入应用容器的 `Application Support/Models/`。安装 engine 版 AWAI 后进入「离线问答」，模型列表按清单名称与文件大小过滤，每次重新加载还要流式验证 SHA-256。建议每次只试一款，先完成首次加载并核对热状态，再增加上下文。

## 个人问答

- 在数学、物理、化学、生物和通用之间切换时保留同一模型。每个模式单独保存最近一轮对话，提问和回答各保留前 90 个字符。四科可开关「知识补充」。上下文过长时可点「清空本模式」重试。
- 计算中可先暂停，再从顶部切换模式。五个模式各有一个暂停位置，切换后仍可返回原模式继续。选项中的「暂停」标记表示该模式存在未完成的题目。「放弃本题」只清除当前模式的进度和上下文。
- 快答默认上下文 1024，最多生成 96 token，解码每 20 秒暂停。深思每段 60 秒，可继续或点「现在作答」。Qwen3.5 的深思默认 2048，先用 F16 KV。接近上下文上限时会结束思考，至少保留 128 token 供最终回答。计时可能因当前微批次而略有超出。
- 四科可另选「提取并计算」。模型以固定 GBNF 语法给出单个运算，独立计算器再核对并执行。支持算式和实数方程、合外力、电流、动能、方程式配平、摩尔质量及单基因杂交。语法约束只能限制格式。请对照显示的提取式检查数值、单位、符号与题意，必要时用「学科工具」手动输入。
- 低可用内存时停止计算。温度为 serious 时降为单线程，critical 时暂停。切出前台后不启动新微批次。问答会逐段持久化提示词、生成 token 和已显示内容，完成或「放弃本题」时清除。到达分段时限且余量足够时还会尝试保存序列快照。若没有可用快照，则重新预填充。采样模式恢复后随机序列会变化，后续文字可能不同。
- 若安装时覆盖或移除 App，请事先保留 Windows 端的模型和已导出记录。聊天进度只存在表端；聊天日志记录性能指标，基准日志另含答案和参考答案。

## 40 题性能测试

先导出之前的测试日志。断开蓝牙、Wi-Fi 和蜂窝网络，保持手表未充电。选定模型后设为 512 上下文、2 线程、F16，再点「基准测试 · 40 题」。每次启动都会新建一个运行编号，从第 1 题开始。请保持前台，切出、极高温度或主动中止都可能中断本轮。

1. 前 10 题关闭前缀复用，之后 20 道短题与 10 道中题按固定顺序混排。短题输入不超过 128 token，输出最多 96 token。中题输入 129–320 token，输出最多 160 token。实际长度由模型分词器在表上计算。
2. 全部 40 题均使用统一中文提示和贪心解码，不附加知识、历史或工具。加载后使用同一个上下文。引擎逐题核对 token 前缀，无法部分回退的递归状态会退回冷预填充。核查 `cached`、`expected_warm`、`length_ok` 和 `available_min`，如有未命中、输入长度错误、线程降级或异常中断应单列。
3. 时延从每题自动提交开始算到主线程收到完整回答，首题包括校验及模型加载。30 个短题样本中第 27 个有序值为 P90。空答、截断、超时排在完整回答之后。回到「真机测试」封存日志，恢复连接后导出，使用以下命令核验当前轮的文件。另行核对设备诊断报告及参考答案。

```powershell
python tools/verify_exports.py exports/RUN_SEQUENCE.jsonl --benchmark
```

通过文件完整性和 P90 核验仅能说明这轮的记录及速度满足对应条件。该套题用于观察运行特征，无法据此宣称高考成功率。真机内存峰值、热状态、连续稳定性、前缀命中和中断恢复均需实测。

## 自有模型

在可信的 PC 环境中完成合并及量化，确保文本 GGUF v3 与所选模型家族的分词器和聊天模板兼容。指定新文件名后运行以下命令。

```powershell
python models/fetch.py --register build/models/my-q4.gguf --family qwen25 --name "个人模型 Q4"
python -m unittest discover -s models -v
```

命令更新 `models/manifest.json`，不复制或上传权重。可选家族为 `qwen25`、`qwen3`、`qwen35`、`mnn`。注册只检验 GGUF 文件头、大小、摘要及命名，实际可加载性须用相同版本引擎验证。将更新后的清单纳入重新构建的 engine IPA，安装后再导入原文件并复跑真机测试。

## 可选学科 LoRA

「学科 LoRA」默认关闭。项目不附带已经训练好的学科适配器。使用前要准备与所选基础模型同源且分词器、架构兼容的标准 LoRA GGUF，当前不支持 aLoRA 或原始 safetensors。可以在电脑或 Colab 用固定版本 llama.cpp 的 `convert_lora_to_gguf.py` 转换 PEFT 目录。以下示例使用 Qwen2.5 0.5B，路径替换成自己的已训练目录和匹配的原始基座目录。

```powershell
python llama.cpp/convert_lora_to_gguf.py --base local-qwen25 --outfile build/models/math-v1.gguf --outtype f16 my-math-peft
python models/adapters.py --adapter qwen25 math build/models/math-v1.gguf 1.0
```

1. 第二条命令生成 `build/models/adapters.json`。可重复指定 `--adapter`，每一项依次为清单中的基础模型 ID、学科（`math`、`physics`、`chemistry`、`biology`）、适配器文件名和非零缩放系数。每个基础模型和学科只选一个文件。更新时保存旧清单后使用 `--output build/v2/adapters.json` 输出完整新清单。
2. 用 iPhone 传输基础模型、适配器 GGUF，最后传输 `adapters.json`。原有 IPA 已内置相应基础模型的清单项时无需重新编译。适配器最多 128 MiB，表端还要求加载前可用内存至少为 72 MiB 加两倍文件大小。
3. 在「离线问答」选定科目和模型，打开「学科 LoRA」。手表从 `Application Support/Resources/adapters.json` 匹配 `base_sha256` 和 `subject`，从 `Application Support/Models/` 取出 `filename`，流式核对 `sha256` 后按 `scale` 加载。清单是 UTF-8 JSON 数组，最多 64 KiB。文件或配置不匹配时，新题使用基础模型并提示。
4. 切换学科时会解绑并清理缓存。通用模式、受约束工具提取和 40 题性能测试固定使用基础模型。续答会复验原适配器身份与缩放系数。原文件缺失或已变更时，可恢复原文件继续，或选「用基础模型重答」从原问题重新开始。
5. `Engine/test_pipeline.py` 为 MNN 临时生成一对秩为 1 的合成张量，测试加载、生成、解绑及恢复基础模型。该检查仅验证运行路径。分别在开发集和真表上评估学科效果、内存与切换耗时。

## 裁剪底座与四科动态 LoRA

使用 `training/prune_vocab.py` 与 `training/export_gguf.py` 生成的 `AWAI-qwen35-pruned-*.gguf` 保留完整 256 字节回退与 BPE merge 闭包，并剔除视觉权重。
使用 `training/export_lora.py` 导出的分科 `*-lora-f16.gguf` 与 `adapters.json` 可通过 `benchmarks/evaluate.py --lora <path>` 或 Watch 端 `Engine` 动态切换与校验。
