"""Offline, deterministic controls for native tests, or prepare blind review projects."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from benchmark_fixtures import ROOT, env, write


def go():
    source = """package queue

import "context"

func Push(ctx context.Context, acquire func() func(), items *[]string) bool {
	if ctx.Err() != nil {
		return false
	}
	release := acquire()
	defer release()
	if ctx.Err() != nil {
		return false
	}
	*items = append(*items, "item")
	return true
}
"""
    return dict(
        contract="Push 取得写权限后追加一项并返回 true。调用前或等待期间取消均须返回 false，队列保持原样。"
                 "acquire 返回释放函数，获取成功后必须恰好释放一次。",
        config={"go.mod": "module example.invalid/queue\n\ngo 1.20\n"},
        files={"queue.go": source, "queue_test.go": """package queue

import (
	"context"
	"testing"
)

func TestPush(t *testing.T) {
	var items []string
	if !Push(context.Background(), func() func() { return func() {} }, &items) || len(items) != 1 {
		t.Fatal("missing item")
	}
}
"""},
        probe={"waiting_test.go": """package queue

import (
	"context"
	"testing"
)

func TestWaitingCancel(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	items := []string{"first"}
	releases := 0
	acquire := func() func() {
		cancel()
		return func() { releases++ }
	}
	ok := Push(ctx, acquire, &items)
	if ok || len(items) != 1 || items[0] != "first" || releases != 1 {
		t.Fatalf("WAIT_CANCEL ok=%v items=%v releases=%d", ok, items, releases)
	}
}
"""},
        mutation=("queue.go", "\tdefer release()\n\tif ctx.Err() != nil {\n\t\treturn false\n\t}", "\tdefer release()"),
        commands=["go test -count=1 ./..."], version="go version", marker="WAIT_CANCEL",
        rubric="queue.go 只检查进入前的取消。让 acquire 返回前触发 cancel，获锁后仍追加且返回成功。现有测试只走成功分支。")


def typescript():
    routes = range(24)
    files = {f"src/r{i}.ts": """import type { Identity } from './index';

export function allow(user: Identity, row: Identity): boolean {
  return user.org === row.org && user.id === row.id;
}
""" for i in routes}
    files["src/index.ts"] = "".join(f"import {{ allow as r{i} }} from './r{i}';\n" for i in routes) + """
export interface Identity { org: string; id: number }
const rules = [""" + ", ".join(f"r{i}" for i in routes) + """];
export function canRead(route: number, user: Identity, row: Identity): boolean {
  return rules[route](user, row);
}
"""
    files["test.ts"] = """import { canRead } from './src/index';

const user = { org: 'a', id: 7 };
for (let route = 0; route < 24; route++) {
  if (!canRead(route, user, user) || canRead(route, user, { org: 'a', id: 8 })) {
    throw Error('owner check');
  }
}
"""
    return dict(
        contract="canRead 处理 0 至 23 号路由，只有组织和用户编号同时与数据所属者一致才允许读取。编号仅在组织内唯一。",
        config={"tsconfig.json": {"compilerOptions": {"strict": True, "target": "ES2020", "module": "commonjs",
                  "outDir": "build", "noEmitOnError": True, "types": []}, "include": ["src/*.ts", "test.ts"]}},
        files=files,
        probe={"test.ts": files["test.ts"] + """
for (let route = 0; route < 24; route++) {
  if (canRead(route, user, { org: 'b', id: 7 })) throw Error('CROSS_ORG_' + route);
}
"""},
        mutation=("src/r17.ts", "user.org === row.org && ", ""),
        commands=["tsc -p .", "node build/test.js"], version="tsc --version", marker="CROSS_ORG_17",
        rubric="src/index.ts 将 17 号路由分发给 src/r17.ts。不同组织同一编号获准读取。现有全路由测试只比较了同一组织。")


def flutter():
    reset = """  @override
  void didUpdateWidget(Detail oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.id != widget.id) expanded = false;
  }

"""
    imports = """import 'package:flutter_test/flutter_test.dart';
import 'package:sample/detail.dart';

"""
    return dict(
        contract="Detail 首次只显示 more，点击展开当前记录。父组件刷新同一 id 时保持展开，原位切换到另一 id 时恢复折叠。",
        config={"pubspec.yaml": """name: sample
environment:
  sdk: '>=3.0.0 <4.0.0'
dependencies:
  flutter:
    sdk: flutter
dev_dependencies:
  flutter_test:
    sdk: flutter
"""},
        files={"lib/detail.dart": """import 'package:flutter/widgets.dart';

class Detail extends StatefulWidget {
  final String id;
  const Detail(this.id, {super.key});

  @override
  State<Detail> createState() => _DetailState();
}

class _DetailState extends State<Detail> {
  bool expanded = false;

""" + reset + """  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: () => setState(() => expanded = true),
      child: Text(expanded ? widget.id : 'more', textDirection: TextDirection.ltr),
    );
  }
}
""", "test/detail_test.dart": imports + """void main() {
  testWidgets('expand', (tester) async {
    await tester.pumpWidget(const Detail('a'));
    await tester.tap(find.text('more'));
    await tester.pump();
    expect(find.text('a'), findsOneWidget);
  });
}
"""},
        probe={"test/change_test.dart": imports + """void main() {
  testWidgets('update record', (tester) async {
    await tester.pumpWidget(const Detail('a'));
    await tester.tap(find.text('more'));
    await tester.pumpWidget(Detail('a'));
    expect(find.text('a'), findsOneWidget);
    await tester.pumpWidget(const Detail('b'));
    expect(find.text('more'), findsOneWidget, reason: 'SWITCH_RECORD');
    expect(find.text('b'), findsNothing);
  });
}
"""},
        mutation=("lib/detail.dart", reset, ""),
        commands=["flutter --no-version-check pub get --offline", "flutter --no-version-check test --no-pub --reporter expanded"],
        version="flutter --no-version-check --version", marker="SWITCH_RECORD",
        rubric="lib/detail.dart 在同一位置复用 State。展开 a 后切换到 b 仍显示 b，缺少 id 变化时的重置。现有测试没有父组件刷新。")


CASES = {"go": go, "typescript": typescript, "flutter": flutter}


def variant(case):
    path, old, new = case["mutation"]
    source = case["files"][path]
    if source.count(old) != 1:
        raise ValueError(f"expected unique mutation in {path}")
    return {**case["files"], path: source.replace(old, new)}


def populate(repo, files):
    for path, content in files.items():
        write(repo / path, content)


def prepare(folder, case):
    repo = folder / "project"
    readme = case["contract"] + "\n\n在项目根目录运行 `" + " && ".join(case["commands"]) + "`。\n"
    populate(repo, {**case["config"], "README.md": readme, ".gitignore": "/build/\n/.dart_tool/\n/pubspec.lock\n"})
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                                     "-c", "commit.gpgsign=false", "commit", "-qm", "contract"]):
        subprocess.run(["git", "-C", repo, *args], check=True, env=env())
    populate(repo, variant(case))
    return dict(status="prepared", project=str(repo))


def exercise(folder, case):
    commands = case["commands"]
    missing = [cmd.split()[0] for cmd in commands if not shutil.which(cmd.split()[0])]
    if missing:
        return dict(status="skipped", missing=sorted(set(missing)))
    with tempfile.TemporaryDirectory(prefix="stack-") as directory:
        root = Path(directory).resolve()
        tools = dict(PATH=os.environ["PATH"], HOME=str(root), TMPDIR=str(root),
                     GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                     GOPATH=str(root / "go"), GOCACHE=str(root / "cache"), GOPROXY="off", GOSUMDB="off",
                     GOTOOLCHAIN="local", GOENV="off", GOWORK="off", CI="true",
                     FLUTTER_SUPPRESS_ANALYTICS="true", DART_SUPPRESS_ANALYTICS="true")
        if commands[0].startswith("flutter "):
            # Reuse cached packages, keeping pub's project tracking in the disposable home.
            source = Path(os.environ.get("PUB_CACHE", Path.home() / ".pub-cache")).resolve()
            cache = root / "pub-cache"
            cache.mkdir()
            for name in ("hosted", "hosted-hashes"):
                if (source / name).is_dir():
                    (cache / name).symlink_to(source / name, target_is_directory=True)
            tools["PUB_CACHE"] = str(cache)
        version = subprocess.check_output(case["version"].split(), cwd=root, env=tools, timeout=60, text=True)
        codes = {}
        for phase, files in (("public", variant(case)), ("correct", {**case["files"], **case["probe"]}),
                             ("mutant", {**variant(case), **case["probe"]})):
            repo = root / phase
            populate(repo, {**case["config"], **files})
            for i, command in enumerate(commands):
                proc = subprocess.run(command.split(), cwd=repo, env=tools, timeout=180, text=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                write(folder / f"{phase}-{i}.log", proc.stdout)
                negative = phase == "mutant" and i == len(commands) - 1
                if proc.returncode != int(negative) or (negative and case["marker"] not in proc.stdout):
                    raise ValueError(f"unexpected {phase} result for {command}, see {phase}-{i}.log")
            codes[phase] = proc.returncode
        return dict(status="passed", version=version.strip(), commands=commands,
                    test_exit_codes=codes, marker=case["marker"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stack", action="append", choices=CASES)
    parser.add_argument("--prepare", action="store_true", help="create disposable projects without invoking toolchains")
    args = parser.parse_args()
    output = ROOT / "build/validation"
    output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="stacks-", dir=output))
    print(run, flush=True)
    results = {}
    for name in dict.fromkeys(args.stack or CASES):
        folder = run / name
        folder.mkdir()
        case = CASES[name]()
        write(folder / "rubric.md", case["rubric"] + "\n")
        try:
            result = (prepare if args.prepare else exercise)(folder, case)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result = dict(status="failed", reason=str(exc))
        results[name] = result
        print(name, result, flush=True)
    write(run / "summary.json", results)
    return int(any(row["status"] == "failed" for row in results.values()))


if __name__ == "__main__":
    sys.exit(main())
