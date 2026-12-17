import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from history_core import asset_checkpoint as checkpoint


@unittest.skipUnless(os.open in os.supports_dir_fd and hasattr(os, 'O_NOFOLLOW'), 'POSIX adapter')
class AssetCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / 'project'
        self.root.mkdir()
        (self.root / 'assets').mkdir()
        self.data = b'BLENDER-fixture\x00\xff' + bytes(range(256)) * 8192
        (self.root / 'assets/scene.blend').write_bytes(self.data)
        (self.root / 'assets/scene.blend').chmod(0o640)
        (self.root / 'assets/texture.bin').write_bytes(b'fixture-texture\x00')
        self.paths = ['assets/scene.blend', 'assets/texture.bin', 'output/new.bin']
        self.snapshot = self.base / 'baseline'
        self.anchor = 'a' * 64

    def create(self, **kw):
        return checkpoint.create_checkpoint(self.root, self.paths, self.snapshot,
                                            anchor_digest=self.anchor,
                                            context={'script_revision': 'fixture-v1'}, **kw)

    def test_binary_restore_retains_absence_permissions_and_original_working_edits(self):
        baseline = self.create()
        self.assertEqual(baseline['files']['output/new.bin'], {'kind': 'absent'})
        (self.root / 'assets/scene.blend').write_bytes(b'broken candidate')
        (self.root / 'output').mkdir()
        (self.root / 'output/new.bin').write_bytes(b'new candidate')
        target = self.base / 'restored'
        receipt = checkpoint.restore_checkpoint(self.snapshot, target,
                                                expected_digest=baseline['manifest_digest'])
        self.assertEqual(receipt['status'], 'restored')
        self.assertEqual((target / 'assets/scene.blend').read_bytes(), self.data)
        self.assertEqual((target / 'assets/scene.blend').stat().st_mode & 0o777, 0o640)
        self.assertFalse((target / 'output/new.bin').exists())
        self.assertEqual((self.root / 'assets/scene.blend').read_bytes(), b'broken candidate')
        self.assertEqual(checkpoint.inventory(target, self.paths, allow_missing=True)['fingerprint'],
                         receipt['fingerprint'])

    def test_inventory_fingerprint_changes_on_new_deleted_and_same_path_changed_files(self):
        before = checkpoint.inventory(self.root, self.paths, allow_missing=True)
        (self.root / 'output').mkdir()
        (self.root / 'output/new.bin').write_bytes(b'new')
        added = checkpoint.inventory(self.root, self.paths, allow_missing=True)
        self.assertNotEqual(before['fingerprint'], added['fingerprint'])
        (self.root / 'assets/texture.bin').unlink()
        deleted = checkpoint.inventory(self.root, self.paths, allow_missing=True)
        self.assertEqual(deleted['files']['assets/texture.bin'], {'kind': 'absent'})
        self.assertNotEqual(added['fingerprint'], deleted['fingerprint'])
        (self.root / 'assets/scene.blend').write_bytes(b'different')
        changed = checkpoint.inventory(self.root, self.paths, allow_missing=True)
        self.assertNotEqual(deleted['fingerprint'], changed['fingerprint'])
        with self.assertRaises(FileNotFoundError):
            checkpoint.inventory(self.root, self.paths)

    def test_corrupt_payload_and_wrong_manifest_cannot_restore(self):
        manifest = self.create()
        with self.assertRaisesRegex(ValueError, 'stale checkpoint'):
            checkpoint.restore_checkpoint(self.snapshot, self.base / 'wrong', expected_digest='b' * 64)
        (self.snapshot / 'files/assets/texture.bin').write_bytes(b'corrupted')
        with self.assertRaisesRegex(ValueError, 'differs from manifest'):
            checkpoint.verify_checkpoint(self.snapshot)
        with self.assertRaises(ValueError):
            checkpoint.restore_checkpoint(self.snapshot, self.base / 'corrupt',
                                          expected_digest=manifest['manifest_digest'])
        self.assertFalse((self.base / 'wrong').exists())
        self.assertFalse((self.base / 'corrupt').exists())

    def test_manifest_tampering_and_unlisted_payload_are_rejected(self):
        manifest = self.create()
        tampered = copy.deepcopy(manifest)
        tampered['anchor_digest'] = 'b' * 64
        (self.snapshot / 'manifest.json').write_text(json.dumps(tampered))
        with self.assertRaisesRegex(ValueError, 'manifest digest mismatch'):
            checkpoint.verify_checkpoint(self.snapshot)
        (self.snapshot / 'manifest.json').write_text(json.dumps(manifest))
        (self.snapshot / 'files/extra.bin').write_bytes(b'extra')
        with self.assertRaisesRegex(ValueError, 'coverage mismatch'):
            checkpoint.verify_checkpoint(self.snapshot)

    def test_existing_targets_are_never_overwritten(self):
        manifest = self.create()
        original = (self.snapshot / 'manifest.json').read_bytes()
        with self.assertRaises(FileExistsError):
            self.create()
        self.assertEqual((self.snapshot / 'manifest.json').read_bytes(), original)
        target = self.base / 'existing'
        target.mkdir()
        (target / 'user-edit').write_text('keep')
        with self.assertRaises(FileExistsError):
            checkpoint.restore_checkpoint(self.snapshot, target, expected_digest=manifest['manifest_digest'])
        self.assertEqual((target / 'user-edit').read_text(), 'keep')

    def test_copy_failure_leaves_no_published_or_partial_checkpoint(self):
        original = checkpoint._stream
        def fail_on_texture(tree, relative, remaining, sink=None):
            if sink is not None and relative == 'assets/texture.bin':
                raise OSError('injected copy failure')
            return original(tree, relative, remaining, sink)
        with patch.object(checkpoint, '_stream', side_effect=fail_on_texture):
            with self.assertRaisesRegex(OSError, 'injected'):
                self.create()
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(list(self.base.glob('.baseline*')), [])
        self.assertEqual((self.root / 'assets/scene.blend').read_bytes(), self.data)

    def test_budget_is_streamed_and_failure_is_not_published(self):
        with self.assertRaisesRegex(ValueError, 'byte budget'):
            self.create(max_bytes=1024)
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(list(self.base.glob('.baseline*')), [])
        with self.assertRaises(ValueError):
            checkpoint.inventory(self.root, ['assets/scene.blend'], max_bytes=-1)

    def test_rejects_paths_duplicates_symlinks_and_special_files(self):
        for paths in ([], ['assets/scene.blend'] * 2, ['../outside'], ['/absolute'],
                      ['assets/../outside'], ['.git/config'], ['nested/.GIT/config'],
                      ['assets\\scene.blend'], ['assets', 'assets/scene.blend']):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                checkpoint.inventory(self.root, paths, allow_missing=True)
        (self.root / 'link').symlink_to(self.root / 'assets/scene.blend')
        (self.root / 'linked-parent').symlink_to(self.root / 'assets', target_is_directory=True)
        for paths in (['link'], ['linked-parent/scene.blend'], ['linked-parent/missing']):
            with self.subTest(paths=paths), self.assertRaises((ValueError, OSError)):
                checkpoint.inventory(self.root, paths, allow_missing=True)
        os.mkfifo(self.root / 'pipe')
        with self.assertRaises(ValueError):
            checkpoint.inventory(self.root, ['pipe'])

    def test_snapshot_cannot_be_created_inside_source(self):
        with self.assertRaisesRegex(ValueError, 'outside the asset root'):
            checkpoint.create_checkpoint(self.root, self.paths, self.root / 'snapshot',
                                         anchor_digest=self.anchor)

    def test_linked_payload_is_rejected_before_directory_traversal(self):
        self.create()
        payload = self.snapshot / 'files'
        payload.rename(self.snapshot / 'original-payload')
        payload.symlink_to(self.root, target_is_directory=True)
        # Keep only the standard top-level names, leaving original bytes elsewhere.
        (self.snapshot / 'original-payload').rename(self.base / 'preserved-payload')
        with patch.object(checkpoint, '_payload_names', side_effect=AssertionError('must not traverse')):
            with self.assertRaisesRegex(ValueError, 'symlinked paths'):
                checkpoint.verify_checkpoint(self.snapshot)

    def test_a_file_changed_while_other_files_copy_rejects_snapshot(self):
        original = checkpoint._stream
        def mutate_previous(tree, relative, remaining, sink=None):
            result = original(tree, relative, remaining, sink)
            if sink is not None and relative == 'assets/texture.bin':
                (self.root / 'assets/scene.blend').write_bytes(b'concurrent change')
            return result
        with patch.object(checkpoint, '_stream', side_effect=mutate_previous):
            with self.assertRaisesRegex(ValueError, 'changed during capture'):
                self.create()
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(list(self.base.glob('.baseline*')), [])

    def test_cas_keeps_first_published_candidate_and_rejects_second(self):
        self.create()
        pointer = self.base / 'active.json'
        self.assertIsNone(checkpoint.read_pointer(pointer))
        initial = checkpoint.publish_checkpoint(self.snapshot, pointer, expected_revision=None)
        self.assertEqual(checkpoint.read_pointer(pointer), initial)
        for name in ('candidate-a', 'candidate-b'):
            (self.root / 'assets/texture.bin').write_text(name)
            checkpoint.create_checkpoint(self.root, self.paths, self.base / name, anchor_digest=self.anchor)
        first = checkpoint.publish_checkpoint(self.base / 'candidate-a', pointer,
                                              expected_revision=initial['revision'])
        with self.assertRaisesRegex(ValueError, 'stale publication'):
            checkpoint.publish_checkpoint(self.base / 'candidate-b', pointer,
                                          expected_revision=initial['revision'])
        self.assertEqual(json.loads(pointer.read_text()), first)
        self.assertEqual(checkpoint.read_pointer(pointer), first)
        with self.assertRaisesRegex(ValueError, 'stale publication'):
            checkpoint.publish_checkpoint(self.snapshot, pointer, expected_revision=None)
        self.assertEqual(json.loads(pointer.read_text()), first)

    def test_existing_lock_or_nonpointer_file_cannot_be_replaced(self):
        self.create()
        pointer = self.base / 'active.json'
        lock = self.base / '.active.json.tracemesh-lock'
        lock.write_text('other publisher')
        with self.assertRaises(FileExistsError):
            checkpoint.publish_checkpoint(self.snapshot, pointer, expected_revision=None)
        self.assertEqual(lock.read_text(), 'other publisher')
        lock.unlink()
        pointer.write_text('user file')
        with self.assertRaises(ValueError):
            checkpoint.publish_checkpoint(self.snapshot, pointer, expected_revision=None)
        self.assertEqual(pointer.read_text(), 'user file')

    def test_cli_create_verify_restore_and_explicit_publication(self):
        executable = [sys.executable, '-m', 'history_core.asset_checkpoint']
        args = ['create', '--root', str(self.root), '--destination', str(self.snapshot),
                '--anchor-digest', self.anchor]
        for path in self.paths:
            args += ['--path', path]
        result = subprocess.run(executable + args, capture_output=True, text=True, check=True)
        digest = json.loads(result.stdout)['manifest_digest']
        verify = subprocess.run(executable + ['verify', '--snapshot', str(self.snapshot),
                                              '--expected-digest', digest], capture_output=True, text=True)
        self.assertEqual(verify.returncode, 0, verify.stderr)
        target = self.base / 'cli-restored'
        restore = subprocess.run(executable + ['restore', '--snapshot', str(self.snapshot),
                    '--destination', str(target), '--expected-digest', digest], capture_output=True, text=True)
        self.assertEqual(restore.returncode, 0, restore.stderr)
        self.assertEqual(json.loads(restore.stdout)['status'], 'restored')
        pointer = self.base / 'cli-active.json'
        publish = subprocess.run(executable + ['publish', '--snapshot', str(self.snapshot),
                    '--pointer', str(pointer), '--initial'], capture_output=True, text=True)
        self.assertEqual(publish.returncode, 0, publish.stderr)
        failure = subprocess.run(executable + ['publish', '--snapshot', str(self.snapshot),
                    '--pointer', str(pointer), '--initial'], capture_output=True, text=True)
        self.assertEqual(failure.returncode, 2)


if __name__ == '__main__':
    unittest.main()
