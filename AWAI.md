# AWAI — Apple Watch S10 全离线 AI 助手实施计划（v5 审核修订版）

**审核结论**　建议先在 Apple Watch Series 10 上验证安装、离线运行和数据回传。基准模型的仓库记录、引擎接口与 KV 缓存估算已核对。短题 P90 能否控制在 20 秒以内、连续推理时可用内存能否保持在 64 MiB 以上，仍需真机验证。

项目根目录为 `F:\112233\Workplace\AWAI\`。项目名与双端显示名统一为 **AWAI**。手表端构建产物约定为 `AWAIWatch.app`，Swift 入口为 `WatchApp/AWAIApp.swift`。双端 Bundle ID 由 `project.yml` 配置，签名后核对伴侣关联。

## 1. 审核结果与阶段安排

原计划将近期范围限定在步骤 1、2a 和 2b。步骤 3、4 仍暂缓。本版保留 v5 补充条款的测试门槛，统一以下验收规则。

| 原稿问题 | 修订后的判定 |
| --- | --- |
| P8 要跨日观察，步骤 1 摘要却要求全部跑完 | 第 0 天建档即可进入并行观察，实际过期与恢复另行结项 |
| 对静态库和 App 目录直接运行 `vtool` | 对 Watch 可执行文件运行 `vtool`，对静态归档成员运行 `otool` |
| 生命周期图只按状态文件大小判断能否保存 | 保存与恢复分别估算额外峰值，预算不足时只保留轻量路径 |
| 40 题协议中的时延样本与稳定性样本容易混淆 | 时延取全部 30 道短题的第 27 个值，稳定性看最后 30 道混合题 |
| 清单缺少 Windows 端校验脚本，步骤 2b 缺少最终复验 | 补入 `tools/verify_exports.py`，入选配置须按步骤 2a 同一协议复验 |

### 阶段与交付物

| 步骤 | 工作与交付证据 | 预计工期 | 通过条件或未通过处理 |
| --- | --- | ---: | --- |
| 1 | 构建、免费侧载、P1–P8 探针和原始 JSON 回传 | 2–4 天 | 按第 2 节验收。若 WatchBridge 与同源 iLoader 在目标系统上均失败，记录版本和错误并暂停，暂不切换付费路线 |
| 2a | `Qwen2.5-0.5B-Instruct` 在表端离线答题，测试前缀缓存、时延、稳定性、内存与中断恢复 | 2–3 天 | 步骤 1 通过后开展。第 4 节门槛全部满足后进入 2b。变更参数须保留首次结果并另开实验 |
| 2b | 比较 ARM 默认构建与优化构建，精简横测三个候选模型并导出原始数据 | 3–4 天 | 按第 5 节复验最终配置，连同 2a、2b 的原始 JSON 提交步骤 3 评审 |
| 3（暂缓） | 单一底座、五科模板、50–200 MB 审校知识库、Swift 确定性工具（含自实现 `BigInt` 化学配平）、表端公式键盘与模板 | 7–10 天 | 另行审批。集成后复测，对输入、检索、计算和生成分别排查 |
| 4（暂缓） | 核对 P8 结项记录。隔离开发集与 1,000 题盲测集。先在开发集做 50 步冒烟测试和 A/B 对比，冻结方案后只做一次盲评 | 7–11 天 | 训练预算上限 ¥100。相对“基线 + 工具 + 知识库”，四科均分提升不足 5.0 分则停止追加训练费用，可交付达标的未微调版 |

**后续待定**　步骤 3 覆盖五科，步骤 4 只按四科均分判定。盲评前需明确计分的四科、权重和第五科的报告方式。当前保留原定范围与阈值。

## 2. 步骤 1　构建、探针与回传

**通过条件**　双端免费安装并启动成功，P1–P7 完成且有可核验记录，P8 第 0 天已建档，原始 JSON 已回传并通过 Windows 端校验。P8 此时记为 `observing`。未实测的能力或缺失的关键证据不得计为通过。

### P1　设备与 ARM 特性

记录 iOS、watchOS 版本、硬件型号、架构、签名后的双端 Bundle ID 和 Team ID。目标环境为 S10 与 watchOS 27.2.1，以实机版本为准。记录 [WatchBridge](https://github.com/AdminZachary/WatchBridge) 版本、开发者模式与双端启动结果。

用 `sysctlbyname` 读取 `hw.machine`、`hw.memsize` 和 `hw.optional.arm.` 下的 `FEAT_DotProd`、`FEAT_I8MM`、`FEAT_FP16`、`FEAT_BF16`。逐项保存返回码、长度、值和失败时的 `errno`。调用失败或长度异常记 `unknown`。只有成功读取且值为 0 时，才将对应特性记为不支持。

### P2　构建与打包

1. 使用 [GitHub Actions 的 `xcode-27` 镜像](https://github.com/actions/runner-images/blob/main/images/macos/xcode-27-arm64-Readme.md)。显式选择 Xcode 并锁定 XcodeGen 版本。记录镜像版本、`xcodebuild -version` 和 `xcrun --sdk watchos --show-sdk-version`。校验选择的 watchOS 27.x SDK 与计划一致。SDK 版本和最低部署版本分别记录。
2. `project.yml` 与 CMake 均指定 watchOS `26.0`、真机 `arm64`。CI 用 `xcrun --sdk watchos clang -target arm64-apple-watchos26.0 -E -dM - </dev/null | grep __ARM_FEATURE` 保存编译器默认 ARM 宏。
3. 检查 `Payload/*.app/Watch/AWAIWatch.app`，从其 `Info.plist` 读取 `CFBundleExecutable`。对实际可执行文件运行 `lipo -archs` 和 `vtool -show-build`，要求仅含 `arm64`、无 `arm64_32`，平台为 `WATCHOS`，`minos` 等于 `26.0`。双端不使用 App Groups，探针 IPA 小于 5 MB。
4. 步骤 2 增加静态库核验。在 `llama.xcframework/Info.plist` 的 `AvailableLibraries` 中选择 watchOS 真机切片，核对架构并用 `otool -l` 逐一核验归档成员的 `LC_BUILD_VERSION`。最终仍须链接 Watch App 并重复可执行文件检查。[Apple 的 vtool 手册](https://github.com/apple-oss-distributions/cctools/blob/main/man/vtool.1#L332-L340)注明该工具不支持目标文件和归档。

### P3　内存与换页

- 对同一个 50 MB 文件做只读 `mmap`，按系统页大小首次逐页触碰，再复读同一映射。每轮前后分别记录 `task_info(TASK_EVENTS_INFO).pageins` 和 `getrusage(RUSAGE_SELF).ru_majflt` 的调用结果、计数与增量。两者在[公开 XNU 实现](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/kern/kern_resource.c#L1769-L1785)中可能同源。零增量保留 `0`，接口不可用填 `null`，仅凭零增量不能判定失败。
- 同步采集 `F(t) = TASK_VM_INFO.phys_footprint`、`A(t) = os_proc_available_memory()`、`thermalState` 和电量。先设置 `WKInterfaceDevice.current().isBatteryMonitoringEnabled = true`。保留原始字节、单调时间戳、操作阶段和接口返回状态。

### P4　中文全文检索

在临时数据库创建 FTS5 表，插入中文词条并执行 `MATCH` 和 `bm25()` 排序。将“高中数学函数图像”和“高中 数学 函数 图像”分两行，查询“函数”，记录分词器、命中行和排序。若连续中文未命中，增加一致的索引与查询分词后复测。若缺少 FTS5，改测 FTS4 与 `matchinfo()` 计算排序。FTS4 不调用 `bm25()`。

### P5　生命周期

前台分段计算，观察落腕、通知遮挡、切出应用和重新抬腕时实际收到的 `scenePhase` 事件。按第 4 节状态图验证暂停、轻量检查点和重新启动后的恢复。步骤 1 用模拟计算验证流程，步骤 2a 再验证真实引擎状态。不使用 `WKExtendedRuntimeSession` 的 `self-care` 类型。

### P6 与 P7　模型传输

iPhone 用固定种子现场生成 50,000,000 字节的测试文件，Windows 复用相同文件。传输前核对 SHA-256。两端记录各自的时间戳、整包字节数、重试次数和校验结果。P6 由发送端计时至收到校验成功回执，P7 由手表计时至下载并校验完成。报告含排队时间的端到端耗时与平均吞吐量。

| 编号 | 传输路径 | 检查点 |
| --- | --- | --- |
| P6 | iPhone → Watch，使用 [`WCSession.transferFile`](https://developer.apple.com/documentation/watchconnectivity/wcsession/transferfile(_:metadata:)) | 会话激活后发送，[接收回调返回前同步移走文件](https://developer.apple.com/documentation/watchconnectivity/wcsessiondelegate/session(_:didreceive:))，再校验。分块传输时测中断、重复块、空间不足和损坏回退 |
| P7 | Windows → Watch，使用[后台 URLSession](https://developer.apple.com/documentation/watchos-apps/making-background-requests) 访问局域网分发服务 | 验证后台回调、断点续传和整文件摘要。查验设备是否允许目标地址与协议。单独记录等待调度的时间和失败原因 |

接收与合并前按文件大小预留至少 2 倍临时空间。大文件导入测试覆盖约 491–533 MB 的模型，逐个核验来源、字节数和 SHA-256。`WCSession` 采用系统调度，不能单凭 API 名称判定实际走蓝牙或 Wi-Fi。记录无线开关和手机连接状态，无法确认物理链路时只比较两条传输路径。

### P8　签名有效期与恢复

签名端与设备端通过 `run_id` 关联。第 0 天建档，第 5 天覆盖重签，按新描述文件实际过期时间验证失效与恢复（约第 12 天）。各节点记录描述文件到期时间、签名证书序列号和启动结果。过期观察期间记录是否发生自动续签。若提前续签或证书被吊销，不能计作自然过期恢复成功。

### 原始数据与 Windows 校验

1. 每项测试或每题开始前先追加 `run_id`、`item_id` 和 `status: "started"`。完成后追加终态和结果。重启发现无终态的记录时标记 `interrupted_unexplained`，保留原记录并核对设备诊断信息。
2. 离线阶段先封存原始 JSON，另存列有各文件 SHA-256 的清单。结束离线测试后恢复连接，由 Watch 通过 `WCSession.transferFile` 将 `Documents/Exports/` 中的文件发往 iPhone。iPhone 在回调返回前将文件移至 `Documents/WatchExports/`。
3. iPhone 启用 `UIFileSharingEnabled`、`LSSupportsOpeningDocumentsInPlace`，另提供 `ShareLink`。Windows 经 Apple Devices 的“文件”面板拷出数据，用 `tools/verify_exports.py` 校验摘要、运行编号、预期题号集合、终态、重复项和总数。缺失、冲突或原因不明的中断均须列入异常清单。

## 3. 步骤 2　引擎构建与内存估算

### 固定版本与构建参数

锁定 [`llama.cpp` 提交 `bbad387c`](https://github.com/ggml-org/llama.cpp/tree/bbad387cf9a58ed19722e3a14ea7bdf35331f067)。Windows 头文件语法预检的结论限于接口检查，最终以 Apple clang 编译、链接和 S10 运行结果为准。

[`GGML_BLAS` 与 `GGML_ACCELERATE` 是两个独立开关](https://github.com/ggml-org/llama.cpp/blob/bbad387cf9a58ed19722e3a14ea7bdf35331f067/ggml/CMakeLists.txt#L189-L195)，首轮同时关闭。BLAS 工作区会按需扩容，在后端存活期间保留高水位，销毁后端时释放。基线只收集 `libllama.a`、`libggml.a`、`libggml-base.a`、`libggml-cpu.a` 四个静态库，用于生成真机切片。BLAS 如需评估，另开实验。

以下命令按一次构建编写。A 组使用默认指令集，将 `ARM_ARCH` 留空。B 组只采用 P1 确认支持且编译器验证通过的特性。`armv8.2-a+dotprod+fp16` 仅为示例，`+i8mm` 还需 `FEAT_I8MM == 1`。两组分别使用独立目录，记录真实编译命令和生效宏。

```bash
set -eu
LLAMA_CPP_COMMIT="bbad387cf9a58ed19722e3a14ea7bdf35331f067"
test "$(git -C llama.cpp rev-parse HEAD)" = "$LLAMA_CPP_COMMIT"
arch="${ARM_ARCH:-}"
build_dir="build-watchos-arm64-${arch:-default}"

cmake -S llama.cpp -B "$build_dir" \
  -DCMAKE_SYSTEM_NAME=watchOS \
  -DCMAKE_OSX_SYSROOT=watchos \
  -DCMAKE_OSX_ARCHITECTURES=arm64 \
  -DCMAKE_OSX_DEPLOYMENT_TARGET=26.0 \
  -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=OFF \
  -DGGML_NATIVE=OFF \
  -DGGML_OPENMP=OFF \
  -DGGML_METAL=OFF \
  -DGGML_BLAS=OFF \
  -DGGML_ACCELERATE=OFF \
  -DGGML_CPU_REPACK=OFF \
  -DGGML_CPU_ARM_ARCH="$arch" \
  -DLLAMA_BUILD_APP=OFF \
  -DLLAMA_BUILD_COMMON=OFF \
  -DLLAMA_BUILD_TESTS=OFF \
  -DLLAMA_BUILD_EXAMPLES=OFF \
  -DLLAMA_BUILD_TOOLS=OFF \
  -DLLAMA_BUILD_SERVER=OFF
cmake --build "$build_dir" --target llama --config Release --verbose
```

CI 缓存键包含源码提交、Xcode 与 watchOS SDK 版本、目标架构、最低部署版本、`GGML_CPU_ARM_ARCH` 和完整 CMake 参数摘要。

### 步骤 2a 的基线参数

按[锁定版本的头文件](https://github.com/ggml-org/llama.cpp/blob/bbad387cf9a58ed19722e3a14ea7bdf35331f067/include/llama.h#L336-L436)初始化。以下为唯一基线，其他组合单独报告。

```cpp
llama_model_params mparams = llama_model_default_params();
mparams.load_mode = LLAMA_LOAD_MODE_MMAP;
mparams.use_extra_bufts = false;
mparams.n_gpu_layers = 0;

llama_context_params cparams = llama_context_default_params();
cparams.n_ctx = 512;
cparams.n_batch = 32;
cparams.n_ubatch = 32;
cparams.n_seq_max = 1;
cparams.n_threads = 2;
cparams.n_threads_batch = 2;
cparams.n_outputs_max = 1;
cparams.n_outputs_max_per_seq = 1;
cparams.no_perf = false;
cparams.type_k = GGML_TYPE_F16;
cparams.type_v = GGML_TYPE_F16;
cparams.flash_attn_type = LLAMA_FLASH_ATTN_TYPE_DISABLED;
```

- **输出位置**　在 `llama_decode` 前由桥接层检查每批最多请求一个输出位置。预填充只取需要的末位。内部性能计时与端到端计时分开记录。
- **三组对照**　依次测试 F16 K/V 关闭 Flash Attention（FA）、F16 K/V 开启 FA、Q8_0 K/V 开启 FA。后两组显式设 `LLAMA_FLASH_ATTN_TYPE_ENABLED`，量化组同时把 K、V 设为 `GGML_TYPE_Q8_0`。不用 `AUTO`。除 K/V 类型和 FA 开关外，三组采用相同的模型、题目、解码策略和参数。按基线判定步骤 2a 是否通过，两个对照组分别报告。
- **日志**　保存原始引擎输出并按实际缓冲类型提取 [`KV buffer size`](https://github.com/ggml-org/llama.cpp/blob/bbad387cf9a58ed19722e3a14ea7bdf35331f067/src/llama-kv-cache.cpp#L278-L293)、[`compute buffer size`](https://github.com/ggml-org/llama.cpp/blob/bbad387cf9a58ed19722e3a14ea7bdf35331f067/src/llama-context.cpp#L920-L933)、[`output buffer size`](https://github.com/ggml-org/llama.cpp/blob/bbad387cf9a58ed19722e3a14ea7bdf35331f067/src/llama-context.cpp#L519-L528) 和混合模型的 [`RS buffer size`](https://github.com/ggml-org/llama.cpp/blob/bbad387cf9a58ed19722e3a14ea7bdf35331f067/src/llama-memory-recurrent.cpp#L151-L175)。保留多条记录、实际参数和 mmap 日志。解析时容忍对齐空格，缺失字段填 `null`。

### 模型与内存复算

各组 KV 数值依次对应 **512 / 1,024 / 4,096 token**，单位为 MiB。4,096 仅用于估算。每个 token 的 KV 字节数按全注意力层数 × KV 头数 × 头维 × 2（K 与 V）× 每元素字节数计算。F16 每元素 2 字节，Q8_0 每 32 个元素占 34 字节。

| 模型与文件体积 | 层 × 头 × 头维 | F16 KV | Q8_0 KV，FA 开启 | 额外状态 | CPU 计算缓冲 |
| --- | ---: | ---: | ---: | --- | --- |
| [Qwen2.5-0.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/main) Q4_K_M，491.4 MB | 24 × 2 × 64 | 6 / 12 / 48 | 3.19 / 6.38 / 25.50 | 无 | 待实测 |
| [MNN-Pocket-0.3B](https://huggingface.co/taobao-mnn/MNN-Pocket-0.3B-GGUF/tree/main) Q4_1，191.9 MB | 28 × 2 × 64 | 7 / 14 / 56 | 3.72 / 7.44 / 29.75 | 无 | 待实测 |
| [Qwen3-0.6B](https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/tree/main) Q4_K_M，396.7 MB | 28 × 8 × 128 | 56 / 112 / 448 | 29.75 / 59.50 / 238.00 | 无 | 待实测 |
| [Qwen3.5-0.8B](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/tree/main) Q3_K_M 470.2 MB，Q4_K_M 532.5 MB | 6 × 2 × 256 | 6 / 12 / 48 | 3.19 / 6.38 / 25.50 | FP32 递归 18 MiB，卷积约 1.27 MiB | 待实测 |

文件体积用十进制 MB，内存用 `1 MiB = 1,048,576 字节`。表中 KV 仅计数据区。另测权重驻留、计算图、输出缓冲、临时副本与系统开销。以 Qwen3.5 为例，4,096 token 的 Q8_0 KV 加递归和卷积状态约 44.77 MiB，若导出时完整复制一份，两份合计约 89.54 MiB。实际峰值以设备观测为准。

## 4. 步骤 2a　离线问答与恢复验收

### 基准文件与测试环境

使用 `qwen2.5-0.5b-instruct-q4_k_m.gguf`。仓库 LFS 记录为 **491,400,032 字节**，SHA-256 为 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`。导入后在设备端重新计算并比对。

测试前固定题集、题序、模板、模型摘要、构建版本和生效参数。关闭 Wi-Fi、蜂窝和蓝牙，确认与手机断连。测试期间不插电，各题独立，统一贪心解码。记录电量与热状态，测试完成后按第 2 节封存和回传。

### 40 题协议

| 顺序 | 样本 | 计入短题时延 | 计入连续稳定性 |
| --- | --- | ---: | ---: |
| 第 1–10 题 | 10 道冷前缀短题，每题重新预填充前缀 | 10 | 0 |
| 第 11–40 题 | 20 道热前缀短题与 10 道中题按固定顺序混排，连续运行。逐题核实缓存是否命中 | 20 | 30 |
| 合计 | 40 道独立题 | 30 | 30 |

完整输入包含系统提示、历史前缀和聊天模板。短题输入最多 128 token，输出最多 96 token。中题输入 129–320 token，输出最多 160 token。按实际送入模型的完整序列计数，缓存命中不扣减输入长度。

- **时延**　用单调时钟从点击提交计到完整答案显示。若模型加载发生在提交之后，计入该题并单列加载耗时。30 道短题按耗时升序取第 27 个值，要求 **P90 ≤ 20.0 秒**。超时、空答、异常、截断和只保存进度均排在完整作答之后，保留原始耗时和结果类型。至少 27 道短题在时限内完整作答。另报冷热分组、完整率和正确率。
- **稳定性**　连续混排 30 题须 **0 次崩溃、0 次 Jetsam**。不得重启或补跑替换失败题。原因未明的中断需结合设备记录核查，证据不足时不能判通过。主动中断用例另测。

### 内存门槛

`A` 取 [`os_proc_available_memory()`](https://developer.apple.com/documentation/os/os_proc_available_memory) 实时返回的可用字节。记录模型加载与初始化峰值，以及微批次边界、分配、读写和释放前后的观测值。采样最低值可能遗漏瞬时低点，以下阈值用于筛选配置，不能保证系统不会终止进程。

| 时段 | 门槛 | 处理方式 |
| --- | --- | --- |
| 常规预填充、解码、轻量检查点和切题 | `min(A) ≥ 64 MiB` | 低于下限时停止发起新批次并记录失败 |
| 二进制保存或恢复前 | `A_pre ≥ max(64 MiB, 32 MiB + 本次额外峰值预算)` | 保存与读取分别估算，计入状态缓冲、引擎临时数组、桥接复制与文件操作临时对象。状态大小为 0、预算不明或余量不足时仅走轻量路径 |
| 二进制保存或恢复期间 | `min(A) ≥ 32 MiB` | 单独统计，释放临时对象后恢复 64 MiB 常规下限 |

评估 `llama_state_seq_save_file` 和 `llama_state_seq_load_file` 的分片缓冲实现。文件格式与原始字节格式分开管理。[读取时传入 `tokens_out == nullptr`](https://github.com/ggml-org/llama.cpp/blob/bbad387cf9a58ed19722e3a14ea7bdf35331f067/src/llama-context.cpp#L4054-L4087) 只查询 token 数量。实际恢复须提供足够容量的非空缓冲，并检查读取结果。

### 生命周期与恢复

```mermaid
stateDiagram-v2
    [*] --> Active: 前台分段解码
    Active --> Inactive: 收到 inactive，停止发起新批次
    Inactive --> Active: 当前微批次完成前重新激活，继续计算
    Inactive --> Paused: 微批次结束，按内存与时间预算保存
    Active --> Background: 收到 background
    Inactive --> Background: 进入后台，停止发起二进制保存
    Background --> Paused: 只做有界的轻量收尾
    Active --> Paused: 应用计时截止或内存不足
    Paused --> Active: 回到前台后继续，校验快照或重放轻量日志
```

前台分段可设置 20、60、120 秒的应用预算，记录实际选值。短题仍按 20.0 秒验收。应用随时可能被挂起，不能依赖后台回调保存最后一段内容。

1. **缓存键**　绑定 `model_sha256`、`lora_sha256_and_scales`、`template_hash`、`llama_commit`、`n_ctx`、K/V 类型、`flash_attn_type`、`n_seq_max`、状态格式版本、实际前缀 token ID 序列摘要和长度。二进制续写另绑定构建标识、有效批次与线程参数、采样方式、精确位置及待解码 token。不同 ARM 构建隔离缓存。
2. **先写后显**　在界面发布每个文本片段前，持久化对应 token 与显示边界。快照用同目录临时文件写入、`fsync`、原子 `rename` 提交。旧快照落后时用日志补齐。验收覆盖进程退出、崩溃和损坏回退，暂不评估掉电恢复。
3. **恢复样本**　固定 10 题，每题设两个中断点。两条路径各做 20 个用例，与同配置的不间断运行对比。

| 路径 | 验收要求 |
| --- | --- |
| 二进制状态 | **20/20** 成功恢复。快照已处理到第 k 个 token 时，送入尚未解码的第 k+1 个 token，后续贪心 token 须 100% 一致。跳过、降级和失败单列，均不计成功 |
| 轻量文本与 token 日志 | **20/20** 保留所有已显示文本。记录重放后首次分叉位置和发生分叉的题目占比。批量预填充与逐个解码可能因浮点累加顺序产生不同后续输出 |

## 5. 步骤 2b　模型横测与复验

步骤 2a 全部门槛通过后，先在同一基准模型上比较默认指令集与 P1 实测支持的 ARM 构建。相同题集、模板、线程和缓存条件下成对记录耗时、内存、热状态与电量变化。若没有可验证的新特性，保留默认构建并说明原因。

- 候选范围为 MNN-Pocket-0.3B Q4_1、Qwen3-0.6B Q4_K_M、Qwen3.5-0.8B Q3_K_M 与 Q4_K_M。记录模型文件摘要、模板、思考模式及其输出开销。
- 从 512 token 起步，按余量扩展至 1,024 或 2,048。Qwen3-0.6B 跳过大于 1,024 的上下文与高风险未量化 KV 组合。可选线程为 1 或 2，`n_ubatch` 为 16 或 32，满足 `n_ubatch ≤ n_batch ≤ 128`。对跳过或不支持的组合记录原因。
- 依据原始数据选定配置。若模型、指令集或运行参数有变化，按第 4 节完整复验入选配置。提交两阶段原始 JSON、校验结果和复验结论后，再决定是否进入步骤 3。

## 6. 计划文件清单

步骤 1 对应以下文件。目录树表示计划交付范围。

```text
AWAI/
├── project.yml                             # XcodeGen、双端 Bundle ID、watchOS 26.0、arm64
├── .github/workflows/
│   └── stage1-probe.yml                    # 选定工具链，执行 P2 并输出 IPA
├── iOSCompanion/
│   ├── CompanionApp.swift                  # 生成测试文件、分块推送模型、分享导出文件
│   ├── CompanionSessionManager.swift       # WCSession 发送队列与回传文件接收
│   └── Info.plist                          # 文件共享与原位打开
├── WatchApp/
│   ├── AWAIApp.swift                       # 手表入口、scenePhase 与后台传输回调
│   ├── Info.plist                          # WKApplication 与伴侣关联配置
│   ├── Services/
│   │   ├── WatchSessionService.swift       # 收件、空间检查、导出 JSON
│   │   ├── LanDownloadService.swift        # 局域网后台下载与 SHA-256 校验
│   │   ├── ProbeTelemetry.swift            # 系统信息、内存、换页、温度、电量和运行编号
│   │   ├── SQLiteProbeService.swift        # 中文检索、排序与 FTS4 回退
│   │   └── CheckpointStore.swift           # 轻量日志、原子快照与损坏回退
│   └── Views/
│       └── Stage1ProbeView.swift           # 设备探针、P2 结果关联、P8 台账与导出
├── tools/
│   ├── model_lan_server.py                 # Windows 局域网分发、HTTP Range 与带外摘要
│   └── verify_exports.py                   # Windows 核验文件清单、题号与终态
└── docs/
    └── WINDOWS_SIDELOAD_GUIDE.md           # Apple Devices、免费安装、签名和跨日记录
```

手表端设置 `WKApplication = true`，将 `WKCompanionAppBundleIdentifier` 指向签名后的 iPhone Bundle ID。计划使用 `WKRunsIndependentlyOfCompanionApp = true`，验证在没有伴侣 App 的情况下能否完成首次导入与离线答题。Apple 的 [`NSAllowsLocalNetworking` 平台列表](https://developer.apple.com/documentation/bundleresources/information-property-list/nsapptransportsecurity/nsallowslocalnetworking)未列出 watchOS，局域网传输能力由 P7 真机验证。

步骤 1 通过后，步骤 2 计划增加 `scripts/build_llama_watchos.sh`、`Engine/WatchLlamaBridge.{h,mm}`、`Engine/module.modulemap`、`.github/workflows/stage2-benchmark-ipa.yml` 和 `WatchApp/Views/BenchmarkLabView.swift`。

**修订依据**　v4 审核报告的 N1–N5 与第 3 节一般问题、v5 复核与步骤 2a 预登记建议，以及原计划的 v5 补充条款。
