# AWAI SharedCore

此目录提供 C++17 离线计算与少量中文检索样例。Swift、C 和 Windows 测试端共用 [C 接口](include/awai_core.h)。所有参数与返回的 JSON 均为以 NUL 结尾的 UTF-8 字符串，返回值非空时由调用方使用 `awai_free` 释放。若返回空指针，则本次调用发生内部错误或内存不足，调用方应停止使用该结果。

## 构建与验证

在仓库根目录运行以下命令，要求 CMake 3.20 或更高版本以及支持 C11、C++17 的编译器。

```sh
cmake -S SharedCore -B build/core-host -DBUILD_TESTING=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build/core-host --config Release
ctest --test-dir build/core-host -C Release --output-on-failure
```

Apple 默认生成静态库，其他平台默认生成动态库。可用 `-DBUILD_SHARED_LIBS=OFF` 指定静态库。使用静态库的 Apple 应用最终目标还需链接系统 `libc++`。交叉编译时仅构建库，主机上的 C ABI 回归测试和手表端的运行探针分别记录。

首次配置下载 [SQLite 3.55.0 合并源码](https://sqlite.org/2026/sqlite-amalgamation-3550000.zip)，并核对 [CMake 固定的 SHA-256](CMakeLists.txt)。可以将相同归档预置在构建目录，文件名为 `sqlite-amalgamation-3550000.zip`。每次配置都会重验。应用运行期间不需要下载。

`src/sqlite_embed.c` 内部定义 `SQLITE_API static`，仅在该 C 翻译单元中包含一次 `sqlite3.c`。不要将后者加入源文件列表，也不要通过前缀头引入 `sqlite3.h`。此配置关闭动态扩展加载，禁止 SQLite 自身的 TEST、DEBUG 和 IOTRACE 宏，以免与其 `extern` 声明冲突。应用侧只调用公开的 `awai_*` 接口。

## 求解与输入格式

调用 `awai_solve(mode, input)`。成功返回 `ok=true`、中文 `answer` 以及工具名 `tool`。未识别、条件不足、越界等情况返回 `ok=false` 及空答案。可按应用设置继续离线问答。输入上限为 512 个 UTF-8 字节，数值按双精度计算，显示至多 12 位有效数字。

| 模式 | 可直接输入的样例 | 假定与限制 |
| --- | --- | --- |
| math / 数学 | `x^2-5x+6=0`、`3*(x-2)=12` | 一元一次、二次方程的实根 |
| math / 数学 | `求导:2x³-3x²+x-7` | 展开的多项式逐项求一阶导数，次数 0 至 12 |
| math / 数学 | `点积:(1,2);(-3,4)`、`(1,0,-1)·(1,2,1)` | 两个同维的二维或三维向量 |
| math / 数学 | `方程组:2x+y=7;x-y=2` | 用分号隔开两个展开的一次方程。移项后各系数和常数须为绝对值不超过 100 万的整数 |
| math / 数学 | `等差:a1=2,d=3,n=5`、`等比:a1=3,q=2,n=4` | 返回第 n 项和前 n 项和，n 为 1 至 100 万的整数 |
| math / 数学 | `sin(30°)+cos(π/3)`、`tan(45度)` | 角度需带 ° 或“度”，默认弧度。可用 pi 表示 π |
| physics / 物理 | `m=2,a=3,F=?`、`U=12,R=2,I=?` | 牛顿第二定律和欧姆定律，已知两个量求第三个 |
| physics / 物理 | `并联:R1=3,R2=6,U=12`、`串联:R1=2,R2=4` | 两个正电阻。给定电压时追加总电流 |
| physics / 物理 | `m=3,v=4`、`v0=1,a=2,t=3` | 分别求动能和匀变速直线运动末速度。物理参数均使用国际单位制，数值后不附单位 |
| physics / 物理 | `平抛:v0=3,h=20,g=10` | 忽略空气阻力，由水平初速度、离地高度、重力加速度求下落时间与水平位移 |
| physics / 物理 | `斜面:theta=30,g=10`、`斜面:θ=45°,μ=0.2,g=9.8` | 角度制，沿斜面向下为正。省略 μ 表示光滑斜面，提供 μ 时按已在下滑的物体计算 |
| physics / 物理 | `重力:m=2,g=9.8` | 由质量和给定地点的重力加速度求重力 |
| chemistry / 化学 | `摩尔质量:Al2(SO4)3` | 使用内置常用高中近似原子量，结果为 g/mol。若题目另给原子量，优先使用题目数值 |
| chemistry / 化学 | `物质的量:m=9,M=18`、`m=117,M=58.5,n=?` | 质量 m 以 g 计，摩尔质量 M 以 g/mol 计，返回 n=m/M，单位 mol |
| chemistry / 化学 | `Fe+O2=Fe2O3`、`C2H6+O2→CO2+H2O` | 中性分子式，使用普通数字下标，无前置系数。仅配平有唯一正整数比例的方程，不判断反应是否实际发生 |
| biology / 生物 | `Aa×Aa`、`AA*aa` | 常染色体单基因杂交，给出基因型概率，假定配子等概率且随机结合 |
| general / 通用 | `(9+3)/4` | 通用模式可处理同一批数学算式，日常对话交由上层模型 |

配平对元素守恒矩阵进行有理数消元，约分后分子绝对值和分母上限均为 10⁹。最多 12 个化学式、6 层括号，超限拒答。输出前再次验证元素守恒。暂不解析带电离子、结晶水分隔符或反应条件。

## SQLite 探针与检索

- `awai_probe_sqlite()` 在内存中创建 FTS5 表，对比“高中数学函数图像”和“高中 数学 函数 图像”。原文以 `unicode61` 搜索“函数”应命中第二条，中文相邻字符二元分词后应命中两条。JSON 保留原始行号和 BM25 分数，分值较低的结果排在前面。
- `awai_open_knowledge(path)` 只读打开[预建知识库](../knowledge/README.md)，返回 `ok`、`readonly` 和条目数 `count`。替换失败时保留原库。删除或移动当前文件前调用 `awai_close_knowledge()`。
- `awai_search(mode, query)` 优先查询外库，未打开、查询失败或未命中时回退 12 条内置样例。通用模式可跨学科搜索。查询按相同方式分词，最多保留 64 个不同的搜索词。返回最多三条 `hits`，首条文本放入 `answer`，并用 `source` 区分 `external` 和 `builtin`。单个汉字无法形成二元词组。

