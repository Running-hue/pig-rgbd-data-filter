import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app import Handler, Review, ThreadingHTTPServer, Workspace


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
        import gc
        gc.collect()  # Release SQLite connection cycles before deleting files on Windows.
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

    def test_reset_pig_covers_all_cameras_and_hidden_records(self):
        ids = [cid for cid, c in self.review.captures.items() if c['pig_id'] == '1']
        other = next(cid for cid, c in self.review.captures.items() if c['pig_id'] == '2')
        old_reason = '已移除的自定义原因'
        self.review.custom_reasons = [old_reason]
        self.review.decide({'id': ids[0], 'status': 'reject', 'reasons': [old_reason], 'note': '保留旧备注'})
        self.review.decide({'id': ids[1], 'status': 'keep', 'note': '强制拍摄备注'})
        self.review.decide({'id': other, 'status': 'keep', 'note': '其他猪不受影响'})
        make_capture(self.source / '双目' / 'pig_1' / 'normal', '1')
        review = Review(self.source, self.state, self.output)
        normal = next(cid for cid in review.captures if cid.endswith('/normal'))
        review.decide({'id': normal, 'status': 'unsure', 'note': '普通拍摄备注'})
        self.assertNotIn(ids[1], review.captures)
        before = review.decisions()
        source_before = {p: p.read_bytes() for p in self.source.rglob('*') if p.is_file()}
        with review.connect() as db:
            events_before = db.execute('SELECT COUNT(*) FROM events').fetchone()[0]
        result = review.reset_pig({'pig_id': '1'})
        self.assertEqual(result['count'], 3)
        self.assertEqual(set(result['decisions']), set(ids + [normal]))
        after = review.decisions()
        for cid in ids + [normal]:
            self.assertEqual(after[cid]['status'], 'pending')
            self.assertEqual(after[cid]['reasons'], before[cid]['reasons'])
            self.assertEqual(after[cid]['note'], before[cid]['note'])
        self.assertEqual(after[other], before[other])
        with review.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM events').fetchone()[0], events_before + 3)
            events = db.execute('SELECT before_json, after_json FROM events ORDER BY sequence DESC LIMIT 3').fetchall()
        self.assertEqual({json.loads(e['before_json'])['status'] for e in events}, {'keep', 'reject', 'unsure'})
        self.assertTrue(all(json.loads(e['after_json'])['status'] == 'pending' for e in events))
        self.assertEqual(Review(self.source, self.state, self.output).decisions(), after)
        self.assertEqual({p: p.read_bytes() for p in source_before}, source_before)

    def test_reset_pig_validates_identity_and_rolls_back_on_failure(self):
        import sqlite3
        for cid in self.review.captures:
            self.review.decide({'id': cid, 'status': 'keep'})
        before = self.review.decisions()
        for pig in [None, '', '   ', 1, [], {}, 'missing']:
            with self.subTest(pig=pig), self.assertRaises(ValueError):
                self.review.reset_pig({'pig_id': pig})
        ids = [cid for cid, c in self.review.captures.items() if c['pig_id'] == '1']
        with self.review.connect() as db:
            event_count = db.execute('SELECT COUNT(*) FROM events').fetchone()[0]
            blocked = ids[-1].replace("'", "''")
            db.execute(f"CREATE TRIGGER block_reset BEFORE INSERT ON decisions WHEN NEW.id='{blocked}' "
                       "AND NEW.status='pending' BEGIN SELECT RAISE(ABORT, 'simulated reset failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.review.reset_pig({'pig_id': '1'})
        self.assertEqual(self.review.decisions(), before)
        with self.review.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM events').fetchone()[0], event_count)

    def test_reset_pig_api_auth_and_persistence(self):
        from urllib.request import Request
        from urllib.error import HTTPError
        workspace = Workspace(self.base / 'reset-api', self.output, self.source)
        cid = next(cid for cid, c in workspace.review.captures.items() if c['pig_id'] == '1')
        workspace.review.decide({'id': cid, 'status': 'keep', 'note': '保留备注'})
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.workspace = workspace
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        def post(pig='1', token=None, dataset=None):
            request = Request(f'http://127.0.0.1:{server.server_port}/api/reset-pig',
                              json.dumps({'pig_id': pig}).encode(),
                              {'Content-Type': 'application/json',
                               'X-Review-Token': workspace.token if token is None else token,
                               'X-Dataset-Id': workspace.dataset_id if dataset is None else dataset})
            with urlopen(request, timeout=3) as response:
                return json.load(response)
        try:
            for token, dataset, code in [('wrong', None, 403), (None, 'stale-dataset', 400)]:
                with self.assertRaises(HTTPError) as error:
                    post(token=token, dataset=dataset)
                self.assertEqual(error.exception.code, code); error.exception.close()
            self.assertEqual(workspace.review.decisions()[cid]['status'], 'keep')
            with self.assertRaises(HTTPError) as error:
                post('missing')
            self.assertEqual(error.exception.code, 400); error.exception.close()
            result = post()
            self.assertEqual(result['count'], 2)
            self.assertEqual(result['decisions'][cid]['note'], '保留备注')
            self.assertTrue(all(d['status'] == 'pending' for d in result['decisions'].values()))
            self.assertEqual(Workspace(self.base / 'reset-api', self.output).review.decisions()[cid]['status'], 'pending')
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=3)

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
            page = urlopen(url + '/', timeout=3).read(); self.assertIn('图片筛选平台'.encode(), page)
            root = Path(__file__).resolve().parents[2]
            for route, relative, mime in [
                ('/', 'index.html', 'text/html'),
                ('/app.js?v=layout-check', 'js/app.js', 'text/javascript'),
                ('/style.css?v=layout-check', 'css/style.css', 'text/css'),
            ]:
                with self.subTest(route=route), urlopen(url + route, timeout=3) as response:
                    self.assertEqual(response.headers.get_content_type(), mime)
                    self.assertEqual(response.read(), (root / 'frontend' / relative).read_bytes())
            for route in ['/backend/app.py', '/review_state/settings.json', '/../README.md',
                          '/frontend/../backend/app.py']:
                with self.subTest(route=route), self.assertRaises(HTTPError) as error:
                    urlopen(url + route, timeout=3)
                self.assertEqual(error.exception.code, 404)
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

    def test_custom_reasons_persist_across_restart_and_datasets(self):
        sessions = self.base / 'custom-sessions'
        w = Workspace(sessions, self.output, self.source)
        result = w.add_reason('  猪背有水，深度反光明显  ')
        reason = result['reason']
        self.assertTrue(result['created'])
        self.assertEqual(reason, '猪背有水，深度反光明显')
        self.assertFalse(w.add_reason(reason)['created'])
        self.assertFalse(w.add_reason('曝光异常')['created'])
        self.assertEqual(w.data()['custom_reasons'], [reason])
        cid = next(iter(w.review.captures))
        w.review.decide({'id': cid, 'status': 'reject', 'reasons': [reason], 'note': '备注保留'})
        restored = Workspace(sessions, self.output)
        self.assertIn(reason, restored.data()['reasons'])
        self.assertEqual(restored.review.decisions()[cid]['reasons'], [reason])
        restored.review.decide({'id': cid, 'status': 'reject', 'reasons': [reason], 'note': ''})
        other = self.base / 'custom-other'; make_source(other)
        restored.open_source(str(other))
        self.assertEqual(restored.data()['custom_reasons'], [reason])
        other_id = next(iter(restored.review.captures))
        restored.review.decide({'id': other_id, 'status': 'reject', 'reasons': [reason], 'note': ''})
        self.assertEqual(restored.review.decisions()[other_id]['reasons'], [reason])

    def test_deleted_reason_preserves_saved_decisions(self):
        sessions = self.base / 'deleted-reasons'
        w = Workspace(sessions, self.output, self.source)
        reason = '误添加或不再常用的原因'
        w.add_reason(reason)
        first, second, _ = list(w.review.captures)
        w.review.decide({'id': first, 'status': 'reject', 'reasons': [reason], 'note': '原备注'})
        before = w.review.decisions()
        result = w.delete_reason(reason)
        self.assertTrue(result['deleted'])
        self.assertNotIn(reason, result['reasons'])
        self.assertEqual(w.review.decisions(), before)
        self.assertFalse(w.delete_reason(reason)['deleted'])
        for invalid in ['曝光异常', '', None, [], '长' * 101]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                w.delete_reason(invalid)
        restored = Workspace(sessions, self.output)
        self.assertNotIn(reason, restored.data()['reasons'])
        self.assertEqual(restored.review.decisions()[first], before[first])
        # Editing a saved record must work even though its reason is no longer a common option.
        saved = restored.review.decide({'id': first, 'status': 'unsure', 'reasons': [reason], 'note': '补充备注'})
        self.assertEqual(saved['reasons'], [reason])
        with self.assertRaises(ValueError):
            restored.review.decide({'id': second, 'status': 'reject', 'reasons': [reason]})
        self.assertTrue(restored.add_reason(reason)['created'])
        restored.review.decide({'id': second, 'status': 'reject', 'reasons': [reason]})
        self.assertEqual(restored.review.decisions()[second]['reasons'], [reason])

    def test_custom_reason_validation(self):
        w = Workspace(self.base / 'custom-validation', self.output, self.source)
        for invalid in [None, 42, [], {}, '', '   ', '长' * 101]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                w.add_reason(invalid)
        self.assertEqual(w.data()['custom_reasons'], [])
        reason = '长' * 100
        self.assertTrue(w.add_reason(reason)['created'])
        cid = next(iter(w.review.captures))
        with self.assertRaises(ValueError):
            w.review.decide({'id': cid, 'status': 'reject', 'reasons': ['未注册的标签']})
        self.assertEqual(w.review.decisions(), {})

    def test_custom_reason_export(self):
        w = Workspace(self.base / 'custom-export', self.output, self.source)
        reason = '自定义：<深度异常> & 空洞'
        w.add_reason(reason)
        self.review = w.review
        cid = next(iter(self.review.captures))
        self.review.decide({'id': cid, 'status': 'reject', 'reasons': [reason], 'note': '保留原备注'})
        w.delete_reason(reason)
        self.review.start_export(False)
        job = self.wait_job(); self.assertEqual(job['status'], 'complete', job)
        result = Path(job['path'])
        self.assertIn(reason, (result / '全部筛选记录.csv').read_text(encoding='utf-8-sig'))
        manifest = json.loads((result / 'review_manifest.json').read_text(encoding='utf-8'))
        self.assertIn(reason, json.dumps(manifest, ensure_ascii=False))
        report = (result / '筛选报告.html').read_text(encoding='utf-8')
        self.assertIn('&lt;深度异常&gt;', report)
        self.assertNotIn('<深度异常>', report)

    def test_custom_reason_api_auth_and_persistence(self):
        from urllib.request import Request
        from urllib.error import HTTPError
        state = self.base / 'custom-api'
        workspace = Workspace(state, self.output, self.source)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.workspace = workspace
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        def post(reason, token=None, dataset=None, path='/api/reasons'):
            request = Request(url + path, json.dumps({'reason': reason}).encode(),
                              {'Content-Type': 'application/json',
                               'X-Review-Token': workspace.token if token is None else token,
                               'X-Dataset-Id': workspace.dataset_id if dataset is None else dataset})
            with urlopen(request, timeout=3) as response:
                return json.load(response)
        try:
            for token, dataset, status in [('wrong', None, 403), (None, 'stale-dataset', 400)]:
                with self.assertRaises(HTTPError) as error:
                    post('不应保存', token, dataset)
                self.assertEqual(error.exception.code, status)
                error.exception.close()
            self.assertEqual(workspace.data()['custom_reasons'], [])
            with self.assertRaises(HTTPError) as error:
                post('   ')
            self.assertEqual(error.exception.code, 400); error.exception.close()
            self.assertTrue(post(' 背景深度异常 ')['created'])
            self.assertFalse(post('背景深度异常')['created'])
            with urlopen(url + '/api/data', timeout=3) as response:
                self.assertEqual(json.load(response)['custom_reasons'], ['背景深度异常'])
            self.assertEqual(Workspace(state, self.output).data()['custom_reasons'], ['背景深度异常'])
            for token, dataset, status in [('wrong', None, 403), (None, 'stale-dataset', 400)]:
                with self.assertRaises(HTTPError) as error:
                    post('背景深度异常', token, dataset, '/api/reasons/delete')
                self.assertEqual(error.exception.code, status); error.exception.close()
            self.assertTrue(post('背景深度异常', path='/api/reasons/delete')['deleted'])
            self.assertFalse(post('背景深度异常', path='/api/reasons/delete')['deleted'])
            self.assertEqual(Workspace(state, self.output).data()['custom_reasons'], [])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=3)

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
