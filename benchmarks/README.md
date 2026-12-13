# 主机批测与盲测集验收

以下命令在仓库根目录运行。评测脚本使用 Python 3.10 及以上版本的标准库。它复用 SharedCore 和 Engine 的 C 接口，在 Windows 或 Linux 上加载对应的本机动态库。批测耗时只代表运行主机。S10 的时延、温升和稳定性须另行实测。

## 快速检查

```sh
python benchmarks/test_evaluate.py
python benchmarks/evaluate.py validate benchmarks/smoke.jsonl --smoke
cmake -S benchmarks -B build/bench -DCMAKE_BUILD_TYPE=Release
cmake --build build/bench --config Release
python benchmarks/evaluate.py run benchmarks/smoke.jsonl --smoke --core build/bench/core/libawaicore.so --tools --out benchmarks/data/smoke01
python benchmarks/evaluate.py report benchmarks/smoke.jsonl --out benchmarks/data/smoke01
```

Windows 的 Visual Studio 多配置构建通常使用 `build/bench/core/Release/awaicore.dll`。Zig 或 MinGW 可能带有 `lib` 前缀。输出目录须为新目录。5 条样例仅测试接口，`--smoke` 跳过正式配额，也不会输出正式准确率。仅启用工具时，自然语言题会记录为 `unsupported`。

若需本地模型推理，准备提交 `bbad387cf9a58ed19722e3a14ea7bdf35331f067` 对应的 llama.cpp 源码，将下方目录和模型文件替换为实际路径。模型系列从仓库清单中的 SHA-256 确定。自训练模型需另传 `--family qwen25`、`mnn`、`qwen3` 或 `qwen35`。Windows 使用生成的 `Release/awaihost.dll`。

```sh
cmake -S benchmarks -B build/host -DCMAKE_BUILD_TYPE=Release -DLLAMA_SOURCE_DIR=/path/to/llama.cpp
cmake --build build/host --config Release --target awaicore awaihost
python benchmarks/evaluate.py run benchmarks/smoke.jsonl --smoke --core build/host/core/libawaicore.so --tools --knowledge --engine build/host/libawaihost.so --model /path/to/model.gguf --out benchmarks/data/smoke02
```

`--tools` 先尝试确定性求解，失败后才交给模型。`--knowledge` 允许为四科问题补充一条相关检索样例。如需评测学科 LoRA，可追加 `--lora /path/to/adapter.gguf --lora-scale 1.0`。默认使用 1,024 上下文、2 线程、F16 KV、256 个输出 token 和每题 120 秒软时限。可通过 `--ctx`、`--threads`、`--kv`、`--tokens`、`--seconds` 修改。KV 档位 0、1、2 分别代表 F16、F16 加 FA、Q8_0 加 FA。Qwen3 与 Qwen3.5 可以传 `--deep`，需至少 137 个输出 token。引擎每次完成微批次后检查时限并检测重复/思考循环。模型加载单列，各题独立且不复用前缀。

## 盲测题目规范

保留一份由独立出题人整理和复核的 JSONL 文件，每行是一个 UTF-8 JSON 对象。盲测文件、评分和输出都保存在被 Git 忽略的 `benchmarks/data/` 下。正式集包含数学、物理、化学、生物各 250 道，以及单独评估的通用题 200 道。四科各至少 50 道图题，至少 75 道新题或独立变式。两类可以重叠。仓库只含接口测试样例。

- 所有题都填写唯一 `id`、`subject`、`question`、`source`、`origin` 和 `kind`。学科取 `math`、`physics`、`chemistry`、`biology`、`general`。题干应含选项及单位要求。
- `origin` 可为 `existing`、`new`、`variant`。改数或改编题须给出原题出处或编号 `parent` 和人工核验标志 `independent=true`。只改数未独立复核的题不计新题。自动查重会沿用训练管线的编号、规范化题干和三元字符组相似度检查。疑似近重复应换题并重审。
- 图题通过 `diagram` 对象提供可见信息。只允许 `objects`、`labels`、`connections`、`values`、`conditions` 五个字符串数组，至少填写对象。明确标出的数值、标签、直接可见的连线和题干条件可以录入。禁止推导关系、解题提示、推断出的几何性质或答案。由复核人对照原图确认，再填写题目顶层 `visible_only_reviewed=true` 和 `reviewer`。脚本只能筛查字段和部分可疑词，无法代替人工核图或证明题源新颖性。
- `kind=choice` 使用 `answer` 存储 A 至 H 的大写选项，可多选。评分只接受全部选项字母一致的回答，忽略顺序和分隔符。
- `kind=numeric` 使用数值型 `answer` 和非负绝对误差 `atol`。若指定 `unit`，输出必须含该单位。评分不对任意长回答抽取猜测数字。需要解释的题型改用 `manual`。
- `kind=manual` 必须提供 `rubric`。人工评审文件每行如 `{"id":"sm-b","reviewer":"R1","score":1}`，分值介于 0 与 1 之间。人工记录必须和待评题一一对应，不能覆盖自动判定结果。

## 正式运行

先核对题集分布与训练集、开发集的隔离情况。冻结题目、两份对照配置和评分规则后再盲测。对每份预登记配置只运行一次，保留所有失败记录和原始输出，禁止据此调参。训练集与开发集采用 [训练管线](../training/data_pipeline.py) 的 JSONL 格式。

```sh
python benchmarks/evaluate.py validate benchmarks/data/blind.jsonl --train training/data/train.jsonl --dev training/data/dev.jsonl
python benchmarks/evaluate.py run benchmarks/data/blind.jsonl --train training/data/train.jsonl --dev training/data/dev.jsonl --core build/host/core/libawaicore.so --tools --knowledge --engine build/host/libawaihost.so --model /path/to/model.gguf --out benchmarks/data/frozen01
python benchmarks/evaluate.py report benchmarks/data/blind.jsonl --out benchmarks/data/frozen01 --reviews benchmarks/data/review01.jsonl
```

`config.json` 记录实际配置、主机、模型及输入文件摘要。`results.jsonl` 逐题追加 UTC 开始时刻、耗时、状态、答案、工具名和分值。引擎另记输入、输出 token 及预填和生成耗时。输入给模型的只有提示、题干、允许的图面信息及可选知识卡。标准答案、来源和评分规范不进入模型。

运行全部完成后生成 `complete.json`。报告会重验题目集、配置和答案摘要，拒绝中断或缺项的输出。超时、截断、异常和未支持的问题均计零分。主观题未评完仅列出待评编号。全部评完后按科计算百分制得分，再取四科等权平均，通用得分单独展示。
