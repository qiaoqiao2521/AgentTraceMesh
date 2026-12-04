import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from history_core.project_assets import project_assets, _project_path


class ProjectAssetsTests(unittest.TestCase):
    def test_path_scope(self):
        self.assertEqual(_project_path('/p','docs/a.md'),('project','docs/a.md'))
        self.assertEqual(_project_path('/p','../p2/a.md'),('outside','/p2/a.md'))
        self.assertEqual(_project_path(r'C:\p',r'C:\p\docs\a.md'),('project','docs/a.md'))
        self.assertEqual(_project_path(r'C:\p',r'D:\p\a.md'),('outside','D:/p/a.md'))
        self.assertIsNone(_project_path('/p','https://example.org/a'))

    def test_cross_store_attribution_missing_tokens_and_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stores = []
            footprint = {
                'local':[{'path':'docs/DECISIONS.md','source':'tool','confidence':'high','edit_count':1},
                         {'path':'../other.md','source':'tool','confidence':'high','write_count':1}],
                'inferred':[{'path':'docs/guess.md'}],
                'remote':[{'path':'/remote/result.md','source':'ssh','write_count':2}]}
            for n,(source,slot,tokens) in enumerate([('codex','one',100),('codex','two',0),('claude','',250)]):
                db = root/f'{n}.sqlite'
                with sqlite3.connect(db) as conn:
                    conn.execute('CREATE TABLE sessions(id TEXT,title TEXT,cwd TEXT,start_ts_ms INT,end_ts_ms INT,tokens_total INT,files_touched_json TEXT)')
                    conn.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?)',('same','<script>literal</script>','/p',1,n+1,tokens,json.dumps(footprint)))
                    conn.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?)',('other','Other','/p2',1,1,999,'{}'))
                stores.append(dict(kind='indexed',source=source,slot=slot,store_key=str(n),
                                   label=source+slot,db_path=str(db),origin_path=str(db),is_archive=False))
            stores.append(dict(stores[0],store_key='copy'))
            stores.append(dict(kind='hermes',source='hermes',label='Hermes'))
            before = {p:p.read_bytes() for p in root.glob('*.sqlite')}
            with patch('history_core.project_assets.discover_omni_stores',return_value=stores) as discovery:
                idx = project_assets(demo=True,data_dir=root)
                pid = next(p['id'] for p in idx['projects'] if p['path']=='/p')
                result = project_assets(project_id=pid,demo=True,data_dir=root)
                discovery.assert_called_with(root,demo=True,include_archives=False)
            p = result['project']
            self.assertEqual(p['recordings'],3)
            self.assertEqual(p['tokens'],350)
            self.assertEqual(p['token_recordings'],2)
            self.assertEqual(len(p['agents']),3)
            f = next(f for f in p['files'] if f['path']=='docs/DECISIONS.md')
            self.assertEqual(f['category'],'memory')
            self.assertEqual(f['signals'],['tool_record'])
            self.assertEqual(f['ref_count'],3)
            self.assertEqual(len(f['agents']),3)
            self.assertEqual(f['recorded_edits'],3)
            self.assertEqual(next(f for f in p['files'] if f['path']=='docs/guess.md')['signals'],['inferred'])
            self.assertEqual(len([f for f in p['files'] if f['scope']=='remote']),3)
            self.assertEqual(p['current_verification'],'not_performed')
            self.assertEqual(result['coverage']['unsupported_sources'],['Hermes'])
            self.assertEqual(before,{path:path.read_bytes() for path in before})

    def test_demo_and_native_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(project_assets(demo=True,data_dir=root)['projects'],[])
            db = root/'native.sqlite'
            with sqlite3.connect(db) as conn:
                conn.execute('CREATE TABLE session(id TEXT,title TEXT,directory TEXT,time_created INT,time_updated INT)')
                conn.execute("INSERT INTO session VALUES ('s','test','/p',1,2)")
            store = dict(kind='opencode_family',source='opencode',slot='',store_key='s',
                         label='OpenCode',db_path=str(db),origin_path=str(db))
            with patch('history_core.project_assets.discover_omni_stores',return_value=[store]):
                idx = project_assets()
                result = project_assets(project_id=idx['projects'][0]['id'])
            self.assertEqual(result['project']['recordings'],1)
            self.assertIsNone(result['project']['tokens'])
            self.assertEqual(result['project']['files'],[])
            self.assertEqual(result['coverage']['file_metadata_missing'],1)

    def test_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'large.sqlite'
            with sqlite3.connect(db) as conn:
                conn.execute('CREATE TABLE sessions(id TEXT,title TEXT,cwd TEXT,start_ts_ms INT,end_ts_ms INT,tokens_total INT,files_touched_json TEXT)')
                conn.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?)',('s','s','/p',1,2,0,'x'*70000))
            store = dict(kind='indexed',source='codex',slot='',store_key='s',label='Codex',db_path=str(db),origin_path=str(db))
            with patch('history_core.project_assets.discover_omni_stores',return_value=[store]):
                idx = project_assets()
                detail = project_assets(project_id=idx['projects'][0]['id'])
            self.assertEqual(detail['coverage']['footprints_omitted'],1)
            self.assertIsNone(detail['project']['tokens'])
            with self.assertRaises(ValueError):
                project_assets(project_id='../secret')
