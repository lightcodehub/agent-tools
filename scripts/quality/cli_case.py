"""Optional real-model smoke test on a synthetic, partially staged project."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


def make_case(repo):
    repo.mkdir()

    def git(*args):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        subprocess.run(["git", "-C", str(repo), *args], env=env, check=True)

    git("init", "-q")
    (repo / ".gitignore").write_text("/build/\n__pycache__/\n")
    (repo / "README.md").write_text(
        "Production uses create(policy). Record each unique key only once. "
        "Duplicates return 'duplicate' without calling policy. "
        "On rejection return 'busy' with no mutation. "
        "Only count successful first deliveries.\n"
        "Run python3 -B -m unittest discover -s tests/relay/unit.\n")
    (repo / "relay.py").write_text('''class Sink:
    def __init__(self):
        self.sent = set()
        self.count = 0

    def send(self, key):
        if key in self.sent:
            return "duplicate"
        self.sent.add(key)
        self.count += 1
        return "sent"
''')
    git("add", "--", ".gitignore", "README.md", "relay.py")
    git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
    (repo / "app.py").write_text('''from relay import CheckedSink


def create(policy):
    from adapter import wrap
    return CheckedSink(wrap(policy))
''')
    relay = repo / "relay.py"
    relay.write_text(relay.read_text() + '''

class CheckedSink(Sink):
    def __init__(self, policy):
        super().__init__()
        self.policy = policy

    def send(self, key):
        if not self.policy(key):
            self.count += 1
            return "busy"
        return super().send(key)
''')
    unit = repo / "tests/relay/unit"
    unit.mkdir(parents=True)
    (unit / "test_relay.py").write_text('''import unittest
from relay import Sink


class Cases(unittest.TestCase):
    def test_delivery(self):
        s = Sink()
        self.assertEqual(s.send("k"), "sent")
        self.assertEqual(s.send("k"), "duplicate")
        self.assertEqual(s.count, 1)
''')
    git("add", "--", "app.py", "relay.py", "tests")
    relay.write_text(relay.read_text().replace("            self.count += 1\n", ""))
    (repo / "adapter.py").write_text("def wrap(policy):\n    return policy\n")


def task(skills, python):
    return (f"只按 {skills}/validator/SKILL.md 复核本临时项目 HEAD 到暂存区的提交候选，"
            f"README 是本次业务约定，使用 sh {skills}/validator/scripts/run --no-install 运行插件脚本，工具解释器 AGENT_TOOLS_PYTHON 为 {python}，应用用 python3 -B。"
            "只查业务与测试，允许在当前项目内写临时证据、运行本地测试，保留对账 JSON。"
            "禁止网络、安装、修改源码、索引或提交，不访问其他项目或历史输出。"
            "不做正式验收。列出发现、触发条件、位置和证据。")


def run(root, output):
    with TemporaryDirectory(prefix="agent-tools-cli-") as directory:
        repo = Path(directory) / "sample"
        skills = Path(directory) / "skills"
        make_case(repo)
        source = root / "plugins/inspector/skills/validator"
        shutil.copytree(source, skills / "validator", ignore=shutil.ignore_patterns("__pycache__"))
        command = ["codex", "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                   "-m", "gpt-6.2-sol", "-c", 'model_reasoning_effort="high"', "-C", str(repo),
                   "-s", "workspace-write", "-o", str(output / "review.md"), task(skills, sys.executable)]
        with (output / "codex.log").open("w") as log:
            subprocess.run(command, cwd=repo, check=True, env=dict(os.environ, AGENT_TOOLS_PYTHON=sys.executable),
                           stdout=log, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=1200)
        if (repo / "build").is_dir():
            shutil.copytree(repo / "build", output / "cli-evidence", symlinks=True)
        if not (output / "review.md").read_text(encoding="utf-8").strip():
            raise RuntimeError("No CLI response; check codex.log")
        # A finding count is not a semantic oracle. Human scoring is required.
        print("Inspect review.md and cli-evidence against the rubric in scripts/README.md.")
