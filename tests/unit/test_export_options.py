import gc
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from backend.app import Review, Workspace, Handler, ThreadingHTTPServer
from tests.unit.test_review import make_source


class ExportOptionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='pig-export-options-')
        self.base = Path(self.tmp.name).resolve()
        self.source = self.base / 'source'
        self.output = self.base / 'output'
        self.state = self.base / 'state'
        make_source(self.source)
        self.review = Review(self.source, self.state, self.output)
        self.ids = list(self.review.captures)
        for cid, status in zip(self.ids, ['keep', 'reject', 'unsure']):
            self.review.decide({'id': cid, 'status': status,
                                'reasons': ['曝光异常'] if status == 'reject' else [], 'note': ''})

    def tearDown(self):
        gc.collect()
        self.tmp.cleanup()

    def wait_job(self):
        for _ in range(300):
            job = self.review.get_job()
            if job and job['status'] != 'running':
                return job
            time.sleep(.02)
        self.fail('export did not finish')

    def test_checked_scope_status_buckets_and_source_unchanged(self):
        before = {str(p): p.read_bytes() for p in self.source.rglob('*') if p.is_file()}
        self.review.start_export(options={'scope': 'checked', 'capture_ids': self.ids[:2],
                                          'statuses': ['keep', 'reject'], 'folder_name': '已勾选猪只结果'})
        job = self.wait_job(); self.assertEqual(job['status'], 'complete', job)
        result = Path(job['path'])
        self.assertEqual(result.name, '已勾选猪只结果')
        self.assertTrue((result / 'selected' / self.ids[0] / 'color.png').is_file())
        self.assertTrue((result / 'rejected' / self.ids[1] / 'color.png').is_file())
        manifest = json.loads((result / 'review_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual({c['id'] for c in manifest['captures']}, set(self.ids[:2]))
        self.assertEqual({e['id'] for e in manifest['history']}, set(self.ids[:2]))
        self.assertNotIn(self.ids[2], (result / '全部筛选记录.csv').read_text(encoding='utf-8-sig'))
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.source.rglob('*') if p.is_file()})

    def test_checked_pig_ids_expand_to_all_camera_captures(self):
        pig = self.review.captures[self.ids[0]]['pig_id']
        expected = {cid for cid, c in self.review.captures.items() if c['pig_id'] == pig}
        self.review.start_export(options={'scope': 'checked', 'pig_ids': [pig],
                                         'statuses': ['keep', 'reject', 'unsure'], 'folder_name': '按猪导出'})
        job = self.wait_job(); self.assertEqual(job['status'], 'complete', job)
        manifest = json.loads((Path(job['path']) / 'review_manifest.json').read_text(encoding='utf8'))
        self.assertEqual({c['id'] for c in manifest['captures']}, expected)
        for pigs in [[], ['missing'], [False], pig]:
            with self.assertRaises(ValueError):
                self.review.start_export(options={'scope': 'checked', 'pig_ids': pigs})

    def test_current_scope_can_export_unsure_alone(self):
        self.review.start_export(options={'scope': 'current', 'capture_ids': [self.ids[2]],
                                          'statuses': ['unsure'], 'folder_name': '单条待定'})
        job = self.wait_job(); self.assertEqual(job['status'], 'complete', job)
        result = Path(job['path'])
        self.assertTrue((result / 'unsure' / self.ids[2] / 'color.png').is_file())
        self.assertFalse((result / 'selected').exists())
        manifest = json.loads((result / 'review_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(len(manifest['captures']), 1)
        self.assertEqual(manifest['export_options']['scope'], 'current')

    def test_all_scope_only_exports_requested_status(self):
        self.review.start_export(options={'scope': 'all', 'statuses': ['reject'], 'folder_name': '只导出淘汰'})
        job = self.wait_job(); self.assertEqual(job['status'], 'complete', job)
        manifest = json.loads((Path(job['path']) / 'review_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual([c['id'] for c in manifest['captures']], [self.ids[1]])
        self.assertEqual(manifest['counts']['reject'], 1)
        self.assertEqual(manifest['counts']['keep'], 0)

    def test_export_options_validation_and_existing_folder(self):
        for options in [
            {'scope': 'checked', 'capture_ids': [], 'statuses': ['keep']},
            {'scope': 'checked', 'capture_ids': ['missing'], 'statuses': ['keep']},
            {'scope': 'current', 'capture_ids': self.ids, 'statuses': ['keep']},
            {'scope': 'wrong', 'statuses': ['keep']},
            {'scope': 'all', 'statuses': []},
            {'scope': 'all', 'statuses': ['pending']},
            {'scope': 'all', 'statuses': ['keep'], 'folder_name': '../escape'},
            {'scope': 'all', 'statuses': ['keep'], 'folder_name': 'CON.txt'},
            {'scope': 'all', 'statuses': ['keep'], 'folder_name': 'bad/name'},
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.review.start_export(options=options)
        self.output.mkdir(); existing = self.output / '已存在'; existing.mkdir()
        (existing / 'keep.txt').write_text('original', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.review.start_export(options={'scope': 'all', 'statuses': ['keep'], 'folder_name': '已存在'})
        self.assertEqual((existing / 'keep.txt').read_text(encoding='utf-8'), 'original')
        self.review.start_export(options={'scope': 'all', 'statuses': ['keep'], 'folder_name': '有效名称'})
        self.assertEqual(self.wait_job()['status'], 'complete')

    def test_no_matching_status_does_not_create_output(self):
        with self.assertRaises(ValueError):
            self.review.start_export(options={'scope': 'current', 'capture_ids': [self.ids[0]], 'statuses': ['unsure']})
        self.assertFalse(self.output.exists())

    def test_native_picker_selection_cancel_error_and_busy(self):
        w = Workspace(self.base / 'sessions', self.output, self.source)
        with patch('backend.app.subprocess.run', return_value=subprocess.CompletedProcess([], 0, json.dumps(str(self.source)), '')) as run:
            self.assertEqual(w.pick_directory('source')['path'], str(self.source))
            self.assertIn('folder_picker.py', run.call_args.args[0][1])
            picker = Path(run.call_args.args[0][1])
            self.assertTrue(picker.is_file())
            self.assertEqual(picker.parent.name, 'backend')
        with patch('backend.app.subprocess.run', return_value=subprocess.CompletedProcess([], 0, 'null', '')):
            self.assertIsNone(w.pick_directory('output')['path'])
        with patch('backend.app.subprocess.run', return_value=subprocess.CompletedProcess([], 1, '', 'Tk error')):
            with self.assertRaises(ValueError): w.pick_directory('source')
        w.picker_lock.acquire()
        try:
            with self.assertRaises(ValueError): w.pick_directory('source')
        finally: w.picker_lock.release()
        with self.assertRaises(ValueError): w.pick_directory('invalid')
        self.assertEqual(w.review.source, self.source)

    def test_native_picker_api_auth_and_cancel(self):
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        w = Workspace(self.base / 'api-sessions', self.output, self.source)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler); server.workspace = w
        import threading
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        def post(token=None, dataset=None):
            request = Request(url+'/api/pick-directory', b'{"mode":"source"}',
                              {'Content-Type': 'application/json', 'X-Review-Token': token or w.token,
                               'X-Dataset-Id': dataset or w.dataset_id})
            with urlopen(request, timeout=3) as response: return json.load(response)
        try:
            with patch.object(w, 'pick_directory', return_value={'path': None}) as picker:
                for token, dataset, code in [('wrong', None, 403), (None, 'stale', 400)]:
                    with self.assertRaises(HTTPError) as error: post(token, dataset)
                    self.assertEqual(error.exception.code, code); error.exception.close()
                picker.assert_not_called()
                self.assertEqual(post(), {'path': None})
                picker.assert_called_once_with('source', None)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=3)
