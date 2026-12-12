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
python -m unittest discover -s training -p test_training.py
python training/data_pipeline.py check --train training/data/seed.jsonl --dev training/data/dev.jsonl --blind training/data/blind.jsonl
python training/data_pipeline.py distill --train training/data/seed.jsonl --dev training/data/dev.jsonl --blind training/data/blind.jsonl --out training/data/labeled.jsonl --limit 10 --reserve-cny 0.10 --budget-cny 1
```

上述末行仅预览 10 次请求。已有人工答案时，直接用已标注文件作为 `labeled.jsonl`。需要实际蒸馏时，通过本机环境安全提供 `OPENAI_API_KEY`、`OPENAI_BASE_URL`（HTTPS 接口根路径，通常以 `/v1` 结尾）和 `OPENAI_MODEL`，核查服务商允许蒸馏后追加 `--execute`。请求使用 Chat Completions，输出上限 256 token，不自动重试。输出文件只允许新建，意外中断时先检查已完成行，再单独处理未完成题。

预算示例不代表服务商报价。单次预留金额由用户按真实计价填写，脚本只限制本次预估费用。各批次和租卡合计上限 100 元，需在服务商侧限制可用余额，并根据账单扣除已支出金额。训练前按科目抽取 10% 向上取整，固定种子 720。核验题意、答案、步骤、守恒、单位、术语及工具输出，审核通过只把对应行 `approved` 改为 `true`。有错则修订原数据，重新抽样并复查同类题。

```powershell
python training/data_pipeline.py sample --train training/data/labeled.jsonl --dev training/data/dev.jsonl --blind training/data/blind.jsonl --out training/data/review.jsonl
python training/data_pipeline.py prepare --train training/data/labeled.jsonl --dev training/data/dev.jsonl --blind training/data/blind.jsonl --reviews training/data/review.jsonl --out training/data/bundle
```

## Colab 50 步验证

只上传脚本和已通过审核的 `bundle`，保留目录结构。先选择 GPU 并检查现有环境。下列命令在 Colab 的终端运行。

```bash
python training/smoke.py --check
python -m pip check
```

保留现有 CUDA 和 PyTorch。按检查结果仅补装缺少或不兼容的包，例如 `python -m pip install 'transformers>=5.24,<6' peft accelerate safetensors`，重启内核后复查。脚本在通过检查后先用 `pip list --format=freeze` 固化环境，再加载模型。若租卡未配好 GPU 就停止实例。

```bash
REV=$(python -c 'from huggingface_hub import model_info; print(model_info("Qwen/Qwen2.5-0.5B-Instruct").sha)')
python training/smoke.py --train --revision "$REV" --length 512 --bundle training/data/bundle --out training/runs/smoke-01
```

基座为原始指令模型，首次训练会下载对应权重。脚本记录提交、运行配置、数据摘要、50 次单样本更新损失、显存峰值、最多 32 条开发样本前后损失和独立适配器。训练只对回答计算损失，LoRA rank 8、alpha 16，目标 `q_proj` 和 `v_proj`，学习率 0.0001。默认 512 token，可显式调到 2,048。超长样本会报错，避免静默截掉答案。若表端选中其他基座，需要先适配其模板、层名和版本并重新测量。

## 决定是否扩大训练

用同一开发集比较未微调和微调两版，保持工具、知识库、量化、上下文及解码参数一致。由人工按同一评分标准记录每题得分，归一化到 0 至 1。每条记录为 `{"id":"dev-m01","subject":"math","before":0.5,"after":1.0}`。

```powershell
python training/compare.py training/data/scores.jsonl
```

只有四科等权平均提升至少 5 个百分点才考虑扩大训练，工具和通用单列，检查是否退化。损失下降不能替代真实配对评分。未过门槛即停止付费。冻结候选后仅盲评一次。适配器不能直接作为手表 GGUF，后续须在相同基座上合并、转换和量化，再更新模型清单的文件名、字节数和 SHA-256，重做手表离线、时延、恢复和内存复验。
