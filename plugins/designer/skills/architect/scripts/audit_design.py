#!/usr/bin/env python3
"""Inventory template sections, risks, table fields and contract locators. Output JSON to stdout.

This is a worklist, not a compliance verdict. A source/requirement/test review
is needed even when every structural check passes. Complex Markdown and custom
layouts require the caller to verify the corresponding items separately.
"""
import argparse
from collections import defaultdict
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote

sys.dont_write_bytecode = True
from coverage_map import leads
from case_history import compare as compare_cases
from document_format import check_objects, project_file_references
from document_gate import check_body
from design_header import check_header, header_schema, title_of
from case_locations import feature_title, CASE_ID, check_cases, definition_role
from design_impact import collect_callers, definitions, impact, references
from rendered_prose import collect_declarations, parse_tokens, review_rendering
from read_section import sections
from table_headers import check as check_headers
from table_headers import document_links, module_link_problem, no_risk, scan, split_link, visible_lines


ASSETS = Path(__file__).resolve().parent.parent / "assets"
BARE = re.compile(r"§\s*\d+(?:\.\d+)*(?:\s*[/、,，]\s*§?\s*\d+(?:\.\d+)*)*")
DEPENDENCY_FIELDS = ("依赖模块", "预期用途", "关联接口或类型")


def infer_template(path):
    if path == Path("index.md"):
        return "design-index.md"
    if path == Path("visual-spec.md"):
        return "visual-spec.md"
    if path.parts[0] == "external-service":
        return "api-service.md" if path.name == "index.md" else "api-module.md"
    if len(path.parts) == 2 and path.name == "index.md":
        return "design-module.md"
    return None


def section_key(title):
    num = re.match(r"^(\d+(?:\.\d+)*)(?:[.、]\s*|\s+)", title)
    return num[1] if num else title.split("（")[0].strip()


def schema(text, name):
    tokens = parse_tokens(text)
    heads, tables = scan(text, tokens=tokens)
    fixed = defaultdict(list)
    heading_at = {h["line"]: h for h in heads}
    current = ""
    for n, line in visible_lines(text, tokens=tokens):
        if n in heading_at:
            current = section_key(heading_at[n]["title"])
        label = re.match(r"^(?:- )?\*\*([^*]+)\*\*\s*[:：]", line)
        if label and current in ("1", "5.3", "7", "8.1", "8.3", "8.4") and not any(
                word in line for word in ("按需", "仅有", "无则", "没有时", "可省略")):
            fixed[current].append(label[1])
    case_types = []
    for table in tables:
        if "测试场景" in table["fields"] and "类型" in table["fields"] and table["rows"]:
            case_types = table["rows"][0][1][table["fields"].index("类型")].strip("{} ").split("/")
    return dict(name=name, header_fields=header_schema(tokens),
                top=[h["title"] for h in heads if h["level"] == 2 and "按需" not in h["title"] and name != "visual-spec.md"],
                headings=[h["title"] for h in heads if h["level"] >= 2], fixed_labels=fixed,
                case_types=case_types, tables=[dict(section=t["section"][1:], fields=t["fields"]) for t in tables])


def audit(text, spec, tokens, file):
    table_issues = []
    heads, tables = scan(text, tokens=tokens, issues=table_issues)
    issues = defaultdict(list)
    contracts = []
    shared_entries = defaultdict(list)
    models = defaultdict(list)
    for model in spec.get("tables", []):
        if model["section"]:
            models[section_key(model["section"][-1])].append(model["fields"])
    present = set()
    if spec.get("name") == "design-module.md":
        for heading in heads:
            if re.fullmatch(r"(?:[0-9.]+\s+)?实现映射(?:[（(].*[）)])?", heading["title"]):
                issues["obsolete_implementation_mapping"].append(heading["line"])
    observed = {section_key(h["title"]): h["title"] for h in heads if h["level"] == 2}
    for title in spec.get("top", []):
        if title not in observed.values():
            issues["section_missing_or_renamed"].append(dict(expected=title, actual=observed.get(section_key(title))))
    for t in tables:
        header = t["fields"]
        # A group heading does not change the enclosing template section.
        where = next((s for s in reversed(t["section"]) if section_key(s) in models),
                     t["section"][-1] if t["section"] else "")
        key = section_key(where)
        present.add((key, tuple(header)))
        # A numbered section may contain several alternative or conditional tables.
        # List expectations for comparison; matching the table's shape is not proof of applicability.
        candidates = models.get(key)
        if candidates and header not in candidates:
            issues["compare_table_to_template"].append(dict(line=t["line"], section=where, actual=header, expected=candidates))
        index = "API 定义" in header and "功能" in header
        binding = spec.get("name") == "design-module.md" and (
            key == "1.1" or all(field in header for field in DEPENDENCY_FIELDS))
        dependency = binding or any(word in where for word in ("依赖", "调用方", "契约归属"))
        if index:
            target_column = header.index("API 定义")
        elif binding:
            target_column = header.index("关联接口或类型") if "关联接口或类型" in header else 2
        else:
            target_column = None
        for n, row in t["rows"]:
            if spec.get("name") == "design-index.md" and key == "3.1" and "模块标识" in header:
                col = header.index("模块标识")
                cells = t["links"][n]
                problem = module_link_problem(cells[col] if col < len(cells) else [], file)
                if problem:
                    table_issues.append(dict(line=n, problem=problem))
            if len(row) != len(header):
                issues["table_width"].append(n)
            for column, value in enumerate(row):
                if BARE.fullmatch(value.strip("*` ")):
                    issues["bare_section_reference"].append(dict(line=n, section=where, column=column+1, value=value))
            if not (dependency or index):
                continue
            cells = t["links"][n]
            links = [dict(column=column, label=label, href=href)
                     for column, cell in enumerate(cells, 1) for label, href in cell]
            targets = cells[target_column] if target_column is not None and target_column < len(cells) else []
            if spec.get("name") == "design-module.md" and target_column is not None:
                if not targets:
                    issues["verify_design_definition_target"].append(dict(line=n, column=target_column+1))
                for _, href in targets:
                    url = split_link(href)
                    if url is None:
                        continue
                    line_anchor = re.fullmatch(r"L\d+(?:[-:]L?\d+)?", url.fragment)
                    if line_anchor or (url.path and not url.fragment and not url.scheme and not url.netloc):
                        issues["verify_design_definition_target"].append(dict(line=n, href=href))
            entry = dict(line=n, section=where, fields=row, links=links)
            if binding:
                purpose = header.index("预期用途") if "预期用途" in header else 1
                entry["binding"] = dict(column=target_column+1, purpose=row[purpose] if purpose < len(row) else "")
            contracts.append(entry)
            if index:
                for _, href in targets:
                    shared_entries[href].append((n,row[0]))
    # Report absent template tables as review items. Optional sections and substituted
    # project templates still require an applicability decision by the reviewer.
    visible = dict(visible_lines(text, tokens=tokens))
    no_risks = spec.get("name") == "design-index.md" and no_risk(heads, visible)
    for expected in spec.get("tables", []):
        if no_risks and expected["section"] and section_key(expected["section"][-1]) == "6.1":
            continue
        if expected["section"] and (section_key(expected["section"][-1]), tuple(expected["fields"])) not in present:
            issues["verify_missing_or_conditional_table"].append(expected)
    # Keep a sparse projection so independently installed skills scan exactly the
    # same visible prose without maintaining two Markdown parsers.
    object_findings = check_objects(text, visible, spec.get("name"), tables, heads)
    object_findings.extend(dict(line=i["line"], rule="表格待核实", detail=i["problem"]) for i in table_issues)
    prose_overrides = {n: visible.get(n, "") for n, line in enumerate(text.splitlines(), 1)
                       if visible.get(n, "") != line}
    return dict(template=spec.get("name"), object_findings=object_findings, prose_overrides=prose_overrides, headings=heads,
                tables=[dict(line=t["line"], section=t["section"], fields=t["fields"],
                             rows=[n for n,_ in t["rows"]]) for t in tables],
                format=issues, contracts=contracts, locators=[],
                shared_entries={k:v for k,v in shared_entries.items() if len(v)>1})


def check_document(path, text, tokens, doc, blocks):
    """One projection of the existing checks. Keep every rendered node in reading order."""
    kind = (doc["template"] or "").removesuffix(".md")
    headers = {}
    if kind in ("design-index", "design-module", "api-service"):
        headers = check_headers(path, kind, text=text, tokens=tokens)
        headers.pop("file", None)
    # Plain strings preserve text nodes. All other node types keep their value, including link URLs.
    rows = [[b["line"], b["end"], b["column"],
             *[value if label == "text" else [label, value] for label, value in b["nodes"]]] for b in blocks]
    return dict(template=doc["template"], **doc["rendering"], headers=headers,
                template_issues=check_body(text, tokens, kind), counterexamples=leads(doc, text),
                findings=doc["object_findings"], review=doc["format"], rendered=rows)


def main(argv=None, *, collect=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="Project design-document directory")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--file", action="append", help="Audit a changed or impacted document relative to --root; repeat for each")
    scope.add_argument("--all", action="store_true", help="Audit the whole design-document directory")
    parser.add_argument("--view", choices=["summary","inventory","contracts","format","rendered","impact","check"], default="summary")
    parser.add_argument("--case", help="In impact view, select a single complete UT or IT ID")
    parser.add_argument("--previous-root", type=Path, help="Compare case IDs to matching previous module documents in impact view")
    args = parser.parse_args(argv)
    if args.case is not None and (args.view != "impact" or not CASE_ID.fullmatch(args.case)):
        parser.error("--case requires --view impact and a full case ID such as orders-UT-001")
    root = args.root.resolve()
    previous = args.previous_root.resolve() if args.previous_root else None
    if previous and (args.view != "impact" or previous == root or not previous.is_dir() or args.case):
        parser.error("--previous-root requires a different design directory and --view impact without --case")
    if not root.is_dir():
        parser.error("design-document directory does not exist")
    files = [root / name for name in args.file] if args.file else sorted(root.rglob("*.md"))
    if not files or any(not f.resolve().is_relative_to(root) or not f.is_file() for f in files):
        parser.error("expected Markdown files within the authorized design directory")
    specs = {f.name: schema(f.read_text(encoding="utf-8"), f.name) for f in sorted(ASSETS.glob("*.md"))
             if not f.stem.endswith("test-report")}
    docs = {}
    callers = defaultdict(list)
    anchor_cache = {}
    contents = {}
    hashes = {}

    def read_document(path):
        # Use identical bytes for the digest, section parsing and anchor resolution.
        if path not in contents:
            if path.is_file():
                data = path.read_bytes()
                contents[path] = data.decode("utf-8")
                hashes[str(path.relative_to(root))] = hashlib.sha256(data).hexdigest()
            else:
                contents[path] = None
                hashes[str(path.relative_to(root))] = None
        return contents[path]

    # Extensionless, mixed-case project entry files also occur as plain literals in prose.
    project_names = sorted(p.name for p in root.parent.iterdir()
                           if re.fullmatch(r"[A-Z][A-Za-z0-9_-]*[a-z][A-Za-z0-9_-]*", p.name) and p.is_file())
    @lru_cache(maxsize=None)
    def link_target(source, href):
        url = split_link(href)
        if not url or url.scheme or url.netloc or Path(unquote(url.path)).is_absolute():
            return None, []
        try:
            target = (source.parent / unquote(url.path)).resolve() if url.path else source
            if not target.is_relative_to(root) or target.suffix.lower() != ".md" or read_document(target) is None:
                return None, []
        except (OSError, RuntimeError, ValueError):
            return None, []
        if not url.fragment:
            return target, []
        if target not in anchor_cache:
            try:
                anchors = defaultdict(list)
                parents = []
                for h in sections(read_document(target).splitlines(keepends=True)):
                    parents = [p for p in parents if p["level"] < h["level"]] + [h]
                    for anchor in set([h["anchor"], *h["aliases"]]):
                        anchors[anchor].append(parents)
                anchor_cache[target] = anchors
            except ValueError:
                anchor_cache[target] = None
        anchors = anchor_cache[target]
        return target, anchors.get(unquote(url.fragment), []) if anchors is not None else None

    parsed = {}
    for file in files:
        content = read_document(file)
        if content is None:
            parser.error("document disappeared during inventory: " + str(file.relative_to(root)))
        parsed[file] = parse_tokens(content)

    @lru_cache(maxsize=None)
    def case_index(path):
        tokens = parsed[path] if path in parsed else parse_tokens(read_document(path))
        return definitions(path.parent.name, tokens)

    @lru_cache(maxsize=None)
    def parent_title(path):
        if not path.resolve().is_relative_to(root):
            return ""
        if path in parsed:
            return title_of(parsed[path])
        content = read_document(path)
        return title_of(parse_tokens(content)) if content is not None else ""

    declarations = collect_declarations(parsed.values())
    for file, tokens in parsed.items():
        name = str(file.relative_to(root))
        text = read_document(file)
        case_rows = []
        template = infer_template(Path(name))
        if args.view == "impact":
            if template != "design-module.md":
                continue
            if tokens is None:
                docs[name] = dict(findings=[dict(line=1, rule="未解析文档", detail="缺少 markdown-it-py")])
                continue
            render_findings = []
        else:
            rendering, render_findings, blocks = review_rendering(text, include_nodes=args.view in ("rendered", "check"),
                        project_names=project_names, spec=specs.get(template), tokens=tokens, declarations=declarations)
            render_findings.extend(check_header(file, root, tokens, specs.get(template), parent_title))
            links = list(document_links(tokens, text))
            for line, _, href in links:
                if split_link(href) is None:
                    render_findings.append(dict(line=line, rule="链接地址无效", detail=href))
        if template == "design-module.md" and tokens is not None:
            @lru_cache(maxsize=None)
            def classify(href):
                target, matches = link_target(file, href)
                if not matches or len(matches) != 1:
                    return None, None
                hierarchy = matches[0]
                kind = infer_template(target.relative_to(root))
                role = definition_role(kind, hierarchy, specs.get(kind, {}).get("headings", []))
                owner = next((h["start"] for h in hierarchy if h["level"] == 3 and
                              feature_title(h["heading"])), None) if target == file else None
                return role, owner

            render_findings.extend(check_cases(tokens, classify,
                                  case_rows if args.view in ("inventory", "impact") else None))
            for i, token in enumerate(tokens):
                if token.type == "heading_open" and token.tag == "h3" and re.fullmatch(
                        r"3\.\d+[.、]?", tokens[i+1].content.strip()):
                    render_findings.append(dict(line=token.map[0]+1, rule="功能标题缺少名称",
                                                detail="功能序号后应写明业务动作"))

            @lru_cache(maxsize=None)
            def case_source(href):
                target, matches = link_target(file, href)
                if not matches or len(matches) != 1 or infer_template(target.relative_to(root)) != "design-module.md":
                    return None
                for heading in matches[0]:
                    category = {"8.2": "UT", "8.4": "IT"}.get(section_key(heading["heading"]))
                    if category:
                        leaf = matches[0][-1]
                        return target.parent.name, category, case_index(target)[0], (leaf["start"], leaf["end"])
                return None

            refs, issues = references(file.parent.name, tokens, case_index(file), case_source)
            render_findings.extend(issues)
            if args.view == "impact":
                heads, tables = scan(text, tokens=tokens)
                def resolve_document(href):
                    target, _ = link_target(file, href)
                    return str(target.relative_to(root)) if target else None

                collect_callers(callers, name, tables, resolve_document)
                projection = impact(heads, tables, case_rows, refs, render_findings, args.case,
                                    lambda href: classify(href)[1])
                if projection is not None:
                    if previous:
                        try:
                            history, problems = compare_cases(previous, name, tokens, case_index(file)[0])
                        except (OSError, ValueError, RuntimeError) as exc:
                            problems = [dict(line=1, rule="无法比较旧版", detail=str(exc))]
                            history = None
                        projection["findings"].extend(problems)
                        if history and projection["findings"]:
                            history["next_number"] = None
                        projection["history"] = history
                    docs[name] = projection
                continue
        if args.view == "rendered":
            docs[name] = dict(rendering=rendering, findings=render_findings, blocks=blocks)
            continue
        doc = audit(text, specs.get(template, {}), tokens, file)
        doc["rendering"] = rendering
        if template == "design-module.md":
            doc["case_rows"] = case_rows
        doc["object_findings"].extend(render_findings)
        if doc["template"] in ("design-module.md", "design-index.md"):
            doc["object_findings"].extend(project_file_references(dict(visible_lines(text, tokens)), file, root, links))
        # Snapshot direct design links in prose as well as in indexed contracts.
        # A target document is fingerprinted, not implicitly added to the review scope.
        resolved = {}
        for line, label, href in links:
            url = split_link(href)
            if url and not url.fragment and not unquote(url.path).lower().endswith(".md"):
                continue
            target, matches = link_target(file, href)
            info = {}
            if target is None:
                info["target_review"] = "目标未纳入快照，核实链接、设计目录边界或外部版本"
            else:
                info["target"] = str(target.relative_to(root))
                if url.fragment:
                    info["headings"] = ([(path[-1]["start"], path[-1]["heading"]) for path in matches]
                                        if matches is not None else None)
                    if not matches or len(matches) != 1:
                        info["target_review"] = "锚点未唯一定位，按实际渲染结果核实"
            if "target_review" in info:
                doc["format"]["verify_unresolved_locator"].append(dict(line=line, href=href, reason=info["target_review"]))
            doc["locators"].append(dict(line=line, label=label, href=href, **info))
            resolved[href] = info
        for entry in doc["contracts"]:
            for link in entry["links"]:
                link.update(resolved.get(link["href"], {}))
        if args.view == "inventory" and template:
            doc["template_issues"] = check_body(text, tokens, template.removesuffix(".md"))
            doc["counterexamples"] = leads(doc, text)
        if args.view == "check":
            try:
                docs[name] = check_document(file, text, tokens, doc, blocks)
            except (OSError, ValueError) as exc:
                parser.error(str(exc))
        elif args.view == "format":
            if doc["object_findings"]:
                docs[name] = doc["object_findings"]
        elif args.view=="summary":
            groups=defaultdict(list)
            for item in doc["format"].get("bare_section_reference",[]):
                groups[item["section"]].append(item["line"])
            docs[name]=dict(template=doc["template"], headings=len(doc["headings"]),tables=len(doc["tables"]),
                            object_findings=len(doc["object_findings"]), format_checks={k:len(v) for k,v in doc["format"].items()},
                            bare_reference_lines=groups, contract_rows=len(doc["contracts"]), reused_index_targets=doc["shared_entries"])
        elif args.view=="contracts":
            docs[name]=doc["contracts"]
        else:
            docs[name]=doc
    if args.view == "check":
        # The raw inventory is intentionally a separate versioned protocol for contract_review.py.
        print(json.dumps(dict(sha256=hashes, documents=docs), ensure_ascii=False, separators=(",", ":")))
        return int(any(not doc["parser"] or not doc["template"] or doc["findings"]
                       or doc["template_issues"] or doc["headers"].get("issues") for doc in docs.values()))
    if args.view == "impact":
        for name, doc in docs.items():
            if name in callers:
                doc["referenced_by"] = callers[name]
        print(json.dumps(dict(documents=docs, case=args.case,
                         limit="仅列所选模块文档的直接线索。依赖及调用方属模块级候选，须核对原始需求、真实调用及断言。"),
                         ensure_ascii=False))
        return int(not docs or any(doc["findings"] for doc in docs.values()))
    if args.view == "rendered":
        print(json.dumps(docs, ensure_ascii=False))
        return int(any(not doc["rendering"]["parser"] for doc in docs.values()))
    output = dict(templates=specs if args.view == "inventory" else list(specs), documents=docs)
    if args.view == "inventory":
        output["snapshot"] = dict(version=2, scope="all" if args.all else "files", sha256=hashes)
    if collect and args.view == "inventory":
        return output
    if args.view == "format":
        print(json.dumps(docs, ensure_ascii=False, indent=2))
        return int(bool(docs))
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__=="__main__":
    sys.exit(main())
