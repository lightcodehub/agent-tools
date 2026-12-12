"""Round-trip the compact bundle and reconcile explicit numbered decisions."""
import json
import subprocess
import sys
import unittest

import contracts

sys.path.insert(0, str(contracts.REVIEW.parent))
from contract_review import make_bundle


def expand(bundle):
    """Recover full IDs and every evidence field without a second inventory."""
    result = {}
    for group in bundle["groups"]:
        for row in group["rows"]:
            assert len(group["columns"]) == len(row)
            fields = dict(zip(group["columns"], row))
            n = fields.pop("n")
            assert type(n) is int and n not in result
            item = dict(file=group["file"], kind=group["kind"], **group["shared"], **fields)
            item.setdefault("cues", [])
            item["id"] = f"{item['file']}:{item['line']}:{item['kind']}"
            if "binding" in item:
                item["binding"] = dict(id=item["id"], **item["binding"])
            result[n] = item
    return [result[n] for n in range(1, len(result)+1)]


class CompactContract(unittest.TestCase):
    def setUp(self):
        self.f = contracts.Contracts()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        subprocess.run(["git", "init", "-q", self.f.root.parent], check=True)
        self.f.save("../.gitignore", "/build/\n")
        self.f.save("policy.md", "# 约定\n\n## 重试\n\n仅在失败后重试。\n")
        self.scope = ["--file", "policy.md"]

    def bundle(self, *args, code=0):
        output = self.f.cli(contracts.REVIEW, "--view", "bundle", *self.scope, *args, code=code)
        return output if code == 2 else json.loads(output)

    def submit(self, digest, decisions, *args, code=0, **extra):
        record = dict(inventory_sha256=digest, decisions=decisions, **extra)
        self.f.save("../build/decisions.json", json.dumps(record))
        return self.bundle(*args, "--decisions", self.f.root.parent/"build/decisions.json", code=code)

    def test_repeated_context_shrinks_without_clipping_a_long_condition(self):
        condition = "仅在" + "很长的前置条件" * 120 + "全部满足时重试。"
        sections = "".join(f"\n## 处理步骤 {n}\n" for n in range(40))
        self.f.save("policy.md", "# 约定\n" + sections + "\n" + condition + "\n")
        full = self.bundle()
        compact = self.bundle("--compact")
        rows = expand(compact)
        self.assertEqual(rows, full["items"])
        self.assertEqual(rows[-1]["text"], condition)
        self.assertEqual(len(rows[-1]["cues"]), 2)
        self.assertLess(len(json.dumps(compact, ensure_ascii=False)), len(json.dumps(full, ensure_ascii=False)))

    def test_round_trip_with_caller_locations_cases_and_cache(self):
        self.f.save("index.md", contracts.POLICY)
        self.f.save("app/index.md", contracts.DEPENDENCY + """
## 8. 测试设计

### 8.2 测试用例

| 用例编号 | 场景与输入 | 预期结果 | 状态 |
| --- | --- | --- | --- |
| `app-UT-001` | [正常](#后端) | 只有成功才提交 | 待测 |
| `app-UT-009` | [失败](#后端) | 不提交 | 待测 |

| 用例编号 | 其他 |
| --- | --- |
| `app-UT-011` | 单独检查 |
""")
        self.scope = ["--all", "--consumer", "app=src"]
        full = self.bundle()
        args = ["--cache-dir", "build/cache", "--compact"]
        compact = self.bundle(*args)
        self.assertEqual(compact["cache"], "miss")
        self.assertEqual(self.bundle(*args), dict(compact, cache="hit"))
        for field in ("inventory_sha256", "candidate", "counts"):
            self.assertEqual(compact[field], full[field])
        rows = expand(compact)
        self.assertEqual(rows, full["items"])
        targets = next(r["binding"]["targets"] for r in rows if "binding" in r)
        self.assertEqual(targets[0]["caller_candidates"], ["src/app.py:1"])
        self.assertTrue(targets[1]["review"])
        cases = [r for r in rows if r["kind"] == "用例归属"]
        self.assertEqual([r["case"] for r in cases], ["app-UT-001", "app-UT-009", "app-UT-011"])
        self.assertTrue(cases[2]["review"])
        self.assertTrue(any(r["kind"] == "条件" and r["line"] == cases[0]["line"]
                            and r["file"] == cases[0]["file"] for r in rows))
        self.scope = ["--all"]
        self.assertIn("current snapshot", self.submit(full["inventory_sha256"], [], code=2))

    def test_equivalent_decisions_and_unaccounted(self):
        full = self.bundle()
        digest = full["inventory_sha256"]
        ids = [row["id"] for row in full["items"]]
        self.assertEqual(ids, ["policy.md:1:文件", "policy.md:3:章节", "policy.md:5:条件"])
        a = [1, "不适用", "补充文档无项目模板"]
        b = [[2, 3], "未核实", "尚无重试实现可核对触发分支"]
        partial = self.submit(digest, [a], "--compact", code=1)
        self.assertEqual(partial["unaccounted"], ids[1:])
        legacy = [dict(items=[ids[0]], status=a[1], basis=a[2]),
                  dict(items=ids[1:], status=b[1], basis=b[2])]
        expected = self.submit(digest, legacy)
        self.assertEqual(expected["reviewed"], {"不适用": 1, "未核实": 2})
        self.assertNotIn("candidate", expected)
        result, inventory = make_bundle(self.f.root, files=["policy.md"],
                                        decisions=dict(inventory_sha256=digest, decisions=[a, b]))
        self.assertEqual(result, dict(expected, candidate=full["candidate"]))
        self.assertEqual(list(inventory["documents"]), ["policy.md"])
        self.assertEqual(self.submit(digest, [a, b]), expected)
        self.assertEqual(self.submit(digest, [dict(legacy[0], items=[1]), b], "--compact"), expected)
        self.assertIn("candidate", self.submit(digest, [a, b], candidate="forged", code=2))
        self.f.save("../src/app.py", "retry()\n")
        self.assertIn("current snapshot", self.submit(digest, [a, b], "--compact", code=2))

    def test_invalid_numbers_status_and_evidence(self):
        digest = self.bundle("--compact")["inventory_sha256"]
        verified = [3, "偏差", "调用方无失败分支", "src/app.py:1"]
        self.assertEqual(self.submit(digest, [verified], code=1)["reviewed"], {"偏差": 1})
        for value in (True, 1.0, 0, -1, 4, "3", "1-3", [], [3, 3], [3, "policy.md:5:条件"]):
            with self.subTest(value=value):
                self.submit(digest, [[value, *verified[1:]]], code=2)
        for bad in ([verified, verified], [[1]], [[1, "通过", "未定义状态"]],
                    [[3, "未核实", "  "]], [verified[:-1]], [[3, "符合", "有依据", ["src/app.py:1", " "]]]):
            with self.subTest(bad=bad):
                self.submit(digest, bad, "--compact", code=2)
        self.assertIn("--view bundle", self.f.cli(contracts.REVIEW, "--all", "--compact", code=2))


if __name__ == "__main__":
    unittest.main()
