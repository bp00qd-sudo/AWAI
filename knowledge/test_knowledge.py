"""Verify FTS5 import, real native lookups, rejection and fallback."""
import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from build import Core, build

SOURCE = Path(__file__).with_name("cards.tsv")
CORE = None


class KnowledgeTests(unittest.TestCase):
    def test_invalid(self):
        with TemporaryDirectory() as folder:
            p = Path(folder) / "bad.tsv"
            p.write_text("subject\tkeywords\tbody\nmath\t计算\t\n",encoding="utf8")
            with self.assertRaises(ValueError):
                build(p,p.with_suffix(".sqlite"))

    def test_import(self):
        with TemporaryDirectory() as folder:
            p = Path(folder) / "卡片.csv"
            db = p.with_suffix(".sqlite")
            with SOURCE.open(encoding="utf8",newline="") as f, p.open("w",encoding="utf8",newline="") as out:
                csv.writer(out).writerows(csv.reader(f,delimiter="\t"))
            result = build(p,db,CORE)
            self.assertEqual(result["subjects"],dict.fromkeys(["math","physics","chemistry","biology"],40))
            if not CORE:
                return
            self.assertTrue(CORE.call("awai_open_knowledge",str(db))["ok"])
            try:
                self.assertFalse(CORE.call("awai_open_knowledge",str(p))["ok"])
                for s, q, snippet in [("math","椭圆","离心率"),("physics","洛伦兹力","半径"),
                                      ("chemistry","盖斯定律","焓变"),("biology","转录翻译","核糖体")]:
                    hit=CORE.call("awai_search",s,q)
                    self.assertEqual(hit["source"],"external")
                    self.assertIn(snippet,hit["answer"])
                    self.assertTrue(hit["hits"][0].get("chapter"))
                chap_hit = CORE.call("awai_search","math/解析几何","离心率")
                self.assertTrue(chap_hit["ok"])
                self.assertEqual(chap_hit["hits"][0]["chapter"],"解析几何")
                self.assertFalse(CORE.call("awai_search","math/概率统计","离心率")["ok"])
                self.assertFalse(CORE.call("awai_search","math","洛伦兹力")["ok"])
                self.assertFalse(CORE.call("awai_search","math","2x+11=3")["ok"])
                self.assertFalse(CORE.call("awai_search","math","解 2x+11=3")["ok"])
                self.assertTrue(CORE.call("awai_search","biology","DNA")["ok"])
                self.assertTrue(CORE.call("awai_search","chemistry","pH")["ok"])
                self.assertEqual(CORE.call("awai_search","math","判别式")["source"],"builtin")
            finally:
                CORE.lib.awai_close_knowledge()
            self.assertFalse(CORE.call("awai_search","physics","洛伦兹力")["ok"])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--core",type=Core)
    CORE=parser.parse_args().core
    unittest.main(argv=["test_knowledge"])

