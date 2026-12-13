"""noemeo-deliver: an author replies on review threads but never resolves them."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "noemeo-deliver" / "SKILL.md"


class ReviewThreadRule(unittest.TestCase):
    def step6(self) -> str:
        text = SKILL.read_text()
        m = re.search(r"^## 6\. Pull request$(.*?)^\*\*Exit:\*\*", text, re.M | re.S)
        self.assertIsNotNone(m, "step 6 not found")
        return " ".join(m.group(1).split())

    def test_author_replies_but_never_resolves(self) -> None:
        step = self.step6()
        self.assertIn("Review comments on an open PR", step)
        self.assertIn("Reply on its thread with what changed", step)
        self.assertIn("Never resolve a thread you didn't start", step)
        self.assertIn("approving your own work", step)

    def test_disagreement_goes_to_the_user(self) -> None:
        self.assertIn("tell the user, who decides", self.step6())


if __name__ == "__main__":
    unittest.main()
