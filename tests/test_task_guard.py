import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from history_core.task_anchor import seal, amend
from history_core.task_guard import observe, review_packet, review_result, hook, hook_config


class TaskGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'repo'
        self.root.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        (self.root / 'src').mkdir()
        (self.root / 'src/editor.py').write_text('original\n')
        (self.root / 'README.md').write_text('original\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'baseline')
        self.base = self.git('rev-parse', 'HEAD').strip()
        self.spec = {'task_id': 'layout', 'goal': '修复图片排版',
                     'source': {'ref': 'user:1', 'quote': '修复图片排版，不改入口'},
                     'constraints': ['不改入口'], 'allowed_write_scope': ['src'],
                     'criteria': {'layout': '排版不变', 'export': '真实导出'}}
        self.anchor = seal(self.spec)
        self.contract = Path(self.tmp.name) / 'anchor.json'
        self.contract.write_text(json.dumps(self.anchor))
        self.env = {'TRACEMESH_TASK_ROOT': str(self.root), 'TRACEMESH_TASK_CONTRACT': str(self.contract),
                    'TRACEMESH_TASK_BASE': self.base, 'TRACEMESH_TASK_SESSION': 'session-a'}

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], text=True)

    def obs(self):
        return observe(self.anchor, self.root, self.base)

    def event(self, name, **kw):
        return {'hook_event_name': name, 'cwd': str(self.root), 'session_id': 'session-a', **kw}

    def report(self, obs):
        report = copy.deepcopy(review_packet(self.anchor, obs)['review_template'])
        for path in report['paths']:
            report['paths'][path] = {'relation': 'direct', 'criterion_ids': ['layout'],
                                     'reason': 'inspected source', 'evidence': ['diff:src/editor.py']}
        for key in ('criteria', 'constraints_and_corrections'):
            for name in report[key]:
                report[key][name] = {'status': 'pass', 'evidence': ['fixture-test-log']}
        return report

    def test_git_footprint_catches_committed_and_untracked_drift(self):
        (self.root / 'README.md').write_text('unrelated\n')
        self.git('add', 'README.md')
        self.git('commit', '-qm', 'drift')
        (self.root / 'extra.txt').write_text('untracked')
        result = self.obs()
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['outside_scope'], ['README.md', 'extra.txt'])
        self.assertEqual(result['files'], {})

    def test_staged_difference_not_hidden_by_worktree(self):
        file = self.root / 'README.md'
        file.write_text('drift\n')
        self.git('add', 'README.md')
        file.write_text('original\n')
        self.assertIn('README.md', self.obs()['outside_scope'])

    def test_same_path_changed_bytes_invalidates_review(self):
        file = self.root / 'src/editor.py'
        file.write_text('first fix\n')
        obs = self.obs()
        report = self.report(obs)
        self.assertEqual(review_result(self.anchor, obs, report)['status'], 'review_ready')
        file.write_text('next change\n')
        next_obs = self.obs()
        self.assertNotEqual(obs['observation_digest'], next_obs['observation_digest'])
        self.assertIn('stale_review', review_result(self.anchor, next_obs, report)['errors'])

    def test_same_scope_semantic_drift_and_missing_constraints(self):
        (self.root / 'src/editor.py').write_text('new unrelated framework\n')
        obs = self.obs()
        report = self.report(obs)
        report['paths']['src/editor.py']['relation'] = 'unrelated'
        report['constraints_and_corrections'].clear()
        errors = review_result(self.anchor, obs, report)['errors']
        self.assertIn('path_needs_review:src/editor.py', errors)
        self.assertIn('incomplete_constraints_and_corrections_review', errors)

    def test_correction_invalidates_old_review(self):
        obs = self.obs()
        report = self.report(obs)
        self.anchor = amend(self.anchor, {'previous_digest': self.anchor['digest'],
                            'correction': {'ref': 'user:2', 'quote': '不要重构，直接修复'}, 'task': self.spec})
        result = review_result(self.anchor, self.obs(), report)
        self.assertIn('stale_review', result['errors'])
        self.assertIn('incomplete_constraints_and_corrections_review', result['errors'])

    def test_hook_reinjects_and_isolates_session(self):
        for host in ('codex', 'claude'):
            event = self.event('SessionStart', source='compact')
            result = hook(event, host=host, environ=self.env)
            self.assertIn('修复图片排版', result['hookSpecificOutput']['additionalContext'])
            self.assertEqual(hook({**event, 'session_id': 'other'}, host=host, environ=self.env), {})
            self.assertEqual(hook(event, host=host, environ={}), {})
            self.assertEqual(hook({**event, 'source': 'fork'}, host=host, environ=self.env), {})
            self.assertIn('compact', hook_config(host)['hooks']['SessionStart'][0]['matcher'])

    def test_hook_blocks_write_and_patch_move(self):
        for tool, args in [('Write', {'file_path': str(self.root / 'README.md')}),
                           ('apply_patch', {'command': '*** Begin Patch\n*** Update File: src/editor.py\n*** Move to: README.md\n*** End Patch'})]:
            event = self.event('PreToolUse', tool_name=tool, tool_input=args)
            result = hook(event, host='codex', environ=self.env)
            self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')
        event = self.event('PreToolUse', tool_name='Edit', tool_input={'file_path': 'src/editor.py'})
        self.assertEqual(hook(event, host='claude', environ=self.env), {})

    def test_symlink_write_rejected(self):
        (self.root / 'src/link').symlink_to(self.root / 'README.md')
        result = hook(self.event('PreToolUse', tool_name='Write', tool_input={'file_path': 'src/link'}), host='claude', environ=self.env)
        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_stop_only_requests_one_correction(self):
        (self.root / 'README.md').write_text('drift')
        result = hook(self.event('Stop', stop_hook_active=False), host='codex', environ=self.env)
        self.assertEqual(result['decision'], 'block')
        result = hook(self.event('Stop', stop_hook_active=True), host='codex', environ=self.env)
        self.assertNotIn('decision', result)
        self.assertIn('unresolved', result['systemMessage'])


if __name__ == '__main__':
    unittest.main()
