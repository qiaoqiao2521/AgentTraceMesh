#!/usr/bin/env python3
"""Generate a local current-source + historical-evidence project reading report."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlencode, urlsplit

from specmesh.scripts import build_architecture as explorer
import mesh_analysis

SCHEMA = "mesh.project-view.v1"
HISTORY_BASE = "http://127.0.0.1:8787"
MAX_DISPLAY = 2000


def project_id(root):
    return hashlib.sha256(str(root).encode("utf-8")).hexdigest()


def read_history(root, data_dir=None):
    # History's project identity is exact CWD, not a fuzzy repository name.
    from history_core.project_assets import project_assets
    try:
        return project_assets(project_id=project_id(root), data_dir=data_dir)
    except ValueError as error:
        if str(error) == "project_asset_not_found":
            return None
        raise


def join_view(root, architecture, history=None, *, history_requested=False):
    current = {}
    for node in architecture["map"]["nodes"]:
        path = node.get("path")
        if (path and node["id"] == "code://" + path
                and node.get("authority") == "derived" and node.get("exists")):
            current[path] = {"path": path, "source_sha256": node["source_sha256"],
                             "url": node.get("url"), "historical": None}
    historical = {"status": "not_requested", "coverage": None, "project_id": None,
                  "recordings": None, "unmatched_paths": [], "matched_paths": 0,
                  "outside_scope_count": 0}
    if history_requested:
        historical["status"] = "unavailable"
    if history is not None:
        project = history.get("project")
        if (not project or project.get("id") != project_id(root)
                or history.get("demo") is not False):
            raise ValueError("history_project_identity_mismatch")
        historical.update(status="observed", project_id=project["id"],
                          recordings=project.get("recordings"),
                          coverage=history.get("coverage"))
        for item in project["files"]:
            if item.get("scope") != "project":
                historical["outside_scope_count"] += 1
                continue
            path = item["path"]
            evidence = {"signals": item["signals"], "ref_count": item["ref_count"],
                        "refs": [{"store_key": r["store_key"], "session_id": r["session_id"],
                                  "signal": r["signal"]} for r in item["refs"]],
                        "authority": "historical_path_candidate_not_current_verification"}
            if path in current:
                current[path]["historical"] = evidence
            else:
                historical["unmatched_paths"].append({"path": path, **evidence})
        historical["matched_paths"] = sum(r["historical"] is not None for r in current.values())
    return {"schema": SCHEMA, "project": architecture["project"], "source": architecture["source"],
            "map_counts": architecture["map"]["counts"], "check_summary": architecture["summary"],
            "current_files": [current[p] for p in sorted(current)], "history": historical,
            "authority": {"current": "derived_source_snapshot",
                          "history": "historical_path_match_only",
                          "acceptance": "not_inferred_from_history",
                          "writeback": "none"}}


def _escape(value):
    return html.escape(str(value), quote=True)


def _source_link(row):
    url = row.get("url") or ""
    parsed = urlsplit(url)
    label = _escape(row["path"])
    if parsed.scheme == "https" and parsed.netloc == "github.com":
        return '<a rel="noreferrer" href="' + _escape(url) + '">' + label + '</a>'
    return label


def _evidence_links(item):
    if item is None:
        return "未见匹配历史（不代表未发生）"
    links = []
    for ref in item["refs"]:
        href = HISTORY_BASE + "/studio?" + urlencode({"tab": "search",
            "store_key": ref["store_key"], "session": ref["session_id"]})
        links.append('<a rel="noreferrer" href="' + _escape(href) + '">会话证据：'
                     + _escape(ref["signal"]) + '</a>')
    return (_escape(", ".join(item["signals"])) + " · " + _escape(item["ref_count"])
            + " 条历史引用<br>" + " · ".join(links))


def render(view):
    history, source = view["history"], view["source"]
    files, unmatched = view["current_files"], history["unmatched_paths"]
    current_rows = "".join('<tr><td>' + _source_link(r) + '</td><td><code>'
        + _escape(r["source_sha256"][:12]) + '</code></td><td>'
        + _evidence_links(r["historical"]) + '</td></tr>' for r in files[:MAX_DISPLAY])
    old_rows = "".join('<tr><td>' + _escape(r["path"]) + '</td><td>'
        + _evidence_links(r) + '</td></tr>' for r in unmatched[:MAX_DISPLAY])
    assets = (HISTORY_BASE + "/assets?" + urlencode({"project_id": history["project_id"]})
              if history["project_id"] else HISTORY_BASE + "/assets")
    label = {"not_requested": "未请求历史", "unavailable": "未找到可读取的精确项目历史",
             "observed": "已读取有界历史索引"}[history["status"]]
    coverage = _escape(json.dumps(history["coverage"], ensure_ascii=False)) if history["coverage"] else "未取得"
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Mesh · 项目理解</title><style>'
        'body{font:15px/1.6 system-ui,sans-serif;margin:0;background:#f6f8fb;color:#182333}'
        'main{max-width:1150px;margin:auto;padding:24px}h1{margin:0}h2{font-size:19px}'
        'a{color:#175a9c}header,section{background:white;border:1px solid #dae1ea;border-radius:10px;padding:20px;margin-bottom:18px}'
        '.muted{color:#566678}nav{display:flex;flex-wrap:wrap;gap:18px}table{border-collapse:collapse;width:100%;table-layout:fixed}'
        'td,th{padding:9px;border-bottom:1px solid #e1e7ef;text-align:left;overflow-wrap:anywhere;vertical-align:top}'
        'input{padding:9px;width:min(90%,400px);font:inherit}code{font-size:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere}'
        '</style><main><header><p class="muted">Mesh / 项目理解 · 只读快照</p><h1>'
        + _escape(view["project"]["title"]) + '</h1><p>修订：<code>'
        + _escape(source["revision"] or "未版本化") + '</code> · 工作区变更：'
        + _escape(source["dirty"]) + '</p><nav><a href="architecture/index.html">交互架构图 / 演化 / 检查</a>'
        '<a href="flows.html">业务流程与数据形态</a><a href="mesh.json">机器可读快照</a><a rel="noreferrer" href="' + _escape(assets)
        + '">历史资产 / 会话原文（本机工作台）</a>'
        '<a href="' + HISTORY_BASE + '/knowledge">问题案例生命周期</a></nav>'
        '<p class="muted">当前源码、历史足迹、实际验收分别保留权威。文件匹配仅为历史线索；不证明写入成功、设计动机或当前验收。报告包含本地项目路径及历史定位，请勿公开。</p></header>'
        '<section><h2>项目概览</h2><p>当前文件 ' + str(len(files))
        + ' · 代码图节点 ' + str(view["map_counts"]["nodes"])
        + ' · 图关系 ' + str(view["map_counts"]["edges"]) + ' · 历史匹配文件 '
        + str(history["matched_paths"]) + ' · ' + label
        + '</p><p>检查状态：' + _escape(json.dumps(view["check_summary"]["check_status_counts"], ensure_ascii=False))
        + '（空集表示没有检查证据）</p><details><summary>历史覆盖与限制</summary><pre>'
        + coverage + '</pre><p>排除项目外/远程/未解析条目：' + str(history["outside_scope_count"])
        + '</p></details></section><section><h2>当前源码与历史证据</h2>'
        '<input id="filter" type="search" placeholder="筛选文件路径" aria-label="筛选文件路径">'
        '<p class="muted">展示 ' + str(min(len(files), MAX_DISPLAY)) + '/' + str(len(files))
        + '；完整数据见 JSON。历史链接需要同一本机的原索引。</p>'
        '<table id="files"><thead><tr><th>当前文件</th><th>内容指纹</th><th>历史证据</th></tr></thead><tbody>'
        + current_rows + '</tbody></table></section><section><h2>未匹配到当前图的历史路径</h2>'
        '<p class="muted">不推断已删除、改名或不存在。展示 ' + str(min(len(unmatched), MAX_DISPLAY))
        + '/' + str(len(unmatched)) + '。</p><table><thead><tr><th>历史路径</th><th>历史证据</th></tr></thead><tbody>'
        + old_rows + '</tbody></table></section></main><script>'
        'document.getElementById("filter").addEventListener("input",function(){const q=this.value.toLowerCase();'
        'for(const row of document.querySelectorAll("#files tbody tr")){row.hidden=!row.cells[0].textContent.toLowerCase().includes(q);}});'
        '</script></html>')


def build(root, output, *, with_history=False, history_data_dir=None, focus=None,
          base_ref=None, results_path=None, no_model=False, budget=None, typescript=None):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("root must be a directory")
    given = Path(output).absolute()
    if any(p.is_symlink() for p in (given, *given.parents)):
        raise ValueError("output cannot traverse symlinks")
    output = given.resolve()
    if (output.exists() or output.is_relative_to(root) or root.is_relative_to(output)):
        raise ValueError("output must be a new directory outside the project")
    if not output.parent.is_dir():
        raise ValueError("output parent must already exist")
    architecture = explorer.build_architecture(root, no_model=no_model, focus=focus,
        base_ref=base_ref, results_path=results_path, budget=budget, run_checks=False)
    history = read_history(root, history_data_dir) if with_history else None
    view = join_view(root, architecture, history, history_requested=with_history)
    view["analysis"] = mesh_analysis.analyze(root, view["current_files"], architecture, focus=focus, typescript=typescript)
    view["checks"] = [{"id": c["id"], "status": c["status"], "reason": c.get("reason")} for c in architecture["checks"]]
    # Build in a private sibling directory. Never modify the target source or
    # execute its declared commands. Never merge old reports with new data.
    with tempfile.TemporaryDirectory(prefix=".mesh-report-", dir=output.parent) as temp:
        stage = Path(temp) / "report"
        stage.mkdir(mode=0o700)
        explorer.write_bundle(architecture, stage / "architecture", root=root)
        (stage / "mesh.json").write_text(json.dumps(view, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
        (stage / "index.html").write_text(render(view), encoding="utf-8")
        (stage / "flows.html").write_text(mesh_analysis.render(view), encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise ValueError("output appeared while building")
        os.rename(stage, output)
    return view


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--with-history", action="store_true",
                        help="explicitly read existing local history indexes for this exact CWD")
    parser.add_argument("--history-data-dir", type=Path)
    parser.add_argument("--focus")
    parser.add_argument("--base-ref")
    parser.add_argument("--results", type=Path, help="replay existing revision-bound check results")
    parser.add_argument("--no-model", action="store_true")
    parser.add_argument("--budget", type=int)
    parser.add_argument("--typescript", type=Path, help="optional trusted installed TypeScript lib/typescript.js")
    args = parser.parse_args(argv)
    if args.history_data_dir and not args.with_history:
        parser.error("--history-data-dir requires --with-history")
    try:
        view = build(args.root, args.output, with_history=args.with_history,
                     history_data_dir=args.history_data_dir, focus=args.focus,
                     base_ref=args.base_ref, results_path=args.results,
                     no_model=args.no_model, budget=args.budget, typescript=args.typescript)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(2, f"Mesh report failed: {error}\n")
    print(json.dumps({"schema": SCHEMA, "output": str(args.output.resolve()),
                      "history_status": view["history"]["status"],
                      "source": view["source"], "map_counts": view["map_counts"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
