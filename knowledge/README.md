# 中文知识卡

[cards.tsv](cards.tsv) 收录 48 条手工编写的高考复习卡，数学、物理、化学和生物各 12 条。用于验证检索与端侧引用，暂未完成全课程覆盖或独立学科审校。

## 生成与验证

在仓库根目录执行。Python 的 sqlite3 需要支持 FTS5。

```sh
python knowledge/build.py knowledge/cards.tsv knowledge/awai.sqlite
python knowledge/test_knowledge.py
```

可用 `--core` 指定新编译的 SharedCore 主机动态库，按行核对 C++ 分词结果，并验证生成的库可以在原生引擎以只读方式打开。此选项同时适用于生成命令和测试命令。例如在 Linux 上运行以下命令。

```sh
python knowledge/build.py knowledge/cards.tsv knowledge/awai.sqlite --core build/bench/core/libawaicore.so
python knowledge/test_knowledge.py --core build/bench/core/libawaicore.so
```

Windows 使用实际生成的 DLL 路径。生成脚本在输出文件旁边建立临时库，完成 SQLite 及 FTS5 完整性检查后替换目标。只需传输生成的 `awai.sqlite`。按本次生成命令输出的字节数和 SHA-256 核对传输结果，不同主机的 SQLite 版本可能产生不同文件摘要。生成文件默认被 Git 忽略。

## 扩充方式

UTF-8 CSV 或 TSV 表头须依次为 `subject`、`keywords`、`body`。科目取 `math`、`physics`、`chemistry`、`biology`。关键词可以用空格分开。正文保持简洁并标注公式适用条件，每条正文上限 2,048 字节，关键词和正文合计上限 4,096 字节。禁止重复正文和模板控制标记。

索引基于相邻汉字二元词组和小写英文数字词。原始正文随库保存。数据库的 `application_id` 为 `0x41574149`，`user_version` 为 1。运行期通过 `awai_open_knowledge` 打开本地路径，`awai_search` 以 BM25 排序，仅取前三条，`awai_close_knowledge` 释放连接。切换文件时先核验摘要，避免原地改写正在使用的数据库。
