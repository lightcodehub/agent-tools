"""Suggest review depth and reading from an inventory. Never decide acceptance."""
from pathlib import PurePosixPath
import re


# Prefer operations and contract files over isolated words such as "async" or "data".
PATH_RULES = {
    "persistence": r"(?:^|/)(?:migrations?|schema)(?:/|\.sql$)",
    "transaction-recovery": r"(?:^|/)(?:rollback|recovery|upgrade|migrations?)(?:/|\.)",
    "api-compatibility": r"\.(?:proto|graphqls?)$|(?:^|/)(?:openapi|swagger|authz|permissions?)\.",
    "build-deployment": (r"(?:^|/)(?:\.github/workflows|\.gitlab-ci|deploy|deployment|helm|k8s)/"
                         r"|(?:^|/)(?:dockerfile|makefile|jenkinsfile|\.gitlab-ci|build|deploy|release)(?:\.|$)"
                         r"|(?:^|/)(?:package(?:-lock)?\.json|pyproject\.toml|requirements\.txt|go\.(?:mod|sum)"
                         r"|cargo\.(?:toml|lock)|pubspec\.(?:yaml|lock)|pom\.xml|cmakelists\.txt)$"),
}
CODE_RULES = {
    "concurrency": (r"\b(?:mutex|rwmutex|semaphore|synchronized|atomic|lock_guard|shared_mutex)\b"
                    r"|\b(?:r?lock|r?unlock|acquire|compare_?and_?swap|with_?lock|create_task)\s*\("
                    r"|\bgo\s+[\w.]+\s*\(|\b(?:with|async with)\s+[\w.]*lock\b"),
    "async-cancellation": (r"\b(?:cancel(?:led|ed|lation_?token|_?task|_?request)?|abort_?controller|abort_?signal)\b"
                           r"|\b(?:abort|with_?timeout|with_?cancel|is_?cancell?ed|create_task)\s*\("
                           r"|\b(?:ctx|context)\.(?:done|err)\s*\("),
    "persistence": (r"\b(?:delete\w*|truncate|upsert|persist|save_?state|migrate)\s*\("
                    r"|\b(?:db|store|repository|session)\.(?:save|put|remove|insert|update)\s*\("),
    "transaction-recovery": (r"\b(?:transaction|transactional|rollback|roll_back|recovery|savepoint)\b"
                             r"|\b(?:commit|begin_?tx|begin_?transaction|restore|upgrade|migrate|resume"
                             r"|(?:start|resume|run)_?(?:recovery|upgrade|rollback))\s*\("),
    "api-compatibility": (r"\b(?:authz?|(?:is_?)?authori[sz](?:e|ed|ation)|permissions?|is_?admin|allow_?anonymous"
                          r"|(?:check|has|require|can|verify)_?(?:auth|access|permission|role|scope|write|read))\b"
                          r"|\b(?:router|app)\.(?:get|post|put|patch|delete|route)\s*\("),
    "file-operations": (r"\b(?:unlink|rmtree|rmdir|rename|removeall|write_?(?:file|bytes|text)|fsync)\s*\("
                        r"|\b(?:os|fs|file|directory)\.(?:remove|replace|delete|rename|rm)\s*\("
                        r"|(?:^|[;&|]\s*)(?:sudo\s+)?(?:rm|remove-item)\s+"),
    "build-deployment": r"\b(?:docker\s+(?:build|push)|kubectl\s+(?:apply|rollout)|npm\s+publish)\b",
}
PATH_RULES = {topic: re.compile(pattern, re.I) for topic, pattern in PATH_RULES.items()}
CODE_RULES = {topic: re.compile(pattern, re.I) for topic, pattern in CODE_RULES.items()}
SQL = re.compile(r"\b(?:delete\s+from|truncate|(?:create|alter|drop)\s+table"
                 r"|insert\s+into|update\s+\w+\s+set)\b", re.I)
SQL_SOURCE = re.compile(r"\b(?:(?:exec(?:ute|context)?|query|executemany)\s*\(|(?:sql|query|statement)\s*:?=)", re.I)
LITERALS = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`|//.*|#.*|/\*.*?\*/''')
TEXT = {".txt", ".log", ".csv", ".tsv", ".html", ".svg", ".xml", ".snap", ".po", ".mdx"}


def patches(batches, contents):
    # Units can split one line and a new patch for the same path may show index-only changes.
    parts = []
    for batch in batches:
        for unit in batch["units"]:
            if not unit["offset"]:
                if parts:
                    yield path, method, b"".join(parts)
                path, method, parts = unit["path"], batch["method"], []
            parts.append(contents[unit["id"]])
    if parts:
        yield path, method, b"".join(parts)


def changed_lines(patch):
    hunk = False
    for line in patch.split(b"\n"):
        if line.startswith(b"diff --git "):
            hunk = False
        elif line.startswith(b"@@ "):
            hunk = True
        elif hunk and line.startswith((b"+", b"-")):
            yield line[1:].decode("utf-8", errors="replace").strip()


def assess(batches, contents):
    """Report the first matching path for each topic, without copying source into the plan."""
    paths, triggers = set(), {}
    changes = 0
    for path, method, patch in patches(batches, contents):
        paths.add(path)
        item = PurePosixPath(path.lower())
        text = item.suffix in TEXT or item.name in {"readme", "license", "changelog"}
        if method == "test":
            triggers.setdefault("test-effectiveness", path)
        elif method not in {"document", "report"} and (not text or item.name in {"requirements.txt", "pom.xml"}):
            for topic, pattern in PATH_RULES.items():
                if pattern.search(path):
                    triggers.setdefault(topic, path)
        scan = method in {"source", "config"} and not text
        for line in changed_lines(patch):
            changes += 1
            if not scan or line.startswith(("#", "//", "/*", "* ", "-- ")):
                continue
            code = LITERALS.sub("", line)
            if (item.suffix == ".sql" or SQL_SOURCE.search(code)) and SQL.search(line):
                triggers.setdefault("persistence", path)
            for topic, pattern in CODE_RULES.items():
                if topic not in triggers and pattern.search(code):
                    triggers[topic] = path

    files = len(paths)
    if triggers.keys() - {"test-effectiveness"} or files >= 12 or changes >= 500 or len(batches) >= 4:
        level = "complex"
    elif files <= 2 and 0 < changes <= 40:
        level = "small"
    else:
        level = "normal"
    reasons = [f"{files} 个路径，增删 {changes} 行，初始分为 {len(batches)} 批"]
    reasons.extend(f"{topic} · {path}" for topic, path in triggers.items())
    return dict(level=level, topics=list(triggers), reasons=reasons)
