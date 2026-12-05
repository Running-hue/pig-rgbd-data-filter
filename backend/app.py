#!/usr/bin/env python3
"""Local, read-only-source RGB-D capture review. Python standard library only."""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import webbrowser

APP_DIR = Path(__file__).resolve().parents[1]
FRONTEND_DIR = APP_DIR / 'frontend'
REASONS = ['身体不完整／出画', '遮挡／多猪混入', '姿态弯曲／倾斜', '运动模糊／失焦',
           '曝光异常', '深度缺失／空洞', '深度噪声／边缘异常', '距离／角度不合适',
           '重复拍摄，已有更好样本', '文件缺失／损坏', '其他（填写备注）']
MEDIA = {'color': 'color.png', 'depth': 'depth_preview.png', 'infrared': 'infrared_preview.png'}
STATUSES = {'pending', 'keep', 'reject', 'unsure'}


def now():
    return datetime.now(timezone.utc).isoformat()


def overlaps(a, b):
    return a == b or a in b.parents or b in a.parents


def validate_locations(source, state, output):
    if not source.is_dir():
        raise ValueError(f'原始数据目录不存在：{source}')
    for label, path in [('进度目录', state), ('导出目录', output)]:
        if overlaps(source, path):
            raise ValueError(f'{label}必须与原始目录相互独立，不能相同或互相包含：{path}')
    if overlaps(state, output):
        raise ValueError('进度目录与导出目录必须相互独立')


def natural(value):
    import re
    return [int(v) if v.isdigit() else v.casefold() for v in re.split(r'(\d+)', str(value))]


def read_json(path):
    with path.open(encoding='utf-8') as f:
        return json.load(f)


def capture_identity(source, rel, meta):
    # forced/ is a storage category, not a pig or a separate camera.
    pig_folder = next((p[4:] for p in reversed(rel.parts[:-1]) if p.startswith('pig_')), None)
    pig_id = str(meta.get('pig_id') or pig_folder or '未知编号')
    if rel.parts[0] in {'itof', '双目'}:
        sensor = rel.parts[0]
    elif source.name in {'itof', '双目'}:
        sensor = source.name
    elif source.name == 'forced' and source.parent.name in {'itof', '双目'}:
        sensor = source.parent.name
    else:
        sensor = rel.parts[0] if len(rel.parts) > 2 and not rel.parts[0].startswith('pig_') and rel.parts[0] != 'forced' else source.name
    forced = 'forced' in rel.parts[:-1] or source.name == 'forced' or bool(meta.get('forced_capture')) or bool((meta.get('capture_quality') or {}).get('forced_capture'))
    return sensor, pig_id, forced


def sensor_summary(captures):
    rows = list(captures)
    result = []
    for sensor in sorted({r['sensor'] for r in rows}, key=natural):
        cs = [r for r in rows if r['sensor'] == sensor]
        result.append({'sensor': sensor, 'pigs': len({c['pig_id'] for c in cs}), 'captures': len(cs),
                       'forced_captures': sum(c['forced'] for c in cs),
                       'forced_pigs': len({c['pig_id'] for c in cs if c['forced']})})
    return result


def inventory(folder, source):
    """Reject symlinks: neither previews nor exports may escape the source."""
    entries = []
    for p in sorted(folder.rglob('*')):
        if any(part.startswith('.') for part in p.relative_to(folder).parts):
            continue
        if p.is_symlink() or source not in p.resolve().parents:
            raise ValueError(f'不支持符号链接：{p}')
        if p.is_file():
            s = p.stat()
            entries.append({'path': p.relative_to(folder).as_posix(), 'size': s.st_size,
                            'mtime_ns': s.st_mtime_ns})
    return entries


class Review:
    def __init__(self, source, state, output):
        self.source, self.state, self.output = [Path(p).expanduser().resolve() for p in (source, state, output)]
        validate_locations(self.source, self.state, self.output)
        self.captures = {}
        # Discover incomplete captures too, provided at least one known capture file exists.
        names = {'metadata.json', 'color.png', 'depth_preview.png', 'depth_mm.npy', 'infrared_preview.png'}
        folders = set()
        for p in self.source.rglob('*'):
            if p.name in names and p.is_file() and not any(v.startswith('.') for v in p.relative_to(self.source).parts):
                folders.add(p.parent)
        for folder in sorted(folders, key=lambda p: natural(p.relative_to(self.source))):
            rel = folder.relative_to(self.source)
            warnings = []
            meta = {}
            try:
                meta = read_json(folder / 'metadata.json')
                if not isinstance(meta, dict):
                    raise ValueError('metadata.json 必须是对象')
            except Exception as e:
                warnings.append(f'元数据无法读取：{e}')
                meta = {}
            files = inventory(folder, self.source)
            present = {v['path'] for v in files}
            missing = [v for v in ['metadata.json', 'color.png', 'depth_mm.npy', 'calibration.json',
                                  'reconstruction.json', 'depth_preview.png', 'infrared_preview.png'] if v not in present]
            if missing:
                warnings.append('缺少文件：' + '、'.join(missing))
            q = meta.get('capture_quality') or {}
            cid = rel.as_posix()
            sensor, pig_id, forced = capture_identity(self.source, rel, meta)
            self.captures[cid] = {
                'id': cid, 'sensor': sensor, 'pig_id': pig_id,
                'capture_id': folder.name, 'timestamp': meta.get('timestamp_iso8601', folder.name),
                'forced': forced, 'passed': meta.get('final_passed'),
                'eligible': meta.get('training_eligible_by_default'),
                'quality': {k: q.get(k) for k in ['valid_depth_ratio', 'sharpness', 'motion_mm',
                                                 'distance_mm', 'segmentation_method']},
                'machine_reasons': q.get('reasons', []), 'reason_codes': q.get('reason_codes', []),
                'machine_warnings': q.get('warnings', []), 'warnings': warnings,
                'media': {key: filename in present for key, filename in MEDIA.items()},
                'files': files, 'file_count': len(files), 'original_files': [v['path'] for v in files],
                'bytes': sum(v['size'] for v in files),
                'auto_excluded': None,
            }
        if not self.captures:
            raise ValueError('未找到拍摄数据，请选择包含 itof、双目 文件夹的数据根目录')
        # Forced captures are fallback records. If the same camera and ear tag has
        # at least one non-forced capture, show/review/export only that non-forced set.
        self.all_captures = self.captures
        normal_keys = {(c['sensor'], c['pig_id']) for c in self.all_captures.values() if not c['forced']}
        for c in self.all_captures.values():
            if c['forced'] and (c['sensor'], c['pig_id']) in normal_keys:
                c['auto_excluded'] = '同相机同耳号已有非强制拍摄，优先保留非强制拍摄'
        self.captures = {cid: c for cid, c in self.all_captures.items() if c['auto_excluded'] is None}
        self.state.mkdir(parents=True, exist_ok=True)
        self.db_path = self.state / 'review.sqlite3'
        self.lock = threading.RLock()
        self.export_lock = threading.Lock()
        self.job = None
        self.token = secrets.token_urlsafe(32)
        self.custom_reasons = []
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS decisions (
                    id TEXT PRIMARY KEY, status TEXT NOT NULL, reasons TEXT NOT NULL,
                    note TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
                    id TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL);
            ''')
            old = db.execute("SELECT value FROM config WHERE key='source'").fetchone()
            if old and old[0] != str(self.source):
                raise ValueError('该进度目录属于其他数据集，请用 --state 指定一个新目录')
            db.execute("INSERT OR IGNORE INTO config VALUES ('source', ?)", (str(self.source),))

    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def decisions(self):
        with self.connect() as db:
            return {r['id']: {'status': r['status'], 'reasons': json.loads(r['reasons']),
                             'note': r['note'], 'updated_at': r['updated_at']}
                    for r in db.execute('SELECT * FROM decisions')}

    def data(self):
        with self.lock:
            decisions = self.decisions()
        captures = [{k: v for k, v in c.items() if k != 'files'} | {
            'decision': decisions.get(cid, {'status': 'pending', 'reasons': [], 'note': '', 'updated_at': None})
        } for cid, c in self.captures.items()]
        return {'source': str(self.source), 'output': str(self.output), 'state': str(self.state),
                'captures': captures, 'reasons': REASONS + self.custom_reasons,
                'custom_reasons': self.custom_reasons[:], 'token': self.token,
                'sensors': sensor_summary(captures),
                'deduplication': {
                    'rule': 'same_camera_and_pig_normal_preferred',
                    'hidden_forced_captures': sum(c['auto_excluded'] is not None for c in self.all_captures.values()),
                    'hidden_forced_pigs': len({(c['sensor'], c['pig_id']) for c in self.all_captures.values() if c['auto_excluded']}),
                }}

    def decide(self, body):
        cid, status = body.get('id'), body.get('status')
        if cid not in self.captures or status not in STATUSES:
            raise ValueError('无效拍摄记录或筛选状态')
        reasons, note = body.get('reasons', []), body.get('note', '')
        if not isinstance(reasons, list) or any(not isinstance(r, str) for r in reasons):
            raise ValueError('无效淘汰原因')
        if not isinstance(note, str) or len(note) > 10000:
            raise ValueError('备注过长或格式错误')
        if status == 'reject' and not reasons and not note.strip():
            raise ValueError('淘汰时请至少选择一项原因或填写备注')
        with self.lock, self.connect() as db:
            row = db.execute('SELECT * FROM decisions WHERE id=?', (cid,)).fetchone()
            before = dict(row) if row else {'status': 'pending', 'reasons': [], 'note': ''}
            if row:
                before['reasons'] = json.loads(before['reasons'])
            # A removed common reason remains valid only on captures that already saved it.
            allowed = REASONS + self.custom_reasons + before['reasons']
            if any(r not in allowed for r in reasons):
                raise ValueError('无效淘汰原因，请刷新页面后选择')
            after = {'status': status, 'reasons': list(dict.fromkeys(reasons)), 'note': note, 'updated_at': now()}
            db.execute('INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?)',
                       (cid, status, json.dumps(after['reasons'], ensure_ascii=False), note, after['updated_at']))
            db.execute('INSERT INTO events (at,id,before_json,after_json) VALUES (?,?,?,?)',
                       (after['updated_at'], cid, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False)))
        return after

    def reset_pig(self, body):
        pig_id = body.get('pig_id')
        if not isinstance(pig_id, str) or not pig_id.strip():
            raise ValueError('无效猪编号')
        ids = [cid for cid, c in self.all_captures.items() if c['pig_id'] == pig_id]
        if not ids:
            raise ValueError('未找到该猪的拍摄记录')
        decisions = {}
        with self.lock, self.connect() as db:
            timestamp = now()
            for cid in ids:
                row = db.execute('SELECT * FROM decisions WHERE id=?', (cid,)).fetchone()
                before = dict(row) if row else {'status': 'pending', 'reasons': [], 'note': ''}
                if row:
                    before['reasons'] = json.loads(before['reasons'])
                after = {'status': 'pending', 'reasons': before['reasons'],
                         'note': before['note'], 'updated_at': timestamp}
                db.execute('INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?)',
                           (cid, 'pending', json.dumps(after['reasons'], ensure_ascii=False),
                            after['note'], timestamp))
                db.execute('INSERT INTO events (at,id,before_json,after_json) VALUES (?,?,?,?)',
                           (timestamp, cid, json.dumps(before, ensure_ascii=False),
                            json.dumps(after, ensure_ascii=False)))
                decisions[cid] = after
        return {'pig_id': pig_id, 'count': len(decisions), 'decisions': decisions}

    def media_path(self, cid, kind):
        if cid not in self.captures or kind not in MEDIA:
            raise ValueError('图片不存在')
        p = self.source / cid / MEDIA[kind]
        if p.is_symlink() or self.source not in p.resolve().parents or not p.is_file():
            raise ValueError('图片不存在或路径异常')
        return p

    def start_export(self, rejected=False, options=None):
        if not isinstance(rejected, bool):
            raise ValueError('无效导出选项')
        if not self.export_lock.acquire(blocking=False):
            raise ValueError('已有导出任务正在进行')
        try:
            validate_locations(self.source, self.state.resolve(), self.output.resolve())
            with self.lock:
                snapshot = self.decisions()
                with self.connect() as db:
                    events = [dict(r) for r in db.execute('SELECT * FROM events ORDER BY sequence')]
                for e in events:
                    e['before'] = json.loads(e.pop('before_json'))
                    e['after'] = json.loads(e.pop('after_json'))
            config = None
            if options is not None and any(k in options for k in ('scope', 'statuses', 'capture_ids', 'pig_ids', 'folder_name')):
                statuses = options.get('statuses', ['keep'])
                if not isinstance(statuses, list) or not statuses or any(s not in ('keep', 'reject', 'unsure') for s in statuses):
                    raise ValueError('请至少勾选一种有效筛选状态')
                scope = options.get('scope', 'all')
                if scope not in ('current', 'checked', 'all'):
                    raise ValueError('无效导出范围')
                if scope == 'checked' and 'pig_ids' in options:
                    pigs = options['pig_ids']
                    known_pigs = {c['pig_id'] for c in self.captures.values()}
                    if (not isinstance(pigs, list) or not pigs or
                            any(not isinstance(pig, str) or pig not in known_pigs for pig in pigs)):
                        raise ValueError('导出范围为空或包含无效猪编号，请重新勾选猪只')
                    selected_pigs = set(pigs)
                    ids = [cid for cid, c in self.captures.items() if c['pig_id'] in selected_pigs]
                else:
                    ids = list(self.captures) if scope == 'all' else options.get('capture_ids')
                if (not isinstance(ids, list) or not ids or
                        any(not isinstance(cid, str) or cid not in self.captures for cid in ids)):
                    raise ValueError('导出范围为空或包含无效拍摄，请先勾选猪只')
                ids = list(dict.fromkeys(ids))
                if scope == 'current' and len(ids) != 1:
                    raise ValueError('当前拍摄范围只能包含一条拍摄')
                label = options.get('folder_name', '')
                if not isinstance(label, str):
                    raise ValueError('结果文件夹名必须为文本')
                label = label.strip() or datetime.now().strftime('筛选_%Y%m%d_%H%M%S_') + secrets.token_hex(3)
                if (len(label) > 100 or label in ('.', '..') or label.endswith(('.', ' ')) or
                        any(ch in '<>:"/\\|?*' or ord(ch) < 32 for ch in label) or
                        label.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL'} |
                        {f'{prefix}{i}' for prefix in ('COM', 'LPT') for i in range(1, 10)}):
                    raise ValueError('结果文件夹名无效，请勿包含路径或特殊字符')
                target = self.output / label
                if target.exists() or target.is_symlink():
                    raise ValueError('同名结果文件夹已存在，请更换名称，已有结果不会覆盖')
                export_ids = [cid for cid in ids if snapshot.get(cid, {}).get('status', 'pending') in statuses]
                if not export_ids:
                    raise ValueError('该范围内没有符合所选状态的拍摄，请调整勾选或筛选状态')
                config = {'scope': scope, 'statuses': list(dict.fromkeys(statuses)), 'capture_ids': export_ids,
                          'range_count': len(ids), 'folder_name': label}
                chosen = set(export_ids)
                events = [e for e in events if e['id'] in chosen]
            elif not any(cid in self.captures and d['status'] in {'keep', 'reject'} for cid, d in snapshot.items()):
                raise ValueError('请先保留或淘汰至少一次拍摄')
            with self.lock:
                self.job = {'status': 'running', 'done': 0, 'total': 0, 'current': '准备导出', 'path': None}
            threading.Thread(target=self._export, args=(snapshot, events, rejected, config), daemon=True).start()
            return self.get_job()
        except Exception:
            self.export_lock.release()
            raise

    def get_job(self):
        with self.lock:
            return dict(self.job) if self.job else None

    def _export(self, snapshot, events, rejected, config=None):
        staging = None
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            label = config['folder_name'] if config else datetime.now().strftime('筛选_%Y%m%d_%H%M%S_') + secrets.token_hex(3)
            final = self.output / label
            if final.exists() or final.is_symlink():
                raise ValueError('同名结果文件夹已存在，请更换名称')
            staging = self.output / ('.' + label + '.' + secrets.token_hex(3) + '.inprogress')
            staging.mkdir()
            export_ids = set(config['capture_ids']) if config else None
            rows, copies = [], []
            for cid, c in self.all_captures.items():
                if export_ids is not None and cid not in export_ids:
                    continue
                d = snapshot.get(cid, {'status': 'pending', 'reasons': [], 'note': '', 'updated_at': None})
                if c['auto_excluded'] is not None:
                    d = {'status': 'auto_skipped', 'reasons': [c['auto_excluded']], 'note': '', 'updated_at': None}
                row = {k: v for k, v in c.items() if k != 'files'} | {'decision': d, 'exported_files': []}
                rows.append(row)
                if c['auto_excluded'] is None and (config is not None or d['status'] == 'keep' or (rejected and d['status'] == 'reject')):
                    bucket = {'keep': 'selected', 'reject': 'rejected', 'unsure': 'unsure'}[d['status']]
                    copies.append((cid, c, row, bucket))
            total = sum(len(c['files']) for _, c, _, _ in copies)
            with self.lock:
                self.job['total'] = total
            for cid, c, row, bucket in copies:
                folder = self.source / cid
                if inventory(folder, self.source) != c['files']:
                    raise ValueError(f'原文件自程序启动后发生变化，请重启后核对：{cid}')
                for f in c['files']:
                    src = folder / f['path']
                    dst = staging / bucket / cid / f['path']
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if src.is_symlink() or self.source not in src.resolve().parents:
                        raise ValueError(f'原文件路径异常：{src}')
                    digest = hashlib.sha256()
                    with src.open('rb') as source_file, dst.open('xb') as out:
                        while block := source_file.read(1024 * 1024):
                            digest.update(block)
                            out.write(block)
                    s = src.stat()
                    if (s.st_size, s.st_mtime_ns) != (f['size'], f['mtime_ns']):
                        raise ValueError(f'复制时原文件发生变化：{src}')
                    with dst.open('rb') as check:
                        verified = hashlib.file_digest(check, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else hash_stream(check)
                    if verified != digest.hexdigest():
                        raise ValueError(f'复制校验失败：{src}')
                    shutil.copystat(src, dst)
                    row['exported_files'].append({'source_relative_path': cid + '/' + f['path'],
                                                 'export_relative_path': dst.relative_to(staging).as_posix(),
                                                 'bytes': f['size'], 'sha256': verified})
                    with self.lock:
                        self.job['done'] += 1
                        self.job['current'] = cid + '/' + f['path']
                if inventory(folder, self.source) != c['files']:
                    raise ValueError(f'复制时原拍摄目录发生变化：{cid}')
            counts = {s: sum(r['decision']['status'] == s for r in rows) for s in STATUSES | {'auto_skipped'}}
            manifest = {'schema_version': 1, 'exported_at': now(), 'source': str(self.source),
                        'counts': counts, 'rejected_files_copied': 'reject' in config['statuses'] if config else rejected,
                        'unit': 'entire_capture_folder', 'captures': rows, 'history': events}
            if config:
                manifest['export_options'] = config
            (staging / 'review_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
            write_csv(staging / '全部筛选记录.csv', rows)
            write_csv(staging / '淘汰记录.csv', [r for r in rows if r['decision']['status'] == 'reject'])
            (staging / '筛选报告.html').write_text(report_html(manifest), encoding='utf-8')
            (staging / '说明.txt').write_text(
                'selected/：保留的完整拍摄，目录层级及原文件内容保持不变。\n'
                'rejected/：勾选淘汰状态时生成；unsure/：勾选待定状态时生成。\n'
                'CSV、JSON、HTML：本次导出范围与状态内的记录、原因、原始相对路径和操作历史。\n'
                'pending=未审，unsure=待定，keep=保留，reject=淘汰。未审、待定不会进入 selected。\n'
                '每次导出均为独立快照；修改筛选结论后请重新导出，并使用最新结果。\n'
                '导出图片不叠加文字、不压缩，PNG/NPY/JSON/标定等整组保留；隐藏系统文件不复制。\n', encoding='utf-8')
            if final.exists() or final.is_symlink():
                raise ValueError('同名结果文件夹已存在，请更换名称')
            staging.rename(final)
            with self.lock:
                self.job.update(status='complete', path=str(final), counts=counts, current='导出完成')
        except Exception as e:
            if staging and staging.exists():
                (staging / 'EXPORT_FAILED.txt').write_text(str(e), encoding='utf-8')
            with self.lock:
                self.job.update(status='failed', error=str(e), path=str(staging) if staging else None)
            traceback.print_exc()
        finally:
            self.export_lock.release()


def hash_stream(f):
    h = hashlib.sha256()
    while block := f.read(1024 * 1024):
        h.update(block)
    return h.hexdigest()


def write_csv(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['原始相对目录', '相机', '猪编号', '拍摄时间', '人工筛选', '淘汰原因', '备注',
                         '强制拍摄', '设备判定通过', '更新时间', '原文件数量', '原文件列表'])
        names = {'pending': '未审', 'keep': '保留', 'reject': '淘汰', 'unsure': '待定', 'auto_skipped': '自动跳过'}
        def safe(v):
            text = str(v) if v is not None else ''
            return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text
        for r in rows:
            d = r['decision']
            writer.writerow([safe(v) for v in [r['id'], r['sensor'], r['pig_id'], r['timestamp'], names[d['status']],
                              '；'.join(d['reasons']), d['note'], r['forced'], r['passed'], d['updated_at'],
                              r['file_count'], '\n'.join(safe(v) for v in r['original_files'])]])


def report_html(manifest):
    names = {'pending': '未审', 'keep': '保留', 'reject': '淘汰', 'unsure': '待定', 'auto_skipped': '自动跳过'}
    rows = ''.join('<tr>' + ''.join('<td>' + html.escape(str(v)) + '</td>' for v in [r['id'],
                   names[r['decision']['status']], '；'.join(r['decision']['reasons']), r['decision']['note']]) + '</tr>'
                   for r in manifest['captures'])
    return ('<!doctype html><meta charset="utf-8"><title>筛选存档</title><style>body{font:15px system-ui;'
            'max-width:1400px;margin:40px auto;padding:20px}table{border-collapse:collapse;width:100%}'
            'td,th{border:1px solid #ddd;padding:10px;text-align:left;white-space:pre-wrap}</style>'
            '<h1>生猪 RGB-D 数据筛选存档</h1><p>原始目录：' + html.escape(manifest['source']) +
            '</p><p>导出时间：' + html.escape(manifest['exported_at']) +
            '</p><p>状态统计：' + html.escape(str({names[k]: v for k, v in manifest['counts'].items()})) +
            '</p><table><thead><tr><th>原始相对目录</th><th>人工筛选</th><th>淘汰原因</th><th>备注</th></tr></thead><tbody>' + rows + '</tbody></table>')


class Workspace:
    """One local review session, with isolated progress for each chosen dataset."""
    def __init__(self, state, output, source=None):
        self.state = Path(state).expanduser().resolve()
        self.default_output = Path(output).expanduser().resolve()
        self.state.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.state / 'settings.json'
        self.settings = {}
        if self.settings_path.is_file():
            try:
                self.settings = read_json(self.settings_path)
            except (OSError, ValueError):
                pass
        self.token = secrets.token_urlsafe(32)
        saved_reasons = self.settings.get('custom_reasons', [])
        self.custom_reasons = list(dict.fromkeys(
            r.strip() for r in saved_reasons
            if isinstance(r, str) and 0 < len(r.strip()) <= 100 and r.strip() not in REASONS
        ))[:200] if isinstance(saved_reasons, list) else []
        self.dataset_id = ''
        self.picker_lock = threading.Lock()
        self.lock = threading.RLock()
        self.review = None
        self.startup_warning = None
        last = source or self.settings.get('last_source')
        if not last and (self.state / 'review.sqlite3').is_file():
            # The original progress database also remembers the source; no machine-specific default.
            try:
                with sqlite3.connect(self.state / 'review.sqlite3') as db:
                    row = db.execute("SELECT value FROM config WHERE key='source'").fetchone()
                    last = row[0] if row else None
            except sqlite3.Error:
                pass
        if last:
            try:
                self.open_source(str(last))
            except (ValueError, OSError, sqlite3.Error) as e:
                self.startup_warning = f'上次目录未载入，请重新选择：{e}'

    def save_settings(self):
        temporary = self.settings_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.settings_path)

    def data(self):
        with self.lock:
            result = self.review.data() if self.review else {
                'source': None, 'output': str(self.default_output), 'state': str(self.state),
                'captures': [], 'reasons': REASONS, 'sensors': []}
            result.update(token=self.token, dataset_id=self.dataset_id, startup_warning=self.startup_warning,
                          reasons=REASONS + self.custom_reasons, custom_reasons=self.custom_reasons[:])
            return result

    def add_reason(self, reason):
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 100:
            raise ValueError('请输入 1–100 字的自定义原因')
        reason = reason.strip()
        with self.lock:
            created = reason not in REASONS + self.custom_reasons
            if created:
                if len(self.custom_reasons) >= 200:
                    raise ValueError('自定义原因已达到 200 项上限')
                updated = self.custom_reasons + [reason]
                self.settings['custom_reasons'] = updated
                self.save_settings()
                self.custom_reasons = updated
                if self.review:
                    self.review.custom_reasons = updated
            return {'reason': reason, 'created': created, 'reasons': REASONS + self.custom_reasons,
                    'custom_reasons': self.custom_reasons[:]}

    def delete_reason(self, reason):
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 100:
            raise ValueError('无效自定义原因')
        reason = reason.strip()
        if reason in REASONS:
            raise ValueError('系统预设原因不可删除')
        with self.lock:
            deleted = reason in self.custom_reasons
            if deleted:
                updated = [r for r in self.custom_reasons if r != reason]
                self.settings['custom_reasons'] = updated
                self.save_settings()
                self.custom_reasons = updated
                if self.review:
                    self.review.custom_reasons = updated
            return {'deleted': deleted, 'reasons': REASONS + self.custom_reasons,
                    'custom_reasons': self.custom_reasons[:]}

    def require_review(self):
        if self.review is None:
            raise ValueError('请先选择数据目录')
        return self.review

    def open_source(self, path):
        with self.lock:
            if self.review and self.review.get_job() and self.review.get_job()['status'] == 'running':
                raise ValueError('导出进行中，请等待完成后再切换数据目录')
            source = Path(path).expanduser().resolve()
            key = hashlib.sha256(str(source).encode('utf-8')).hexdigest()[:24]
            output = Path(self.settings.get('outputs', {}).get(str(source), self.default_output)).resolve()
            # Keep progress from the original version, without binding new sources to its DB.
            state = self.state / 'datasets' / key
            legacy = self.state / 'review.sqlite3'
            if legacy.is_file():
                with sqlite3.connect(legacy) as db:
                    row = db.execute("SELECT value FROM config WHERE key='source'").fetchone()
                    if row and row[0] == str(source):
                        state = self.state
            validate_locations(source, self.state, output)
            review = Review(source, state, output)
            review.token = self.token
            review.custom_reasons = self.custom_reasons
            self.settings['last_source'] = str(source)
            self.save_settings()
            self.review = review
            self.dataset_id = secrets.token_hex(12)
            self.startup_warning = None
            return self.data()

    def set_output(self, path):
        with self.lock:
            review = self.require_review()
            if review.get_job() and review.get_job()['status'] == 'running':
                raise ValueError('导出进行中，请等待完成后修改导出目录')
            output = Path(path).expanduser().resolve()
            if not output.is_dir():
                raise ValueError('请选择一个已有文件夹作为导出目录')
            validate_locations(review.source, self.state, output)
            self.settings.setdefault('outputs', {})[str(review.source)] = str(output)
            self.save_settings()
            review.output = output
            return self.data()

    def pick_directory(self, mode, initial=None):
        if mode not in ('source', 'output'):
            raise ValueError('无效目录选择类型')
        if initial is not None and not isinstance(initial, str):
            raise ValueError('目录路径必须为文本')
        if not self.picker_lock.acquire(blocking=False):
            raise ValueError('文件夹选择窗口已打开，请先完成或取消选择')
        try:
            with self.lock:
                default = self.review.source if mode == 'source' and self.review else self.default_output if mode == 'output' else Path.home()
                if mode == 'output' and self.review:
                    default = self.review.output
            folder = Path(initial or default).expanduser().resolve()
            while not folder.is_dir() and folder.parent != folder:
                folder = folder.parent
            title = '选择数据目录' if mode == 'source' else '选择导出目录'
            result = subprocess.run([sys.executable, str(Path(__file__).with_name('folder_picker.py')), '--initial', str(folder), '--title', title],
                                    capture_output=True, text=True, encoding='utf-8',
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            if result.returncode:
                raise ValueError('无法打开系统文件夹选择窗口，请确认当前 Python 可使用 tkinter（Tk）')
            try:
                selected = json.loads(result.stdout)
            except (ValueError, TypeError) as e:
                raise ValueError('系统文件夹选择未返回有效结果') from e
            if selected is not None and (not isinstance(selected, str) or not Path(selected).is_dir()):
                raise ValueError('请选择有效文件夹')
            return {'path': str(Path(selected).resolve()) if selected else None}
        finally:
            self.picker_lock.release()

    def directories(self, path=None):
        # Compatibility for older clients; current UI uses the native folder picker.
        if path is not None and not isinstance(path, str):
            raise ValueError('目录路径必须为文本')
        folder = Path(path or Path.home()).expanduser().resolve()
        if not folder.is_dir():
            raise ValueError('文件夹不存在，请输入有效目录')
        entries = []
        for p in folder.iterdir():
            if p.name.startswith('.'):
                continue
            try:
                if p.is_dir():
                    entries.append({'name': p.name, 'path': str(p.resolve())})
            except OSError:
                continue
        return {'path': str(folder), 'parent': str(folder.parent), 'home': str(Path.home()),
                'directories': sorted(entries, key=lambda e: natural(e['name']))}



class Handler(BaseHTTPRequestHandler):
    server_version = 'PigReview/1.0'

    def log_message(self, fmt, *args):
        if args and str(args[0]).startswith('POST'):
            super().log_message(fmt, *args)

    @property
    def review(self):
        return self.server.workspace.require_review()

    def send(self, data, status=200, mime='application/json; charset=utf-8'):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-cache' if mime == 'image/png' else 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self'; style-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def valid_host(self):
        return self.headers.get('Host') in {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}

    def do_GET(self):
        if not self.valid_host():
            return self.send({'error': '无效 Host'}, 403)
        parsed = urlparse(self.path)
        try:
            if parsed.path == '/api/data':
                return self.send(self.server.workspace.data())
            if parsed.path == '/api/export':
                return self.send(self.server.workspace.review.get_job() if self.server.workspace.review else None)
            if parsed.path == '/api/image':
                q = parse_qs(parsed.query)
                with self.server.workspace.lock:
                    if q.get('dataset', [''])[0] != self.server.workspace.dataset_id:
                        raise ValueError('数据目录已切换，请刷新页面')
                    p = self.review.media_path(q.get('id', [''])[0], q.get('kind', [''])[0])
                return self.send(p.read_bytes(), mime='image/png')
            static = {'/': 'index.html', '/app.js': 'js/app.js', '/style.css': 'css/style.css'}
            if parsed.path in static:
                p = FRONTEND_DIR / static[parsed.path]
                mime = {'html': 'text/html; charset=utf-8', 'js': 'text/javascript; charset=utf-8', 'css': 'text/css; charset=utf-8'}[p.suffix[1:]]
                return self.send(p.read_bytes(), mime=mime)
            self.send({'error': '页面不存在'}, 404)
        except (ValueError, OSError) as e:
            self.send({'error': str(e)}, 404)

    def do_POST(self):
        workspace = self.server.workspace
        if not self.valid_host() or self.headers.get('X-Review-Token') != workspace.token:
            return self.send({'error': '请求验证失败，请刷新页面'}, 403)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size < 50000:
                raise ValueError('请求大小无效')
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError('请求格式无效')
            if self.path == '/api/pick-directory':
                with workspace.lock:
                    if self.headers.get('X-Dataset-Id', '') != workspace.dataset_id:
                        raise ValueError('数据目录已切换，请刷新页面')
                return self.send(workspace.pick_directory(body.get('mode'), body.get('path')))
            # Keep dataset changes and capture mutations serialized; old tabs cannot alter a new dataset.
            with workspace.lock:
                if self.headers.get('X-Dataset-Id', '') != workspace.dataset_id:
                    raise ValueError('数据目录已在其他页面切换，请刷新页面后操作')
                if self.path == '/api/directories':
                    return self.send(workspace.directories(body.get('path')))
                if self.path == '/api/source':
                    if not isinstance(body.get('path'), str) or not body['path'].strip():
                        raise ValueError('请选择数据目录')
                    return self.send(workspace.open_source(body['path']))
                if self.path == '/api/output':
                    if not isinstance(body.get('path'), str) or not body['path'].strip():
                        raise ValueError('请选择导出目录')
                    return self.send(workspace.set_output(body['path']))
                if self.path == '/api/reasons':
                    return self.send(workspace.add_reason(body.get('reason')))
                if self.path == '/api/reasons/delete':
                    return self.send(workspace.delete_reason(body.get('reason')))
                if self.path == '/api/decision':
                    return self.send(self.review.decide(body))
                if self.path == '/api/reset-pig':
                    return self.send(self.review.reset_pig(body))
                if self.path == '/api/export':
                    return self.send(self.review.start_export(body.get('copy_rejected', False), body))
            self.send({'error': '接口不存在'}, 404)
        except (ValueError, OSError, sqlite3.Error) as e:
            self.send({'error': str(e)}, 400)


def main():
    parser = argparse.ArgumentParser(description='生猪 RGB-D 数据筛选，原始数据只读')
    parser.add_argument('--source', type=Path, help='可选：启动时载入的数据根目录；也可在页面选择')
    parser.add_argument('--state', type=Path, default=APP_DIR / 'review_state', help='自动保存进度的目录')
    parser.add_argument('--output', type=Path, default=APP_DIR.parent / 'outputs' / '数据筛选结果', help='独立导出目录')
    parser.add_argument('--port', type=int, default=8764)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    try:
        workspace = Workspace(args.state, args.output, args.source)
        server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
        server.workspace = workspace
    except (ValueError, OSError) as e:
        parser.exit(1, f'启动失败：{e}\n')
    print(f'已载入 {len(workspace.review.captures) if workspace.review else 0} 次拍摄；可在页面选择数据目录。原始数据只读。', flush=True)
    url = f'http://127.0.0.1:{server.server_port}'
    print(f'打开 {url}\n进度：{workspace.state}\n按 Ctrl+C 停止。', flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        review = workspace.review
        if review and review.get_job() and review.get_job()['status'] == 'running':
            print('等待当前导出完成，请勿关闭窗口。', flush=True)
            with review.export_lock:
                pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
