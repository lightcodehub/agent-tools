"""Optional immutable inventory cache. Only parsed inputs, never decisions or test outcomes."""
import hashlib
import json
from pathlib import Path
import sys

from document_format import project_file_references
from rendered_prose import parse_tokens
from snapshot import require_ignored
from table_headers import document_links


def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def rules():
    here = Path(__file__).resolve().parent
    import markdown_it
    versions = [list(sys.version_info[:3]), getattr(markdown_it, "__version__", "")]
    files = [*here.glob("*.py"), *(here.parent/"assets").glob("*.md")]
    return checksum([versions, sorted((p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in files)])


def project_links(data, contents):
    """Keep real links, including targets that did not yet exist at the time of parsing."""
    return {name: list(document_links(parse_tokens(contents[name]), contents[name]))
            for name, doc in data["documents"].items()
            if doc["template"] in ("design-index.md", "design-module.md")}


def references_current(root, data, contents, links):
    # The design snapshot covers Markdown targets. Other project references depend
    # on filesystem existence and symlink resolution, even for Git-ignored paths.
    for name, targets in links.items():
        doc = data["documents"][name]
        visible = {n: doc["prose_overrides"].get(str(n), line)
                   for n, line in enumerate(contents[name].splitlines(), 1)}
        expected = [item for item in doc["object_findings"] if item["rule"] == "项目文件用途"]
        if project_file_references(visible, root/name, root, targets) != expected:
            return False
    return True


def inventory(args, verify):
    """Always regenerate for reconciliation. Cache lookup validates the scope, rules and dependencies."""
    from audit_design import main as audit
    root = args.root.resolve()
    select = sorted(set(args.file or []))
    options = [part for name in select for part in ("--file", name)] or ["--all"]
    cache = args.cache_dir
    policy = rules()
    if cache and not args.decisions:
        # Only use explicitly authorised, ignored project-local storage.
        parent = root.parent
        location = parent/cache
        require_ignored(parent, location/"probe.json")
        labels = sorted(p.name for p in parent.iterdir() if p.is_file())
        key = checksum([str(root), policy, select, labels])
        record = location/(key+".json")
        require_ignored(parent, record)
        if record.is_file():
            try:
                saved = json.loads(record.read_text(encoding="utf-8"))
                data, links = saved["inventory"], saved["links"]
                if (saved["key"] == key and saved["digest"] == checksum([data, links])
                        and (not select or sorted(data["documents"]) == select)
                        and references_current(root, data, verify(root, data), links)):
                    return data, "hit", policy
            except (OSError, KeyError, ValueError, TypeError, AttributeError):
                pass
    data = audit(["--root", str(root), "--view", "inventory", *options], collect=True)
    data = json.loads(json.dumps(data))  # Match the externally supplied inventory's key types.
    if not cache or args.decisions:
        return data, "fresh", policy
    location.mkdir(parents=True, exist_ok=True)
    require_ignored(parent, record)
    # Do not replace an unrecognised file. A new session may use a different cache directory.
    if record.exists():
        return data, "stale", policy
    links = project_links(data, verify(root, data))
    try:
        with record.open("x", encoding="utf-8") as out:
            json.dump(dict(key=key, digest=checksum([data, links]), inventory=data, links=links),
                      out, ensure_ascii=False)
    except FileExistsError:
        pass
    return data, "miss", policy
