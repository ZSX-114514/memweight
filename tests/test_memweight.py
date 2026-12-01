"""memweight 的自测。只用标准库，跑：python -m unittest discover -s tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "memweight.py")


def run(args, data):
    """跑一次 CLI，返回 (退出码, stdout+stderr)。"""
    p = subprocess.run([sys.executable, "-X", "utf8", SCRIPT, "--data", data] + args,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


class MemWeight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="memweight-")
        self.data = os.path.join(self.tmp, "weights.json")

    def tearDown(self):
        for root, dirs, files in os.walk(self.tmp, topdown=False):
            for f in files:
                os.remove(os.path.join(root, f))
            for d in dirs:
                os.rmdir(os.path.join(root, d))
        os.rmdir(self.tmp)

    # ---- add / list ----

    def test_add_creates_entry_with_id(self):
        code, out = run(["add", "--text", "超时设 8 秒", "--weight", "5",
                         "--survive", "verbatim", "--anchor", "8秒"], self.data)
        self.assertEqual(code, 0, out)
        with open(self.data, encoding="utf-8") as f:
            db = json.load(f)
        self.assertEqual(len(db["entries"]), 1)
        self.assertEqual(db["entries"][0]["id"], "w0001")
        self.assertEqual(db["entries"][0]["weight"], 5)

    def test_add_same_text_updates_instead_of_duplicating(self):
        run(["add", "--text", "同一句", "--weight", "2"], self.data)
        run(["add", "--text", "同一句", "--weight", "4"], self.data)
        with open(self.data, encoding="utf-8") as f:
            db = json.load(f)
        self.assertEqual(len(db["entries"]), 1)
        self.assertEqual(db["entries"][0]["weight"], 4)

    def test_weight_is_clamped_to_0_5(self):
        run(["add", "--text", "太高的权重", "--weight", "99"], self.data)
        with open(self.data, encoding="utf-8") as f:
            db = json.load(f)
        self.assertEqual(db["entries"][0]["weight"], 5)

    def test_list_on_empty_table_says_so(self):
        code, out = run(["list"], self.data)
        self.assertEqual(code, 0, out)
        self.assertIn("空", out)

    # ---- touch / effective weight ----

    def test_touch_counts_and_raises_effective_weight(self):
        run(["add", "--text", "会被用到的", "--weight", "3"], self.data)
        for _ in range(3):
            code, out = run(["touch", "--id", "w0001"], self.data)
            self.assertEqual(code, 0, out)
        with open(self.data, encoding="utf-8") as f:
            e = json.load(f)["entries"][0]
        self.assertEqual(e["hits"], 3)
        # 3 次用过 = +1 加成；闲置 0 天 = 不衰减
        self.assertIn("有效权重 4", out)

    def test_touch_unknown_id_reports_instead_of_crashing(self):
        run(["add", "--text", "占位", "--weight", "3"], self.data)
        code, out = run(["touch", "--id", "w9999"], self.data)
        self.assertEqual(code, 0, out)
        self.assertIn("没有这个 id", out)

    def test_idle_decay_lowers_effective_weight(self):
        run(["add", "--text", "很久没动的", "--weight", "5"], self.data)
        with open(self.data, encoding="utf-8") as f:
            db = json.load(f)
        db["entries"][0]["last_used"] = "2020-01-01T00:00:00"
        with open(self.data, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False)
        code, out = run(["decay"], self.data)
        self.assertEqual(code, 0, out)
        self.assertIn("有效 0", out)

    # ---- plan / audit ----

    def test_plan_lists_load_bearing_and_skips_optional(self):
        run(["add", "--text", "承重的", "--weight", "5", "--survive", "verbatim"], self.data)
        run(["add", "--text", "随便的", "--weight", "1", "--survive", "optional"], self.data)
        plan = os.path.join(self.tmp, "plan.md")
        code, out = run(["plan", "--out", plan], self.data)
        self.assertEqual(code, 0, out)
        with open(plan, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("承重的", text)
        self.assertNotIn("## w0002", text)

    def test_audit_flags_missing_anchor_with_exit_1(self):
        run(["add", "--text", "超时设 8 秒", "--weight", "5",
             "--anchor", "8秒,超时"], self.data)
        summary = os.path.join(self.tmp, "summary.txt")
        with open(summary, "w", encoding="utf-8") as f:
            f.write("今天聊了超时的事，结论先这样。")   # 有「超时」没「8秒」
        code, out = run(["audit", "--summary", summary], self.data)
        self.assertEqual(code, 1, out)
        self.assertIn("分散", out)          # 只中一部分，不再笼统报「丢了」
        self.assertIn("8秒", out)

    def test_audit_passes_when_all_anchors_present(self):
        run(["add", "--text", "超时设 8 秒", "--weight", "5",
             "--anchor", "8秒,超时"], self.data)
        summary = os.path.join(self.tmp, "summary.txt")
        with open(summary, "w", encoding="utf-8") as f:
            f.write("约定：超时 8秒，别无限等。")
        code, out = run(["audit", "--summary", summary], self.data)
        self.assertEqual(code, 0, out)
        self.assertIn("在位", out)
        self.assertIn("同一段", out)

    def test_single_anchor_is_weak_not_ok(self):
        # 常见词（比如「宿主」）在别处出现，不能算核过
        run(["add", "--text", "压缩是宿主做的", "--weight", "5", "--anchor", "宿主"], self.data)
        summary = os.path.join(self.tmp, "summary.txt")
        with open(summary, "w", encoding="utf-8") as f:
            f.write("这是宿主压出来的摘要。\n")   # 就是那个别处的「宿主」
        code, out = run(["audit", "--summary", summary], self.data)
        self.assertEqual(code, 1, out)
        self.assertIn("弱", out)
        self.assertIn("只有一个锚点", out)

    def test_anchors_in_different_paragraphs_is_partial(self):
        run(["add", "--text", "超时设 8 秒", "--weight", "5",
             "--anchor", "8秒,超时"], self.data)
        summary = os.path.join(self.tmp, "summary.txt")
        with open(summary, "w", encoding="utf-8") as f:
            f.write("第一段提到超时。\n\n第二段才写 8秒。\n")   # 分居两段
        code, out = run(["audit", "--summary", summary], self.data)
        self.assertEqual(code, 1, out)
        self.assertIn("分散", out)

    def test_audit_shows_the_line_it_matched(self):
        # 报「在位」时要把摘要里那一行打出来，好判断是概念还在还是真丢了
        run(["add", "--text", "超时设 8 秒", "--weight", "5",
             "--anchor", "8秒,超时"], self.data)
        summary = os.path.join(self.tmp, "summary.txt")
        with open(summary, "w", encoding="utf-8") as f:
            f.write("第一行无关。\n约定：超时 8秒，别无限等。\n")
        code, out = run(["audit", "--summary", summary], self.data)
        self.assertEqual(code, 0, out)
        self.assertIn("摘要里：", out)
        self.assertIn("超时 8秒", out)

    def test_audit_on_missing_file_exits_2(self):
        run(["add", "--text", "占位", "--weight", "5", "--anchor", "x"], self.data)
        code, out = run(["audit", "--summary", os.path.join(self.tmp, "nope.txt")], self.data)
        self.assertEqual(code, 2, out)

    # ---- distill ----

    def test_distill_tiers_follow_effective_weight(self):
        run(["add", "--text", "高权重的条目内容", "--weight", "5"], self.data)
        run(["add", "--text", "中权重的条目内容", "--weight", "3"], self.data)
        run(["add", "--text", "低权重的条目内容", "--weight", "1"], self.data)
        digest = os.path.join(self.tmp, "digest.md")
        code, out = run(["distill", "--out", digest], self.data)
        self.assertEqual(code, 0, out)
        with open(digest, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("逐字留下", text)
        self.assertIn("只留要点", text)
        self.assertIn("只剩线索", text)


if __name__ == "__main__":
    unittest.main()
