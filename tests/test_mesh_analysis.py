import hashlib
from pathlib import Path
import tempfile
import unittest

import mesh_analysis as flow


class StaticFlowTests(unittest.TestCase):
    def analyze(self, root, files, **kwargs):
        rows=[]
        for name, text in files.items():
            p=root/name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            rows.append({"path":name,"source_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"url":None})
        architecture={"map":{"selection":{"node_ids":[]}},"source":{"source_fingerprint":"fixture"},"modules":[]}
        return flow.analyze(root,rows,architecture,**kwargs)

    def test_python_call_assignment_and_unknown_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            result=self.analyze(Path(d),{
                "app.py":"from worker import convert\n\ndef run(raw):\n    result=convert(raw)\n    dynamic(result)\n    return result\n",
                "worker.py":"def convert(value):\n    return value\n"})
            self.assertEqual(result["coverage"]["parsed"],2)
            self.assertIn(("code://app.py#run","code://worker.py#convert"),
                          [(e["from"],e["to"]) for e in result["edges"]])
            row=next(f for f in result["functions"] if f["name"]=="run")
            self.assertEqual(row["assignments"][0]["target"],"result")
            self.assertEqual(row["returns"][0]["value"],"result")
            self.assertGreater(result["coverage"]["unresolved"]["unresolved_calls"],0)
            self.assertEqual(result["authority"],flow.AUTHORITY)
            entry=next(e for e in result["entrypoints"] if e["entry"]=="code://app.py#run")
            self.assertIn("code://worker.py#convert",[n["id"] for n in entry["trace"]])

    def test_typescript_ast_and_cross_language_http_candidate(self):
        if not flow.typescript_path() or not flow.shutil.which("node"):
            self.skipTest("optional TypeScript AST unavailable")
        with tempfile.TemporaryDirectory() as d:
            result=self.analyze(Path(d),{
                "ui.ts":"import { format } from './util';\nexport async function load(x: string) { const y = format(x); return fetch('/api/data', {method:'POST'}); }\n",
                "util.ts":"export const format = (v: string) => v.trim();\n",
                "server.py":"@app.post('/api/data')\ndef data():\n    return {}\n"})
            self.assertEqual(result["coverage"]["parsed"],3)
            self.assertEqual(result["coverage"]["languages"]["typescript"],2)
            edges={(e["from"],e["to"],e["kind"]) for e in result["edges"]}
            self.assertIn(("code://ui.ts#load","code://util.ts#format","calls"),edges)
            self.assertIn(("code://ui.ts#load","code://server.py#data","http_literal_match"),edges)
            self.assertTrue(all(e["authority"]==flow.AUTHORITY for e in result["edges"]))

    def test_stale_and_symlink_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            path=root/"x.py"
            path.write_text("secret=1")
            with self.assertRaisesRegex(ValueError,"source_changed"):
                flow.read_bound(root,{"path":"x.py","source_sha256":"old"})
            (root/"link.py").symlink_to(path)
            with self.assertRaisesRegex(ValueError,"symlink"):
                flow.read_bound(root,{"path":"link.py","source_sha256":"old"})

    def test_duplicate_symbol_not_resolved(self):
        with tempfile.TemporaryDirectory() as d:
            result=self.analyze(Path(d),{"a.py":"def f(): pass\ndef f(): pass\ndef g(): f()\n"})
            self.assertEqual(result["coverage"]["duplicate_function_definitions"],2)
            self.assertFalse(result["edges"])
