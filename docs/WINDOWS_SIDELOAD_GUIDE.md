# AWAI 在 Windows 上安装到 Apple Watch

适用于个人自用的 Windows PC、iPhone 与 Apple Watch Series 10。当前工程最低要求为 iOS 26、watchOS 27。目标系统是 watchOS 27.2.1，具体组合要在本人的设备上验证。云端构建通过只说明生成了安装包，双端签名、续签、离线启动和模型性能仍需真机验证。

**首次使用建议**先安装 `AWAI-engine-A.ipa`，用 P6 导入一个模型，再断开手机测试。安装、签名和首次获取模型需要联网。完成导入后，答题在手表上运行。免费签名到期后仍需重新签名。

## 1. 准备安装包和驱动

在 GitHub 仓库的 **Actions → Build AWAI IPA → Run workflow** 选择 `engine` 或 `probe`。任务成功后下载同名的 `AWAI-engine` 或 `AWAI-probe` 构件并解压。保留同一批次的 `.ipa`、`.sha256` 和 `.json`。如果已有这些文件，可直接核验。

| 安装包 | 用法 |
| --- | --- |
| `AWAI-engine-A.ipa` | 日常使用。含离线问答、工具和真机测试，使用系统默认网络策略，模型另行导入 |
| `AWAI-engine-B.ipa` | 具备问答能力的局域网对照包，Watch 端额外声明 `NSAllowsLocalNetworking` |
| `AWAI-probe-A.ipa`、`AWAI-probe-B.ipa` | 精简诊断包，分别对应相同的 A/B 网络设置，均无「离线问答」 |

同一工程的这些包使用相同的应用标识。一次只安装一个，通常按覆盖更新处理。换包前先导出记录，在 PC 留存模型和原始 IPA。B 包的声明在 watchOS 上是否生效须实测。若某次构建只提供 A 包，先走 P6。

在解压目录运行 PowerShell，按需替换文件名。校验对象是尚未重签的原始 IPA。

```powershell
$ipa = 'AWAI-engine-A.ipa'
$expected = ((Get-Content -LiteralPath ($ipa -replace '\.ipa$', '.sha256') -Raw).Trim() -split '\s+')[0]
if ((Get-FileHash -LiteralPath $ipa -Algorithm SHA256).Hash -ne $expected) { throw 'IPA SHA-256 mismatch' }
```

1. 使用 Windows 10 22H2 或 Windows 11 x64，安装 Microsoft Store 的 [Apple 设备](https://apps.microsoft.com/detail/9np83lwlpz9k)和 WebView2 运行时。已有 iTunes 提供的 Apple Mobile Device Service 时，无需为驱动重复安装。后文文件共享按「Apple 设备」说明。
2. 参考 [WatchBridge v0.1.8 发布页](https://github.com/AdminZachary/WatchBridge/releases/tag/v0.1.8)和[项目说明](https://github.com/AdminZachary/WatchBridge/blob/v0.1.8/README.zh-CN.md)。此工具由社区维护，Windows 可执行文件未签名。只从项目发布页获取 `watchbridge-windows.zip`，解压后核对 `BUILD.json`、`SHA256SUMS.txt` 和 `Get-FileHash .\WatchBridge.exe -Algorithm SHA256`。若来源或完整性存在疑问，停止使用。不要把 Apple 账户信息、验证码、私钥、配对记录上传到 GitHub。
3. iPhone 应已和目标手表完成配对。WatchBridge 要求配对列表中只有一只手表，关闭另一只的电源不会移除配对记录。用支持数据的 USB 线直连解锁的 iPhone，按提示信任电脑并确认「Apple 设备」能识别它。首次准备开发者模式需要有线连接。

## 2. 首配、签名和启动

1. 打开 WatchBridge，选中连线的 iPhone，进行手表配对准备，在手表上亲自确认信任。请求显示手表的「开发者模式」开关。重启 WatchBridge 后可能需要重新建立会话。
2. 按系统提示在双端「设置 → 隐私与安全性 → 开发者模式」开启开发者模式，重启并再次确认。iPhone 的开关可能在首次尝试安装开发签名应用后才显示。回到 WatchBridge 重新检查状态。
3. 仅在本机工具中登录自己的 Apple 账户，按系统提示完成验证。选择原始双端 IPA，重签并安装。保留 iPhone 宿主和内嵌的 `Watch/AWAIWatch.app`，不要仅选手表应用。等待手机和手表两项安装都结束。若 iPhone 提示开发者未受信任，按系统提示在「设置 → 通用 → VPN 与设备管理」核对自己的开发者身份。
4. 分别在手机和手表手动打开 AWAI。手机应显示「已配对 · 可以排队传输」。手表打开「真机测试」，依次运行「P1 设备与内存」「P2 安装记录」，记录实际设备、系统版本、签名后的应用标识和安装包版本。在「P8 续签台账」选「首次安装」，填写实测信息后点「记录」。不知道的证书字段填「未知」，不要推定有效期。

## 3. 下载一个模型

以下 Python 命令均在项目根目录运行，要求 Python 3.11 或更新版本。先用较小的 MNN 验证链路，也可改用基准模型 `qwen25`。一次导入一个文件。

```powershell
python models/fetch.py
python models/fetch.py mnn
Get-FileHash -Algorithm SHA256 -LiteralPath 'build\models\MNN-Pocket-0.3B-Instruct-Q4_1.gguf'
```

脚本按 [模型清单](../models/manifest.json)核对版本、大小和摘要。保持文件原名，避免系统自动追加 `(1)` 或 `.txt`。手表和 iPhone 应各预留至少约两倍文件大小的临时空间。更多选型见[模型说明](../models/README.md)。

### P6 · 通过 iPhone 发送，建议先试

1. 手表打开「导入资源」或「真机测试 → P6 / P7 传输」。手机选 32 MiB，点「生成并发送 50 MB 测试文件」。等待手表校验并回执，手机显示端到端耗时。测试文件有 50,000,000 字节，不含模型。
2. 在 Windows 的「Apple 设备 → iPhone → 文件 → AWAI」中添加 GGUF。也可通过 iPhone「文件」App 将文件保存到「我的 iPhone」的本地目录。若从云盘选取，先保证文件已完整下载。
3. 在 iPhone 的 AWAI 点「导入 GGUF 或资源文件」，从「文件 → 浏览 → 我的 iPhone → AWAI」或实际保存位置选中 GGUF。仅复制到手机不会自动传至手表。
4. 等待手表收齐各块。系统可推迟传输，回到手表前台完成合并和校验。等手机显示「手表校验通过」并收到手表 P6 结果后再断开。丢块或未获确认时点「重发上次未确认的文件」。要更换任务可点「取消待确认的发送」，已导入的文件会保留。

### P7 · 从 Windows 局域网下载，可选

仅在可信的私有网络中使用。手表和 Windows 应能互相访问。以下示例的 `192.168.1.2` 要替换成 PC 当前网卡的实际私网 IPv4。不要填 `localhost`、`127.0.0.1` 或 `0.0.0.0`。命令不带 `--bind` 时只监听本机。若防火墙询问，限定为所需的专用网络。

```powershell
Get-NetIPConfiguration
python tools/model_lan_server.py --test --bind 192.168.1.2 --port 8080
```

1. 手表「导入资源 → P7 · 局域网」填 `http://192.168.1.2:8080`，只填协议、地址和端口。点「恢复测试文件摘要」，选 32 MiB，再点「校验清单并下载」。手表先读小清单，再排队下载。保持 PC 唤醒，回到手表前台等待完整校验。
2. 测试成功后在 PowerShell 按 Ctrl+C 停止测试服务器，改为分发单个模型。

```powershell
python tools/model_lan_server.py --file 'build\models\MNN-Pocket-0.3B-Instruct-Q4_1.gguf' --bind 192.168.1.2 --port 8080
```

3. 点「选择模型摘要」，在「内置清单」中选「MNN 0.3B QAT」，确认出现勾选后返回。若未提供预设，在「文件 SHA-256」填写 Windows 本地独立计算的完整 64 位十六进制摘要，并与模型清单核对。不要沿用测试文件摘要。再次点「校验清单并下载」。明文 HTTP 不提供机密性。
4. 可对照「整文件」「32」「64」。推荐分块以便缺块补取。中断后保持相同文件和地址，点「继续未完成的下载」。需要换文件、地址或分块大小时先「取消局域网下载」。成功后按 Ctrl+C 关闭分发服务。

P6、P7 是两种应用传输方式。watchOS 自行选择实际无线链路。单测手表直连时，在 iPhone 的「设置」关闭蓝牙和 Wi-Fi，手表关闭蜂窝，保留手表 Wi-Fi。记录实际开关状态，不能只凭传输速度认定链路类型。

## 4. 断网首测与导出

1. 打开 engine 版的「离线问答」，确认模型列表能看到刚导入的文件，必要时点「重新检测」或退出重进。建议首次选 512 上下文、2 线程、F16，先关深思和学科 LoRA。部分模型没有深思开关。
2. 退出 AWAI，在手表「设置」中分别关闭 Wi-Fi、蓝牙和可用的蜂窝数据。确认手机已断连，避免只切飞行模式。重新启动手表上的 AWAI，进入「离线问答」。先选「数学」，在「输入问题」或「符号键盘」输入「解 2x+3=11」，点「快速回答」，人工检查结果是否为 `x=4`。再切换物理、化学、生物和通用，分别试一条短问答。断网输入受语言和机型影响，勿依赖手机键盘或在线听写。
3. 试一次落腕和恢复，观察「继续作答」「继续 +60 秒」是否保留已显示内容。暂停后可切模式。「真机测试」另有 P3–P5、P9 和 P10。需要运行「基准测试 · 40 题」时先导出之前批次，重新断网、不充电并保持前台，按[基准说明](../models/README.md)单独测试。
4. 在「真机测试」点「封存并传到手机」，再恢复连接。若会话未激活，请连接后重试。手机「手表导出文件」应出现同一前缀的 `.jsonl` 和 `.sha256`。在「Apple 设备 → iPhone → 文件 → AWAI」把 `WatchExports` 保存到 PC，或在 AWAI 逐一分享两个文件。不要改名或编辑原文。确认两份文件都已保存再点「新建批次」。

```powershell
python tools/verify_exports.py .\exports\WatchExports
python tools/verify_exports.py .\exports\WatchExports\RUN_SEQUENCE.jsonl --require P1,P2,P6
python tools/verify_exports.py .\exports\WatchExports\RUN_SEQUENCE.jsonl --benchmark
```

按实际保存路径和文件名替换示例。第二行仅用于含这些项目的同一批次，第三行只用于独立的 40 题批次。P8 记录为 `observing`，不加入 `--require`。`ok: true` 不能替代真机诊断或正确率评审。日志可含测试回答与设备信息，请保留在本地。

## 5. 续签和常见问题

[Apple 免费个人团队](https://developer.apple.com/support/compare-memberships/)的描述文件通常自签发起有效 7 天。建议第 5 天检查剩余有效期，使用同一账户和应用标识覆盖续签，避免先卸载。WatchBridge 可配置自动续签，但要核对手机和手表实际是否都能打开，模型、批次和暂停记录是否保留。记录新证书的实际到期时间。若自然到期后无法打开，先在 PC 记下现象，联网重签并重新安装，再在 P8 补记「自然到期」「恢复启动」。提前续签或证书吊销不能当作自然到期。

| 现象 | 优先检查 |
| --- | --- |
| Windows 找不到 iPhone | 在 PowerShell 运行 `Get-Service -DisplayName 'Apple Mobile Device Service'`，确认服务运行。检查数据线、信任提示、驱动和解锁状态 |
| 登录或开发者模式准备失败 | 记录工具版本、错误阶段、双端系统和脱敏错误。确认只配对一只表，重启工具后重新建立信任。避免反复请求验证码或随意撤销其他应用所用证书 |
| 仅手机安装成功 | 检查双端开发者模式、原 IPA 内嵌 Watch App、重签后伴侣标识、设备注册与签名额度，再尝试 probe-A。仍失败可核查 [AndreySemjonov 的 iLoader 分支](https://github.com/AndreySemjonov/iloader)，同源实现也需真机验证 |
| P7 报 `-1022` | 记录为 ATS 拦截。改走 P6，或换同版本 B 包复测。具备匹配地址且系统信任的证书时可用服务器的 `--cert`、`--key` 和 HTTPS。超时先检查防火墙、访客 Wi-Fi 隔离和 PC 睡眠 |
| P7 报分块或摘要不符 | 核对原文件名、完整 SHA-256、服务器输出和分块选项。更换服务文件后重启服务器。不要跳过校验 |
| 找不到模型、问答被中断 | 确认已装 engine、传输完成且文件名和大小与本次 IPA 的清单一致。待手表降温，回到 512 上下文、1 线程和 F16，先用较小模型复测。异常退出需核查设备诊断 |
