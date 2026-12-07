"""Native trigger evidence survives indexing without creating evaluation data."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from history_core import HistoryReader
from history_core.sources import parse_codex_session_file, parse_claude_session_file
from history_core.trace_markers import LEARNING_OUTPUT_STYLE_PREFIX, DECLARED_MARKER_PREFIX


class TraceMarkerParserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, rows):
        source = self.root / name
        source.mkdir()
        path = source / 'fixture.jsonl'
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return source, path

    def test_codex_actual_context_and_declaration_keep_native_locations(self):
        def message(role, text):
            return {'type': 'response_item', 'timestamp': '2026-10-10T00:00:00Z',
                    'payload': {'type': 'message', 'role': role, 'content': [{'type': 'input_text', 'text': text}]}}
        _, path = self.write('codex', [
            {'type': 'session_meta', 'payload': {'id': 'codex-markers', 'cwd': '/repo/original'}},
            message('developer', LEARNING_OUTPUT_STYLE_PREFIX + '\nSYNTHETIC_PRIVATE_CONTEXT'),
            message('user', LEARNING_OUTPUT_STYLE_PREFIX),
            {'type': 'turn_context', 'payload': {'cwd': '/repo/selected', 'turn_id': 'turn-2'}},
            message('assistant', DECLARED_MARKER_PREFIX + json.dumps({'name': 'example-skill', 'path': '/repo/skills/example/SKILL.md', 'version': '2'})),
            {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'Skill', 'call_id': 'native-skill', 'arguments': '{"skill":"another-skill"}'}},
            {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'exec_command', 'arguments': '{"cmd":"cat /repo/skills/read-only/SKILL.md"}'}},
        ])
        raw = path.read_bytes()
        rows = parse_codex_session_file(path)['messages']
        tagged = [row for row in rows if row.get('trace_markers')]
        self.assertEqual([r['trace_markers'][0]['event'] for r in tagged], ['context_injected', 'agent_declared', 'invocation_requested'])
        self.assertEqual([r['raw_ref']['line_no'] for r in tagged], [2, 5, 6])
        self.assertEqual(tagged[1]['trace_context']['cwd'], '/repo/selected')
        self.assertEqual(tagged[1]['trace_context']['turn_id'], 'turn-2')
        self.assertEqual(tagged[2]['tool_call_id'], 'native-skill')
        self.assertEqual(path.read_bytes(), raw)

    def test_claude_sessionstart_and_skill_blocks_keep_call_and_block_identity(self):
        _, path = self.write('claude', [
            {'type': 'attachment', 'sessionId': 'claude-markers', 'cwd': '/repo/claude', 'uuid': 'hook-record',
             'attachment': {'type': 'hook_additional_context', 'hookEvent': 'SessionStart', 'content': [LEARNING_OUTPUT_STYLE_PREFIX + '\nPRIVATE_HOOK_CONTEXT']}},
            {'type': 'attachment', 'sessionId': 'claude-markers', 'attachment': {'type': 'hook_success', 'hookEvent': 'SessionStart', 'exitCode': 0}},
            {'type': 'assistant', 'sessionId': 'claude-markers', 'uuid': 'call-record', 'cwd': '/repo/current', 'message': {'role': 'assistant', 'content': [
                {'type': 'text', 'text': 'A normal discussion of another skill'},
                {'type': 'tool_use', 'id': 'skill-1', 'name': 'Skill', 'input': {'skill': 'project:example', 'args': 'NOT_MARKER_METADATA'}},
            ]}},
            {'type': 'user', 'sessionId': 'claude-markers', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'skill-1', 'content': 'Failure to load skill', 'is_error': True}]}},
        ])
        raw = path.read_bytes()
        rows = parse_claude_session_file(path)['messages']
        tagged = [row for row in rows if row.get('trace_markers')]
        self.assertEqual(len(tagged), 2)
        self.assertEqual(tagged[0]['trace_markers'][0]['evidence_origin'], 'recorded_hook_context')
        self.assertEqual(tagged[0]['raw_ref']['json_pointer'], '/attachment/content/0')
        self.assertEqual(tagged[1]['raw_ref']['json_pointer'], '/message/content/1')
        self.assertEqual(tagged[1]['trace_context']['cwd'], '/repo/current')
        self.assertEqual(tagged[1]['tool_call_id'], 'skill-1')
        self.assertEqual(rows[-1]['tool_call_id'], 'skill-1')
        self.assertEqual(tagged[1]['trace_markers'][0]['event'], 'invocation_requested')
        self.assertNotIn('NOT_MARKER_METADATA', json.dumps(tagged[1]['trace_markers']))
        self.assertEqual(path.read_bytes(), raw)

    def test_later_claude_hook_block_and_missing_codex_turn_id_are_precise(self):
        _, path = self.write('later-block', [
            {'type': 'attachment', 'sessionId': 'later-block', 'attachment': {
                'type': 'hook_additional_context', 'hookEvent': 'SessionStart',
                'content': ['Other hook context', LEARNING_OUTPUT_STYLE_PREFIX]}}
        ])
        rows = parse_claude_session_file(path)['messages']
        self.assertEqual(rows[0]['raw_ref']['json_pointer'], '/attachment/content/1')
        self.assertEqual(rows[0]['trace_markers'][0]['event'], 'context_injected')
        _, path = self.write('later-turn', [
            {'type': 'session_meta', 'payload': {'id': 'later-turn', 'cwd': '/repo/base'}},
            {'type': 'turn_context', 'payload': {'cwd': '/repo/old', 'turn_id': 'old-turn'}},
            {'type': 'turn_context', 'payload': {'cwd': '/repo/new'}},
            {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'content': [
                {'type': 'output_text', 'text': DECLARED_MARKER_PREFIX + '{"name":"turn-skill"}'}]}}
        ])
        row = parse_codex_session_file(path)['messages'][-1]
        self.assertEqual(row['trace_context']['cwd'], '/repo/new')
        self.assertIsNone(row['trace_context']['turn_id'])

    def test_codex_read_tools_and_bounded_exec_commands_mark_skill_file_reads(self):
        _, path = self.write('codex-reads', [
            {'type': 'session_meta', 'payload': {'id': 'codex-reads', 'cwd': '/repo'}},
            {'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'name': 'exec', 'call_id': 'call-1',
             'input': 'await tools.exec_command({cmd:"cat /repo/skills/face-detail-refinement/SKILL.md"})'}},
            {'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'name': 'exec', 'call_id': 'call-2',
             'input': 'echo "cat /repo/skills/ignored/SKILL.md"'}},
            {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'read_file', 'call_id': 'call-3',
             'arguments': json.dumps({'path': '/repo/skills/cao-swarm/SKILL.md'})}},
        ])
        tagged = [row for row in parse_codex_session_file(path)['messages'] if row.get('trace_markers')]
        self.assertEqual([[(m['event'], m['name']) for m in row['trace_markers']] for row in tagged],
                         [[('skill_file_read', 'face-detail-refinement')], [('skill_file_read', 'cao-swarm')]])
        self.assertEqual([row['raw_ref']['line_no'] for row in tagged], [2, 4])
        self.assertTrue(all(m['request_status'] == 'requested' for row in tagged for m in row['trace_markers']))

    def test_mcode_read_and_native_skill_calls_keep_line_and_block_identity(self):
        folder = self.root / 'mcode' / 'session'
        folder.mkdir(parents=True)
        (folder / 'manifest.json').write_text(json.dumps({'schemaVersion': 1, 'sessionId': 'm1', 'cwd': '/repo'}))
        messages = folder / 'messages.jsonl'
        messages.write_text(json.dumps({'message_id': 'a1', 'turn_id': 't1', 'message': {
            'role': 'assistant', 'timestamp': 1790526001000, 'content': [
                {'type': 'toolCall', 'id': 'call-1', 'name': 'read',
                 'arguments': {'path': '/repo/skills/studio-client-package/SKILL.md'}},
                {'type': 'toolCall', 'id': 'call-2', 'name': 'skill', 'arguments': {'name': 'cao-swarm'}},
                {'type': 'toolCall', 'id': 'call-3', 'name': 'bash',
                 'arguments': {'command': 'cat /repo/skills/mentions-only/SKILL.md'}},
            ]}}) + '\n')
        from history_core.mcode import parse_mcode_session_file
        tagged = [row for row in parse_mcode_session_file(messages)['messages'] if row.get('trace_markers')]
        self.assertEqual([[(m['event'], m['name']) for m in row['trace_markers']] for row in tagged],
                         [[('skill_file_read', 'studio-client-package')], [('invocation_requested', 'cao-swarm')]])
        self.assertEqual([row['raw_ref']['block_index'] for row in tagged], [0, 1])
        self.assertEqual(tagged[0]['raw_ref']['line_no'], 1)
        self.assertEqual(tagged[0]['trace_context']['cwd'], '/repo')

    def test_codebuddy_read_and_native_skill_calls_use_claude_envelopes(self):
        from history_core.codebuddy import parse_codebuddy_session_file
        rows = [
            {'type': 'function_call', 'timestamp': 1790078400000, 'sessionId': 'cb', 'cwd': '/repo',
             'name': 'Read', 'callId': 'call-1', 'arguments': json.dumps(
                 {'file_path': '/repo/skills/student-3d-report-pdf/SKILL.md'})},
            {'type': 'function_call', 'timestamp': 1790078401000, 'sessionId': 'cb', 'cwd': '/repo',
             'name': 'Skill', 'callId': 'call-2', 'arguments': {'skill': 'apple-keynote-3d-video'}},
        ]
        path = self.root / 'cb.jsonl'
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        tagged = [row for row in parse_codebuddy_session_file(path)['messages'] if row.get('trace_markers')]
        self.assertEqual([[(m['event'], m['name']) for m in row['trace_markers']] for row in tagged],
                         [[('skill_file_read', 'student-3d-report-pdf')], [('invocation_requested', 'apple-keynote-3d-video')]])
        self.assertEqual([row['raw_ref']['line_no'] for row in tagged], [1, 2])
        self.assertTrue(all(row['trace_markers'][0]['path'].startswith('/repo/skills/') for row in tagged[:1]))

    def test_refresh_restores_markers_in_formal_prior_cache_without_new_tables(self):
        for source, old_version in (('codex', 7), ('claude', 5)):
            with self.subTest(source=source):
                if source == 'codex':
                    rows = [{'type': 'session_meta', 'payload': {'id': 'cache-markers', 'cwd': '/repo/cache'}},
                            {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': DECLARED_MARKER_PREFIX + '{"name":"cache-skill"}'}]}}]
                else:
                    rows = [{'type': 'assistant', 'sessionId': 'cache-markers', 'cwd': '/repo/cache', 'message': {'role': 'assistant', 'content': DECLARED_MARKER_PREFIX + '{"name":"cache-skill"}'}}]
                directory, path = self.write(source, rows)
                raw = path.read_bytes()
                cache = self.root / (source + '-cache')
                with patch('history_core.reader.parser_version', return_value=old_version):
                    with HistoryReader(source, directory, cache) as reader:
                        reader.refresh()
                import sqlite3
                database = next(cache.rglob('index.sqlite'))
                with sqlite3.connect(database) as conn:
                    before_tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
                    conn.execute("UPDATE messages SET activity_meta_json='{}'")
                with HistoryReader(source, directory, cache) as reader:
                    before = reader.search(query='cache-skill')['index_revision']
                    reader.refresh()
                    after = reader.search(query='cache-skill')['index_revision']
                    self.assertNotEqual(before, after)
                with sqlite3.connect(database) as conn:
                    meta = json.loads(conn.execute('SELECT activity_meta_json FROM messages').fetchone()[0])
                    self.assertEqual(meta['trace_markers'][0]['name'], 'cache-skill')
                    self.assertEqual(before_tables, conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall())
                self.assertEqual(path.read_bytes(), raw)


if __name__ == '__main__':
    unittest.main()
