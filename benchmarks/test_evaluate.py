from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
from evaluate import COUNTS, diagram, grade, rows, validate

EXAMPLES = list(rows(Path(__file__).with_name("smoke.jsonl")))
PICTURE = dict(diagram={"objects": ["A点", "B点"], "connections": ["线段AB"]},
               visible_only_reviewed=True, reviewer="test")


class EvaluationTests(unittest.TestCase):
    def test_smoke(self):
        self.assertTrue(validate(EXAMPLES, True)["smoke"])
        with self.assertRaises(ValueError):
            validate(EXAMPLES, False)
        with self.assertRaises(ValueError):
            validate(EXAMPLES + EXAMPLES[:1], True)

    def test_diagram(self):
        self.assertIn("线段AB", diagram(PICTURE))
        for bad in (dict(PICTURE, visible_only_reviewed=False),
                    dict(PICTURE, diagram={"objects":["因此两角相等"]}),
                    dict(PICTURE, diagram={"objects":["A"], "solution":["4"]})):
            with self.assertRaises(ValueError):
                diagram(bad)

    def test_numeric(self):
        row = {"kind":"numeric", "answer":3.2, "atol":.01, "unit":"N"}
        for answer, expected in (("3.21 N",1),("3.211 N",0),("3.2 J",0),("3.2",0),("NaN N",0)):
            self.assertEqual(grade(row, dict(status="complete", answer=answer)),expected)
        self.assertEqual(grade(row, dict(status="timeout", answer="3.2 N")),0)
        self.assertEqual(grade({"kind":"numeric","answer":20,"atol":0,"unit":""},
                               dict(status="complete", tool="combination", answer="组合数 C(6,3)=20")), 1)
        self.assertEqual(grade({"kind":"numeric","answer":0.1,"atol":1e-6,"unit":"mol/L"},
                               dict(status="complete", tool="dilution", answer="溶质守恒 c₁V₁=c₂V₂，c₂=0.1 mol/L")), 1)

    def test_choice(self):
        for answer, expected in (("A.7",1),("A.8",0),("A.7 B.8",0),("B.8",0)):
            self.assertEqual(grade(EXAMPLES[-1],dict(status="complete",answer=answer)),expected)
        row = {"kind":"choice","answer":"AB"}
        for answer, expected in (("B、A",1),("AA",0),("A或B",0),("答案：AB",1)):
            self.assertEqual(grade(row, dict(status="complete", answer=answer)),expected)
        self.assertIsNone(grade(dict(kind="manual"), dict(status="complete",answer="A")))

    @patch("evaluate.load",return_value=[])
    @patch("evaluate.check_splits")
    def test_quotas(self,*_):
        # Metadata only. Never write synthetic questions to an evaluation file.
        metadata = [dict(EXAMPLES[0], subject=s, id=f"{s}{i}", origin="new" if i<75 else "existing",
                         **(PICTURE if i<50 else {}))
                    for s,n in COUNTS.items() for i in range(n)]
        validate(metadata,False,"training","development")
        for idx, changes in ((0,dict(diagram=None)),(74,dict(origin="existing"))):
            with self.assertRaises(ValueError):
                validate(metadata[:idx]+[dict(metadata[idx],**changes)]+metadata[idx+1:],
                         False,"training","development")
        with self.assertRaises(ValueError):
            validate(metadata[:-1],False,"training","development")


if __name__=="__main__":
    unittest.main()
