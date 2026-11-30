"""Tests for TraceMesh Omni Search, Accomplishment Radar, WeChat Studio, and 0-byte CodeBuddy safety."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from history_core import HistoryReader
from history_core.omni import (
    build_experience_gem_packet,
    discover_omni_stores,
    load_experience_vault,
    omni_radar,
    omni_search,
    omni_session_messages,
    parse_omni_query,
    wechat_studio,
)
from history_core.providers import include_file
from scripts.generate_synthetic_sessions import generate_dataset


class OmniStudioTests(unittest.TestCase):
    def test_zero_byte_codebuddy_file_is_ignored_without_breaking_corrupt_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'cbc'
            cache = Path(tmp) / 'cache'
            root.mkdir()
            empty_file = root / 'empty.jsonl'
            empty_file.write_bytes(b'')
            valid_file = root / 'valid.jsonl'
            valid_file.write_text(
                json.dumps({
                    'type': 'message',
                    'sessionId': 'cbc-valid-1',
                    'role': 'user',
                    'content': [{'type': 'input_text', 'text': 'Build DXF converter'}],
                    'timestamp': '2026-11-10T01:00:00Z',
                }) + '\n',
                encoding='utf-8',
            )
            self.assertFalse(include_file('codebuddy', empty_file))
            self.assertTrue(include_file('codebuddy', valid_file))
            with HistoryReader('codebuddy', root, cache) as reader:
                res = reader.refresh()
                self.assertEqual(res['indexed_sessions'], 1)
                self.assertEqual(res['status'], 'refreshed')

    def test_parse_omni_query_or_and_exclude(self):
        parsed = parse_omni_query('blender | threejs glb -demo "exact match"')
        self.assertEqual(parsed['branches'], [['blender'], ['threejs', 'glb', 'exact match']])
        self.assertEqual(parsed['excludes'], ['demo'])
        empty = parse_omni_query('')
        self.assertEqual(empty['branches'], [])

    def test_omni_search_radar_and_drawer_respect_public_redaction_and_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            codex_src = base / 'codex_src'
            codex_src.mkdir()
            cache_dir = base / 'reader_cache'
            generate_dataset(codex_src, 3, seed=77)
            with HistoryReader('codex', codex_src, cache_dir) as reader:
                reader.refresh()

            stores = discover_omni_stores(cache_dir, demo=False, include_archives=False)
            self.assertEqual(len(stores), 1)
            self.assertEqual(stores[0]['source'], 'codex')
            self.assertEqual(stores[0]['session_count'], 3)

            # Zero-keyword search works and ranks sessions
            browse = omni_search(query='', data_dir=cache_dir, include_archives=False)
            self.assertEqual(browse['total'], 3)
            first = browse['items'][0]

            # OR search works
            or_res = omni_search(
                query=f"{first['id']} | nonexistent_xyz_token",
                data_dir=cache_dir,
                include_archives=False,
            )
            self.assertGreaterEqual(or_res['total'], 1)

            # Radar aggregates project clusters
            radar = omni_radar(data_dir=cache_dir, include_archives=False)
            self.assertEqual(radar['summary']['stores_count'], 1)
            self.assertGreaterEqual(len(radar['project_clusters']), 1)

            # Inline session drawer reads public messages only
            drawer = omni_session_messages(first['store_key'], first['id'], data_dir=cache_dir)
            self.assertEqual(drawer['privacy'], 'public_messages_redacted')
            self.assertTrue(all(m['role'] in ('user', 'assistant', 'tool') for m in drawer['items']))

    def test_experience_vault_and_gem_packet(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / 'vault.json'
            sample = {
                'version': '2026-11-18',
                'items': [{
                    'id': 'exp-01',
                    'category': 'media_3d',
                    'title': 'OCR 认对字不等于刻字刀路正确',
                    'hook': '直接描边会产生双线粘连，中心线简化才闭环',
                    'accomplishment': '交付 cad_from_tif.py 与 dxf_to_slg.py，误差 8.15e-6 mm',
                    'problem': '工业拓印 TIFF 转雕刻机 SLG 刀路粘连',
                    'process': '用 Codex 构建骨架提取 + 人工纠字映射 + 字节级往返校验',
                    'reusable_sop': ['先做格式字节逆向对账', '将识别与几何刀路解耦'],
                    'boundaries': '尚未上实体雕刻机试刻',
                    'evidence': {'source': 'codex', 'session_id': '01a1d8fd', 'date': '2026-11-14', 'project': 'TIF转CAD', 'message_refs': '#1-#80'},
                }],
            }
            vpath.write_text(json.dumps(sample, ensure_ascii=False), encoding='utf-8')
            studio = wechat_studio(category='media_3d', query='刀路', demo=True, vault_path=vpath)
            self.assertEqual(studio['daily_plan']['articles_per_day'], 3)
            self.assertEqual(studio['live_436']['status'], 'demo_isolated')
            self.assertEqual(studio['experience_vault']['total_filtered'], 1)
            md = studio['experience_vault']['items'][0]['gem_packet_md']
            self.assertIn('OCR 认对字不等于刻字刀路正确', md)
            self.assertIn('木乔文风', md)


if __name__ == '__main__':
    unittest.main()
