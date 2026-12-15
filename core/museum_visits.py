"""Local visit archive and resumable photo imports."""

import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from itertools import chain
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps

from . import image_search, visit_doubao
from .image_helpers import EXTS, IMAGE_FORMAT_EXTENSIONS, require_heif
from .projects import config, project_lock
from .visit_analysis import (
    ARTIFACT_FIELDS, FACETS, NOTES_LIMIT, OBJECT_STATUSES, PERIOD_YEARS, PINNABLE, PINNED, SCHEMES,
    chronology, era_suggestion, order_artifacts, preserve_legacy_address, suggest_groups,
)

HEIC_JPEG_DIR = Path('缓存','HEIC转JPEG')

SCHEMA = """
CREATE TABLE IF NOT EXISTS visits (
 id TEXT PRIMARY KEY, venue TEXT NOT NULL, date TEXT NOT NULL,
 exhibition TEXT NOT NULL, notes TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assets (
 hash TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, extension TEXT NOT NULL,
 width INTEGER NOT NULL, height INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS photos (
 id TEXT PRIMARY KEY, visit TEXT NOT NULL REFERENCES visits(id),
 asset TEXT NOT NULL REFERENCES assets(hash), position INTEGER NOT NULL,
 original TEXT NOT NULL, captured TEXT NOT NULL, time_source TEXT NOT NULL,
 name TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
 meta TEXT NOT NULL DEFAULT '{}', analysis TEXT,
 UNIQUE(visit,asset), UNIQUE(visit,position)
);
CREATE TABLE IF NOT EXISTS deleted_photos (
 id TEXT PRIMARY KEY, visit TEXT NOT NULL REFERENCES visits(id),
 deleted_at TEXT NOT NULL, snapshot TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS deleted_photos_by_visit ON deleted_photos(visit,deleted_at);
CREATE TABLE IF NOT EXISTS visit_removals (
 visit TEXT PRIMARY KEY, files TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS imports (
 id TEXT PRIMARY KEY, visit TEXT NOT NULL REFERENCES visits(id), source TEXT NOT NULL,
 trash INTEGER NOT NULL, state TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
 auto_analysis INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS import_files (
 job TEXT NOT NULL REFERENCES imports(id), position INTEGER NOT NULL, name TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '', trash TEXT NOT NULL DEFAULT '',
 photo TEXT REFERENCES photos(id), identity TEXT NOT NULL DEFAULT '', PRIMARY KEY(job,position)
);
CREATE TABLE IF NOT EXISTS artifacts (
 id TEXT PRIMARY KEY, fields TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS links (
 artifact TEXT NOT NULL REFERENCES artifacts(id), photo TEXT NOT NULL REFERENCES photos(id),
 PRIMARY KEY(artifact,photo)
);
CREATE TABLE IF NOT EXISTS visit_artifacts (
 visit TEXT NOT NULL REFERENCES visits(id), artifact TEXT NOT NULL REFERENCES artifacts(id),
 confirmed_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(visit,artifact)
);
INSERT OR IGNORE INTO visit_artifacts (visit,artifact)
 SELECT DISTINCT p.visit,l.artifact FROM links l JOIN photos p ON p.id=l.photo;
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS analysis_jobs (
 visit TEXT PRIMARY KEY REFERENCES visits(id), state TEXT NOT NULL,
 total INTEGER NOT NULL, done INTEGER NOT NULL, error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS drafts (
 visit TEXT PRIMARY KEY REFERENCES visits(id), revision INTEGER NOT NULL, groups TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS visit_research (
 visit TEXT NOT NULL REFERENCES visits(id), group_id TEXT NOT NULL, name TEXT NOT NULL,
 artifact TEXT REFERENCES artifacts(id), state TEXT NOT NULL, results TEXT NOT NULL DEFAULT '[]',
 PRIMARY KEY(visit,group_id)
);
CREATE TABLE IF NOT EXISTS doubao_jobs (
 id TEXT PRIMARY KEY, visit TEXT NOT NULL REFERENCES visits(id), created_at TEXT NOT NULL,
 request TEXT NOT NULL, revision INTEGER NOT NULL, state TEXT NOT NULL,
 result TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '', signature TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS doubao_result_versions (
 job TEXT NOT NULL REFERENCES doubao_jobs(id), version INTEGER NOT NULL,
 loaded_at TEXT NOT NULL, signature TEXT NOT NULL, digest TEXT NOT NULL, result TEXT NOT NULL,
 PRIMARY KEY(job,version)
);
INSERT OR IGNORE INTO doubao_result_versions
 SELECT id,1,'','','',result FROM doubao_jobs WHERE state='done'
 AND NOT EXISTS (SELECT 1 FROM doubao_result_versions WHERE job=doubao_jobs.id);
"""

ARCHIVE_VISIT_REFERENCES = """
    SELECT visit,artifact,'visit' AS kind FROM visit_artifacts
    UNION SELECT p.visit,l.artifact,'photo' FROM links l JOIN photos p ON p.id=l.photo
    UNION SELECT visit,artifact,'research' FROM visit_research WHERE artifact IS NOT NULL
    UNION SELECT d.visit,json_extract(g.value,'$.original_artifact'),'draft'
      FROM drafts d,json_each(d.groups) g WHERE json_extract(g.value,'$.original_artifact') IS NOT NULL
    UNION SELECT d.visit,a.value,'recycle' FROM deleted_photos d,json_each(d.snapshot,'$.artifacts') a
"""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def recognition_text(photo):
    meta = photo.get('meta',{})
    label = meta.get('doubao_label_text','')
    if meta.get('scene',{}).get('category')=='展览展牌' and label:
        return meta.get('ocr_correction',label)
    return meta.get('ocr_correction',photo.get('analysis',{}).get('text') or label)


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def segment(value, limit=110):
    name = re.sub(r'[/\\:\x00-\x1f]', '_', value).strip(' .') or '未命名'
    return name.encode()[:limit].decode(errors='ignore')


def text(value, limit=4000):
    if not isinstance(value, str):
        raise ValueError('字段值必须是文本')
    return value.strip()[:limit]


def capture_time(image, name):
    try:
        exif = image.getexif()
    except (OSError,ValueError,TypeError,SyntaxError):
        exif = Image.Exif()
    return capture_time_from_exif(exif, name)


def capture_time_from_exif(exif, name):
    try:
        values = exif.get_ifd(34665)
    except (OSError,ValueError,TypeError,SyntaxError):
        exif = values = {}
    value = values.get(36867) or exif.get(36867)
    if isinstance(value, str):
        try:
            found = datetime.strptime(value.strip(' \0'), '%Y:%m:%d %H:%M:%S')
            offset = values.get(36881) or exif.get(36881)
            suffix = offset if isinstance(offset, str) and re.fullmatch(r'[+-]\d{2}:\d{2}', offset) else ''
            return found.isoformat() + suffix, 'EXIF'
        except ValueError:
            pass
    match = re.search(r'(?<!\d)(\d{4})[-_]?(0[1-9]|1[0-2])[-_]?([0-3]\d)[ _T-]+([0-2]\d)[-_]?([0-5]\d)[-_]?([0-5]\d)(?!\d)', name)
    if match:
        try:
            return datetime(*map(int, match.groups())).isoformat(), '文件名'
        except ValueError:
            pass
    return '', '导入顺序'


def inspect_image(path, name, validate=False, *, formats=IMAGE_FORMAT_EXTENSIONS):
    with path.open('rb') as file:
        require_heif(file.read(64))
    with Image.open(path) as image:
        extension = formats.get(image.format)
        if not extension or image.width * image.height > 50_000_000:
            raise ValueError('图片格式不受支持或像素过大')
        captured, source = capture_time(image, name)
        size = image.size
        if validate:
            image.load()
    return extension, captured, source, size


def file_identity(info):
    return f'{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}'


def copy_source(source, target, expected=''):
    """Pin the source inode during the copy and reject files edited mid-import."""
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as original, target.open('wb') as out:
        before = os.fstat(original.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('不是普通图片文件')
        if expected and file_identity(before) != expected:
            raise ValueError('源文件在预览后发生变更，请重新选择目录')
        checksum = hashlib.sha256()
        while chunk := original.read(1024 * 1024):
            checksum.update(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
        after = source.lstat()
        if file_identity(before) != file_identity(after):
            raise ValueError('源文件在导入期间发生变更，请重试')
    value = checksum.hexdigest()
    if digest(target) != value:
        raise ValueError('副本校验失败，保留原图')
    return value


class VisitLibrary:
    def __init__(self, root):
        root = Path(root)
        self.root = root.parent.resolve() / root.name
        self.lock = threading.RLock()
        self.import_lock = threading.Lock()
        self.initialized = False
        self.selections = {}
        self.running = set()
        self.analysing = set()
        self.researching = set()
        self.doubao_file_checks = {}
        self.ai_photo_previews = {}

    @contextmanager
    def db(self):
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            if self.root.is_symlink() or (self.root / '档案.sqlite3').is_symlink():
                raise ValueError('资料库和档案数据库须使用实际路径')
            with closing(sqlite3.connect(self.root / '档案.sqlite3', timeout=20)) as db:
                db.row_factory = sqlite3.Row
                db.execute('PRAGMA foreign_keys=ON')
                if not self.initialized:
                    db.executescript(SCHEMA)
                    with db:
                        db.execute('BEGIN IMMEDIATE')
                        for table,column,definition in [
                            ('import_files','identity',"TEXT NOT NULL DEFAULT ''"),
                            ('artifacts','updated_at',"TEXT NOT NULL DEFAULT ''"),
                            ('visit_artifacts','confirmed_at',"TEXT NOT NULL DEFAULT ''"),
                            ('visit_artifacts','updated_at',"TEXT NOT NULL DEFAULT ''"),
                            ('imports','auto_analysis','INTEGER NOT NULL DEFAULT 1'),
                        ]:
                            columns = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
                            if column not in columns:
                                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                        self.migrate_artifact_addresses(db)
                        self.migrate_photo_groups(db)
                    self.initialized = True
                with db:
                    yield db

    @staticmethod
    def clear_grouped_scenes(db,vid):
        db.execute("""
            UPDATE photos
            SET role=CASE WHEN role='环境照' THEN '' ELSE role END,
                meta=json_set(json_remove(meta,'$.scene'),'$.scene_manual',json('true'))
            WHERE visit=? AND (role='环境照' OR json_extract(meta,'$.scene') IS NOT NULL)
              AND (id IN (SELECT photo FROM links) OR id IN (
                  SELECT member.value FROM drafts, json_each(groups) AS g,
                       json_each(g.value,'$.photos') AS member WHERE drafts.visit=?
              ))
        """,(vid,vid))

    def migrate_photo_groups(self,db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='unique_photo_group'").fetchone():
            return
        # An existing archive takes precedence over a provisional assignment.
        # Keep the first surviving archive association if a legacy photo has several.
        db.execute("DELETE FROM links WHERE rowid NOT IN (SELECT min(rowid) FROM links GROUP BY photo)")
        db.execute('CREATE UNIQUE INDEX unique_photo_group ON links(photo)')
        db.execute('DROP INDEX IF EXISTS links_by_photo')
        for row in db.execute('SELECT id FROM visits').fetchall():
            vid = row['id']
            draft = self.draft(db,vid)
            archived = {item['photo'] for item in db.execute(
                'SELECT l.photo FROM links l JOIN photos p ON p.id=l.photo WHERE p.visit=?',(vid,))}
            changed = False
            for group in draft['groups']:
                members = [pid for pid in group['photos'] if pid not in archived]
                if members != group['photos']:
                    group['photos'] = members
                    if group['anchor'] not in members:
                        group['anchor'] = ''
                    changed = True
            if changed:
                self.write_draft(db,vid,draft['revision'],draft['groups'])
            else:
                self.clear_grouped_scenes(db,vid)

    @staticmethod
    def migrate_artifact_addresses(db):
        for row in db.execute("SELECT id,fields FROM artifacts WHERE json_type(fields,'$.address') IS NOT NULL").fetchall():
            fields = json.loads(row['fields'])
            preserve_legacy_address(fields)
            db.execute('UPDATE artifacts SET fields=? WHERE id=?',(json.dumps(fields,ensure_ascii=False),row['id']))
        for row in db.execute('SELECT visit,groups FROM drafts').fetchall():
            groups = json.loads(row['groups'])
            changed = False
            for group in groups:
                if 'address' in group.get('fields',{}):
                    preserve_legacy_address(group['fields'])
                    changed = True
            if changed:
                db.execute('UPDATE drafts SET groups=? WHERE visit=?',(json.dumps(groups,ensure_ascii=False),row['visit']))
        pinned = db.execute("SELECT value FROM settings WHERE key='pinned'").fetchone()
        if pinned and 'address' in (fields:=json.loads(pinned['value'])):
            db.execute("UPDATE settings SET value=? WHERE key='pinned'",(json.dumps([key for key in fields if key!='address']),))

    def file(self, relative):
        target = self.root / relative
        resolved = target.resolve()
        if resolved != target or not resolved.is_relative_to(self.root):
            raise ValueError('资料库文件路径无效')
        return target

    def mac_tool(self):
        if sys.platform != 'darwin':
            raise ValueError('本机选目录、识别与回收需要在 Mac 上运行')
        source = Path(__file__).with_name('visit_mac.swift')
        cache = self.file('缓存/工具')
        cache.mkdir(parents=True, exist_ok=True)
        executable = self.file('缓存/工具/visit-' + digest(source)[:16])
        with self.lock:
            if not executable.is_file():
                with tempfile.TemporaryDirectory(dir=cache) as tmp:
                    binary = Path(tmp) / 'visit'
                    try:
                        subprocess.run(['xcrun','swiftc',str(source),'-o',str(binary)],check=True,
                                       capture_output=True,text=True,timeout=120)
                    except subprocess.CalledProcessError as exc:
                        raise ValueError('本机工具编译失败：' + exc.stderr[-1500:]) from exc
                    binary.replace(executable)
        return executable

    def native(self, operation, *args, timeout=60):
        result = subprocess.run([str(self.mac_tool()),operation,*map(str,args)],capture_output=True,
                                text=True,timeout=timeout)
        if result.returncode:
            raise ValueError(result.stderr.strip() or '本机操作失败')
        return json.loads(result.stdout)

    def save_visit(self, data):
        venue = text(data.get('venue',''),120)
        day = date.fromisoformat(text(data.get('date',''))).isoformat()
        exhibition = text(data.get('exhibition',''),160)
        notes = text(data.get('notes',''),12000)
        if not venue:
            raise ValueError('请填写参观场馆')
        with self.db() as db:
            if vid := data.get('id'):
                self.require_visit(db,vid)
                db.execute('UPDATE visits SET venue=?, date=?, exhibition=?, notes=? WHERE id=?',
                           (venue,day,exhibition,notes,vid))
            else:
                vid = uuid4().hex
                db.execute('INSERT INTO visits VALUES (?,?,?,?,?)',(vid,venue,day,exhibition,notes))
        return {'id':vid}

    @staticmethod
    def require_visit(db, vid):
        row = db.execute('SELECT * FROM visits WHERE id=?',(vid,)).fetchone()
        if not row:
            raise ValueError('参观记录不存在')
        return row

    def visits(self):
        with self.db() as db:
            return [dict(row) for row in db.execute("""
                SELECT v.*,
                (SELECT count(*) FROM photos p WHERE p.visit=v.id) AS photo_count,
                (SELECT count(DISTINCT l.artifact) FROM links l JOIN photos p ON p.id=l.photo WHERE p.visit=v.id) AS artifact_count,
                (SELECT count(*) FROM photos p WHERE p.visit=v.id AND p.role!='环境照'
                 AND json_extract(p.meta,'$.scene.name') IS NULL AND NOT EXISTS
                 (SELECT 1 FROM links l WHERE l.photo=p.id)) AS pending_count
                FROM visits v ORDER BY date DESC,rowid DESC
            """)]

    def visit_removal_plan(self,db,vid):
        visit = dict(self.require_visit(db,vid))
        photos = [row['id'] for row in db.execute('SELECT id FROM photos WHERE visit=? ORDER BY id',(vid,))]
        deleted = [row['id'] for row in db.execute('SELECT id FROM deleted_photos WHERE visit=? ORDER BY id',(vid,))]
        assets = [dict(row) for row in db.execute("""
            WITH visit_assets AS (
                SELECT asset FROM photos WHERE visit=:visit
                UNION SELECT json_extract(snapshot,'$.photo.asset') FROM deleted_photos WHERE visit=:visit
            )
            SELECT a.hash,a.path FROM assets a JOIN visit_assets u ON u.asset=a.hash
            WHERE NOT EXISTS (SELECT 1 FROM photos p WHERE p.asset=a.hash AND p.visit<>:visit)
              AND NOT EXISTS (SELECT 1 FROM deleted_photos d
                WHERE d.visit<>:visit AND json_extract(d.snapshot,'$.photo.asset')=a.hash)
            ORDER BY a.hash
        """,{'visit':vid})]
        archives = [row['artifact'] for row in db.execute(f"""
            WITH uses AS ({ARCHIVE_VISIT_REFERENCES})
            SELECT artifact FROM uses WHERE visit=:visit
            EXCEPT SELECT artifact FROM uses WHERE visit<>:visit
            ORDER BY artifact
        """,{'visit':vid})]
        imports = [row['id'] for row in db.execute('SELECT id FROM imports WHERE visit=? ORDER BY id',(vid,))]
        jobs = []
        for row in db.execute('SELECT id,request FROM doubao_jobs WHERE visit=? ORDER BY id',(vid,)):
            if not re.fullmatch(r'[0-9a-f]{32}',row['id']):
                raise ValueError('AI 整理任务目录无效，无法安全删除参观')
            jobs.append(str(self.doubao_task_relative(row['id'],json.loads(row['request']))))
        return {'visit':visit,'photos':photos,'deleted':deleted,'assets':assets,'archives':archives,
                'imports':imports,'jobs':jobs,'draft':self.draft(db,vid)['revision']}

    @staticmethod
    def visit_removal_revision(plan):
        return hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()

    def preview_visit_removal(self,vid):
        with self.db() as db:
            plan = self.visit_removal_plan(db,vid)
        return {'visit':plan['visit'],'revision':self.visit_removal_revision(plan),
                **{key:len(plan[key]) for key in ('photos','deleted','assets','archives','imports','jobs')}}

    def delete_visit(self,data):
        vid = data.get('id')
        if not isinstance(vid,str) or not re.fullmatch(r'[0-9a-f]{32}',vid) or data.get('confirm') is not True:
            raise ValueError('请确认彻底删除此参观记录')
        with self.lock:
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                if db.execute('SELECT 1 FROM visits WHERE id=?',(vid,)).fetchone():
                    plan = self.visit_removal_plan(db,vid)
                    if any(job in self.running for job in plan['imports']) or vid in self.analysing:
                        raise ValueError('请等本次参观的照片导入或本机识别结束后再删除')
                    if data.get('revision') != self.visit_removal_revision(plan):
                        raise ValueError('参观内容已更新，请重新打开删除窗口核对')
                    files = []
                    for asset in plan['assets']:
                        sha,path = asset['hash'],Path(asset['path'])
                        if not re.fullmatch(r'[0-9a-f]{64}',sha) or not path.is_relative_to(Path('原图')) or '..' in path.parts:
                            raise ValueError('库内原图路径无效，无法安全删除参观')
                        files.extend([
                            ('original',str(path),sha),
                            ('cache',str(HEIC_JPEG_DIR / (sha+'.jpg')),sha),
                            ('cache','缩略图缓存/'+sha+'.jpg',sha),
                            ('cache','缩略图缓存/'+sha+'-840.jpg',sha),
                        ])
                    files.extend(('task',path,'') for path in plan['jobs'])
                    for statement in (
                        'DELETE FROM import_files WHERE job IN (SELECT id FROM imports WHERE visit=?)',
                        'DELETE FROM doubao_result_versions WHERE job IN (SELECT id FROM doubao_jobs WHERE visit=?)',
                        'DELETE FROM links WHERE photo IN (SELECT id FROM photos WHERE visit=?)',
                    ):
                        db.execute(statement,(vid,))
                    for table in ('imports','doubao_jobs','visit_research','visit_artifacts','analysis_jobs',
                                  'drafts','deleted_photos','photos'):
                        db.execute(f'DELETE FROM {table} WHERE visit=?',(vid,))
                    db.executemany('DELETE FROM artifacts WHERE id=?',[(aid,) for aid in plan['archives']])
                    db.executemany('DELETE FROM assets WHERE hash=?',[(asset['hash'],) for asset in plan['assets']])
                    db.execute('DELETE FROM visits WHERE id=?',(vid,))
                    self.queue_removed_visit_files(db,vid,files)
            for key,preview in list(self.ai_photo_previews.items()):
                if preview[0]==vid:
                    self.ai_photo_previews.pop(key)
            pending = self.clean_removed_visit_files(vid)
        return {'ok':True,'pending':pending}

    @staticmethod
    def queue_removed_visit_files(db,vid,files):
        if not files:
            return
        row = db.execute('SELECT files FROM visit_removals WHERE visit=?',(vid,)).fetchone()
        previous = json.loads(row['files']) if row else []
        db.execute('INSERT OR REPLACE INTO visit_removals VALUES (?,?)',
                   (vid,json.dumps(previous+files,ensure_ascii=False)))

    def clean_removed_visit_files(self,vid):
        # Commit the reference changes before unlinking, so failures can be retried
        # without leaving photos in another record pointing at a deleted file.
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT files FROM visit_removals WHERE visit=?',(vid,)).fetchone()
            if not row:
                return 0
            pending = []
            for kind,relative,sha in json.loads(row['files']):
                try:
                    if kind=='original' and db.execute('SELECT 1 FROM assets WHERE path=?',(relative,)).fetchone():
                        continue
                    if kind=='cache' and db.execute('SELECT 1 FROM assets WHERE hash=?',(sha,)).fetchone():
                        continue
                    path = self.file(relative)
                    if kind=='task':
                        if path.exists():
                            shutil.rmtree(path)
                    else:
                        path.unlink(missing_ok=True)
                        if kind=='original':
                            try:
                                path.parent.rmdir()
                            except OSError:
                                pass
                except (OSError,ValueError):
                    pending.append((kind,relative,sha))
            if pending:
                db.execute('UPDATE visit_removals SET files=? WHERE visit=?',(json.dumps(pending,ensure_ascii=False),vid))
            else:
                db.execute('DELETE FROM visit_removals WHERE visit=?',(vid,))
        return len(pending)

    def gallery_photos(self):
        with self.db() as db:
            draft_names = {}
            for row in db.execute('SELECT groups FROM drafts'):
                for group in json.loads(row['groups']):
                    if name := group.get('name'):
                        for photo_id in group['photos']:
                            draft_names.setdefault(photo_id, name)
            rows = db.execute("""
                SELECT p.id,p.visit,p.name,p.original,p.captured,v.venue,v.exhibition,
                       json_extract(p.meta,'$.scene.name') AS scene,
                       (SELECT json_group_array(name) FROM (
                            SELECT json_extract(a.fields,'$.name') AS name FROM links l
                            JOIN artifacts a ON a.id=l.artifact WHERE l.photo=p.id ORDER BY l.artifact
                        )) AS artifact_names
                FROM photos p JOIN visits v ON v.id=p.visit
                ORDER BY v.date DESC,v.rowid DESC,p.position
            """)
            photos = []
            for row in rows:
                names = [name for name in (*json.loads(row['artifact_names']),draft_names.get(row['id']),row['scene']) if name]
                photos.append({
                    'source':'visit','id':row['id'],'visit':row['visit'],
                    'name':row['name'] or next(iter(names),row['original']),
                    'original':row['original'],'artifact_names':names,
                    'context':' · '.join(filter(None,(row['venue'],row['exhibition']))),
                    'captured':row['captured'],
                })
            return photos

    def detail(self, vid):
        with self.db() as db:
            visit = dict(self.require_visit(db,vid))
            photos = self.photo_rows(db,vid)
            registered = {row['artifact']:row for row in db.execute('SELECT * FROM visit_artifacts WHERE visit=?',(vid,))}
            artifacts = []
            for row in self.artifact_rows(db):
                if group := registered.get(row['id']):
                    artifacts.append({**row,'confirmed_at':group['confirmed_at'],
                                      'updated_at':max(row['updated_at'],group['updated_at'])})
            draft = self.draft(db,vid)
            names = {group['id']:group['name'] for group in draft['groups']}
            research = {row['group_id']:self.research_result(row) for row in db.execute(
                'SELECT * FROM visit_research WHERE visit=? AND artifact IS NULL',(vid,))
                if names.get(row['group_id'])==row['name']}
            by_photo = {photo['id']:photo for photo in photos}
            suggested_eras = self.draft_eras(draft['groups'],by_photo)
            job = db.execute('SELECT * FROM analysis_jobs WHERE visit=?',(vid,)).fetchone()
            analysis = dict(job) if job else None
            if analysis and analysis['state'] == 'running' and vid not in self.analysing:
                analysis['state'] = 'interrupted'
            doubao_jobs, doubao_photo_states = self.doubao_visit_status(db,vid)
        return {'visit':visit,'photos':photos,'artifacts':order_artifacts(artifacts),'draft':draft,
                'analysis':analysis,'suggested_eras':suggested_eras,'research':research,
                'doubao_jobs':doubao_jobs,'doubao_photo_states':doubao_photo_states}

    def research_result(self,row):
        state = row['state']
        if state=='pending' and row['group_id'] not in self.researching:
            state='interrupted'
        return {'state':state,'results':json.loads(row['results'])}

    @staticmethod
    def draft_era(group,photos):
        fields = group['fields']
        detected = era_suggestion(recognition_text(photos.get(group['anchor'],{})))
        if fields.get('period') and fields['period']==detected.get('period') and not {'start','end'} & fields.keys():
            return {key:detected[key] for key in ('start','end') if key in detected}
        if any(key in fields for key in ('period','era_raw','start','end')):
            return {}
        return detected

    def draft_eras(self,groups,photos):
        return {group['id']:era for group in groups if (era := self.draft_era(group,photos))}

    @staticmethod
    def photo_rows(db,vid):
        associations = {}
        for link in db.execute('SELECT l.* FROM links l JOIN photos p ON p.id=l.photo WHERE p.visit=?',(vid,)):
            associations.setdefault(link['photo'],[]).append(link['artifact'])
        rows = []
        for row in db.execute("""SELECT p.*,a.width,a.height FROM photos p
            JOIN assets a ON a.hash=p.asset WHERE p.visit=? ORDER BY p.position""",(vid,)):
            photo = dict(row)
            photo['artifacts'] = associations.get(photo['id'],[])
            for key in ('meta','analysis'):
                photo[key] = json.loads(photo[key]) if photo[key] else {}
            rows.append(photo)
        return rows

    def artifact_rows(self,db):
        visits = {}
        for row in db.execute("SELECT DISTINCT l.artifact,p.visit FROM links l JOIN photos p ON p.id=l.photo"):
            visits.setdefault(row['artifact'],set()).add(row['visit'])
        linked_visits = {}
        for row in db.execute("""
            SELECT va.artifact,v.id,v.venue,v.date,v.exhibition
            FROM visit_artifacts va JOIN visits v ON v.id=va.visit
            ORDER BY v.date DESC,v.rowid DESC
        """):
            record = dict(row)
            linked_visits.setdefault(record.pop('artifact'),[]).append(record)
        research = {(row['artifact'],row['name']):self.research_result(row)
                    for row in db.execute('SELECT * FROM visit_research WHERE artifact IS NOT NULL ORDER BY rowid')}
        artifacts = []
        for row in db.execute('SELECT * FROM artifacts ORDER BY rowid'):
            aid = row['id']
            fields = json.loads(row['fields'])
            artifacts.append({'id':aid,**fields,'updated_at':row['updated_at'],
                              'visits':sorted(visits.get(aid,[])),
                              'linked_visits':linked_visits.get(aid,[]),
                              'research':research.get((aid,fields.get('name')))})
        return artifacts

    @staticmethod
    def saved_periods(db,artifacts=None):
        periods = {}
        if artifacts is None:
            artifacts = (json.loads(row['fields']) for row in db.execute('SELECT fields FROM artifacts'))
        drafts = (group.get('fields',{}) for row in db.execute('SELECT groups FROM drafts')
                  for group in json.loads(row['groups']))
        for record in chain(artifacts,drafts):
            if period := record.get('period'):
                periods.setdefault(record.get('scheme',''),set()).add(period)
        return {scheme:sorted(values) for scheme,values in periods.items()}

    def catalog(self, filters):
        with self.db() as db:
            rows = self.artifact_rows(db)
            saved_periods = self.saved_periods(db,rows)
            galleries = {}
            for photo in db.execute("""SELECT l.artifact,p.id,p.role,v.date FROM links l
                JOIN photos p ON l.photo=p.id JOIN visits v ON p.visit=v.id
                ORDER BY CASE WHEN p.role LIKE '全景%' THEN 0 WHEN p.role='展签' THEN 2 ELSE 1 END,
                         v.date DESC,p.position,p.id"""):
                gallery = galleries.setdefault(photo['artifact'],{
                    'cover':photo['id'],'photo_count':0,'only_labels':True,'latest_visit_date':'',
                })
                gallery['photo_count'] += 1
                gallery['only_labels'] &= photo['role']=='展签'
                gallery['latest_visit_date'] = max(gallery['latest_visit_date'],photo['date'])
            options = {key:sorted({row[key] for row in rows if row.get(key)}) for key in FACETS}
            matches = []
            for row in rows:
                if any(value and row.get(key,'') != value
                       for key,value in filters.items() if key in FACETS):
                    continue
                matches.append({**row,'cover':None,'photo_count':0,'only_labels':False,'latest_visit_date':'',
                                **galleries.get(row['id'],{})})
        return {'items':order_artifacts(matches),'options':options,'pinned':self.pinned(),
                'pinnable':PINNABLE,'fields':ARTIFACT_FIELDS,
                'schemes':SCHEMES,'period_years':PERIOD_YEARS,'saved_periods':saved_periods,
                'photo_roles':visit_doubao.PHOTO_ROLES,'scene_categories':visit_doubao.SCENE_CATEGORIES,
                'object_statuses':OBJECT_STATUSES}

    def artifact_detail(self, aid):
        with self.db() as db:
            artifacts = {row['id']:row for row in self.artifact_rows(db)}
            if aid not in artifacts:
                raise ValueError('文物档案不存在')
            artifact = artifacts[aid]
            artifact['delete_blocker'] = self.archive_delete_blocker(db,aid)
            records = [dict(self.require_visit(db,vid)) for vid in artifact['visits']]
            records.sort(key=lambda visit:visit['date'])
            referenced = {row['photo'] for row in db.execute('SELECT photo FROM links WHERE artifact=?',(aid,))}
            return {'artifact':artifact,'records':[
                {'visit':visit,'photos':[photo for photo in self.photo_rows(db,visit['id']) if photo['id'] in referenced]}
                for visit in records]}

    @staticmethod
    def archive_delete_blocker(db,aid):
        kinds = {row['kind'] for row in db.execute(
            f'SELECT kind FROM ({ARCHIVE_VISIT_REFERENCES}) WHERE artifact=?',(aid,))}
        for kind,reason in (
            ('photo','本档案仍有关联照片，请先处理照片归属。'),
            ('draft','待确认分组仍在引用本档案，请先处理该分组。'),
            ('recycle','已删除照片仍可恢复到本档案，请先处理恢复记录。'),
            ('research','仍有研究记录引用本档案，请先处理该记录。'),
        ):
            if kind in kinds:
                return reason
        return ''

    def delete_artifact(self,data):
        aid = data.get('id')
        if not isinstance(aid,str) or not re.fullmatch(r'[0-9a-f]{32}',aid) or data.get('confirm') is not True:
            raise ValueError('请确认删除此文物档案')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT updated_at FROM artifacts WHERE id=?',(aid,)).fetchone()
            if row:
                if data.get('updated_at')!=row['updated_at']:
                    raise ValueError('档案资料已更新，请重新打开档案后核对')
                if reason := self.archive_delete_blocker(db,aid):
                    raise ValueError(reason)
                visits = [link['visit'] for link in db.execute(
                    'SELECT visit FROM visit_artifacts WHERE artifact=? ORDER BY visit',(aid,))]
                if data.get('visits')!=visits:
                    raise ValueError('关联的参观已更新，请重新打开档案后核对')
                db.execute('DELETE FROM visit_artifacts WHERE artifact=?',(aid,))
                db.execute('DELETE FROM artifacts WHERE id=?',(aid,))
        return {'ok':True}

    def pinned(self):
        with self.db() as db:
            row = db.execute("SELECT value FROM settings WHERE key='pinned'").fetchone()
        return json.loads(row['value']) if row else PINNED

    def set_pinned(self,data):
        selection = data.get('fields')
        if not isinstance(selection,list) or any(not isinstance(key,str) or key not in PINNABLE for key in selection):
            raise ValueError('属性选择无效')
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('pinned',?)",(json.dumps(list(dict.fromkeys(selection))),))
        return {'ok':True}

    @staticmethod
    def draft(db,vid):
        row = db.execute('SELECT revision,groups FROM drafts WHERE visit=?',(vid,)).fetchone()
        return {'revision':row['revision'],'groups':json.loads(row['groups'])} if row else {'revision':0,'groups':[]}

    def write_draft(self,db,vid,revision,groups):
        previous = {group['id']:group for group in self.draft(db,vid)['groups']}
        now = timestamp()
        stamped = []
        for group in groups:
            old = previous.get(group['id'],{})
            content = {key:value for key,value in group.items() if key!='updated_at'}
            if old.get('original_artifact'):
                content['original_artifact'] = old['original_artifact']
            if content != {key:value for key,value in old.items() if key!='updated_at'}:
                content['updated_at'] = now
            elif old.get('updated_at'):
                content['updated_at'] = old['updated_at']
            stamped.append(content)
        groups = stamped
        db.execute('INSERT OR REPLACE INTO drafts VALUES (?,?,?)',(vid,revision+1,json.dumps(groups,ensure_ascii=False)))
        self.clear_grouped_scenes(db,vid)
        names = {group['id']:group['name'] for group in groups}
        stale = [(vid,row['group_id']) for row in db.execute(
            'SELECT group_id,name FROM visit_research WHERE visit=? AND artifact IS NULL',(vid,))
            if names.get(row['group_id'])!=row['name']]
        db.executemany('DELETE FROM visit_research WHERE visit=? AND group_id=?',stale)
        return {'revision':revision+1,'groups':groups}

    def save_groups(self,data):
        vid = data['visit']
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self.require_visit(db,vid)
            draft = self.draft(db,vid)
            if data.get('revision') != draft['revision']:
                raise ValueError('分组已更新，请刷新后重新操作')
            available = {row['id']:row for row in self.photo_rows(db,vid)}
            cleaned = self.clean_groups(data['groups'],available)
            saved = self.write_draft(db,vid,draft['revision'],cleaned)
            return {**saved,'suggested_eras':self.draft_eras(saved['groups'],available)}

    def clean_groups(self,groups,available):
        if not isinstance(groups,list) or any(not isinstance(group,dict) for group in groups):
            raise ValueError('分组格式无效')
        used = set()
        ids = set()
        cleaned = []
        for group in groups:
            members = group.get('photos',[])
            gid = text(group.get('id',''),64)
            if not gid or gid in ids or not isinstance(members,list) or any(not isinstance(pid,str) for pid in members):
                raise ValueError('分组或照片格式无效')
            if len(members)!=len(set(members)) or any(pid not in available or pid in used for pid in members):
                raise ValueError('照片重复或不属于本次参观')
            if any(available[pid]['artifacts'] for pid in members):
                raise ValueError('照片已归档，请通过「移动并保存」更改分组')
            used.update(members)
            ids.add(gid)
            anchor = group.get('anchor','')
            cleaned.append({'id':gid,'name':text(group.get('name',''),160),'photos':members.copy(),
                            'anchor':anchor if anchor in members else '',
                            'fields':self.clean_fields(group.get('fields',{}),require_name=False)})
        return cleaned

    def move_photos(self,data):
        vid = data['visit']
        moves = data.get('moves')
        target = data.get('target')
        if not isinstance(target,str) or not isinstance(moves,list) or not moves:
            raise ValueError('请选择要移动的照片和目标分组')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self.require_visit(db,vid)
            draft = self.draft(db,vid)
            if draft['revision'] != data.get('revision'):
                raise ValueError('分组已更新，请刷新后重新操作')
            photos = {row['id']:row for row in self.photo_rows(db,vid)}
            groups = self.clean_groups(data['groups'],photos)
            pending = {'draft:'+group['id']:group for group in groups}
            pending_by_photo = {pid:key for key,group in pending.items() for pid in group['photos']}
            archived = {'artifact:'+row['artifact']:row['artifact']
                        for row in db.execute('SELECT artifact FROM visit_artifacts WHERE visit=?',(vid,))}
            if target != 'ungrouped' and target not in pending and target not in archived:
                raise ValueError('目标分组不存在')
            selected = {}
            for move in moves:
                if not isinstance(move,dict) or not isinstance(move.get('photo'),str) or not isinstance(move.get('source'),str):
                    raise ValueError('照片移动格式无效')
                pid, source = move['photo'], move['source']
                if pid not in photos:
                    raise ValueError('照片不属于本次参观')
                linked = photos[pid]['artifacts']
                loose_source = 'scene' if photos[pid]['meta'].get('scene') else 'ungrouped'
                current_source = 'artifact:'+linked[0] if linked else pending_by_photo.get(pid,loose_source)
                if source != current_source:
                    raise ValueError('照片归属已变化，请刷新后重新操作')
                selected[pid] = source

            target_draft = pending.get(target)
            target_artifact = archived.get(target)
            changed_artifacts = set()
            for pid,source in selected.items():
                photo = photos[pid]
                if source == target:
                    continue
                if source == 'scene' or (target=='ungrouped' and photo['role']=='环境照'):
                    photo['meta'].pop('scene')
                    photo['meta']['scene_manual'] = True
                    role = '' if photo['role']=='环境照' else photo['role']
                    db.execute('UPDATE photos SET role=?,meta=? WHERE id=?',
                               (role,json.dumps(photo['meta'],ensure_ascii=False),pid))
                if source in pending:
                    group = pending[source]
                    group['photos'].remove(pid)
                    if group['anchor'] == pid:
                        group['anchor'] = ''
                        if target_artifact:
                            db.execute("UPDATE photos SET role='展签' WHERE id=? AND role=''",(pid,))
                if source in archived:
                    db.execute('DELETE FROM links WHERE artifact=? AND photo=?',(archived[source],pid))
                    changed_artifacts.add(archived[source])
                if target_draft is not None:
                    target_draft['photos'].append(pid)
                if target_artifact:
                    db.execute('INSERT INTO links VALUES (?,?)',(target_artifact,pid))
                    changed_artifacts.add(target_artifact)
            db.executemany('UPDATE visit_artifacts SET updated_at=? WHERE visit=? AND artifact=?',
                           [(timestamp(),vid,aid) for aid in changed_artifacts])
            self.write_draft(db,vid,draft['revision'],groups)
        return self.detail(vid)

    def remove_archived_group(self,data,*,return_to_review=False):
        vid = data['visit']
        aid = text(data.get('artifact',''),64)
        returned_group = None
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self.require_visit(db,vid)
            draft = self.draft(db,vid)
            if data.get('revision') != draft['revision']:
                raise ValueError('分组已更新，请刷新后重新操作')
            deleted = db.execute('DELETE FROM visit_artifacts WHERE visit=? AND artifact=?',(vid,aid))
            if not deleted.rowcount:
                raise ValueError('本次参观没有该分组')
            available = {row['id']:row for row in self.photo_rows(db,vid)}
            groups = self.clean_groups(data['groups'],available)
            if return_to_review:
                photos = [photo for photo in available.values() if aid in photo['artifacts']]
                members = [photo['id'] for photo in photos]
                row = db.execute('SELECT fields FROM artifacts WHERE id=?',(aid,)).fetchone()
                fields = json.loads(row['fields'])
                returned_group = uuid4().hex
                groups.append({
                    'id':returned_group,'name':text(fields['name'],160),'fields':fields,
                    'photos':members,'anchor':next((photo['id'] for photo in photos if photo['role']=='展签'),''),
                    'original_artifact':aid,
                })
            db.execute('DELETE FROM links WHERE artifact=? AND photo IN (SELECT id FROM photos WHERE visit=?)',(aid,vid))
            self.write_draft(db,vid,draft['revision'],groups)
        detail = self.detail(vid)
        if returned_group:
            detail['returned_group'] = returned_group
        return detail

    @staticmethod
    def clean_fields(data,require_name=True):
        if not isinstance(data,dict):
            raise ValueError('文物资料格式无效')
        long_fields = {'description','notes','context','provenance','inscription','inscription_reading'}
        fields = {key:text(data[key],NOTES_LIMIT if key in long_fields else 1800 if key=='original_ref' else 500)
                  for key,_ in ARTIFACT_FIELDS if key in data}
        if 'address' in data:
            fields['address'] = text(data['address'],500)
            preserve_legacy_address(fields)
        if 'sources' in data:
            fields['sources'] = visit_doubao.clean_sources(data['sources'],text)
        if fields.get('object_status') and fields['object_status'] not in OBJECT_STATUSES:
            raise ValueError('请选择有效的原件或复制品类型')
        if require_name and not fields.get('name'):
            raise ValueError('请输入文物名称')
        for key in ('start','end'):
            if fields.get(key) and (not re.fullmatch(r'-?\d{1,7}',fields[key]) or int(fields[key])==0):
                raise ValueError('年代年份使用整数，公元前填负数，例如 -900')
        if fields.get('start') and fields.get('end') and int(fields['start']) > int(fields['end']):
            raise ValueError('最早年份须早于最晚年份')
        return fields

    def save_artifact(self,data):
        with self.db() as db:
            aid = text(data.get('id',''),64)
            row = db.execute('SELECT fields FROM artifacts WHERE id=?',(aid,)).fetchone()
            if not row:
                raise ValueError('文物档案不存在')
            old = json.loads(row['fields'])
            fields = self.clean_fields({**old,**data.get('fields',{})})
            if fields != old:
                db.execute('UPDATE artifacts SET fields=?,updated_at=? WHERE id=?',
                           (json.dumps(fields,ensure_ascii=False),timestamp(),aid))
        return {'ok':True}

    def confirm(self,data):
        vid = data['visit']
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self.require_visit(db,vid)
            draft = self.draft(db,vid)
            if draft['revision'] != data.get('revision'):
                raise ValueError('分组已更新，请刷新后重新确认')
            group = next((group for group in draft['groups'] if group['id']==data.get('group')),None)
            if not group or not group['photos']:
                raise ValueError('分组需要至少一张照片')
            fields = self.clean_fields(data.get('fields',{}),require_name=False)
            artifact = data.get('artifact',group.get('original_artifact'))
            now = timestamp()
            if 'merge' in data:
                self.merge_archive_fields(db,artifact,fields,data['merge'],now)
            aid = self.archive_group(db,vid,group,{**group['fields'],**fields},artifact,now)
            self.write_draft(db,vid,draft['revision'],[other for other in draft['groups'] if other['id']!=group['id']])
        return {'id':aid}

    def merge_archive_fields(self,db,artifact,fields,merge,now):
        if not artifact or not isinstance(merge,dict):
            raise ValueError('请选择要合并到的已有档案')
        selected = merge.get('fields')
        if not isinstance(selected,list) or any(
            not isinstance(key,str) or key not in fields for key in selected
        ):
            raise ValueError('请选择有效的档案字段')
        row = db.execute('SELECT fields,updated_at FROM artifacts WHERE id=?',(artifact,)).fetchone()
        if not row:
            raise ValueError('已选文物档案不存在')
        if row['updated_at'] != merge.get('updated_at'):
            raise ValueError('已有档案已更新，请重新打开归档窗口核对')
        old = json.loads(row['fields'])
        updates = {key:fields[key] for key in selected}
        if 'sources' in updates:
            updates['sources'] = visit_doubao.merge_sources(old.get('sources',[]),updates['sources'])
        if updates:
            merged = self.clean_fields({**old,**updates})
            if merged != old:
                db.execute('UPDATE artifacts SET fields=?,updated_at=? WHERE id=?',
                           (json.dumps(merged,ensure_ascii=False),now,artifact))

    def confirm_groups(self,data):
        vid = data['visit']
        ids = data.get('ids')
        if not isinstance(ids,list) or not ids or any(not isinstance(gid,str) for gid in ids) or len(ids)!=len(set(ids)):
            raise ValueError('请选择要确认的分组')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self.require_visit(db,vid)
            draft = self.draft(db,vid)
            if draft['revision'] != data.get('revision'):
                raise ValueError('分组已更新，请刷新后重新确认')
            groups = {group['id']:group for group in draft['groups']}
            if any(gid not in groups or not groups[gid]['name'] or not groups[gid]['photos'] for gid in ids):
                raise ValueError('请选择有名称和照片的待确认分组')
            photos = {photo['id']:photo for photo in self.photo_rows(db,vid)}
            now = timestamp()
            for gid in ids:
                group = groups[gid]
                fields = {**self.draft_era(group,photos),**group['fields'],'name':group['name']}
                if 'description' not in fields:
                    anchor = recognition_text(photos.get(group['anchor'],{}))
                    fields['description'] = '\n'.join(line for line in anchor.splitlines()
                                                       if line.strip() and line.strip()!=group['name'])
                self.archive_group(db,vid,group,fields,group.get('original_artifact'),now)
            confirmed = set(ids)
            self.write_draft(db,vid,draft['revision'],[group for gid,group in groups.items() if gid not in confirmed])
        return self.detail(vid)

    def archive_group(self,db,vid,group,fields,aid,now):
        if aid:
            if not db.execute('SELECT 1 FROM artifacts WHERE id=?',(aid,)).fetchone():
                raise ValueError('已选文物档案不存在')
        else:
            fields = self.clean_fields(fields)
            aid = uuid4().hex
            db.execute('INSERT INTO artifacts (id,fields,updated_at) VALUES (?,?,?)',
                       (aid,json.dumps(fields,ensure_ascii=False),now))
        db.execute("""INSERT INTO visit_artifacts (visit,artifact,confirmed_at,updated_at) VALUES (?,?,?,?)
                      ON CONFLICT(visit,artifact) DO UPDATE SET
                      confirmed_at=excluded.confirmed_at,updated_at=excluded.updated_at""",(vid,aid,now,now))
        db.executemany('INSERT INTO links VALUES (?,?)',[(aid,pid) for pid in group['photos']])
        db.execute('UPDATE visit_research SET artifact=? WHERE visit=? AND group_id=? AND name=?',
                   (aid,vid,group['id'],group['name']))
        if group['anchor']:
            db.execute("UPDATE photos SET role='展签' WHERE id=? AND role=''",(group['anchor'],))
        return aid

    def save_photo(self,data):
        pid = data['id']
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM photos WHERE id=?',(pid,)).fetchone()
            if not row:
                raise ValueError('照片不存在')
            meta = json.loads(row['meta'])
            role = text(data.get('role',row['role']),80)
            if 'notes' in data:
                meta['notes'] = text(data['notes'],12000)
            if 'scene_name' in data:
                name = text(data['scene_name'],160)
                category = visit_doubao.scene_category(text(data.get('scene_category',''),80))
                old_scene = meta.get('scene')
                era = visit_doubao.scene_era(data['scene_era'],self.clean_fields) if 'scene_era' in data else (old_scene or {}).get('era',{})
                scene = visit_doubao.scene_metadata({'category':category,'name':name,'era':era}) if name else None
                if scene != meta.get('scene'):
                    if scene:
                        draft = self.draft(db,row['visit'])
                        if db.execute('SELECT 1 FROM links WHERE photo=?',(pid,)).fetchone() or any(
                            pid in group['photos'] for group in draft['groups']
                        ):
                            raise ValueError('请先将照片移出文物分组，再设置场景分组')
                        meta['scene'] = scene
                        role = '环境照'
                        if old_scene and {key:old_scene[key] for key in ('name','category')}=={'name':name,'category':category}:
                            for sibling in self.photo_rows(db,row['visit']):
                                other = sibling['meta'].get('scene')
                                if (sibling['id']!=pid and not sibling['artifacts'] and other
                                        and other['name']==name and other['category']==category):
                                    sibling['meta'].update(scene=scene,scene_manual=True)
                                    db.execute('UPDATE photos SET meta=? WHERE id=?',
                                               (json.dumps(sibling['meta'],ensure_ascii=False),sibling['id']))
                    else:
                        meta.pop('scene',None)
                        if role=='环境照':
                            role = ''
                    meta['scene_manual'] = True
            if 'ocr_correction' in data:
                correction = data['ocr_correction']
                if correction is None:
                    meta.pop('ocr_correction',None)
                elif isinstance(correction,str) and len(correction)<=120000:
                    meta['ocr_correction'] = correction
                else:
                    raise ValueError('展签文字须为不超过 120000 字符的文本')
            if role=='环境照' and (db.execute('SELECT 1 FROM links WHERE photo=?',(pid,)).fetchone() or any(
                pid in group['photos'] for group in self.draft(db,row['visit'])['groups']
            )):
                raise ValueError('请先将照片移出文物分组，再设为环境照')
            db.execute('UPDATE photos SET name=?,role=?,description=?,meta=? WHERE id=?',
                       (text(data.get('name',row['name']),500),role,
                        text(data.get('description',row['description']),12000),json.dumps(meta,ensure_ascii=False),pid))
        return {'ok':True}

    def deleted_photos(self,vid):
        with self.db() as db:
            self.require_visit(db,vid)
            return [dict(row) for row in db.execute("""
                SELECT id,deleted_at,json_extract(snapshot,'$.photo.original') AS original,
                    json_extract(snapshot,'$.photo.name') AS name
                FROM deleted_photos WHERE visit=? ORDER BY deleted_at DESC,rowid DESC
            """,(vid,))]

    def delete_photo(self,data):
        vid,pid = data['visit'],data['id']
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            photo = db.execute('SELECT * FROM photos WHERE id=? AND visit=?',(pid,vid)).fetchone()
            if not photo:
                raise ValueError('照片已移除或不属于本次参观')
            if vid in self.analysing:
                raise ValueError('请等本次参观的本机识别结束后再删除照片')
            draft = self.draft(db,vid)
            drafts = []
            for group in draft['groups']:
                if pid in group['photos']:
                    drafts.append({'id':group['id'],'position':group['photos'].index(pid),'anchor':group['anchor']==pid})
                    group['photos'].remove(pid)
                    if group['anchor']==pid:
                        group['anchor'] = ''
            artifacts = [row['artifact'] for row in db.execute('SELECT artifact FROM links WHERE photo=?',(pid,))]
            imports = [dict(row) for row in db.execute('SELECT job,position FROM import_files WHERE photo=?',(pid,))]
            snapshot = {'photo':dict(photo),'artifacts':artifacts,'drafts':drafts,'imports':imports}
            now = timestamp()
            db.execute('INSERT INTO deleted_photos VALUES (?,?,?,?)',(pid,vid,now,json.dumps(snapshot,ensure_ascii=False)))
            db.execute('UPDATE import_files SET photo=NULL WHERE photo=?',(pid,))
            db.execute('DELETE FROM links WHERE photo=?',(pid,))
            db.execute('DELETE FROM photos WHERE id=?',(pid,))
            db.executemany('UPDATE visit_artifacts SET updated_at=? WHERE visit=? AND artifact=?',
                           [(now,vid,aid) for aid in artifacts])
            self.write_draft(db,vid,draft['revision'],draft['groups'])
        return {'ok':True}

    def restore_photo(self,data):
        vid,pid = data['visit'],data['id']
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT snapshot FROM deleted_photos WHERE id=? AND visit=?',(pid,vid)).fetchone()
            if not row:
                raise ValueError('没有找到这张已删除的照片')
            snapshot = json.loads(row['snapshot'])
            photo = snapshot['photo']
            if db.execute('SELECT 1 FROM photos WHERE visit=? AND asset=?',(vid,photo['asset'])).fetchone():
                raise ValueError('这张原图已重新导入本次参观')
            if db.execute('SELECT 1 FROM photos WHERE visit=? AND position=?',(vid,photo['position'])).fetchone():
                photo['position'] = self.next_position(db,vid)
            db.execute("""
                INSERT INTO photos(id,visit,asset,position,original,captured,time_source,name,role,description,meta,analysis)
                VALUES (:id,:visit,:asset,:position,:original,:captured,:time_source,:name,:role,:description,:meta,:analysis)
            """,photo)
            active_artifacts = {row['artifact'] for row in db.execute('SELECT artifact FROM visit_artifacts WHERE visit=?',(vid,))}
            archived = next((aid for aid in snapshot['artifacts'] if aid in active_artifacts),None)
            if archived:
                db.execute('INSERT INTO links VALUES (?,?)',(archived,pid))
                db.execute('UPDATE visit_artifacts SET updated_at=? WHERE visit=? AND artifact=?',
                           (timestamp(),vid,archived))
            db.executemany('UPDATE import_files SET photo=? WHERE job=? AND position=? AND photo IS NULL',
                           [(pid,item['job'],item['position']) for item in snapshot['imports']])
            draft = self.draft(db,vid)
            saved_groups = {item['id']:item for item in snapshot['drafts']}
            for group in draft['groups']:
                if not archived and (item := saved_groups.get(group['id'])):
                    group['photos'].insert(item['position'],pid)
                    if item['anchor'] and not group['anchor']:
                        group['anchor'] = pid
                    break
            self.write_draft(db,vid,draft['revision'],draft['groups'])
            db.execute('DELETE FROM deleted_photos WHERE id=?',(pid,))
        return {'ok':True}

    def set_links(self,data):
        pid = data['photo']
        ids = data['artifacts']
        if not isinstance(ids,list) or len(ids)>1 or any(not isinstance(aid,str) for aid in ids):
            raise ValueError('一张照片只能选择一个文物分组')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            photo = db.execute('SELECT * FROM photos WHERE id=?',(pid,)).fetchone()
            available = {row['id'] for row in db.execute('SELECT id FROM artifacts')}
            if not photo or not set(ids).issubset(available):
                raise ValueError('照片或文物档案不存在')
            vid = photo['visit']
            before = {row['artifact'] for row in db.execute('SELECT artifact FROM links WHERE photo=?',(pid,))}
            db.execute('DELETE FROM links WHERE photo=?',(pid,))
            db.executemany('INSERT INTO links VALUES (?,?)',[(aid,pid) for aid in ids])
            db.executemany('INSERT OR IGNORE INTO visit_artifacts (visit,artifact) VALUES (?,?)',[(vid,aid) for aid in ids])
            db.executemany('UPDATE visit_artifacts SET updated_at=? WHERE visit=? AND artifact=?',
                           [(timestamp(),vid,aid) for aid in before.symmetric_difference(ids)])
            draft = self.draft(db,vid)
            for group in draft['groups']:
                if pid in group['photos']:
                    group['photos'].remove(pid)
                if group.get('anchor') == pid:
                    group['anchor'] = ''
            if not ids and (photo['role']=='环境照' or json.loads(photo['meta']).get('scene')):
                db.execute("""
                    UPDATE photos SET role=CASE WHEN role='环境照' THEN '' ELSE role END,
                        meta=json_set(json_remove(meta,'$.scene'),'$.scene_manual',json('true')) WHERE id=?
                """,(pid,))
            self.write_draft(db,vid,draft['revision'],draft['groups'])
        return {'ok':True}

    def project_images(self, data):
        ids = data.get('photos')
        if not isinstance(ids,list) or not ids or any(not isinstance(pid,str) for pid in ids) or len(ids)!=len(set(ids)):
            raise ValueError('请选择要加入图鉴的照片')
        aid = data.get('artifact')
        mapping = {'年代 / 制作时间':'era_raw','所属文明':'culture','文物类型':'type','材质':'material',
                   '馆藏机构':'collection','馆藏编号':'catalog','出土地 / 发现地':'site','出土 / 发现时间':'discovered',
                   '制作者 / 创作者':'maker','制作工艺':'technique','尺寸':'dimensions','保存状况':'condition',
                   '发现 / 考古背景':'context','流传与入藏信息':'provenance'}
        images = []
        with self.db() as db:
            row = db.execute('SELECT fields FROM artifacts WHERE id=?',(aid,)).fetchone()
            if not row:
                raise ValueError('请先确认文物归档')
            fields = json.loads(row['fields'])
            for pid in ids:
                photo = db.execute("""SELECT p.*,v.venue,v.date,v.exhibition,a.path,a.extension FROM links l
                    JOIN photos p ON l.photo=p.id JOIN visits v ON p.visit=v.id JOIN assets a ON a.hash=p.asset
                    WHERE l.artifact=? AND l.photo=?""",(aid,pid)).fetchone()
                if not photo:
                    raise ValueError('所选照片未关联此文物')
                meta = {key:fields[value] for key,value in mapping.items() if fields.get(value)}
                meta.setdefault('年代 / 制作时间',' '.join(filter(None,(fields.get('period'),fields.get('phase')))))
                meta.update({
                    '图片名称':photo['name'] or ' · '.join(filter(None,(fields['name'],photo['role']))),
                    '说明':'\n\n'.join(dict.fromkeys(filter(None,(photo['description'],fields.get('description'))))),
                    '备注':json.loads(photo['meta']).get('notes',''),
                    '图片来源':' · '.join(filter(None,(photo['date'],photo['venue'],photo['exhibition'],'个人拍摄（文博足迹）'))),
                    '原始图片标题':photo['original'],'获取方式':'文博足迹选入',
                })
                images.append((self.file(photo['path']),photo['asset'],photo['extension'],meta))
        return self.read_project_images(images)

    @staticmethod
    def read_project_images(images):
        for path,expected,ext,meta in images:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=expected:
                raise ValueError('照片的库内原图校验失败')
            yield {'bytes':raw,'ext':ext,'meta':meta}

    @staticmethod
    def doubao_task_relative(job,request):
        folder = 'AI整理任务' if request.get('task_folder')=='AI整理任务' else '豆包任务'
        return Path(folder) / job

    def delete_doubao_job(self,data):
        vid,job = data.get('visit'),data.get('job')
        if not isinstance(job,str) or not re.fullmatch(r'[0-9a-f]{32}',job) or data.get('confirm') is not True:
            raise ValueError('请确认删除此 AI 整理任务')
        with self.lock:
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                self.require_visit(db,vid)
                row = db.execute('SELECT visit,state,request FROM doubao_jobs WHERE id=?',(job,)).fetchone()
                if row:
                    if row['visit']!=vid:
                        raise ValueError('请选择本次参观的 AI 整理任务')
                    version, = db.execute('SELECT coalesce(max(version),0) FROM doubao_result_versions WHERE job=?',
                                          (job,)).fetchone()
                    if row['state']!=data.get('state') or version!=data.get('version'):
                        raise ValueError('任务状态或结果版本已更新，请重新核对后删除')
                    relative = self.doubao_task_relative(job,json.loads(row['request']))
                    db.execute('DELETE FROM doubao_result_versions WHERE job=?',(job,))
                    db.execute('DELETE FROM doubao_jobs WHERE id=?',(job,))
                    self.queue_removed_visit_files(db,vid,[('task',str(relative),'')])
            self.doubao_file_checks.pop(job,None)
            pending = self.clean_removed_visit_files(vid)
        return {'ok':True,'pending':pending}

    def doubao_summary(self,db,row,request,result):
        version = db.execute("""SELECT version,loaded_at,signature,digest FROM doubao_result_versions
                                WHERE job=? ORDER BY version DESC LIMIT 1""",(row['id'],)).fetchone()
        return {'id':row['id'],'created_at':row['created_at'],'state':row['state'],'error':row['error'],
                'count':len(request['photos']),
                'version':version['version'] if version else 0,
                'update_available':bool(version and self.doubao_has_update(row,request,result,version)),
                'applied':result.get('applied',0),'candidates':result.get('candidates',0),
                'scene_photos':sum(len(scene['photos'])-len(scene.get('skipped',{})) for scene in result.get('scenes',[])),
                'scene_skipped':sum(len(scene.get('skipped',{})) for scene in result.get('scenes',[])),
                'adopted':sum(bool(group.get('adoptions')) for group in result.get('groups',[])),
                'unassigned':len(result.get('unassigned',[]))}

    def doubao_visit_status(self,db,vid):
        jobs, states = [], {}
        rows = db.execute('SELECT * FROM doubao_jobs WHERE visit=? ORDER BY rowid DESC',(vid,))
        for row in rows:
            request = json.loads(row['request'])
            result = json.loads(row['result'])
            jobs.append(self.doubao_summary(db,row,request,result))
            unassigned = set(result.get('unassigned',[]))
            for photo in request['photos']:
                state = 'unassigned' if row['state']=='done' and photo['id'] in unassigned else row['state']
                states.setdefault(photo['photo'],state)
        return jobs,states

    def create_doubao_job(self,data):
        vid = data.get('visit')
        selection = data.get('photos')
        review_photo = data.get('review_photo') is True
        if 'preview_id' in data:
            if not review_photo or not isinstance(selection,list) or len(selection)!=1:
                raise ValueError('请选择一张已预览提示词的照片')
            return self.create_ai_photo_from_preview(vid,selection[0],data['preview_id'])
        request,revision,jpegs,references = self.plan_doubao_job(vid,selection,review_photo)
        return self.register_doubao_job(vid,uuid4().hex,request,revision,jpegs,references)

    @staticmethod
    def doubao_archive_references(db,vid,numbered_photos,draft):
        labels = {photo['id']:key for key,photo in numbered_photos}
        archived = {}
        for key,photo in numbered_photos:
            for aid in photo['artifacts']:
                archived.setdefault(aid,[]).append(key)

        def reference(status,photos,fields):
            values = {key:fields[key] for key,_ in ARTIFACT_FIELDS if key!='notes' and fields.get(key)}
            record = {'status':status,'photos':photos,'fields':values}
            if fields.get('sources'):
                record['sources'] = fields['sources']
            return record

        references = [reference('已归档',archived[row['id']],json.loads(row['fields']))
                      for row in db.execute("""SELECT a.id,a.fields FROM visit_artifacts v
                                               JOIN artifacts a ON a.id=v.artifact WHERE v.visit=? ORDER BY a.rowid""",(vid,))
                      if row['id'] in archived]
        for group in draft['groups']:
            photos = [labels[pid] for pid in group['photos'] if pid in labels]
            if photos and (group['name'] or any(group['fields'].values())):
                references.append(reference('待确认',photos,{**group['fields'],'name':group['name']}))
        return references

    def plan_doubao_job(self,vid,selection,review_photo):
        if not isinstance(selection,list) or not selection or any(not isinstance(pid,str) for pid in selection):
            raise ValueError('请选择要交给 AI 整理的照片')
        if review_photo and len(selection)!=1:
            raise ValueError('单图识别只能选择一张照片')
        wanted = set(selection)
        if len(wanted)!=len(selection):
            raise ValueError('照片选择不能重复')
        with self.db() as db:
            visit = dict(self.require_visit(db,vid))
            selected = [photo for photo in chronology(self.photo_rows(db,vid)) if photo['id'] in wanted]
            if len(selected)!=len(wanted):
                raise ValueError('照片选择包含其他参观的照片')
            draft = self.draft(db,vid)
            numbered = [(f'P{index:03d}',photo) for index,photo in enumerate(selected,1)]
            references = self.doubao_archive_references(db,vid,numbered,draft)
        pictures = []
        jpegs = []
        for key,photo in numbered:
            source,ext = self.photo_path(photo['id'])
            if ext=='.heic':
                jpegs.append((photo['asset'],source,photo['original']))
                source = self.file(HEIC_JPEG_DIR / (photo['asset']+'.jpg'))
            pictures.append({'id':key,'library_path':str(source.relative_to(self.root)),
                             'photo':photo['id'],'original':photo['original'],'captured':photo['captured']})
        request = {'visit':{key:visit[key] for key in ('venue','exhibition','date')},
                   'photos':pictures,'task_folder':'AI整理任务'}
        if references:
            request['reference_photos'] = sorted({key for reference in references for key in reference['photos']})
        if review_photo:
            request['review_photo'] = True
        return request,draft['revision'],jpegs,references

    def preview_ai_photo_prompt(self,vid,pid):
        request,_,_,references = self.plan_doubao_job(vid,[pid],True)
        job = uuid4().hex
        with self.db() as db:
            self.require_visit(db,vid)
            preview = self.doubao_prompt_details(job,request,self.saved_periods(db))
            if len(self.ai_photo_previews)>=128:
                self.ai_photo_previews.pop(next(iter(self.ai_photo_previews)))
            self.ai_photo_previews[job] = (vid,pid,request,preview['prompt'],references)
        return {'id':job,**preview}

    def create_ai_photo_from_preview(self,vid,pid,job):
        if not isinstance(job,str) or not re.fullmatch(r'[0-9a-f]{32}',job):
            raise ValueError('请重新打开 AI识图预览')
        with self.lock:
            with self.db() as db:
                existing = db.execute('SELECT request FROM doubao_jobs WHERE id=? AND visit=?',(job,vid)).fetchone()
            if existing:
                request = json.loads(existing['request'])
                if request.get('review_prompt') and request['photos'][0]['photo']==pid:
                    return self.doubao_job(vid,job)
            preview = self.ai_photo_previews.get(job)
            if not preview or preview[:2]!=(vid,pid):
                raise ValueError('提示词预览已失效，请关闭后重新打开 AI识图')
            request,revision,jpegs,_ = self.plan_doubao_job(vid,[pid],True)
            _,_,planned,prompt,references = preview
            if request['photos']!=planned['photos']:
                raise ValueError('照片信息已变更，请关闭后重新打开 AI识图')
            task = self.register_doubao_job(vid,job,{**planned,'review_prompt':prompt},revision,jpegs,references)
            self.ai_photo_previews.pop(job,None)
            return task

    def register_doubao_job(self,vid,job,request,revision,jpegs,references):
        directory = None
        try:
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                self.require_visit(db,vid)
                for asset,source,original in jpegs:
                    try:
                        self.heic_jpeg(asset,source)
                    except (OSError,ValueError) as exc:
                        raise ValueError(f'{original} 的 JPEG 准备失败：{exc}') from exc
                target = self.file(self.doubao_task_relative(job,request))
                target.mkdir(parents=True)
                directory = target
                if references:
                    (directory / visit_doubao.ARCHIVE_REFERENCE_FILE).write_text(
                        json.dumps(references,ensure_ascii=False,indent=2),encoding='utf-8')
                db.execute("""INSERT INTO doubao_jobs (id,visit,created_at,request,revision,state)
                              VALUES (?,?,?,?,?,'waiting')""",
                           (job,vid,timestamp(),json.dumps(request,ensure_ascii=False),revision))
        except (OSError,ValueError,sqlite3.Error):
            if directory:
                try:
                    (directory / visit_doubao.ARCHIVE_REFERENCE_FILE).unlink(missing_ok=True)
                    directory.rmdir()
                except OSError:
                    pass
            raise
        return self.doubao_job(vid,job)

    def doubao_job(self,vid,job,version=None):
        with self.db() as db:
            row = db.execute('SELECT * FROM doubao_jobs WHERE id=? AND visit=?',(job,vid)).fetchone()
            if not row:
                raise ValueError('AI 整理任务不存在')
            request = json.loads(row['request'])
            saved_periods = self.saved_periods(db) if row['state']!='done' and not request.get('review_prompt') else {}
            result = json.loads(row['result'])
            summary = self.doubao_summary(db,row,request,result)
            versions = [dict(record) for record in db.execute(
                'SELECT version,loaded_at FROM doubao_result_versions WHERE job=? ORDER BY version DESC',(job,))]
            if version is not None and version!=summary['version']:
                record = db.execute('SELECT result FROM doubao_result_versions WHERE job=? AND version=?',(job,version)).fetchone()
                if not record:
                    raise ValueError('此任务的加载记录不存在')
                result = json.loads(record['result'])
        return {**summary,'versions':versions,'result':result,**self.doubao_prompt_details(job,request,saved_periods)}

    def doubao_prompt_details(self,job,request,saved_periods):
        relative_directory = self.doubao_task_relative(job,request)
        directory = self.file(relative_directory)
        photos = []
        input_directories = {}
        for photo in request['photos']:
            if 'library_path' in photo:
                relative = Path(photo['library_path'])
                path = self.file(relative)
                folder,kind = (HEIC_JPEG_DIR,'JPEG 处理图') if relative.parent==HEIC_JPEG_DIR else ('原图','原图')
                input_directories.setdefault(str(self.file(folder)),kind)
            else:
                path = self.file(relative_directory / photo['file'])
                input_directories.setdefault(str(directory),'照片')
            photos.append({**photo,'path':str(path)})
        review_photo = request.get('review_photo',False)
        reference_photos = request.get('reference_photos',[])
        return {'directory':str(directory),'review_photo':review_photo,
                'reference_photos':reference_photos,
                'input_directory':next(iter(input_directories),str(directory)),
                'input_directories':[{'path':path,'kind':kind} for path,kind in input_directories.items()],
                'prompt':request.get('review_prompt') or visit_doubao.task_prompt(
                    job,request['visit'],photos,directory,saved_periods,review_photo=review_photo,
                    archive_reference=bool(reference_photos)),
                'photos':photos}

    @staticmethod
    def doubao_result_payload(report):
        return {
            'groups':[{key:group[key] for key in ('fields','photos','sources','conflicts')}
                      for group in report['groups']],
            'scenes':[{**visit_doubao.scene_metadata(scene),'photos':scene['photos']}
                      for scene in report.get('scenes',[])],
            'unassigned':report['unassigned'],
        }

    @staticmethod
    def doubao_file_signature(info):
        return f'{info.st_ino}:{info.st_mtime_ns}:{info.st_ctime_ns}:{info.st_size}'

    def read_doubao_file(self,path):
        with os.fdopen(os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),'rb') as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('结果须为任务目录内的实际 JSON 文件')
            raw = file.read(32*1024*1024+1)
            if len(raw)>32*1024*1024:
                raise ValueError('结果文件超过 32 MB')
            signature = self.doubao_file_signature(info)
            if signature != self.doubao_file_signature(path.lstat()):
                raise ValueError('结果文件正在更新，请稍后重试')
        return raw,signature

    def checked_doubao_result(self,raw,job,pictures):
        return visit_doubao.checked_result(raw.decode('utf-8-sig'),job,
            (photo['id'] for photo in pictures),self.clean_fields,text)

    def comparable_doubao_result(self,report,job,pictures):
        payload = self.doubao_result_payload(report)
        raw = json.dumps({**payload,'version':1,'job_id':job}).encode()
        return self.checked_doubao_result(raw,job,pictures)

    def doubao_has_update(self,row,request,result,version):
        try:
            path = self.file(self.doubao_task_relative(row['id'],request))/'result.json'
            signature = self.doubao_file_signature(path.lstat())
        except (OSError,ValueError):
            return False
        if signature==version['signature']:
            return False
        key = (signature,version['version'])
        cached = self.doubao_file_checks.get(row['id'])
        if cached and cached[0]==key:
            return cached[1]
        try:
            raw,_ = self.read_doubao_file(path)
            if version['digest'] and hashlib.sha256(raw).hexdigest()==version['digest']:
                changed = False
            else:
                pictures = request['photos']
                current = self.checked_doubao_result(raw,row['id'],pictures)
                changed = current!=self.comparable_doubao_result(result,row['id'],pictures)
        except (OSError,ValueError,RecursionError):
            changed = True
        if len(self.doubao_file_checks)>=256:
            self.doubao_file_checks.clear()
        self.doubao_file_checks[row['id']] = (key,changed)
        return changed

    def reload_doubao_result(self,data):
        vid,job,version = data.get('visit'),data.get('job'),data.get('version')
        if type(version) is not int or version<1:
            raise ValueError('请重新打开任务结果后再加载')
        with self.db() as db:
            row = db.execute("SELECT rowid,* FROM doubao_jobs WHERE id=? AND visit=? AND state='done'",(job,vid)).fetchone()
            if not row:
                raise ValueError('请选择本次参观中已完成的任务')
        request = json.loads(row['request'])
        pictures = request['photos']
        path = self.file(self.doubao_task_relative(job,request))/'result.json'
        try:
            raw,signature = self.read_doubao_file(path)
            result = self.checked_doubao_result(raw,job,pictures)
        except FileNotFoundError as exc:
            raise ValueError('任务目录中未找到 result.json') from exc
        except (OSError,ValueError,RecursionError) as exc:
            raise ValueError(f'重新加载失败，已保留上次结果：{exc}') from exc
        changed = self.apply_doubao_result(row,pictures,result,signature,hashlib.sha256(raw).hexdigest(),reload_version=version)
        return {'changed':changed,'job':self.doubao_job(vid,job)}

    def doubao_adoption(self,vid,job,index,result_version=None):
        with self.db() as db:
            _,group,_,_,targets = self.doubao_adoption_context(db,vid,job,index,result_version)
            return {'name':group['fields']['name'],'targets':targets}

    def doubao_adoption_context(self,db,vid,job,index,result_version=None):
        row = db.execute("SELECT * FROM doubao_jobs WHERE id=? AND visit=? AND state='done'",(job,vid)).fetchone()
        if not row:
            raise ValueError('AI 整理任务结果不存在')
        if result_version is not None:
            if type(result_version) is not int or result_version<1:
                raise ValueError('请选择历史结果版本')
            snapshot = db.execute("""SELECT result FROM doubao_result_versions WHERE job=? AND version=?
                                     AND EXISTS (SELECT 1 FROM doubao_result_versions WHERE job=? AND version>?)""",
                                  (job,result_version,job,result_version)).fetchone()
            if not snapshot:
                raise ValueError('此任务的历史版本不存在')
        else:
            snapshot = row
        report = json.loads(snapshot['result'])
        groups = report['groups']
        if type(index) is not int or not 0<=index<len(groups):
            raise ValueError('请选择要更新的文物结果')
        group = groups[index]
        if result_version is None and not group.get('candidate_reason'):
            raise ValueError('请选择一组补充资料候选')
        group['fields'] = self.clean_fields(group['fields'])
        group['sources'] = visit_doubao.clean_sources(group['sources'],text)
        request = json.loads(row['request'])
        ids = {photo['id']:photo['photo'] for photo in request['photos']}
        observations = {ids[photo['id']]:photo for photo in group['photos']}
        available = {photo['id']:photo for photo in self.photo_rows(db,vid) if photo['id'] in observations}
        linked = {aid for photo in available.values() for aid in photo['artifacts']}
        artifacts = {}
        targets = []
        for item in db.execute("""SELECT a.id,a.fields FROM visit_artifacts v
                                  JOIN artifacts a ON a.id=v.artifact WHERE v.visit=? ORDER BY a.rowid""",(vid,)):
            aid = item['id']
            if aid not in linked or (result_version is None and aid in group.get('adoptions',{})):
                continue
            artifact = {'id':aid,'fields':json.loads(item['fields'])}
            artifacts[aid] = artifact
            photos = [(photo,observations[pid]) for pid,photo in available.items()
                      if result_version is None and aid in photo['artifacts']]
            targets.append(visit_doubao.adoption_target(group,artifact,photos,recognition_text,result_version))
        draft_photos = (available.keys() if result_version is not None or request.get('review_photo') else
                        available.keys() & {ids[key] for key in request.get('reference_photos',[])})
        if draft_photos:
            for draft_group in self.draft(db,vid)['groups']:
                if not draft_photos & set(draft_group['photos']):
                    continue
                key = 'draft:'+draft_group['id']
                if result_version is None and key in group.get('adoptions',{}):
                    continue
                artifact = {'id':key,'fields':{**draft_group['fields'],'name':draft_group['name']}}
                artifacts[key] = artifact
                photos = [(available[pid],observations[pid]) for pid in draft_group['photos']
                          if result_version is None and pid in available]
                target = visit_doubao.adoption_target(group,artifact,photos,recognition_text,result_version)
                target['name'] = (target['name'] or '未命名分组')+'（待确认）'
                targets.append(target)
        return report,group,artifacts,available,targets

    def adopt_doubao_result(self,data):
        vid,job = data.get('visit'),data.get('job')
        result_version = data.get('result_version')
        selected = data.get('changes')
        edits = data.get('edits',{})
        manual_sources = visit_doubao.clean_sources(data['sources'],text) if 'sources' in data else None
        if not isinstance(selected,list) or any(not isinstance(key,str) for key in selected) or (
            not selected and manual_sources is None
        ):
            raise ValueError('请先勾选要更新的字段')
        if not isinstance(edits,dict) or any(key not in selected or not isinstance(value,str) for key,value in edits.items()):
            raise ValueError('请确认人工编辑的字段已勾选，且字段值为文本')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            report,group,artifacts,photos,targets = self.doubao_adoption_context(db,vid,job,data.get('group'),result_version)
            target = next((item for item in targets if item['id']==data.get('target')),None)
            if target is None:
                raise ValueError('当前候选与所选文物没有可确认的照片关联')
            proposed = {change['id']:change for change in target['changes']}
            if data.get('version')!=target['version'] or any(key not in proposed for key in selected):
                raise ValueError('当前资料已更新，请返回结果重新对照后确认')
            artifact_updates = {}
            photo_updates = {}
            adopted_suggestions = set()
            source_updates = []
            for key in dict.fromkeys(selected):
                change = proposed[key]
                if change['field']=='sources':
                    if key in edits:
                        raise ValueError('请使用出处列表编辑资料出处')
                    continue
                value = edits.get(key,change['suggested'])
                if value is None:
                    raise ValueError('请先填写所选字段的值')
                value = value.strip()
                pid = change.get('photo')
                field = change['field']
                if pid:
                    value = text(value,{'name':500,'role':80,'description':12000,'label_text':120000,'notes':12000}[field])
                    if field=='role' and value=='环境照' and value!=change['suggested'] and value!=change['current']:
                        raise ValueError('请先将照片移出文物分组，再设为环境照')
                if value == change['current']:
                    continue
                updates = photo_updates.setdefault(pid,{}) if pid else artifact_updates
                updates[field] = value
                if value==change['suggested']:
                    adopted_suggestions.add(key)
            for change in target['changes']:
                if change['field']!='sources':
                    continue
                required = change['requires']
                explicit = change['id'] in selected
                if explicit and required and required not in adopted_suggestions:
                    raise ValueError('采纳此出处时，请同时选择它支持的 AI 建议值')
                if explicit or required in adopted_suggestions:
                    source_updates.extend(change['source_entries'])
            aid = target['id']
            now = timestamp()
            if artifact_updates or source_updates or manual_sources is not None:
                original = artifacts[aid]['fields']
                fields = self.clean_fields({**original,**artifact_updates},require_name=not aid.startswith('draft:'))
                if manual_sources is not None:
                    fields['sources'] = manual_sources
                elif 'sources' in original or source_updates:
                    retained = visit_doubao.without_source_fields(original.get('sources',[]),artifact_updates)
                    fields['sources'] = visit_doubao.merge_sources(retained,source_updates)
                if aid.startswith('draft:'):
                    draft = self.draft(db,vid)
                    for item in draft['groups']:
                        if item['id']==aid.removeprefix('draft:'):
                            item.update(name=fields['name'],fields=fields)
                    self.write_draft(db,vid,draft['revision'],draft['groups'])
                else:
                    db.execute('UPDATE artifacts SET fields=?,updated_at=? WHERE id=?',
                               (json.dumps(fields,ensure_ascii=False),now,aid))
            for pid,updates in photo_updates.items():
                photo = photos[pid]
                meta = photo['meta']
                if 'label_text' in updates:
                    meta['ocr_correction'] = updates['label_text']
                if 'notes' in updates:
                    meta['notes'] = updates['notes']
                fields = {**photo,**updates}
                db.execute('UPDATE photos SET name=?,role=?,description=?,meta=? WHERE id=?',
                           (fields['name'],fields['role'],fields['description'],json.dumps(meta,ensure_ascii=False),pid))
            if photo_updates:
                self.clear_grouped_scenes(db,vid)
            db.execute('UPDATE visit_artifacts SET updated_at=? WHERE visit=? AND artifact=?',(now,vid,aid))
            if result_version is None:
                group.setdefault('adoptions',{})[aid] = now
                db.execute('UPDATE doubao_jobs SET result=? WHERE id=?',
                           (json.dumps(report,ensure_ascii=False),job))
        return {'updated':len(set(selected))+int(manual_sources is not None)}

    def doubao_scene_review_context(self,db,vid,job,version):
        row = db.execute("""SELECT j.result,j.request,
            (SELECT max(version) FROM doubao_result_versions WHERE job=j.id) AS version
            FROM doubao_jobs j WHERE j.id=? AND j.visit=? AND j.state='done'""",(job,vid)).fetchone()
        if not row or version!=row['version']:
            raise ValueError('AI 结果已更新，请重新打开任务后核对')
        report = json.loads(row['result'])
        ids = {photo['id']:photo['photo'] for photo in json.loads(row['request'])['photos']}
        pending = {pid for group in self.draft(db,vid)['groups'] for pid in group['photos']}
        available = {photo['id']:photo for photo in self.photo_rows(db,vid)
                     if not photo['artifacts'] and photo['id'] not in pending}
        return report,ids,available

    def confirm_doubao_scenes(self,data):
        vid,job = data.get('visit'),data.get('job')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            report,ids,available = self.doubao_scene_review_context(db,vid,job,data.get('version'))
            confirmed_groups = 0
            updates = []
            for scene in report.get('scenes',[]):
                reviewed = set(scene.get('reviewed',[]))
                confirmed = set()
                for item in scene['photos']:
                    key = item['id']
                    photo = available.get(ids[key])
                    if key in reviewed or not photo or not photo['meta'].get('scene'):
                        continue
                    meta = {**photo['meta'],'scene_manual':True}
                    updates.append((json.dumps(meta,ensure_ascii=False),photo['id']))
                    confirmed.add(key)
                if confirmed:
                    scene['reviewed'] = sorted(reviewed | confirmed)
                    confirmed_groups += 1
            if updates:
                db.executemany('UPDATE photos SET meta=? WHERE id=?',updates)
                db.execute('UPDATE doubao_jobs SET result=? WHERE id=?',(json.dumps(report,ensure_ascii=False),job))
        return {'result':report,'detail':self.detail(vid),'confirmed_groups':confirmed_groups,'confirmed_photos':len(updates)}

    def review_doubao_scene(self,data):
        vid,job = data.get('visit'),data.get('job')
        index,selected = data.get('scene'),data.get('photos')
        name = text(data.get('name',''),160)
        category = data.get('category')
        if not name or category not in visit_doubao.SCENE_CATEGORIES:
            raise ValueError('请填写场景分组并选择分类')
        if not isinstance(selected,list) or not selected:
            raise ValueError('请选择要确认的照片')
        scene = visit_doubao.scene_metadata({
            'name':name,'category':category,'era':visit_doubao.scene_era(data.get('era',{}),self.clean_fields),
        })
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            report,ids,available = self.doubao_scene_review_context(db,vid,job,data.get('version'))
            scenes = report.get('scenes',[])
            if type(index) is not int or not 0<=index<len(scenes):
                raise ValueError('请选择有效的场景结果')
            candidate = scenes[index]
            allowed = {photo['id'] for photo in candidate['photos']}
            reviewed = set(candidate.get('reviewed',[]))
            limits = {'name':500,'description':12000,'label_text':120000}
            seen = set()
            for edit in selected:
                key = edit.get('id') if isinstance(edit,dict) else None
                if not isinstance(key,str) or key not in allowed or key in seen:
                    raise ValueError('请选择此场景结果中的照片')
                seen.add(key)
                photo = available.get(ids[key])
                if not photo:
                    raise ValueError('照片已移入文物分组或不再可用，请重新打开任务后核对')
                meta = photo['meta']
                current = {'scene':meta.get('scene'),'name':photo['name'],
                           'description':photo['description'],'label_text':recognition_text(photo)}
                if edit.get('current')!=current:
                    raise ValueError('照片资料已更新，请重新打开任务后核对')
                changes = edit.get('changes')
                if not isinstance(changes,dict) or any(
                    field not in limits or not isinstance(value,str) for field,value in changes.items()
                ):
                    raise ValueError('照片资料格式无效')
                values = {**current,**{field:text(value,limits[field]) for field,value in changes.items()}}
                if 'label_text' in changes and values['label_text']!=current['label_text']:
                    meta['ocr_correction'] = values['label_text']
                meta.update(scene=scene,scene_manual=True)
                db.execute("UPDATE photos SET name=?,role='环境照',description=?,meta=? WHERE id=?",
                           (values['name'],values['description'],json.dumps(meta,ensure_ascii=False),photo['id']))
                reviewed.add(key)
            # A scene's era applies to the whole destination group, including photos from other tasks.
            for photo in available.values():
                meta = photo['meta']
                old = meta.get('scene')
                if old and old!=scene and old['name']==name and old['category']==category:
                    meta.update(scene=scene,scene_manual=True)
                    db.execute('UPDATE photos SET meta=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),photo['id']))
            candidate['reviewed'] = sorted(reviewed)
            db.execute('UPDATE doubao_jobs SET result=? WHERE id=?',(json.dumps(report,ensure_ascii=False),job))
        return {'result':report,'detail':self.detail(vid)}

    def watch_doubao_jobs(self,stop):
        while not stop.wait(2):
            try:
                if (self.root / '档案.sqlite3').is_file():
                    self.poll_doubao_jobs()
                    with self.db() as db:
                        removals = [row['visit'] for row in db.execute('SELECT visit FROM visit_removals')]
                    for vid in removals:
                        self.clean_removed_visit_files(vid)
            except (OSError,sqlite3.Error,ValueError) as exc:
                print('AI 整理任务检查失败：'+str(exc),file=sys.stderr)

    def poll_doubao_jobs(self):
        with self.db() as db:
            rows = db.execute("SELECT * FROM doubao_jobs WHERE state IN ('waiting','invalid')").fetchall()
        for row in rows:
            request = json.loads(row['request'])
            relative_directory = self.doubao_task_relative(row['id'],request)
            try:
                directory = self.file(relative_directory)
                path = directory / 'result.json'
                if not path.exists() and not path.is_symlink():
                    continue
                info = path.lstat()
                signature = self.doubao_file_signature(info)
                if row['signature']==signature:
                    continue
            except (OSError,ValueError):
                continue
            pictures = request['photos']
            try:
                raw,signature = self.read_doubao_file(path)
                result = self.checked_doubao_result(raw,row['id'],pictures)
            except (OSError,ValueError,RecursionError) as exc:
                with self.db() as db:
                    db.execute("""UPDATE doubao_jobs SET state='invalid',error=?,signature=?
                                  WHERE id=? AND state IN ('waiting','invalid')""",
                               (str(exc),signature,row['id']))
                continue
            if self.apply_doubao_result(row,pictures,result,signature,hashlib.sha256(raw).hexdigest()):
                for photo in pictures:
                    # Earlier jobs exported JPEGs. Those are the only image files this job owns.
                    filename = photo.get('file','')
                    if 'library_path' in photo or not re.fullmatch(r'P\d+\.jpg', filename):
                        continue
                    try:
                        self.file(relative_directory / filename).unlink(missing_ok=True)
                    except (OSError,ValueError):
                        pass

    def doubao_artifact_fields(self,group):
        return self.clean_fields({**group['fields'],'notes':text(visit_doubao.evidence_notes(group),NOTES_LIMIT),
                                  'sources':group['sources']})

    def reloadable_doubao_drafts(self,previous,draft,ids):
        groups = [group for group in previous['groups'] if not group.get('candidate_reason')]
        replaceable = set()
        for saved in draft['groups']:
            for group in groups:
                if group.get('draft_id',saved['id'])!=saved['id'] or group['fields']['name']!=saved['name']:
                    continue
                if 'draft_anchor' in group and group['draft_anchor']!=saved['anchor']:
                    continue
                if [ids[photo['id']] for photo in group['photos']]!=saved['photos']:
                    continue
                expected = self.doubao_artifact_fields(group)
                actual = saved['fields']
                if not group.get('draft_id') and not group['sources'] and 'sources' not in actual:
                    expected.pop('sources')
                if actual==expected:
                    replaceable.update(saved['photos'])
        return replaceable

    def apply_doubao_result(self,row,pictures,result,signature,digest,reload_version=None):
        vid = row['visit']
        request = json.loads(row['request'])
        ids = {photo['id']:photo['photo'] for photo in pictures}
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            active = db.execute('SELECT state,result FROM doubao_jobs WHERE id=?',(row['id'],)).fetchone()
            if not active or (reload_version is None and active['state']=='done'):
                return False
            available = {photo['id']:photo for photo in self.photo_rows(db,vid)}
            draft = self.draft(db,vid)
            draft_members = {pid for group in draft['groups'] for pid in group['photos']}
            protected = set()
            old_values = {}
            old_scenes = {}
            replaceable = set()
            version = 1
            if reload_version is not None:
                latest, = db.execute('SELECT max(version) FROM doubao_result_versions WHERE job=?',(row['id'],)).fetchone()
                if active['state']!='done' or latest!=reload_version:
                    raise ValueError('结果已在别处更新，请重新打开任务')
                previous = json.loads(active['result'])
                if result==self.comparable_doubao_result(previous,row['id'],pictures):
                    db.execute('UPDATE doubao_result_versions SET signature=?,digest=? WHERE job=? AND version=?',
                               (signature,digest,row['id'],latest))
                    return False
                version = latest+1
                newer = {photo['photo'] for item in db.execute(
                    'SELECT request FROM doubao_jobs WHERE visit=? AND rowid>?',(vid,row['rowid']))
                         for photo in json.loads(item['request'])['photos']}
                replaceable = self.reloadable_doubao_drafts(previous,draft,ids) - newer
                protected = (draft_members - replaceable) | newer
                old_values = {ids[photo['id']]:photo for group in previous['groups'] if not group.get('candidate_reason')
                              for photo in group['photos']}
                for scene in previous.get('scenes',[]):
                    for photo in scene['photos']:
                        if photo['id'] not in scene.get('skipped',{}):
                            pid = ids[photo['id']]
                            old_values[pid] = {**photo,'role':'环境照'}
                            old_scenes[pid] = visit_doubao.scene_metadata(scene)
            if request.get('review_photo'):
                # Single-photo rechecks can propose edits to a draft without splitting it.
                protected.update(draft_members)
                replaceable.clear()
            reference_members = {ids[key] for key in request.get('reference_photos',[])} & draft_members
            protected.update(reference_members)
            replaceable.difference_update(reference_members)

            def value(saved,pid,key,proposed):
                if key in old_values.get(pid,{}) and old_values[pid][key] and saved==old_values[pid][key]:
                    return proposed
                return saved or proposed

            revision_changed = reload_version is None and draft['revision']!=row['revision']
            blocked_scenes = (draft_members - replaceable) | protected
            new_groups = []
            replaced = {ids[key] for key in result['unassigned']} & replaceable
            for group in result['groups']:
                members = [ids[photo['id']] for photo in group['photos']]
                if any(pid not in available or available[pid]['artifacts'] for pid in members):
                    group['candidate_reason'] = '包含已归档或不再可用的照片'
                    continue
                if revision_changed:
                    group['candidate_reason'] = '任务开始后分组已更新'
                    continue
                if any(pid in protected for pid in members):
                    group['candidate_reason'] = '保留现有分组或较新的任务结果'
                    continue
                if any(available[pid]['meta'].get('scene') and available[pid]['meta'].get('scene_manual')
                       for pid in members):
                    group['candidate_reason'] = '包含已手动归入场景的照片'
                    continue
                fields = self.doubao_artifact_fields(group)
                anchor = ''
                for photo,pid in zip(group['photos'],members):
                    saved = available[pid]
                    role = value(saved['role'],pid,'role',photo['role'])
                    meta = saved['meta']
                    if meta.pop('scene',None) and role=='环境照':
                        role = photo['role'] if photo['role']!='环境照' else ''
                    if role=='展签' and not anchor:
                        anchor = pid
                    label = value(meta.get('doubao_label_text',''),pid,'label_text',photo['label_text'])
                    if label:
                        meta['doubao_label_text'] = label
                    else:
                        meta.pop('doubao_label_text',None)
                    db.execute('UPDATE photos SET name=?,role=?,description=?,meta=? WHERE id=?',
                               (value(saved['name'],pid,'name',photo['name']),role,
                                value(saved['description'],pid,'description',photo['description']),
                                json.dumps(meta,ensure_ascii=False),pid))
                replaced.update(members)
                group['draft_id'] = uuid4().hex
                group['draft_anchor'] = anchor
                new_groups.append({'id':group['draft_id'],'name':fields['name'],'fields':fields,
                                   'photos':members,'anchor':anchor})
            for scene in result['scenes']:
                skipped = {}
                for photo in scene['photos']:
                    pid = ids[photo['id']]
                    saved = available.get(pid)
                    if not saved or saved['artifacts'] or pid in blocked_scenes:
                        skipped[photo['id']] = '照片已有文物分组或不再可用'
                    elif saved['meta'].get('scene_manual'):
                        skipped[photo['id']] = '场景分组已手动调整'
                    else:
                        meta = {**saved['meta'],'scene':visit_doubao.scene_metadata(scene)}
                        label = value(meta.get('doubao_label_text',''),pid,'label_text',photo.get('label_text',''))
                        if label:
                            meta['doubao_label_text'] = label
                        else:
                            meta.pop('doubao_label_text',None)
                        db.execute('UPDATE photos SET name=?,role=?,description=?,meta=? WHERE id=?',
                                   (value(saved['name'],pid,'name',photo['name']),'环境照',
                                    value(saved['description'],pid,'description',photo['description']),
                                    json.dumps(meta,ensure_ascii=False),pid))
                        replaced.add(pid)
                if skipped:
                    scene['skipped'] = skipped
            for key in result['unassigned']:
                pid = ids[key]
                saved = available.get(pid)
                if (pid in old_scenes and saved and not saved['artifacts'] and pid not in protected
                        and not saved['meta'].get('scene_manual') and saved['meta'].get('scene')==old_scenes[pid]):
                    meta = {key:value for key,value in saved['meta'].items() if key!='scene'}
                    db.execute('UPDATE photos SET role=?,meta=? WHERE id=?',
                               ('' if saved['role']=='环境照' else saved['role'],json.dumps(meta,ensure_ascii=False),pid))
            if new_groups or replaced & draft_members:
                remaining = []
                for group in draft['groups']:
                    members = [pid for pid in group['photos'] if pid not in replaced]
                    if members or not group['photos']:
                        remaining.append({**group,'photos':members,'anchor':group['anchor'] if group['anchor'] in members else ''})
                groups = self.clean_groups(remaining+new_groups,available)
                self.write_draft(db,vid,draft['revision'],groups)
            report = {**result,'applied':len(new_groups),'candidates':len(result['groups'])-len(new_groups)}
            snapshot = json.dumps(report,ensure_ascii=False)
            db.execute("UPDATE doubao_jobs SET state='done',error='',result=? WHERE id=?",
                       (snapshot,row['id']))
            db.execute('INSERT INTO doubao_result_versions VALUES (?,?,?,?,?,?)',
                       (row['id'],version,timestamp(),signature,digest,snapshot))
        return True

    def analyse(self,data,automatic=False):
        vid = data['visit']
        with self.db() as db:
            self.require_visit(db,vid)
            if vid in self.analysing:
                return {'ok':True}
            photos = chronology(self.photo_rows(db,vid))
            if not photos:
                raise ValueError('请先导入照片')
            if not any(not photo['artifacts'] and photo['role']!='环境照' and not photo['meta'].get('scene') for photo in photos):
                raise ValueError('本次参观的照片均已归档')
            photos = [photo for photo in photos if photo['role']!='环境照' and not photo['meta'].get('scene')]
            draft = self.draft(db,vid)
            if draft['groups'] and not automatic and data.get('replace') is not True:
                raise ValueError('已有待确认分组，请确认是否重新生成建议')
            db.execute('INSERT OR REPLACE INTO analysis_jobs VALUES (?,?,?,?,?)',(vid,'running',len(photos),0,''))
            self.analysing.add(vid)
        threading.Thread(target=self.run_analysis,args=(vid,photos,draft,automatic),daemon=True).start()
        return {'ok':True}

    def run_analysis(self,vid,photos,draft,automatic):
        analyses = {}
        supplement = False
        suggestions = []
        try:
            filenames = [str(self.photo_path(photo['id'])[0]) for photo in photos]
            with tempfile.TemporaryFile() as errors, subprocess.Popen(
                [str(self.mac_tool()),'vision'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=errors,
                text=True,encoding='utf8'
            ) as proc:
                proc.stdin.write(json.dumps(filenames,ensure_ascii=False))
                proc.stdin.close()
                for line in proc.stdout:
                    result = json.loads(line)
                    index = result.pop('index')
                    analyses[index] = result
                    with self.db() as db:
                        db.execute('UPDATE photos SET analysis=? WHERE id=?',
                                   (json.dumps(result,ensure_ascii=False),photos[index]['id']))
                        db.execute('UPDATE analysis_jobs SET done=? WHERE visit=?',(len(analyses),vid))
                if proc.wait() or len(analyses)!=len(photos):
                    errors.seek(0)
                    raise ValueError(errors.read().decode(errors='replace').strip() or '本机识别未完成，可重新运行')
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                latest = self.draft(db,vid)
                if latest['revision'] == draft['revision']:
                    previous = draft['groups'] if automatic else []
                    locked = {pid for group in previous for pid in group['photos']}
                    candidates = [dict(photo,artifacts=['draft']) if photo['id'] in locked else photo for photo in photos]
                    suggestions = suggest_groups(candidates,analyses)
                    self.write_draft(db,vid,draft['revision'],previous + suggestions)
                    db.executemany('INSERT INTO visit_research (visit,group_id,name,state) VALUES (?,?,?,?)',
                                   [(vid,group['id'],group['name'],'pending') for group in suggestions])
                    self.researching.update(group['id'] for group in suggestions)
                db.execute("UPDATE analysis_jobs SET state='done' WHERE visit=?",(vid,))
                seen = {photo['id'] for photo in photos}
                supplement = any(photo['id'] not in seen and not photo['artifacts'] and photo['role']!='环境照'
                                 and not photo['meta'].get('scene')
                                 for photo in self.photo_rows(db,vid))
        except Exception as exc:
            with self.db() as db:
                db.execute("UPDATE analysis_jobs SET state='failed',error=? WHERE visit=?",(str(exc),vid))
        finally:
            with self.lock:
                self.analysing.discard(vid)
        if suggestions:
            threading.Thread(target=self.research_suggestions,args=(vid,suggestions),daemon=True).start()
        if supplement:
            self.analyse({'visit':vid},automatic=True)

    def research_suggestions(self,vid,groups):
        client = image_search.PublicSources(config()['download'].get('allowed_hosts',[]))
        unavailable = False
        try:
            for group in groups:
                results = []
                if not unavailable:
                    try:
                        client.request_deadline = time.monotonic()+10
                        language = 'zh' if image_search.HAN.search(group['name']) else 'en'
                        results = client.find_details(group['name'],language)
                    except (OSError,ValueError):
                        unavailable = True
                    else:
                        if results and results[0]['title'].casefold()==group['name'].casefold():
                            try:
                                source = client.description_reference(results[0]['url'])
                                if source['summary']:
                                    results[0] = {**source,'loaded':True}
                            except (OSError,ValueError):
                                pass
                state = 'unavailable' if unavailable else 'done'
                with self.db() as db:
                    db.execute('UPDATE visit_research SET state=?,results=? WHERE visit=? AND group_id=?',
                               (state,json.dumps(results,ensure_ascii=False),vid,group['id']))
        finally:
            client.close()
            with self.lock:
                self.researching.difference_update(group['id'] for group in groups)

    def choose(self):
        result = self.native('choose',timeout=300)
        return self.scan(Path(result['path'])) if result['path'] else {'cancelled':True}

    def scan(self, directory):
        directory = directory.resolve(strict=True)
        if not directory.is_dir() or directory.is_relative_to(self.root):
            raise ValueError('请选择资料库外的照片目录')
        files = []
        for path in sorted(directory.iterdir(),key=lambda p:p.name.casefold()):
            if path.name.startswith('.') or path.suffix.lower() not in EXTS or path.is_symlink() or not path.is_file():
                continue
            row = {'id':len(files),'name':path.name}
            try:
                _,row['captured'],row['time_source'],_ = inspect_image(path,path.name)
                info = path.stat()
                row['size'] = info.st_size
                row['identity'] = file_identity(info)
            except (OSError,ValueError,Image.DecompressionBombError) as exc:
                row['error'] = str(exc)
            files.append(row)
        token = uuid4().hex
        with self.lock:
            self.selections[token] = (directory,files)
            if len(self.selections) > 12:
                del self.selections[next(iter(self.selections))]
        return {'token':token,'directory':str(directory),
                'files':[{key:value for key,value in row.items() if key!='identity'} for row in files]}

    def source_path(self, token, index):
        with self.lock:
            if token not in self.selections:
                raise ValueError('目录预览已过期，请重新选择目录')
            directory, rows = self.selections[token]
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValueError('非法照片选项')
        target = directory / rows[index]['name']
        if target.resolve() != target or not target.is_file() or (
                rows[index].get('identity') and file_identity(target.stat()) != rows[index]['identity']):
            raise ValueError('源照片已变更或移动')
        return target

    def start_import(self, data):
        token = data.get('token')
        selection = data.get('files')
        if not isinstance(selection,list) or not selection or any(type(index) is not int for index in selection):
            raise ValueError('请选择要导入的照片')
        if len(selection) != len(set(selection)):
            raise ValueError('照片选择不能重复')
        with self.lock:
            if token not in self.selections:
                raise ValueError('目录预览已过期，请重新选择目录')
            directory,files = self.selections[token]
        if any(not 0<=index<len(files) or files[index].get('error') for index in selection):
            raise ValueError('照片选择包含无法导入的条目')
        job = uuid4().hex
        with self.db() as db:
            self.require_visit(db,data['visit'])
            db.execute('INSERT INTO imports(id,visit,source,trash,state,auto_analysis) VALUES (?,?,?,?,?,?)',
                       (job,data['visit'],str(directory),data.get('trash') is True,'queued',data.get('auto_analysis') is not False))
            db.executemany('INSERT INTO import_files(job,position,name,identity) VALUES (?,?,?,?)',
                           [(job,position,files[index]['name'],files[index]['identity']) for position,index in enumerate(selection)])
        return self.resume(job)

    def resume(self, job, auto_analysis=None):
        with self.db() as db:
            batch = db.execute('SELECT * FROM imports WHERE id=?',(job,)).fetchone()
            if not batch:
                raise ValueError('导入任务不存在')
            if job in self.running:
                return {'job':job}
            if auto_analysis is False:
                db.execute('UPDATE imports SET auto_analysis=0 WHERE id=?',(job,))
            db.execute("UPDATE import_files SET state='pending',error='' WHERE job=? AND state='failed'",(job,))
            db.execute("UPDATE imports SET state='queued',error='' WHERE id=?",(job,))
            self.running.add(job)
        threading.Thread(target=self.run_import,args=(job,),daemon=True).start()
        return {'job':job}

    def run_import(self, job):
        try:
            with self.import_lock, project_lock(self.root):
                with self.db() as db:
                    batch = db.execute('SELECT * FROM imports WHERE id=?',(job,)).fetchone()
                    rows = db.execute("SELECT * FROM import_files WHERE job=? AND state='pending' ORDER BY position",(job,)).fetchall()
                    db.execute("UPDATE imports SET state='running' WHERE id=?",(job,))
                for row in rows:
                    self.import_file(batch,row)
                with self.db() as db:
                    added = db.execute("""SELECT 1 FROM import_files i JOIN photos p ON p.id=i.photo
                        WHERE i.job=? AND p.analysis IS NULL LIMIT 1""",(job,)).fetchone()
                if added and batch['auto_analysis'] and sys.platform=='darwin':
                    try:
                        self.analyse({'visit':batch['visit']},automatic=True)
                    except ValueError:
                        pass
                with self.db() as db:
                    db.execute("UPDATE imports SET state='done' WHERE id=?",(job,))
        except Exception as exc:
            with self.db() as db:
                db.execute("UPDATE imports SET state='interrupted',error=? WHERE id=?",(str(exc),job))
        finally:
            with self.lock:
                self.running.discard(job)

    def import_file(self, batch, row):
        source = Path(batch['source']) / row['name']
        keys = (batch['id'],row['position'])
        destination = None
        published = False
        try:
            if source.resolve() != source or source.parent != Path(batch['source']):
                raise ValueError('源文件路径已变更')
            staging = self.file('缓存/导入')
            staging.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=staging) as tmp:
                staged = Path(tmp) / 'image'
                sha = copy_source(source,staged,row['identity'])
                ext,captured,time_source,(width,height) = inspect_image(staged,row['name'],validate=True)
                warning = ''
                if ext=='.heic':
                    try:
                        self.heic_jpeg(sha,staged)
                    except (OSError,ValueError) as exc:
                        warning = f'原图已入库，JPEG 准备失败：{exc}'
                with self.db() as db:
                    visit = self.require_visit(db,batch['visit'])
                    stored = db.execute('SELECT path FROM assets WHERE hash=?',(sha,)).fetchone()
                    existing = db.execute('SELECT id FROM photos WHERE visit=? AND asset=?',(visit['id'],sha)).fetchone()
                    if stored:
                        if digest(self.file(stored['path'])) != sha:
                            raise ValueError('资料库中的同一原图校验失败，保留源文件')
                    else:
                        number = self.next_position(db,visit['id'])
                        relative = Path('原图',visit['date'][:4],visit['date']+'_'+segment(visit['venue'])+'_'+visit['id'][:12],
                                        f'{number:04d}_{segment(source.stem)}{source.suffix}')
                        destination = self.file(relative)
                        destination.parent.mkdir(parents=True,exist_ok=True)
                        if destination.exists():
                            if digest(destination) != sha:
                                raise ValueError('目标图片已存在，请检查资料库')
                        else:
                            os.link(staged,destination)
                            published = True
                            self.sync_directory(destination.parent)
                        db.execute('INSERT INTO assets VALUES (?,?,?,?,?)',(sha,str(relative),ext,width,height))
                    state = 'reused' if stored else 'imported'
                    if existing:
                        pid = existing['id']
                    else:
                        pid = uuid4().hex
                        db.execute("""INSERT INTO photos(id,visit,asset,position,original,captured,time_source)
                            VALUES (?,?,?,?,?,?,?)""",
                            (pid,visit['id'],sha,self.next_position(db,visit['id']),row['name'],captured,time_source))
                    db.execute('UPDATE import_files SET state=?,photo=?,trash=?,error=? WHERE job=? AND position=?',
                               (state,pid,'pending' if batch['trash'] else '',warning,*keys))
                destination = None
        except Exception as exc:
            if destination and published:
                destination.unlink(missing_ok=True)
            with self.db() as db:
                db.execute("UPDATE import_files SET state='failed',error=? WHERE job=? AND position=?",(str(exc),*keys))
            return
        if batch['trash']:
            result = '已移入废纸篓'
            try:
                if source.resolve() != source:
                    raise ValueError('源文件路径已变更')
                self.native('trash',source,sha)
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                result = '回收失败：' + str(exc)
            with self.db() as db:
                db.execute('UPDATE import_files SET trash=? WHERE job=? AND position=?',(result,*keys))

    @staticmethod
    def sync_directory(path):
        fd = os.open(path,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @staticmethod
    def next_position(db, vid):
        return db.execute('SELECT coalesce(max(position),0)+1 FROM photos WHERE visit=?',(vid,)).fetchone()[0]

    def imports(self, vid):
        with self.db() as db:
            self.require_visit(db,vid)
            jobs = []
            for batch in db.execute('SELECT * FROM imports WHERE visit=? ORDER BY rowid DESC',(vid,)):
                job = dict(batch)
                if job['state'] in ('queued','running') and job['id'] not in self.running:
                    job['state'] = 'interrupted'
                job['files'] = [dict(row) for row in db.execute(
                    'SELECT name,state,error,trash,photo FROM import_files WHERE job=? ORDER BY position',(job['id'],))]
                jobs.append(job)
            return jobs

    def photo_path(self, pid):
        with self.db() as db:
            row = db.execute('SELECT a.path,a.extension FROM assets a JOIN photos p ON p.asset=a.hash WHERE p.id=?',(pid,)).fetchone()
        if not row:
            raise ValueError('照片不存在')
        path = self.file(row['path'])
        if not path.is_file():
            raise ValueError('库内原图文件不存在')
        return path,row['extension']

    def photo_info(self,pid):
        with self.db() as db:
            row = db.execute("""
                SELECT p.original,p.captured,p.time_source,a.path,a.extension,a.width,a.height
                FROM photos p JOIN assets a ON p.asset=a.hash WHERE p.id=?
            """,(pid,)).fetchone()
            if not row:
                raise ValueError('照片不存在')
            info = dict(row)
            info['size'] = self.file(info.pop('path')).stat().st_size
        return info

    def thumbnail(self,pid,path,large=False):
        with self.db() as db:
            row = db.execute('''SELECT p.asset,a.extension FROM photos p
                JOIN assets a ON a.hash=p.asset WHERE p.id=?''',(pid,)).fetchone()
            if not row:
                raise ValueError('照片不存在')
            suffix = '-840.jpg' if large else '.jpg'
            target = self.file('缩略图缓存/'+row['asset']+suffix)
            if target.is_file():
                return target.read_bytes()
            max_edge = 840 if large else 420
            preview = None
            if row['extension'] in ('.heic','.heif'):
                try:
                    cached = self.file(HEIC_JPEG_DIR / (row['asset']+'.jpg'))
                    if cached.is_file():
                        preview = self.jpeg(cached,thumbnail=True,max_edge=max_edge)
                except (OSError,ValueError):
                    pass
            if preview is None:
                preview = self.jpeg(path,thumbnail=True,max_edge=max_edge)
            self.write_jpeg_cache(target,preview)
            return preview

    def heic_jpeg(self,sha,source):
        target = self.file(HEIC_JPEG_DIR / (sha+'.jpg'))
        if not target.is_file():
            self.write_jpeg_cache(target,self.jpeg(source))
        return target

    def heic_preview(self,pid,source):
        with self.db() as db:
            row = db.execute('SELECT asset FROM photos WHERE id=?',(pid,)).fetchone()
            if not row:
                raise ValueError('照片不存在')
            try:
                return self.heic_jpeg(row['asset'],source).read_bytes()
            except (OSError,ValueError):
                return self.jpeg(source)

    @staticmethod
    def write_jpeg_cache(target,data):
        target.parent.mkdir(parents=True,exist_ok=True)
        draft = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as file:
                draft = Path(file.name)
                file.write(data)
            draft.replace(target)
        finally:
            if draft:
                draft.unlink(missing_ok=True)

    @staticmethod
    def jpeg(path, thumbnail=False, *, max_edge=None):
        with Image.open(path) as image, io.BytesIO() as output:
            upright = ImageOps.exif_transpose(image)
            edge = max_edge or (420 if thumbnail else 2600)
            upright.thumbnail((edge,edge))
            upright.convert('RGB').save(output,'JPEG',quality=80 if thumbnail else 90)
            return output.getvalue()
