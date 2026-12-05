"""Read-only source-bound function, call and local value-flow candidates.

The existing SpecMesh Map is the source manifest and identity authority.
No target code, package manager, import, model or compiler plugin is executed.
"""
from __future__ import annotations
import ast
from collections import Counter, defaultdict
import hashlib
import html
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import subprocess
import os
from urllib.parse import urlencode

JS_EXT = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
MAX_FILES = 600
MAX_FILE_BYTES = 256 * 1024
MAX_BYTES = 12 * 1024 * 1024
MAX_FUNCTIONS = 6000
MAX_ITEMS = 60
MAX_EDGES = 16000
AUTHORITY = "static_candidate_not_runtime"
ROUTE = re.compile(r"/[A-Za-z0-9_./{}:-]{0,180}\Z")


def read_bound(root, row, maximum=MAX_FILE_BYTES):
    relative = row["path"]
    p = PurePosixPath(relative)
    if p.is_absolute() or not p.parts or ".." in p.parts or ".git" in p.parts:
        raise ValueError("invalid_source_path")
    path = root.joinpath(*p.parts)
    if any(parent.is_symlink() for parent in (path, *path.parents) if parent != root and parent.is_relative_to(root)):
        raise ValueError("symlink_source_not_analyzed")
    if not path.is_file() or path.stat().st_size > maximum:
        raise ValueError("source_size_or_type_limit")
    with path.open("rb") as handle:
        raw = handle.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("source_size_limit")
    if hashlib.sha256(raw).hexdigest() != row["source_sha256"]:
        raise ValueError("source_changed_since_map")
    return raw.decode("utf-8"), len(raw)


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = dotted(node.value)
        return prefix + "." + node.attr if prefix else ""
    return ""


def shape(node, depth=0):
    if node is None:
        return "none"
    if depth >= 3:
        return type(node).__name__
    name = dotted(node)
    if name:
        return name[:180]
    if isinstance(node, ast.Constant):
        return "<" + type(node.value).__name__ + ">"
    if isinstance(node, ast.Call):
        return (dotted(node.func) or "<callable>")[:120] + "(…)"
    if isinstance(node, ast.Subscript):
        return shape(node.value, depth+1) + "[…]"
    if isinstance(node, (ast.Tuple, ast.List)):
        return "[" + ", ".join(shape(x, depth+1) for x in node.elts[:6]) + "]"
    if isinstance(node, ast.BinOp):
        return shape(node.left, depth+1) + " " + type(node.op).__name__ + " " + shape(node.right, depth+1)
    return "<" + type(node).__name__ + ">"


def function_row(path, name, line, parameters, description="", kind="function"):
    return {"id": "code://" + path + "#" + name, "path": path, "name": name,
            "line": line, "kind": kind, "parameters": parameters[:MAX_ITEMS],
            "description": description[:280], "calls": [], "assignments": [],
            "returns": [], "routes": [], "limited": False,
            "authority": AUTHORITY}


def append(row, field, item):
    if len(row[field]) < MAX_ITEMS:
        row[field].append(item)
    else:
        row["limited"] = True


class PythonBody(ast.NodeVisitor):
    def __init__(self, row):
        self.row = row

    def visit_FunctionDef(self, node):
        pass

    visit_AsyncFunctionDef = visit_FunctionDef
    visit_ClassDef = visit_FunctionDef
    visit_Lambda = visit_FunctionDef

    def visit_Call(self, node):
        append(self.row, "calls", {"callee": dotted(node.func) or "<dynamic>",
               "line": node.lineno, "arguments": [shape(a) for a in node.args[:12]] +
               [str(k.arg or "**") + "=" + shape(k.value) for k in node.keywords[:12]]})
        self.generic_visit(node)

    def visit_Assign(self, node):
        append(self.row, "assignments", {"line": node.lineno,
               "target": ", ".join(shape(t) for t in node.targets[:6]), "value": shape(node.value)})
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            append(self.row, "assignments", {"line": node.lineno,
                   "target": shape(node.target), "value": shape(node.value)})
        self.generic_visit(node)

    def visit_Return(self, node):
        append(self.row, "returns", {"line": node.lineno, "value": shape(node.value)})
        self.generic_visit(node)


def python_facts(path, source):
    tree = ast.parse(source, filename=path)
    imports, functions = {}, []
    is_package = path.endswith("/__init__.py") or path == "__init__.py"
    package = path[:-3].split("/") if is_package else path[:-3].split("/")[:-1]
    if is_package:
        package = package[:-1]
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.asname or alias.name.split(".")[0]
                module = alias.name if alias.asname else alias.name.split(".")[0]
                imports[name] = {"module": module, "member": None}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                ascend = node.level - 1
                if ascend > len(package):
                    continue
                parts = package[:len(package)-ascend] + (node.module or "").split(".")
                module = ".".join(x for x in parts if x)
            else:
                module = node.module or ""
            for alias in node.names:
                if alias.name != "*":
                    imports[alias.asname or alias.name] = {"module": module, "member": alias.name}

    def collect(node, owner=""):
        args = node.args
        params = [a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]]
        if args.vararg:
            params.append("*" + args.vararg.arg)
        if args.kwarg:
            params.append("**" + args.kwarg.arg)
        doc = (ast.get_docstring(node) or "").splitlines()
        row = function_row(path, (owner + "." if owner else "") + node.name,
                           node.lineno, params, doc[0] if doc else "",
                           "method" if owner else "function")
        for d in node.decorator_list:
            if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.args:
                method = d.func.attr.upper()
                value = d.args[0]
                if (method in {"GET", "POST", "PUT", "PATCH", "DELETE"} and
                        isinstance(value, ast.Constant) and isinstance(value.value, str)
                        and ROUTE.fullmatch(value.value)):
                    append(row, "routes", {"role": "handler", "method": method,
                          "path": value.value, "line": d.lineno})
        visitor = PythonBody(row)
        for child in node.body:
            visitor.visit(child)
        functions.append(row)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            collect(node)
        elif isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    collect(member, node.name)
    return {"path": path, "language": "python", "imports": imports,
            "functions": functions[:MAX_ITEMS * 5], "limited": len(functions) > MAX_ITEMS * 5}


def typescript_path(explicit=None):
    if explicit:
        p = Path(explicit).expanduser().resolve(strict=True)
        if not p.is_file() or p.name != "typescript.js":
            raise ValueError("expected explicit path to TypeScript lib/typescript.js")
        return p
    tsc = shutil.which("tsc")
    if tsc:
        resolved = Path(tsc).resolve()
        for path in (resolved.parent / "typescript.js", resolved.parent.parent / "lib/typescript.js"):
            if path.is_file():
                return path
    return None


def js_facts(files, explicit=None):
    engine = typescript_path(explicit)
    node = shutil.which("node")
    if not engine or not node:
        return None, "typescript_ast_unavailable"
    if not files:
        return [], None
    script = Path(__file__).with_name("mesh_ts.cjs")
    try:
        # Never resolve a module from the inspected project. The parser is
        # installed by the operator and the working directory is the tool's.
        env = {k: v for k, v in os.environ.items()
               if k not in {"NODE_OPTIONS", "NODE_PATH", "NODE_V8_COVERAGE"}}
        result = subprocess.run([node, str(script), str(engine)], cwd=script.parent,
                                input=json.dumps(files, ensure_ascii=False), text=True,
                                capture_output=True, timeout=75, env=env)
        if result.returncode:
            return None, "typescript_ast_failed"
        data = json.loads(result.stdout)
        if not isinstance(data, list):
            raise ValueError("invalid_typescript_result")
        return data, None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None, "typescript_ast_failed"


def _module_paths(path, module, paths, language):
    if language == "python":
        base = module.replace(".", "/")
        return [x for x in (base + ".py", base + "/__init__.py") if x in paths]
    if not module.startswith(("./", "../")):
        return []
    base = posixpath.normpath(posixpath.join(posixpath.dirname(path), module))
    if base == ".." or base.startswith("../") or base.startswith("/"):
        return []
    candidates = [base] + [base + ext for ext in sorted(JS_EXT)] + [
        base + "/index" + ext for ext in sorted(JS_EXT)]
    # TS source is frequently imported with its emitted .js extension.
    if base.endswith((".js", ".mjs", ".cjs")):
        stem = base.rsplit(".", 1)[0]
        candidates.extend(stem + ext for ext in (".ts", ".tsx", ".mts", ".cts"))
    return sorted(set(x for x in candidates if x in paths))


def resolve_edges(units, functions):
    by_name = defaultdict(list)
    paths = {u["path"] for u in units}
    unit_map = {u["path"]: u for u in units}
    for f in functions:
        by_name[(f["path"], f["name"])].append(f["id"])
    edges, seen, counts = [], set(), Counter()

    def add(a, b, kind, line):
        key = (a, b, kind, line)
        if key not in seen:
            if len(edges) >= MAX_EDGES:
                counts["edge_limit"] += 1
                return
            seen.add(key)
            edges.append({"from": a, "to": b, "kind": kind, "line": line,
                          "authority": AUTHORITY})

    handlers = defaultdict(list)
    for f in functions:
        for route in f["routes"]:
            if route["role"] == "handler":
                handlers[(route["method"], route["path"])].append(f["id"])

    for f in functions:
        u = unit_map[f["path"]]
        for call in f["calls"]:
            callee = call["callee"]
            parts = callee.split(".")
            candidates = []
            alias = u["imports"].get(parts[0])
            if alias:
                members = ([alias["member"]] if alias.get("member") else []) + parts[1:]
                if members:
                    for path in _module_paths(f["path"], alias["module"], paths, u["language"]):
                        candidates.extend(by_name.get((path, ".".join(members)), []))
                    # Python "from package import module; module.fn()"
                    if alias.get("member") and len(parts) > 1 and u["language"] == "python":
                        for path in _module_paths(f["path"], alias["module"] + "." + alias["member"], paths, "python"):
                            candidates.extend(by_name.get((path, ".".join(parts[1:])), []))
            elif len(parts) == 1:
                candidates = by_name.get((f["path"], callee), [])
            elif len(parts) == 2 and parts[0] in {"self", "cls", "this"} and "." in f["name"]:
                candidates = by_name.get((f["path"], f["name"].rsplit(".", 1)[0] + "." + parts[1]), [])
            candidates = sorted(set(candidates))
            if len(candidates) == 1:
                add(f["id"], candidates[0], "calls", call["line"])
            else:
                counts["ambiguous_calls" if candidates else "unresolved_calls"] += 1
        for route in f["routes"]:
            if route["role"] == "client":
                candidates = handlers.get((route["method"], route["path"]), [])
                if len(set(candidates)) == 1:
                    add(f["id"], candidates[0], "http_literal_match", route["line"])
                else:
                    counts["unresolved_http"] += 1
    return edges, dict(counts)


def entrypoint_candidates(functions, edges):
    """Bounded static path examples; never assert a reachable runtime entry."""
    by_id = {f["id"]: f for f in functions}
    downstream = defaultdict(set)
    incoming = set()
    for e in edges:
        downstream[e["from"]].add(e["to"])
        incoming.add(e["to"])
    roots = []
    for f in functions:
        routes = f["routes"]
        if routes:
            reason = "http_literal_declaration"
        elif f["name"] in {"main", "cli", "run"}:
            reason = "conventional_name_candidate"
        elif f["id"] not in incoming and downstream[f["id"]]:
            reason = "no_observed_incoming_static_edge"
        else:
            continue
        roots.append((reason, f))
    order = {"http_literal_declaration": 0, "conventional_name_candidate": 1,
             "no_observed_incoming_static_edge": 2}
    roots.sort(key=lambda item: (order[item[0]], item[1]["path"], item[1]["line"]))
    result = []
    for reason, f in roots[:80]:
        pending = [(f["id"], 0)]
        seen = set()
        trace = []
        while pending and len(trace) < 24:
            identity, depth = pending.pop(0)
            if identity in seen:
                continue
            seen.add(identity)
            node = by_id[identity]
            trace.append({"id": identity, "path": node["path"], "line": node["line"],
                          "depth": depth, "parameters": node["parameters"],
                          "returns": [x["value"] for x in node["returns"][:5]]})
            if depth < 4:
                pending.extend((child, depth + 1) for child in sorted(downstream[identity])
                               if child not in seen and child in by_id)
        result.append({"entry": f["id"], "reason": reason, "trace": trace,
                       "authority": AUTHORITY})
    return result


def analyze(root, rows, architecture, *, focus=None, typescript=None):
    root = Path(root).resolve()
    rows = {row["path"]: row for row in rows}
    eligible = [p for p in rows if PurePosixPath(p).suffix.lower() in JS_EXT | {".py"}]
    selected = set(architecture["map"]["selection"].get("node_ids", []))
    selected_paths = {s[7:].split("#", 1)[0] for s in selected if s.startswith("code://")}
    eligible.sort(key=lambda p: (p not in selected_paths, p.startswith(("tests/", "specmesh/tests/")), p))
    units, js, skipped, parsed = [], [], [], set()
    used = 0
    for path in eligible:
        if len(parsed) + len(js) >= MAX_FILES or used >= MAX_BYTES:
            skipped.append({"path": path, "reason": "scan_budget"})
            continue
        try:
            source, size = read_bound(root, rows[path])
            if used + size > MAX_BYTES:
                raise ValueError("scan_budget")
            used += size
            if path.endswith(".py"):
                units.append(python_facts(path, source))
                parsed.add(path)
            else:
                js.append({"path": path, "source": source})
        except (OSError, ValueError, UnicodeError, SyntaxError, RecursionError) as error:
            skipped.append({"path": path, "reason": type(error).__name__ if not isinstance(error, ValueError) else str(error)[:80]})
    js_units, reason = js_facts(js, typescript)
    if js_units is None:
        skipped.extend({"path": item["path"], "reason": reason} for item in js)
    else:
        returned = set()
        for item in js_units:
            path = item["path"]
            returned.add(path)
            if item.get("error"):
                skipped.append({"path": path, "reason": item["error"]})
            else:
                units.append(item)
                parsed.add(path)
        skipped.extend({"path": item["path"], "reason": "typescript_result_missing"}
                       for item in js if item["path"] not in returned)

    all_functions = [f for unit in units for f in unit["functions"]]
    # Duplicate definitions are not silently resolved into one function.
    ids = Counter(f["id"] for f in all_functions)
    functions = [f for f in all_functions if ids[f["id"]] == 1][:MAX_FUNCTIONS]
    for f in functions:
        f["source_sha256"] = rows[f["path"]]["source_sha256"]
        f["url"] = rows[f["path"]].get("url")
    edges, unresolved = resolve_edges(units, functions)
    descriptions = []
    for path in ("README.md", "PROJECT.md", "docs/ARCHITECTURE.md"):
        if path not in rows:
            continue
        try:
            content, _ = read_bound(root, rows[path])
        except (OSError, ValueError, UnicodeError):
            continue
        # Quote bounded headings and prose; these are authored claims, not
        # generated design truth. Avoid code blocks and link destinations.
        excerpt, fence = [], False
        for number, line in enumerate(content.splitlines(), 1):
            if line.strip().startswith(("\x60\x60\x60", "~~~")):
                fence = not fence
                continue
            if fence or not line.strip() or line.lstrip().startswith(("<", "|", "![", "[!")):
                continue
            excerpt.append({"line": number, "text": line.strip()[:280]})
            if len(excerpt) == 10:
                break
        descriptions.append({"path": path, "source_sha256": rows[path]["source_sha256"],
                             "authority": "authored_excerpt_not_independent_verification", "lines": excerpt})
    languages = Counter("python" if p.endswith(".py") else "typescript" if PurePosixPath(p).suffix in {".ts",".tsx",".mts",".cts"} else "javascript" for p in parsed)
    unsupported = Counter(PurePosixPath(p).suffix.lower() or "(none)" for p in rows if p not in eligible)
    return {"schema": "mesh.static-flow.v1", "authority": AUTHORITY,
            "source_fingerprint": architecture["source"]["source_fingerprint"],
            "focus": focus, "functions": functions, "edges": edges,
            "entrypoints": entrypoint_candidates(functions, edges),
            "docs": descriptions, "reviewed_modules": [{"id": m["id"], "title": m["title"],
                "summary": m.get("summary", ""), "paths": m["paths"], "status": m["status"],
                "authority": "reviewed_declaration"} for m in architecture["modules"]],
            "coverage": {"eligible": len(eligible), "parsed": len(parsed), "languages": dict(languages),
                         "unparsed": skipped, "unsupported_extensions": dict(unsupported),
                         "duplicate_function_definitions": sum(n for n in ids.values() if n > 1),
                         "functions_omitted": len(all_functions) - len(functions),
                         "limited_units": [u["path"] for u in units if u.get("limited")],
                         "limited_functions": sum(bool(f["limited"]) for f in functions),
                         "unresolved": unresolved},
            "limits": ["Lexical calls and HTTP literal matches are candidates; dynamic dispatch, import shadowing and framework prefixes are not resolved.",
                       "Assignment/return shapes describe syntax, not runtime data provenance or values.",
                       "No execution, model inference, or independent business acceptance."]}


def render(view):
    analysis = view["analysis"]
    # File-level history links are references, not function-level attribution.
    histories = {row["path"]: row["historical"] for row in view["current_files"] if row["historical"]}
    data = json.dumps({"analysis": analysis, "history": histories}, ensure_ascii=False, separators=(",", ":"))
    data = data.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mesh · 业务流程与源码证据</title><style>
body{font:15px/1.6 system-ui,sans-serif;margin:0;background:#f6f8fb;color:#182333}main{max-width:1200px;margin:auto;padding:22px}section,header{background:white;border:1px solid #dae1ea;border-radius:10px;padding:18px;margin-bottom:16px}a{color:#175a9c}h1,h2{margin:0 0 8px}h2{font-size:18px}.muted{color:#526375}.grid{display:grid;grid-template-columns:minmax(220px,1fr) minmax(0,2fr);gap:12px}input,select{font:inherit;width:100%;padding:8px;box-sizing:border-box}select{min-height:340px}button{font:inherit;padding:6px 10px;background:white;border:1px solid #b9c8d7;border-radius:6px;cursor:pointer;text-align:left;overflow-wrap:anywhere}li{overflow-wrap:anywhere}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}.chain{display:grid;grid-template-columns:1fr;gap:6px}.chain p{margin:3px 0}.hop{display:flex;align-items:center;gap:8px;flex-wrap:wrap}code{overflow-wrap:anywhere}@media(max-width:720px){.grid{grid-template-columns:1fr}select{min-height:180px}}
</style><main><header><nav><a href="index.html">项目概览</a> · <a href="architecture/index.html">架构地图</a> · <a href="mesh.json">机器可读证据</a></nav><h1>业务流程与源码证据</h1><p class="muted">按源码符号查看静态调用、入参、赋值、返回值和 HTTP 字面路径候选。不是运行轨迹，不推断真实业务结果。</p><p id="coverage"></p></header>
<section><h2>项目说明与业务模块</h2><div id="docs"></div></section>
<section><h2>入口候选与处理链</h2><p class="muted">从源码观察到的 HTTP 字面声明、常见入口名和无已知上游的函数推导；不能证明实际启动或分支顺序。每条链最多 4 跳、24 个符号。</p><div id="entries"></div></section>
<div class="grid"><section><h2>查找入口或函数</h2><input id="search" placeholder="函数名 / 路径 / 参数" aria-label="筛选函数"><select id="functions" size="14" aria-label="函数列表"></select><p id="count" class="muted"></p></section><section><h2>流程关系与数据形态</h2><div id="detail"></div></section></div>
<section><details><summary>覆盖缺口与静态分析限制</summary><pre id="limits"></pre></details></section></main>
<script type="application/json" id="payload">''' + data + '''</script><script>
"use strict";
const payload=JSON.parse(document.getElementById("payload").textContent), a=payload.analysis;
const $=id=>document.getElementById(id), byId=new Map(a.functions.map(f=>[f.id,f])), inbound=new Map(), outbound=new Map();
for(const e of a.edges){if(!inbound.has(e.to))inbound.set(e.to,[]);inbound.get(e.to).push(e);if(!outbound.has(e.from))outbound.set(e.from,[]);outbound.get(e.from).push(e);}
const el=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n};
$("coverage").textContent="已解析 "+a.coverage.parsed+"/"+a.coverage.eligible+" 个可支持源文件 · "+a.functions.length+" 个函数 · "+a.edges.length+" 条静态关系 · "+JSON.stringify(a.coverage.languages);
$("limits").textContent=JSON.stringify({coverage:a.coverage,limits:a.limits},null,2);
for(const d of a.docs){const box=el("details");box.append(el("summary",d.path+" · 原文摘录"),el("pre",d.lines.map(l=>l.line+": "+l.text).join("\\n")));$("docs").append(box);}
for(const m of a.reviewed_modules){const p=el("p",m.title+" · "+m.status+" · "+m.summary+"（维护者声明）");$("docs").append(p);}
if(!$("docs").children.length)$("docs").append(el("p","没有可引用的项目说明。业务意图未知。"));
const labels=f=>f.name+" · "+f.path+":"+f.line;
function jump(id){$("search").value="";list(id);$("detail").scrollIntoView({block:"nearest"});}
for(const entry of a.entrypoints){const section=el("details"),f=byId.get(entry.entry);if(!f)continue;section.append(el("summary",labels(f)+" · "+entry.reason));for(const hop of entry.trace){const p=el("p"),b=el("button",("  ".repeat(hop.depth))+(hop.depth?"→ ":"")+hop.id);b.type="button";b.onclick=()=>jump(hop.id);p.append(b,el("span"," · L"+hop.line+" · return "+(hop.returns.join(", ")||"未观察到")));section.append(p);}$("entries").append(section);}
if(!a.entrypoints.length)$("entries").append(el("p","没有可定位的入口候选。"));
function lineList(parent,title,items,format){parent.append(el("h3",title));if(!items.length){parent.append(el("p","未观察到（不代表不存在）"));return}const ul=el("ul");for(const item of items)ul.append(el("li",format(item)));parent.append(ul);}
function hops(parent,title,edges,incoming){parent.append(el("h3",title));const div=el("div");div.className="chain";for(const e of edges.slice(0,100)){const target=byId.get(incoming?e.from:e.to);if(!target)continue;const row=el("div");row.className="hop";const button=el("button",labels(target));button.type="button";button.onclick=()=>jump(target.id);row.append(el("span",incoming?"←":"→"),button,el("span",e.kind+" · L"+e.line));div.append(row);}if(!div.children.length)div.append(el("p","没有解析到静态候选"));if(edges.length>100)div.append(el("p","其余关系见 JSON"));parent.append(div);}
function show(id){const f=byId.get(id),d=$("detail");d.replaceChildren();if(!f){d.append(el("p","没有匹配函数"));return;}
d.append(el("h2",f.name),el("p",f.path+":"+f.line),el("code",f.id));if(f.url){try{const u=new URL(f.url);if(u.origin==="https://github.com"){u.hash="L"+f.line;const link=el("a"," 查看固定修订源码");link.href=u.href;link.rel="noreferrer";d.append(link)}}catch{}}
if(f.description)d.append(el("p","源码文档字符串："+f.description));
d.append(el("p","参数："+(f.parameters.join("、")||"未声明")));hops(d,"上游调用候选（变更影响）",inbound.get(id)||[],true);hops(d,"下游调用候选",outbound.get(id)||[],false);
lineList(d,"调用与实参形态",f.calls,c=>"L"+c.line+" "+c.callee+"("+c.arguments.join(", ")+")");lineList(d,"赋值关系",f.assignments,c=>"L"+c.line+" "+c.target+" ← "+c.value);lineList(d,"返回值形态",f.returns,c=>"L"+c.line+" return "+c.value);lineList(d,"HTTP 路径候选",f.routes,r=>r.role+" "+r.method+" "+r.path+" · L"+r.line);
d.append(el("h3","文件级历史证据"));const h=payload.history[f.path];if(h){for(const r of h.refs){const link=el("a","打开历史会话："+r.signal);link.href="http://127.0.0.1:8787/studio?"+new URLSearchParams({tab:"search",store_key:r.store_key,session:r.session_id});link.rel="noreferrer";const p=el("p");p.append(link);d.append(p);}d.append(el("p","路径匹配不代表本函数由该会话修改。"));}else d.append(el("p","当前未取得匹配的历史证据。"));if(f.limited)d.append(el("p","该函数达到展示/分析限制。"));}
function list(preferred){const q=$("search").value.trim().toLowerCase(),matches=a.functions.filter(f=>(f.id+" "+f.parameters.join(" ")+" "+f.description).toLowerCase().includes(q)),s=$("functions");s.replaceChildren();const visible=matches.slice(0,1000);if(preferred&&!visible.some(f=>f.id===preferred)&&byId.has(preferred))visible.unshift(byId.get(preferred));for(const f of visible){const o=el("option",labels(f));o.value=f.id;s.append(o);}if(preferred&&visible.some(f=>f.id===preferred))s.value=preferred;$("count").textContent="显示 "+visible.length+"/"+matches.length+" · 完整数据见 JSON";show(s.value);}
$("search").oninput=()=>list();$("functions").onchange=()=>show($("functions").value);list();
</script></html>'''
