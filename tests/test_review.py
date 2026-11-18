import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import Handler, Review, ThreadingHTTPServer, Workspace


def make_source(root):
    for sensor, pig, capture in [('itof', '1', 'a'), ('双目', '1', 'b'), ('双目', '2', 'c')]:
        folder = root / sensor / f'pig_{pig}' / capture
        folder.mkdir(parents=True)
        (folder / 'metadata.json').write_text(json.dumps({
            'pig_id': pig, 'forced_capture': sensor == '双目',
            'final_passed': True, 'capture_quality': {'valid_depth_ratio': .9, 'reasons': [], 'reason_codes': [], 'warnings': []}
        }, ensure_ascii=False), encoding='utf-8')
        for name in ['color.png', 'depth_preview.png', 'infrared_preview.png']:
            (folder / name).write_bytes(b'png-' + name.encode() + folder.name.encode() + b'\n')
        for name in ['depth_mm.npy', 'calibration.json', 'reconstruction.json', 'extra.txt']:
            (folder / name).write_bytes(b'x' * 23 + folder.name.encode() + name.encode())
    (root / '.DS_Store').write_bytes(b'junk')


def make_capture(folder, pig, forced=False):
    folder.mkdir(parents=True)
    (folder / 'metadata.json').write_text(json.dumps({
        'pig_id': pig, 'forced_capture': forced, 'final_passed': True,
        'capture_quality': {'valid_depth_ratio': .9, 'reasons': [], 'reason_codes': [], 'warnings': []}
    }, ensure_ascii=False), encoding='utf-8')
    for name in ['color.png', 'depth_preview.png', 'infrared_preview.png']:
        (folder / name).write_bytes(f'{folder.name}/{name}'.encode())
    for name in ['depth_mm.npy', 'calibration.json', 'reconstruction.json']:
        (folder / name).write_bytes(f'{folder.name}/{name}'.encode())


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='pig-review-test-')
        self.base = Path(self.tmp.name).resolve()
        self.source = self.base / 'source'; self.state = self.base / 'state'; self.output = self.base / 'output'
        make_source(self.source)
        self.review = Review(self.source, self.state, self.output)

    def tearDown(self):
        self.tmp.cleanup()

    def wait_job(self):
        for _ in range(300):
            job = self.review.get_job()
            if job and job['status'] != 'running': break
            time.sleep(.02)
        self.assertIsNotNone(job, 'export job did not start')
        self.assertIn(job['status'], {'complete', 'failed'}, job)
        return job

    def test_source_and_reports_are_archived_without_mutation(self):
        before = {p: (p.stat().st_mtime_ns, p.stat().st_size, p.read_bytes()) for p in self.source.rglob('*') if p.is_file()}
        first, second, third = list(self.review.captures)
        self.assertEqual(self.review.decide({'id': first, 'status': 'keep', 'reasons': [], 'note': ''})['status'], 'keep')
        with self.assertRaises(ValueError): self.review.decide({'id': second, 'status': 'reject', 'reasons': [], 'note': ''})
        self.review.decide({'id': second, 'status': 'reject', 'reasons': ['运动模糊／失焦'], 'note': '第二张更差'})
        self.review.decide({'id': third, 'status': 'unsure', 'reasons': [], 'note': ''})
        self.assertEqual(self.review.start_export(True)['status'], 'running')
        job = self.wait_job(); self.assertEqual(job['status'], 'complete', job)
        result = Path(job['path']); manifest = json.loads((result / 'review_manifest.json').read_text())
        self.assertEqual(manifest['counts'], {'pending': 0, 'keep': 1, 'reject': 1, 'unsure': 1, 'auto_skipped': 0})
        kept = result / 'selected' / first; rejected = result / 'rejected' / second
        self.assertTrue(all((kept / p.relative_to(self.source / first)).read_bytes() == p.read_bytes() for p in (self.source / first).rglob('*') if p.is_file()))
        self.assertFalse((result / 'selected' / second).exists()); self.assertTrue(rejected.exists()); self.assertFalse((result / 'selected' / third).exists())
        csv_text = (result / '全部筛选记录.csv').read_text(encoding='utf-8-sig'); self.assertIn('运动模糊／失焦', csv_text); self.assertIn(second, csv_text)
        after = {p: (p.stat().st_mtime_ns, p.stat().st_size, p.read_bytes()) for p in self.source.rglob('*') if p.is_file()}
        self.assertEqual(before, after); self.assertFalse((kept / '.DS_Store').exists())

    def test_progress_and_snapshot_isolation(self):
        first, second, third = list(self.review.captures)
        self.review.decide({'id': first, 'status': 'keep', 'reasons': [], 'note': ''})
        self.review.start_export(False); job = self.wait_job(); first_result = job['path']
        self.review.decide({'id': first, 'status': 'reject', 'reasons': ['遮挡／多猪混入'], 'note': 'later'})
        self.review.decide({'id': second, 'status': 'keep', 'reasons': [], 'note': ''})
        reopened = Review(self.source, self.state, self.output)
        self.assertEqual(reopened.decisions()[first]['status'], 'reject')
        self.review.start_export(False); second_job = self.wait_job(); self.assertNotEqual(second_job['path'], first_result)
        first_manifest = json.loads((Path(first_result) / 'review_manifest.json').read_text())
        second_manifest = json.loads((Path(second_job['path']) / 'review_manifest.json').read_text())
        self.assertEqual(first_manifest['captures'][0]['decision']['status'], 'keep')
        self.assertEqual(second_manifest['captures'][0]['decision']['status'], 'reject')
        self.assertFalse((Path(second_job['path']) / 'selected' / first).exists())
        self.assertTrue((Path(second_job['path']) / 'selected' / second).exists())

    def test_web_endpoints_are_local(self):
        try: server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        except PermissionError as e: self.skipTest(f'当前沙箱不允许监听本机端口：{e}')
        server.workspace = Workspace(self.state, self.output, self.source)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f'http://127.0.0.1:{server.server_port}'
            data = json.loads(urlopen(url + '/api/data', timeout=3).read())
            self.assertEqual(len(data['captures']), 3); self.assertEqual(data['token'], server.workspace.token)
            image = urlopen(url + '/api/image?id=' + next(iter(self.review.captures)) + '&kind=color&dataset='+data['dataset_id'], timeout=3).read()
            self.assertTrue(image.startswith(b'png-color.png'))
            page = urlopen(url + '/', timeout=3).read(); self.assertIn('数据筛选工作台'.encode(), page)
        finally: server.shutdown(); server.server_close()

    def test_nested_forced_counts_and_fallback_identity(self):
        folder = self.source / '双目' / 'forced' / 'pig_99' / 'forced_only'
        folder.mkdir(parents=True)
        (folder / 'color.png').write_bytes(b'preview')
        # Missing metadata must not collapse forced-only pigs into a single "forced" pig.
        r = Review(self.source, self.state, self.output)
        row = r.captures['双目/forced/pig_99/forced_only']
        self.assertEqual(row['pig_id'], '99'); self.assertTrue(row['forced']); self.assertEqual(row['sensor'], '双目')
        stats = next(s for s in r.data()['sensors'] if s['sensor'] == '双目')
        self.assertEqual(stats, {'sensor': '双目', 'pigs': 3, 'captures': 3, 'forced_captures': 3, 'forced_pigs': 3})
        camera = Review(self.source / '双目', self.base / 'camera-state', self.output)
        self.assertEqual(len(camera.data()['sensors']), 1)
        self.assertEqual(camera.data()['sensors'][0]['sensor'], '双目')
        self.assertEqual(camera.data()['sensors'][0]['pigs'], 3)

    def test_frontend_directory_sessions_and_progress(self):
        w = Workspace(self.base / 'sessions', self.output)
        self.assertIsNone(w.data()['source']); self.assertEqual(w.data()['captures'], [])
        listed = w.directories(str(self.base))
        self.assertIn('source', [d['name'] for d in listed['directories']])
        w.open_source(str(self.source)); first_id = w.dataset_id
        cid = next(iter(w.review.captures))
        w.review.decide({'id': cid, 'status': 'keep', 'reasons': [], 'note': 'saved'})
        other = self.base / 'other'; make_source(other)
        w.open_source(str(other)); self.assertNotEqual(first_id, w.dataset_id)
        self.assertEqual(w.review.decisions(), {})
        with self.assertRaises(ValueError): w.set_output(str(self.base / 'missing-output'))
        w.open_source(str(self.source)); self.assertEqual(w.review.decisions()[cid]['note'], 'saved')
        self.output.mkdir()
        w.set_output(str(self.output))
        restored = Workspace(self.base / 'sessions', self.base / 'unused-default')
        self.assertEqual(restored.review.source, self.source)
        self.assertEqual(restored.review.output, self.output)
        with self.assertRaises(ValueError): w.set_output(str(self.source))
        with self.assertRaises(ValueError): w.open_source(str(self.base / 'does-not-exist'))
        self.assertEqual(w.review.source, self.source)

    def test_legacy_progress_is_preserved(self):
        cid = next(iter(self.review.captures))
        self.review.decide({'id': cid, 'status': 'keep', 'reasons': [], 'note': 'legacy'})
        w = Workspace(self.state, self.output)
        self.assertEqual(w.review.decisions()[cid]['note'], 'legacy')
        self.assertEqual(w.review.db_path, self.review.db_path)

    def test_normal_capture_replaces_duplicate_forced_capture(self):
        source = self.base / 'preferred'; output = self.base / 'preferred-output'
        normal = source / '双目' / 'pig_88' / 'normal'; duplicate = source / '双目' / 'forced' / 'pig_88' / 'forced'
        make_capture(normal, '88', False); make_capture(duplicate, '88', True)
        review = Review(source, self.base / 'preferred-state', output)
        self.assertEqual(list(review.captures), ['双目/pig_88/normal'])
        self.assertEqual(len(review.all_captures), 2)
        self.assertEqual(review.data()['deduplication']['hidden_forced_captures'], 1)
        review.decide({'id':'双目/pig_88/normal','status':'keep','reasons':[],'note':''})
        review.start_export(True); self.review = review; job = self.wait_job(); self.assertEqual(job['status'], 'complete', job)
        result = Path(job['path']); manifest = json.loads((result/'review_manifest.json').read_text())
        self.assertEqual(manifest['counts'], {'pending':0,'keep':1,'reject':0,'unsure':0,'auto_skipped':1})
        self.assertTrue((result/'selected'/'双目/pig_88/normal/color.png').is_file())
        self.assertFalse((result/'rejected'/'双目/forced/pig_88/forced').exists())
        self.assertIn('自动跳过', (result/'全部筛选记录.csv').read_text(encoding='utf-8-sig'))

    def test_forced_capture_is_used_when_no_normal_capture_exists(self):
        source = self.base / 'fallback'; forced = source / '双目' / 'forced' / 'pig_77' / 'only'
        make_capture(forced, '77', True)
        review = Review(source, self.base / 'fallback-state', self.base / 'fallback-output')
        self.assertEqual(list(review.captures), ['双目/forced/pig_77/only'])
        self.assertTrue(review.captures['双目/forced/pig_77/only']['forced'])
        self.assertEqual(review.data()['deduplication']['hidden_forced_captures'], 0)


if __name__ == '__main__': unittest.main()
