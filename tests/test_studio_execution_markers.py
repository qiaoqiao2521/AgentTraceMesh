import hashlib
import json
import sqlite3

import pytest

from history_core import HistoryReader
from history_core.marker_review import route_requests
from history_core.omni_markers import omni_markers
from history_core.providers import STUDIO_MARKER_REVISION, parser_version
from history_core.trace_markers import skill_script_markers

START = '2026-12-01T00:00:00Z'
TS = '2026-12-01T00:00:01Z'
MILLIS = 1796083201000
CMD = 'systemd-run --user --scope -p MemoryMax=12G python3 "/path with space/skills/blender-mesh-xray/scripts/mesh_xray.py" --secret foo'


@pytest.mark.parametrize('command', [
    'echo "python /repo/mesh_xray.py"; cat /repo/audit_blend_materials.py',
    'python3 -c "x = 1" /repo/mesh_xray.py',
    'python3 -m module mesh_xray.py',
    'cat <<EOF\npython3 mesh_xray.py\nEOF',
    'cp /repo/mesh_xray.py /tmp',
    'echo "text; python3 /repo/skills/blender-mesh-xray/scripts/mesh_xray.py"',
    'printf "%s" "python3 /repo/skills/blender-mesh-xray/scripts/mesh_xray.py"',
    'grep mesh_xray.py /repo/input.txt',
    'python3 /unrelated/mesh_xray.py',
    'echo text # potentially ; python3 mesh_xray.py',
    'echo text # example on multiple lines\n# python3 mesh_xray.py',
    'python3 hand.py',
])
def test_nonexecution_does_not_count(command):
    assert not skill_script_markers('Bash', {'command': command})


def test_deterministic_and_no_argument_leak():
    hits = skill_script_markers('Bash', {'command': CMD})
    assert [(x['name'], x['event'], x['path'], x['request_status']) for x in hits] == [
        ('blender-mesh-xray', 'skill_script_requested', 'mesh_xray.py', 'requested')]
    assert 'secret' not in repr(hits) and 'scope' not in repr(hits)
    assert skill_script_markers('exec', 'await tools.exec_command({cmd:'+json.dumps(CMD)+'})')
    assert not skill_script_markers('exec', 'text('+json.dumps('await tools.exec_command({cmd:'+json.dumps(CMD)+'})')+')')
    assert not skill_script_markers('exec', '// await tools.exec_command({cmd:'+json.dumps(CMD)+'})')
    assert not skill_script_markers('Read', {'command': CMD})
    assert skill_script_markers('terminal', {'cmd': 'blender -b scene.blend --python /repo/skills/blender-material-lookdev/scripts/audit_blend_materials.py'})[0]['name'] == 'blender-material-lookdev'


def write_fixture(root, source):
    root.mkdir()
    if source == 'codex':
        p = root / 'c.jsonl'
        rows = [dict(type='session_meta',timestamp=START,payload={'id':'studio-c','cwd':'/repo'}),
                dict(type='response_item',timestamp=TS,payload={'type':'function_call','name':'exec_command','call_id':'c1',
                                                               'arguments':json.dumps({'cmd':CMD})})]
    elif source == 'codebuddy':
        p = root / 'cb.jsonl'
        rows = [dict(type='function_call',timestamp=MILLIS,sessionId='studio-cb',cwd='/repo',
                     name='Bash',callId='b1',arguments={'command':CMD})]
    else:
        folder = root/'session'
        folder.mkdir()
        (folder/'manifest.json').write_text(json.dumps(dict(schemaVersion=1,sessionId='studio-m',cwd='/repo')))
        p = folder/'messages.jsonl'
        rows = [dict(message_id='m1',turn_id='t1',message={'role':'assistant','timestamp':MILLIS,
                  'content':[{'type':'toolCall','id':'b1','name':'bash','arguments':{'command':CMD}}]})]
    p.write_text(''.join(json.dumps(r)+'\n' for r in rows))
    return p


@pytest.mark.parametrize('source',['codex','codebuddy','mcode'])
def test_refresh_reextracts_unchanged_sessions_from_old_marker_revision(tmp_path,source):
    cache = tmp_path/'reader'
    root = tmp_path/source
    p = write_fixture(root,source)
    source_sha = hashlib.sha256(p.read_bytes()).digest()
    with HistoryReader(source,root,cache) as reader:
        reader.refresh()
    db, = cache.glob('machine-*/index.sqlite')
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE sessions SET parser_version=?', (parser_version(source)-STUDIO_MARKER_REVISION,))
        conn.execute("UPDATE messages SET activity_meta_json=json_remove(activity_meta_json,'$.trace_markers')")
        original_signature, = conn.execute('SELECT file_signature FROM sessions').fetchone()
    options = dict(start=START,end='2026-12-03T00:00:00Z',data_dir=cache, sources=source,event='skill_script_requested')
    old = omni_markers(**options)
    assert old['summary']['total_events']==0
    got = omni_markers(**options, refresh=True)
    assert got['summary']['total_events']==1, got['stores']
    assert got['items'][0]['request_status']=='requested'
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT file_signature,parser_version FROM sessions').fetchone()==(original_signature,parser_version(source))
    assert hashlib.sha256(p.read_bytes()).digest()==source_sha


def test_director_brief_keeps_work_order_but_not_copied_examples():
    assert dict(route_requests('Director Brief\n请使用 blender-mesh-xray 检查穿模','studio'))['blender-mesh-xray']['explicit']
    assert not list(route_requests('Director Brief\n> 请使用 blender-mesh-xray\n示例：请使用 face-detail-refinement','studio'))


def test_native_zcode_readonly_evidence_no_false_coverage(tmp_path, monkeypatch):
    from test_zcode import SCHEMA
    home = tmp_path/'home'
    db = home/'.zcode/cli/db/db.sqlite'
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as c:
        c.executescript(SCHEMA)
        c.execute("INSERT INTO session (id, directory, time_created, time_updated) VALUES ('s','/repo',?,?)",(MILLIS,MILLIS))
        c.execute("INSERT INTO message VALUES ('u','s',?,?,?,0)",(MILLIS,MILLIS,json.dumps({'role':'assistant'})))
        c.execute("INSERT INTO part VALUES ('p','u','s',?,?,?,0)",(MILLIS,MILLIS,json.dumps(
            {'type':'tool','tool':'bash','state':{'input':{'command':CMD},'output':'DO_NOT_EXPORT','status':'error'}})))
    source_sha = hashlib.sha256(db.read_bytes()).digest()
    monkeypatch.setenv('HOME',str(home))
    monkeypatch.setenv('XDG_CACHE_HOME',str(home/'cache'))
    result = omni_markers(start=START,end='2026-12-03T00:00:00Z',sources='zcode',refresh=True,event='skill_script_requested')
    assert result['by_source']['zcode']['total_events'] == 1, result['stores']
    assert result['by_source']['zcode']['rate'] is None
    assert result['items'][0]['raw_ref']['record_id']=='p'
    assert 'DO_NOT_EXPORT' not in repr(result)
    assert hashlib.sha256(db.read_bytes()).digest()==source_sha


def test_codebuddy_repl_literal_bash_call_only():
    assert skill_script_markers('repl', {'code': 'const r = await Bash({command: '+json.dumps(CMD)+'});'})[0]['path']=='mesh_xray.py'
    assert not skill_script_markers('repl', {'code': '// await Bash({command: "python3 mesh_xray.py"})'})
    assert not skill_script_markers('repl', {'code': 'await Write({content: "python3 mesh_xray.py"})'})


SHOT = 'python3 blender/tools/shot-replication/shot_dna_gate.py validate-dna --dna /private/recipe'
BATCH = ('const cwd="/test/repo"; const cmds='
         + json.dumps([['inspect','ls'],['validation',SHOT+'; ffprobe /private/file'],['extras','ls']])
         + ';for(const [i,r] of (await Promise.allSettled(cmds.map(([_,cmd])=>tools.exec_command('
           '{cmd,workdir:cwd,max_output_tokens:3300})))).entries()){text(cmds[i][0]);text(r.value?.output??r.reason);}')


@pytest.mark.parametrize(('label','body','status','count'), [
    ('c1','inspect\nignored\nvalidation\nDNA_VALID\nother stdout\nextras\nignored',None,1),
    ('unpaired','inspect\nvalidation\nDNA_VALID\nextras',None,0),
    ('c1','inspect\nDNA_VALID\nvalidation\nwrong output\nextras',None,0),
    ('c1','inspect\nvalidation\nDNA_VALID\nvalidation\nextras',None,0),
    ('c1','inspect\nvalidation\nDNA_INVALID:\nextras',None,0),
    ('c1','inspect\nvalidation\nDNA_VALID\nextras',1,0),
])
def test_native_codex_index_pairs_only_receipt_in_matching_batch_section(tmp_path,label,body,status,count):
    cache, root = tmp_path/'cache', tmp_path/'root'
    root.mkdir()
    p = root/'session.jsonl'
    rows = [
        dict(type='session_meta',timestamp=START,payload={'id':'shot-test','cwd':'/repo'}),
        dict(type='response_item',timestamp=TS,payload={'type':'custom_tool_call','name':'exec','call_id':'c1','input':BATCH}),
        dict(type='response_item',timestamp='2026-12-01T00:00:02Z',
             payload=dict(type='custom_tool_call_output',call_id=label,output={'output':body, 'exit_code':status})),
    ]
    p.write_text(''.join(json.dumps(row)+'\n' for row in rows))
    with HistoryReader('codex',root,cache) as reader:
        reader.refresh()
    options = dict(start=START,end='2026-12-03T00:00:00Z',data_dir=cache,sources='codex')
    got = omni_markers(**options)
    assert sorted(x['event'] for x in got['items']) == ['skill_script_receipt']*count + ['skill_script_requested']
    assert all(x['operation']=='validate-dna' for x in got['items'])
    assert not any('DNA_VALID' in repr(x) or 'private' in repr(x) or 'validation' in repr(x) for x in got['items'])


@pytest.mark.parametrize('command', [
    'python3 /other/shot_dna_gate.py validate-dna --dna x',
    'python3 blender/tools/shot-replication/shot_dna_gate.py --help',
    SHOT+' --help',
    'python3 blender/tools/shot-replication/shot_dna_gate.py list-hands',
    'echo '+SHOT,
])
def test_unrelated_commands_not_shot_requests(command):
    assert skill_script_markers('exec_command', {'cmd':command}) == []


def test_other_gate_receipts_require_their_native_outputs():
    from history_core.trace_markers import shot_gate_receipt_context, shot_gate_receipt_marker
    commands = [
        (SHOT.replace('validate-dna','check-gate')+' --candidate x',
         '{"summary":{"passed":true,"failure_count":0},"failures":[]}', 'check-gate'),
        ('python3 blender/tools/shot-replication/motion_timeline_gate.py --blend x --dna x --out x',
         'Motion Timeline Gate | Blender=5.0 | Blend=/private\nSTATUS: GATE_PASS','motion-timeline'),
    ]
    for cmd, receipt, operation in commands:
        ctx = shot_gate_receipt_context('exec_command', {'cmd':cmd}, '')
        assert shot_gate_receipt_marker(ctx, receipt, False)[0]['operation'] == operation
        assert not shot_gate_receipt_marker(ctx, 'DNA_VALID', False)
        assert not shot_gate_receipt_marker(ctx, receipt, True)
