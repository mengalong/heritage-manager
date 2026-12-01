"""Local visit archive and resumable photo imports."""

import hashlib
import io
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
from contextlib import closing, contextmanager
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps

from .image_helpers import EXTS, IMAGE_FORMAT_EXTENSIONS, require_heif
from .projects import project_lock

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
CREATE TABLE IF NOT EXISTS imports (
 id TEXT PRIMARY KEY, visit TEXT NOT NULL REFERENCES visits(id), source TEXT NOT NULL,
 trash INTEGER NOT NULL, state TEXT NOT NULL, error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS import_files (
 job TEXT NOT NULL REFERENCES imports(id), position INTEGER NOT NULL, name TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '', trash TEXT NOT NULL DEFAULT '',
 photo TEXT REFERENCES photos(id), PRIMARY KEY(job,position)
);
CREATE TABLE IF NOT EXISTS artifacts (
 id TEXT PRIMARY KEY, fields TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links (
 artifact TEXT NOT NULL REFERENCES artifacts(id), photo TEXT NOT NULL REFERENCES photos(id),
 PRIMARY KEY(artifact,photo)
);
CREATE INDEX IF NOT EXISTS links_by_photo ON links(photo);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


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


def inspect_image(path, name, validate=False):
    with path.open('rb') as file:
        require_heif(file.read(64))
    with Image.open(path) as image:
        extension = IMAGE_FORMAT_EXTENSIONS.get(image.format)
        if not extension or image.width * image.height > 50_000_000:
            raise ValueError('图片格式不受支持或像素过大')
        captured, source = capture_time(image, name)
        size = image.size
        if validate:
            image.load()
    return extension, captured, source, size


def copy_source(source, target):
    """Pin the source inode during the copy and reject files edited mid-import."""
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as original, target.open('wb') as out:
        before = os.fstat(original.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('不是普通图片文件')
        checksum = hashlib.sha256()
        while chunk := original.read(1024 * 1024):
            checksum.update(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
        after = source.lstat()
        identity = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if identity(before) != identity(after):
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
                    self.initialized = True
                with db:
                    yield db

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
                (SELECT count(*) FROM photos p WHERE p.visit=v.id AND NOT EXISTS
                 (SELECT 1 FROM links l WHERE l.photo=p.id)) AS pending_count
                FROM visits v ORDER BY date DESC,rowid DESC
            """)]

    def detail(self, vid):
        with self.db() as db:
            visit = dict(self.require_visit(db,vid))
            photos = [dict(row) for row in db.execute("""SELECT p.*,a.width,a.height FROM photos p
                JOIN assets a ON a.hash=p.asset WHERE p.visit=? ORDER BY p.position""",(vid,))]
        return {'visit':visit,'photos':photos}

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
                row['size'] = path.stat().st_size
            except (OSError,ValueError,Image.DecompressionBombError) as exc:
                row['error'] = str(exc)
            files.append(row)
        token = uuid4().hex
        with self.lock:
            self.selections[token] = (directory,files)
            if len(self.selections) > 12:
                del self.selections[next(iter(self.selections))]
        return {'token':token,'directory':str(directory),'files':files}

    def source_path(self, token, index):
        with self.lock:
            if token not in self.selections:
                raise ValueError('目录预览已过期，请重新选择目录')
            directory, rows = self.selections[token]
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValueError('非法照片选项')
        target = directory / rows[index]['name']
        if target.resolve() != target or not target.is_file():
            raise ValueError('源照片已变更或移动')
        return target

    def start_import(self, data):
        token = data.get('token')
        selection = data.get('files')
        if not isinstance(selection,list) or not selection or any(type(index) is not int for index in selection):
            raise ValueError('请选择要导入的照片')
        if len(selection) != len(set(selection)):
            raise ValueError('照片选择不能重复')
        sources = [self.source_path(token,index) for index in selection]
        job = uuid4().hex
        with self.db() as db:
            self.require_visit(db,data['visit'])
            db.execute('INSERT INTO imports(id,visit,source,trash,state) VALUES (?,?,?,?,?)',
                       (job,data['visit'],str(sources[0].parent),data.get('trash') is True,'queued'))
            db.executemany('INSERT INTO import_files(job,position,name) VALUES (?,?,?)',
                           [(job,index,source.name) for index,source in enumerate(sources)])
        return self.resume(job)

    def resume(self, job):
        with self.db() as db:
            batch = db.execute('SELECT * FROM imports WHERE id=?',(job,)).fetchone()
            if not batch:
                raise ValueError('导入任务不存在')
            if job in self.running:
                return {'job':job}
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
                sha = copy_source(source,staged)
                ext,captured,time_source,(width,height) = inspect_image(staged,row['name'],validate=True)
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
                    db.execute('UPDATE import_files SET state=?,photo=?,trash=? WHERE job=? AND position=?',
                               (state,pid,'pending' if batch['trash'] else '',*keys))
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

    @staticmethod
    def jpeg(path, thumbnail=False):
        with Image.open(path) as image, io.BytesIO() as output:
            upright = ImageOps.exif_transpose(image)
            upright.thumbnail((420,420) if thumbnail else (2600,2600))
            upright.convert('RGB').save(output,'JPEG',quality=80 if thumbnail else 90)
            return output.getvalue()
