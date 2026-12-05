import json
from pathlib import Path
import tempfile
import sys
import unittest

import mesh
import mesh_review


class ReviewTests(unittest.TestCase):
    def fixture(self, temp):
        root=Path(temp)/"repo"
        (root/"docs").mkdir(parents=True)
        (root/"docs/DECISIONS.md").write_text("# Decisions\n",encoding="utf-8")
        (root/"app.py").write_text("def main():\n    return 1\n",encoding="utf-8")
        out=Path(temp)/"view"
        mesh.build(root,out,no_model=True)
        return root,out/"mesh.json"

    def proposal(self, root, report, **kwargs):
        return mesh_review.prepare(root,report,title="Reviewed choice",note="Keep the existing entrypoint.",
            evidence=["app.py"],**kwargs)

    def test_preview_confirm_document_then_reobserve(self):
        with tempfile.TemporaryDirectory() as temp:
            root,report=self.fixture(temp)
            target=root/"docs/DECISIONS.md"
            old=target.read_bytes()
            proposal=self.proposal(root,report,mode="document")
            self.assertEqual(target.read_bytes(),old)
            self.assertIn("+## Reviewed choice",proposal["preview"]["patch"])
            with self.assertRaisesRegex(ValueError,"confirmation"):
                mesh_review.apply(root,proposal,"wrong")
            receipt=mesh_review.apply(root,proposal,proposal["confirmation"])
            self.assertIn("Reviewed choice",target.read_text())
            self.assertEqual(receipt["reindex_status"],"source_reobserved")
            self.assertNotEqual(receipt["before_source"]["source_fingerprint"],
                                receipt["after_source"]["source_fingerprint"])
            self.assertEqual(receipt["acceptance"],"not_independently_verified")
            with self.assertRaisesRegex(ValueError,"source_changed"):
                mesh_review.apply(root,proposal,proposal["confirmation"])

    def test_stale_report_and_stale_proposal_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root,report=self.fixture(temp)
            proposal=self.proposal(root,report,mode="document")
            (root/"app.py").write_text("def changed(): pass\n")
            with self.assertRaisesRegex(ValueError,"source_changed"):
                mesh_review.apply(root,proposal,proposal["confirmation"])
            with self.assertRaisesRegex(ValueError,"report_source_stale"):
                self.proposal(root,report,mode="document")
            self.assertEqual((root/"docs/DECISIONS.md").read_text(),"# Decisions\n")

    def test_case_uses_existing_store_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root,report=self.fixture(temp)
            directory=Path(temp)/"cases"
            proposal=self.proposal(root,report,mode="case",case_dir=directory)
            self.assertFalse(directory.exists())
            receipt=mesh_review.apply(root,proposal,proposal["confirmation"],case_dir=directory)
            data=json.loads((directory/(receipt["case_id"]+".json")).read_text())
            self.assertEqual(data["title"],"Reviewed choice")
            self.assertEqual(data["project"],str(root))
            self.assertEqual(data["evidence"][0]["path"],"app.py")
            with self.assertRaises(ValueError):
                mesh_review.apply(root,proposal,proposal["confirmation"],case_dir=directory)

    def test_reject_outside_or_symlink_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root,report=self.fixture(temp)
            with self.assertRaises(ValueError):
                mesh_review.prepare(root,report,title="x",note="y",evidence=["../outside"],
                                    mode="document")
            with self.assertRaises(ValueError):
                self.proposal(root,report,mode="case",case_dir=root/"cases")

    def test_actual_synthetic_check_receipt_is_replayed_without_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root,report=self.fixture(temp)
            (root/"architecture").mkdir()
            model={"schema":mesh_review.explorer.MODEL_SCHEMA,
                   "project":{"id":"example/project","title":"Fixture","subtitle":"fixture","repository_url":"https://github.com/example/project"},
                   "layers":[{"id":"core","label":"Core"}],
                   "modules":[{"id":"core","title":"Core","layer":"core","paths":["app.py"],"checks":["unit"]}],
                   "relations":[],
                   "checks":[{"id":"unit","label":"Fixture check","command":[sys.executable,"-c","print('ok')"],"timeout_seconds":10}]}
            (root/"architecture/architecture.json").write_text(json.dumps(model))
            observed=mesh_review.explorer.build_architecture(root,run_checks=True)
            self.assertEqual(observed["checks"][0]["status"],"pass")
            mesh_review.explorer.write_bundle(observed,Path(temp)/"checks",root=root)
            results=Path(temp)/"checks/status.json"
            out=Path(temp)/"current"
            mesh.build(root,out,results_path=results)
            proposal=self.proposal(root,out/"mesh.json",mode="document",results_path=results)
            self.assertEqual(proposal["report_checks"]["checks"][0]["status"],"pass")
            with self.assertRaisesRegex(ValueError,"receipt_changed"):
                mesh_review.apply(root,proposal,proposal["confirmation"])
            receipt=mesh_review.apply(root,proposal,proposal["confirmation"],results_path=results)
            self.assertEqual(receipt["acceptance"],"not_independently_verified")
