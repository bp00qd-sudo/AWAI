# AWAI v7.2 低成本微调实验

先用原始 GGUF、表端工具和本地知识库在真表上建立基准。只有模型可以稳定运行且数据有合法训练许可时，才值得投入微调。以下命令从项目根目录执行。脚本默认只预览蒸馏，训练需显式指定 `--train`。项目未附真实训练题、盲题、权重或成绩。

## 本地整理与复核

使用 Python 3.11+。在 `training/data/` 下分别准备 UTF-8 的 `seed.jsonl`、`dev.jsonl` 和 `blind.jsonl`。每行一个对象，字段格式如下。

```json
{"id":"m-001","subject":"math","question":"实数 x 满足 3x+2=11，求 x。","answer":"x=3。两边减 2，再除以 3。"}
```

- 首轮目标 5,000 条。数学 `math`、物理 `physics` 各 1,000，化学 `chemistry`、生物 `biology` 各 800，通用 `general`、工具解读 `tool` 各 700。工具题的题面应包含实际工具输出。工具解读只用于训练，不增加手表模式。
- 按试卷、题源和变式族先分组切分。开发集保留标准答案。独立封存 1,000 道盲题，检查泄漏只读取题号、科目和题面，答案另存。训练源未蒸馏时可省略答案。
- 题号全局唯一。脚本进行 NFKC 规范化、标点去重及字符三元组 Jaccard 相似度 ≥ 0.82 筛查。误报需复核，语义改写仍需人工排查。仅把训练题面发送给教师，切勿上传未授权内容或个人信息。

```powershell
python -m unittest discover -s training
python training/data_pipeline.py check --train training/data/seed.jsonl --dev training/data/dev.jsonl --blind training/data/blind.jsonl
python training/data_pipeline.py distill --train training/data/seed.jsonl --dev training/data/dev.jsonl --blind training/data/blind.jsonl --out training/data/labeled.jsonl --limit 10 --reserve-cny 0 --budget-cny 0
```

上述末行仅预览 10 次请求。已有人工答案时，直接用已标注文件作为 `labeled.jsonl`。需要实际蒸馏时，通过本机环境安全提供 `OPENAI_API_KEY`、`OPENAI_BASE_URL`（HTTPS 接口根路径，通常以 `/v1` 结尾）和 `OPENAI_MODEL`，核查服务商允许蒸馏后追加 `--execute`。请求使用 Chat Completions，输出上限 256 token，不自动重试。输出文件只允许新建，意外中断时先检查已完成行，再单独处理未完成题。

优先使用免费 GPU 和已包含在套餐内的 API 额度。示例的两个零表示预计无新增费用，使用前需核实剩余额度和超额计费规则，避免自动扣费。脚本只检查单次预留金额乘以请求次数是否超过本批预算，实际账单以服务商为准。训练前按科目抽取 10% 向上取整，固定种子 720。核验题意、答案、步骤、守恒、单位、术语及工具输出，审核通过只把对应行 `approved` 改为 `true`。有错则修订原数据，重新抽样并复查同类题。

```powershell
python training/data_pipeline.py sample --train training/data/labeled.jsonl --dev training/data/dev.jsonl --blind training/data/blind.jsonl --out training/data/review.jsonl
python training/data_pipeline.py prepare --train training/data/labeled.jsonl --dev training/data/dev.jsonl --blind training/data/blind.jsonl --reviews training/data/review.jsonl --out training/data/bundle
```

## Colab 50 步验证

只上传脚本和已通过审核的 `bundle`，保留目录结构。先选择 GPU 并检查现有环境。下列命令在 Colab 的终端运行。

```bash
python training/smoke.py --check --verify-model --model qwen35
python -m pip check
```

保留现有 CUDA、PyTorch 和预装 Transformers 5.24+ 环境，**不强制安装 `transformers==5.5.0`**。按检查结果仅在需要时于隔离环境补装缺少或不兼容的包（如 `peft`、`accelerate`、`safetensors`），重启内核后复查。脚本会自动记录 `pip check` 已有冲突、`pip list --format=freeze` 快照、GPU/CUDA/Torch 与代码提交号，并在 50 步训练保存 LoRA 后立即执行 `PeftModel.from_pretrained` 重新加载验证。

```bash
REV=$(python -c 'from huggingface_hub import model_info; print(model_info("Qwen/Qwen2.5-0.5B-Instruct").sha)')
python training/smoke.py --train --model qwen25 --revision "$REV" --length 2048 --bundle training/data/bundle --out training/runs/smoke-01
```

可用 `--model` 切换 `qwen25`、`qwen3`、`qwen35`、`mnn`。数据检查阶段亦可传 `--core <SharedCore DLL/SO>` 对含 `tool_input` 的训练样本执行程序计算交叉复核。

基座为原始指令模型，首次训练会下载对应权重。脚本记录提交、运行配置、数据摘要、50 次单样本更新损失、显存峰值、最多 32 条开发样本前后损失和独立适配器。训练只对回答计算损失，LoRA rank 8、alpha 16，目标 `q_proj` 和 `v_proj`，学习率 0.0001。序列上限默认 2,048 token，按样本实际长度训练。超长样本会报错，避免静默截掉答案。若表端选中其他基座，需要先适配其模板、层名和版本并重新测量。

## 导出可注册的 GGUF

下列命令默认只在本地预览，不读取权重、不发请求、不创建文件。选一种路径，确认输入齐全后在原命令末尾加 `--execute`，输出目录应当尚不存在。

```bash
python training/export_gguf.py --run training/runs/smoke-01 --quant Q4_K_M --out training/runs/q25-q4
python training/export_gguf.py --bf16 build/models/Qwen3.5-0.8B-BF16.gguf --quant IQ3_XS --calibration training/data/bundle --out training/runs/q35-iq3
```

- Qwen2.5 使用该次训练原始提交的本地 Hugging Face 缓存。脚本在 CPU 加载 BF16 基座并安全合并 LoRA，转为 BF16 GGUF，再量化。建议在训练所在环境运行，保留模型缓存和 `run.json`、`result.json`、`adapter/`。
- Qwen3.5 路径从[固定提交的 BF16 文件](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/blob/6ab461498e2023f6e3c1baea90a8f0fe38ab64d0/Qwen3.5-0.8B-BF16.gguf)直接量化，保持张量布局，不合并适配器。文件应为 1,516,744,736 字节，SHA-256 为 `cedf89af31c9041b601fa58303285bc46d99c51baee1b13f5e919626ca526ee5`。已量化的模型不能用作输入。
- 支持 `Q4_K_M`、`Q3_K_M`、`Q3_K_S`、`Q2_K`、`IQ3_M`、`IQ3_XS`。后两种需提供 `--calibration`，其余可选。校准只抽取已审核训练包中的训练样本，最多 512 条。语料至少需 1,024 token，按 512 token 一块计算至多 32 块。校准文本和中间权重保留在输出目录，不要随模型发布。

实际执行需预先准备 C++17 编译器、CMake、Ninja，以及同一提交的干净 llama.cpp 工作树。推荐在 Linux 或 Colab 使用下列准备步骤。若已有源码可用 `--llama` 指定目录。只在独立工作环境中按需补装缺失依赖，保留当前 PyTorch。

```bash
git clone --no-checkout --filter=blob:none https://github.com/ggml-org/llama.cpp.git build/llama-tools
git -C build/llama-tools checkout --detach bbad387cf9a58ed19722e3a14ea7bdf35331f067
python -m pip install ninja 'numpy>=2.2.6' pyyaml tqdm requests sentencepiece protobuf
python build/llama-tools/convert_hf_to_gguf.py --help
```

脚本使用该提交源码编译量化工具。校验最终架构、张量名称与形状、量化类型和文件完整性后生成 `AWAI-*.gguf` 与 `export.json`。只将通过检查的模型复制回 PC。以下注册命令会更新项目模型清单，按实际导出路径选用一条。

```powershell
python models/fetch.py --register training/runs/q25-q4/AWAI-qwen25-Q4_K_M.gguf --family qwen25
python models/fetch.py --register training/runs/q35-iq3/AWAI-qwen35-IQ3_XS.gguf --family qwen35
```

重新构建 engine IPA，按模型清单的原文件名导入 GGUF。导出校验通过后仍需在手表上复测离线加载、时延、中断恢复、可用内存和正确率。

## 决定是否扩大训练

用同一开发集比较未微调和微调两版，保持工具、知识库、量化、上下文及解码参数一致。由人工按同一评分标准记录每题得分，归一化到 0 至 1。每条记录为 `{"id":"dev-m01","subject":"math","before":0.5,"after":1.0}`。

```powershell
python training/compare.py training/data/scores.jsonl
```

只有四科等权平均提升至少 5 个百分点才考虑扩大训练，工具和通用单列，检查是否退化。损失下降不能替代真实配对评分。未过门槛即停止追加投入。冻结候选后仅盲评一次。

## 词表裁剪、多科 LoRA 微调与 Colab Notebook

默认推荐配置为 `Qwen3.5-0.8B`（`--model qwen35`）与 `49,152` 词表（`--target-vocab 49152`），完整协作流程见 [colab_pruned_lora.ipynb](colab_pruned_lora.ipynb)：

```bash
# 1. 预览与执行词表裁剪（默认仅打印计划，加 --execute 写入）
python training/prune_vocab.py --model qwen35 --target-vocab 49152 --llama build/llama-tools --out work/pruned_hf --execute

# 2. 多平台 API 断点续传蒸馏与限速
python training/data_pipeline.py distill --train train.jsonl --dev dev.jsonl --blind blind.jsonl \
  --out work/distilled.jsonl --limit 1000 --budget-cny 10 --reserve-cny 0.01 --resume --rpm 30 --execute

# 3. 基于裁剪后目录 + 160 张知识卡的 imatrix 量化（默认预览）
python training/export_gguf.py --pruned-hf work/pruned_hf --llama build/llama-tools --calibration work/bundle --quant Q4_K_M --out work/gguf_q4 --execute

# 4. 四科 LoRA 训练（Qwen3.5 仅微调非融合层，加 --train 执行）
python training/train_subject_lora.py --model qwen35 --base-dir work/pruned_hf --bundle work/bundle --subject all --steps 50 --include-tool --out work/lora_runs --train

# 5. 导出 GGUF 动态 LoRA 与 adapters.json（校验与基座张量尺寸匹配）
python training/export_lora.py --base-hf work/pruned_hf --base-gguf work/gguf_q4/AWAI-qwen35-pruned-Q4_K_M.gguf \
  --run-root work/lora_runs --llama build/llama-tools --out work/lora_gguf --execute
```
