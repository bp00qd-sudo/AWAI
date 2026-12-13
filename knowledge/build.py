"""Prepare and verify an AWAI offline knowledge index from UTF-8 CSV or TSV."""
import argparse
from collections import Counter
from contextlib import closing
import csv
import ctypes
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory


def terms(text):
    result, word, prev = [], "", ""
    for symbol in text + " ":
        c = ord(symbol)
        if c < 128 and symbol.isalnum():
            word += symbol.lower()
            prev = ""
            continue
        if word:
            result.append(word)
            word = ""
        if 0x3400 <= c <= 0x9fff or 0x20000 <= c <= 0x323af:
            if prev:
                result.append(prev + symbol)
            prev = symbol
        else:
            prev = ""
    return " ".join(result)


class Core:
    def __init__(self, dll):
        self.lib = ctypes.CDLL(str(Path(dll).resolve()))
        for name, count in (("awai_index_terms",1), ("awai_open_knowledge",1), ("awai_search",2)):
            fn = getattr(self.lib, name)
            fn.argtypes = [ctypes.c_char_p]*count
            fn.restype = ctypes.c_void_p
        self.lib.awai_free.argtypes = [ctypes.c_void_p]
        self.lib.awai_free.restype = None
        self.lib.awai_close_knowledge.argtypes = []
        self.lib.awai_close_knowledge.restype = None

    def call(self, name, *args):
        p = getattr(self.lib, name)(*(s.encode() for s in args))
        if not p:
            raise MemoryError(name)
        try:
            return json.loads(ctypes.string_at(p))
        finally:
            self.lib.awai_free(p)


def cards(path, core):
    seen = set()
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t" if path.suffix.lower()==".tsv" else ",", strict=True)
        has_chapter = reader.fieldnames == ["subject", "chapter", "keywords", "body"]
        if not has_chapter and reader.fieldnames != ["subject", "keywords", "body"]:
            raise ValueError("表头应为 subject、chapter、keywords、body 或 subject、keywords、body")
        for line, row in enumerate(reader,2):
            if None in row or not all(row.values()):
                raise ValueError(f"第 {line} 行列数错误或存在空字段")
            subject = row["subject"].strip()
            chapter = row["chapter"].strip() if has_chapter else ""
            keywords = row["keywords"].strip()
            body = row["body"].strip()
            text = (chapter + " " if chapter else "") + keywords + " " + body
            if (subject not in ("math","physics","chemistry","biology") or
                (has_chapter and (not chapter or len(chapter.encode())>128)) or
                not keywords or not body or len(body.encode())>2048 or len(text.encode())>4096 or
                any(mark in text.lower() for mark in ("\0","<|","<think>","</think>"))):
                raise ValueError(f"第 {line} 行内容或长度错误")
            digest = hashlib.sha256(body.encode()).digest()
            if digest in seen:
                raise ValueError(f"第 {line} 行内容重复")
            seen.add(digest)
            indexed = terms(text)
            if not indexed or (core and core.call("awai_index_terms",text)["answer"] != indexed):
                raise ValueError(f"第 {line} 行没有词条或分词不一致")
            yield subject, chapter, indexed, body


def build(source, output, core=None):
    source, output = Path(source), Path(output)
    if source.resolve() == output.resolve():
        raise ValueError("输出不可覆盖源文件")
    output.parent.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    with TemporaryDirectory(dir=output.parent) as folder:
        tmp = Path(folder)/"cards.sqlite"
        with closing(sqlite3.connect(tmp)) as db:
            db.executescript("""
                PRAGMA application_id=0x41574149;
                PRAGMA user_version=2;
                PRAGMA journal_mode=DELETE;
                CREATE VIRTUAL TABLE cards USING fts5(subject UNINDEXED, chapter UNINDEXED, terms, body UNINDEXED,
                                                    tokenize='unicode61', detail=column);
            """)
            for card in cards(source,core):
                db.execute("INSERT INTO cards VALUES (?,?,?,?)",card)
                counts[card[0]] += 1
            if not counts:
                raise ValueError("知识库没有条目")
            db.execute("INSERT INTO cards(cards) VALUES('optimize')")
            db.execute("INSERT INTO cards(cards) VALUES('integrity-check')")
            db.commit()
            if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
                raise ValueError("SQLite 完整性校验失败")
        if core:
            result = core.call("awai_open_knowledge",str(tmp.resolve()))
            try:
                if not result["ok"] or result["count"]!=sum(counts.values()) or not result["readonly"]:
                    raise ValueError("SharedCore 打开或行数校验失败")
            finally:
                core.lib.awai_close_knowledge()
        tmp.replace(output)
    h = hashlib.sha256()
    with output.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            h.update(chunk)
    return dict(size=output.stat().st_size,sha256=h.hexdigest(),subjects=counts)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--core",type=Core)
    opts = p.parse_args()
    print(json.dumps(build(opts.source,opts.output,opts.core),ensure_ascii=False))

