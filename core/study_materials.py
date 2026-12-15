"""Local learning materials and their original attachment versions."""

import base64
import binascii
import io
import os
import struct
import unicodedata
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from PIL import Image

from .image_helpers import IMAGE_FORMAT_EXTENSIONS
from .museum_visits import capture_time_from_exif, inspect_image


MAX_UPLOAD = 100 * 1024 * 1024
OFFICE_PACKAGE = {'.docx': 'word/document.xml', '.pptx': 'ppt/presentation.xml'}
LEGACY_EXTENSIONS = {'.pdf', '.doc', '.ppt', *OFFICE_PACKAGE}
INLINE_IMAGE_TYPES = {
    '.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.png':'image/png', '.gif':'image/gif',
    '.webp':'image/webp', '.avif':'image/avif', '.bmp':'image/bmp', '.ico':'image/x-icon',
}
CONVERTED_IMAGE_EXTENSIONS = {'.heic', '.heif', '.tif', '.tiff', '.mpo'}
PREVIEW_IMAGE_EXTENSIONS = INLINE_IMAGE_TYPES.keys() | CONVERTED_IMAGE_EXTENSIONS
STUDY_IMAGE_FORMATS = {**IMAGE_FORMAT_EXTENSIONS, 'GIF':'.gif', 'ICO':'.ico', 'AVIF':'.avif', 'MPO':'.mpo'}
FIELD_LABELS = {'title':'资料名称','topic':'专题','theme':'主题','summary':'摘要','tags':'标签','source':'出处','name':'文件名'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS study_entries (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, topic TEXT NOT NULL, summary TEXT NOT NULL,
 tags TEXT NOT NULL, source TEXT NOT NULL, uploaded_at TEXT NOT NULL,
 deleted_at TEXT, revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS study_visits (
 entry TEXT NOT NULL REFERENCES study_entries(id) ON DELETE CASCADE,
 visit TEXT NOT NULL REFERENCES visits(id) ON DELETE CASCADE, PRIMARY KEY (entry, visit)
);
CREATE INDEX IF NOT EXISTS study_visits_by_visit ON study_visits(visit);
CREATE TABLE IF NOT EXISTS study_attachments (
 id TEXT PRIMARY KEY, entry TEXT NOT NULL REFERENCES study_entries(id) ON DELETE CASCADE,
 current_version TEXT REFERENCES study_versions(id), deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS study_attachments_by_entry ON study_attachments(entry);
CREATE TABLE IF NOT EXISTS study_versions (
 id TEXT PRIMARY KEY, attachment TEXT NOT NULL REFERENCES study_attachments(id) ON DELETE CASCADE,
 version INTEGER NOT NULL, name TEXT NOT NULL, extension TEXT NOT NULL, size INTEGER NOT NULL,
 uploaded_at TEXT NOT NULL, UNIQUE(attachment, version)
);
CREATE TABLE IF NOT EXISTS study_office_edits (
 id TEXT PRIMARY KEY, source TEXT NOT NULL REFERENCES study_versions(id) ON DELETE CASCADE,
 state TEXT NOT NULL DEFAULT 'editing', result TEXT REFERENCES study_versions(id)
);
CREATE INDEX IF NOT EXISTS study_office_edits_by_source ON study_office_edits(source);
CREATE INDEX IF NOT EXISTS study_office_edits_by_result ON study_office_edits(result);
"""


def png_metadata(path, name):
    """Read PNG headers and EXIF without inflating large scans or relaxing pixel limits."""
    with path.open('rb') as stream:
        header = stream.read(33)
        if (len(header) != 33 or not header.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')
                or binascii.crc32(header[12:29]) != int.from_bytes(header[29:],'big')):
            raise ValueError('无法读取原图信息，请检查图片是否完整。')
        size = struct.unpack_from('>II',header,16)
        exif = Image.Exif()
        for _ in range(16384):
            chunk = stream.read(8)
            if len(chunk) != 8:
                break
            length, kind = struct.unpack('>I4s',chunk)
            if kind == b'IEND':
                break
            if kind == b'eXIf' and length <= 1024 * 1024:
                data = stream.read(length)
                if len(data) == length and binascii.crc32(kind+data) == int.from_bytes(stream.read(4),'big'):
                    try:
                        exif.load(data)
                    except (OSError,ValueError,TypeError,SyntaxError,struct.error):
                        exif = Image.Exif()
                break
            stream.seek(length+4,os.SEEK_CUR)
    captured, source = capture_time_from_exif(exif,name)
    return '.png', captured, source, size


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def theme_key(name):
    return unicodedata.normalize('NFKC',name).strip().lower()


def field(data, key, limit, required=False):
    value = data.get(key, '')
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ValueError(f'请填写有效的{FIELD_LABELS[key]}（最多 {limit} 字）')
    return value.strip()


def upload_files(files):
    if not isinstance(files, list) or not 1 <= len(files) <= 20 or not all(isinstance(item, dict) for item in files):
        raise ValueError('每次请选择 1 至 20 个附件')
    if any(not isinstance(item.get('data'), str) for item in files):
        raise ValueError('附件编码无效')
    if sum(len(item['data']) for item in files) > 4 * ((MAX_UPLOAD + 2) // 3) + 4 * len(files):
        raise ValueError('每次上传的附件总大小不能超过 100 MB')
    result = []
    size = 0
    for item in files:
        name = field(item, 'name', 255, required=True)
        if name in ('.','..') or Path(name).name != name or '\\' in name or any(ord(char) < 32 for char in name):
            raise ValueError('附件文件名无效')
        extension = Path(name).suffix.lower()
        try:
            raw = base64.b64decode(item['data'], validate=True)
        except (ValueError, binascii.Error):
            raise ValueError(f'{name} 的附件编码无效') from None
        size += len(raw)
        if size > MAX_UPLOAD:
            raise ValueError('每次上传的附件总大小不能超过 100 MB')
        if extension in OFFICE_PACKAGE:
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    archive.getinfo('[Content_Types].xml')
                    archive.getinfo(OFFICE_PACKAGE[extension])
            except (zipfile.BadZipFile, KeyError):
                raise ValueError(f'{name} 不是有效的 Office 文件') from None
        elif extension == '.pdf' and not raw.startswith(b'%PDF-'):
            raise ValueError(f'{name} 不是有效的 PDF 文件')
        elif extension in ('.doc', '.ppt') and not raw.startswith(bytes.fromhex('D0CF11E0A1B11AE1')):
            raise ValueError(f'{name} 不是有效的 Office 文件')
        result.append((name, extension, raw))
    return result


class StudyLibrary:
    def __init__(self, visits):
        self.visits = visits
        self.initialized = False

    @contextmanager
    def db(self):
        with self.visits.db() as db:
            if not self.initialized:
                db.executescript(SCHEMA)
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    columns = {row['name'] for row in db.execute('PRAGMA table_info(study_attachments)')}
                    if 'deleted_at' not in columns:
                        db.execute('ALTER TABLE study_attachments ADD COLUMN deleted_at TEXT')
                self.initialized = True
            yield db

    @contextmanager
    def write(self):
        published = []
        try:
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                yield db, published
        except Exception:
            for path in published:
                path.unlink(missing_ok=True)
            raise

    def index(self):
        with self.db() as db:
            entries = {row['id']: {**dict(row), 'visits': [], 'attachments': []} for row in
                       db.execute('SELECT * FROM study_entries ORDER BY uploaded_at DESC, id')}
            visits = [dict(row) for row in db.execute('SELECT id,date,venue,exhibition FROM visits ORDER BY date DESC,venue,id')]
            for row in db.execute('SELECT entry,visit FROM study_visits'):
                entries[row['entry']]['visits'].append(row['visit'])
            attachments = {}
            for row in db.execute('SELECT * FROM study_attachments ORDER BY rowid'):
                attachment = {'id':row['id'], 'deleted_at':row['deleted_at'], 'versions':[]}
                entries[row['entry']]['attachments'].append(attachment)
                attachments[row['id']] = attachment
            for row in db.execute('''SELECT v.*,EXISTS(SELECT 1 FROM study_office_edits e WHERE e.result=v.id) AS edited
                    FROM study_versions v JOIN study_attachments a ON a.id=v.attachment
                    ORDER BY v.id=a.current_version DESC,v.version DESC'''):
                attachments[row['attachment']]['versions'].append({**dict(row),
                    'preview_image': row['extension'] in PREVIEW_IMAGE_EXTENSIONS})
            return {'entries': list(entries.values()), 'visits': visits}

    @staticmethod
    def require_entry(db, entry, active=True):
        row = db.execute('SELECT * FROM study_entries WHERE id=?',(entry,)).fetchone()
        if not row or (active and row['deleted_at']):
            raise ValueError('资料不存在或已移入回收站')
        return row

    @staticmethod
    def require_attachment(db, entry, attachment, *, active=True):
        row = db.execute('SELECT * FROM study_attachments WHERE entry=? AND id=?',(entry,attachment)).fetchone()
        if not row or (active and row['deleted_at']):
            raise ValueError('文件不存在或已移入回收站')
        return row

    def attachment_path(self, version_id, extension):
        # Older files include their extension on disk. Other files use the ID alone.
        suffix = extension if extension in LEGACY_EXTENSIONS else ''
        return self.visits.file(Path('学习资料','附件',version_id+suffix))

    def add_file(self, db, published, entry, file, when, attachment=None, *, promote=True):
        name, extension, raw = file
        if attachment:
            previous = db.execute('''
                SELECT v.version,v.extension FROM study_versions v JOIN study_attachments a ON a.id=v.attachment
                WHERE a.entry=? AND a.id=? ORDER BY v.version DESC LIMIT 1
            ''',(entry,attachment)).fetchone()
            if not previous or previous['extension'] != extension:
                raise ValueError('请上传同格式的新版文件，其他格式可作为单独附件添加')
            version = previous['version'] + 1
        else:
            attachment = uuid4().hex
            version = 1
            db.execute('INSERT INTO study_attachments(id,entry) VALUES (?,?)',(attachment,entry))
        version_id = uuid4().hex
        path = self.attachment_path(version_id,extension)
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb') as stream:
            published.append(path)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        self.visits.sync_directory(path.parent)
        db.execute('INSERT INTO study_versions VALUES (?,?,?,?,?,?,?)',
                   (version_id,attachment,version,name,extension,len(raw),when))
        if promote:
            db.execute('UPDATE study_attachments SET current_version=? WHERE id=?',(version_id,attachment))
        return version_id

    def save(self, data):
        theme = field(data,'theme',160,True) if 'theme' in data else ''
        title = theme or field(data,'title',160,True)
        values = (title,theme or field(data,'topic',100),field(data,'summary',8000),
                  field(data,'tags',320),field(data,'source',1000))
        visits = data.get('visits', [])
        if not isinstance(visits,list) or not all(isinstance(vid,str) for vid in visits):
            raise ValueError('请选择有效的参观记录')
        existing = data.get('id')
        files = upload_files(data.get('files')) if not existing else []
        entry = existing or uuid4().hex
        when = timestamp()
        with self.write() as (db,published):
            for vid in set(visits):
                self.visits.require_visit(db,vid)
            matches = []
            if theme:
                matches = [row['id'] for row in db.execute(
                    'SELECT id,title,topic FROM study_entries WHERE deleted_at IS NULL ORDER BY uploaded_at,id')
                    if theme_key(row['topic'] or row['title']) == theme_key(theme)]
            if existing:
                row = self.require_entry(db,entry)
                if row['revision'] != data.get('revision'):
                    raise ValueError('资料已更新，请重新打开后编辑')
                if theme and theme_key(theme) != theme_key(row['topic'] or row['title']) and matches:
                    raise ValueError('已有同名主题，请使用其他名称')
                if theme and row['topic'] and row['title'] != row['topic']:
                    values = (row['title'],*values[1:])
                db.execute('''UPDATE study_entries SET title=?,topic=?,summary=?,tags=?,source=?,revision=revision+1
                    WHERE id=?''',(*values,entry))
                db.execute('DELETE FROM study_visits WHERE entry=?',(entry,))
            elif matches:
                entry = matches[0]
                db.execute('UPDATE study_entries SET revision=revision+1 WHERE id=?',(entry,))
            else:
                db.execute('''INSERT INTO study_entries(id,title,topic,summary,tags,source,uploaded_at)
                    VALUES (?,?,?,?,?,?,?)''',(entry,*values,when))
            db.executemany('INSERT OR IGNORE INTO study_visits VALUES (?,?)',((entry,vid) for vid in dict.fromkeys(visits)))
            for file in files:
                self.add_file(db,published,entry,file,when)
        return {'id': entry}

    def add_files(self, data):
        entry = data.get('id')
        attachment = data.get('attachment')
        files = upload_files(data.get('files'))
        if attachment and len(files) != 1:
            raise ValueError('每次请选择一个新版文件')
        when = timestamp()
        with self.write() as (db,published):
            self.require_entry(db,entry)
            if attachment:
                self.require_attachment(db,entry,attachment)
            for file in files:
                self.add_file(db,published,entry,file,when,attachment)
        return {'id': entry}

    def link_visit(self, data):
        entry = data.get('id')
        visit = data.get('visit')
        with self.write() as (db,_):
            self.require_entry(db,entry)
            self.visits.require_visit(db,visit)
            cursor = db.execute('INSERT OR IGNORE INTO study_visits VALUES (?,?)',(entry,visit))
            if cursor.rowcount:
                db.execute('UPDATE study_entries SET revision=revision+1 WHERE id=?',(entry,))
        return {'id': entry}

    def restore_version(self, data):
        entry = data.get('id')
        version = data.get('version')
        with self.write() as (db,_):
            self.require_entry(db,entry)
            row = db.execute('''SELECT a.id FROM study_attachments a JOIN study_versions v ON v.attachment=a.id
                WHERE a.entry=? AND v.id=? AND a.deleted_at IS NULL''',(entry,version)).fetchone()
            if not row:
                raise ValueError('该版本不属于本条资料')
            db.execute('UPDATE study_attachments SET current_version=? WHERE id=?',(version,row['id']))
        return {'id': entry}

    def set_deleted(self, data, deleted):
        entry = data.get('id')
        with self.write() as (db,_):
            self.require_entry(db,entry,active=False)
            db.execute('UPDATE study_entries SET deleted_at=?,revision=revision+1 WHERE id=?',
                       (timestamp() if deleted else None,entry))
        return {'id': entry}

    def set_attachment_deleted(self, data, deleted):
        entry = data.get('id')
        attachment = data.get('attachment')
        with self.write() as (db,_):
            self.require_entry(db,entry)
            row = self.require_attachment(db,entry,attachment,active=False)
            if bool(row['deleted_at'])!=deleted:
                db.execute('UPDATE study_attachments SET deleted_at=? WHERE id=?',
                           (timestamp() if deleted else None,attachment))
        return {'id':entry}

    def file(self, version, *, include_deleted=False):
        with self.db() as db:
            row = db.execute('''SELECT v.id,v.name,v.extension,v.size,a.deleted_at FROM study_versions v
                JOIN study_attachments a ON a.id=v.attachment WHERE v.id=?''',(version,)).fetchone()
            if not row or (row['deleted_at'] and not include_deleted):
                raise ValueError('文件不存在或已移入回收站')
            path = self.attachment_path(row['id'],row['extension'])
            if not path.is_file() or path.stat().st_size != row['size']:
                raise ValueError('库内附件已丢失或大小变更')
            return path, row['name'], row['extension']

    def photo_info(self, version):
        path, name, extension = self.file(version)
        if extension not in PREVIEW_IMAGE_EXTENSIONS:
            raise ValueError('此文件格式不支持图片预览')
        try:
            metadata = png_metadata(path,name) if extension == '.png' else inspect_image(path,name,formats=STUDY_IMAGE_FORMATS)
            kind, captured, source, (width, height) = metadata
        except OSError as error:
            raise ValueError('无法读取原图信息，请检查图片是否完整。') from error
        return {'original':name, 'extension':kind, 'size':path.stat().st_size, 'width':width, 'height':height,
                'captured':captured, 'time_source':source if captured else '未记录'}

    def start_office(self, version, *, editing):
        with self.write() as (db,_):
            row = db.execute('''SELECT v.id,v.name,v.extension,a.current_version,a.entry,e.deleted_at
                FROM study_versions v JOIN study_attachments a ON a.id=v.attachment
                JOIN study_entries e ON e.id=a.entry WHERE v.id=? AND a.deleted_at IS NULL''',(version,)).fetchone()
            if not row:
                raise ValueError('文件不存在或已移入回收站')
            key = 'view-'+version
            if editing:
                if row['deleted_at'] or row['current_version'] != version:
                    raise ValueError('请重新打开当前版本后再编辑')
                existing = db.execute("SELECT id FROM study_office_edits WHERE source=? AND state='editing'",
                                      (version,)).fetchone()
                if existing:
                    key = existing['id']
                else:
                    key = 'edit-'+uuid4().hex
                    db.execute('INSERT INTO study_office_edits(id,source) VALUES (?,?)',(key,version))
            return {**dict(row),'key':key}

    @staticmethod
    def require_office_edit(db, key):
        row = db.execute('SELECT * FROM study_office_edits WHERE id=?',(key,)).fetchone()
        if not row:
            raise ValueError('在线编辑记录不存在')
        return row

    def office_status(self, key):
        with self.db() as db:
            row = self.require_office_edit(db,key)
            return {'state':row['state'],'version':row['result']}

    def office_edit_source(self, key):
        with self.db() as db:
            source = self.require_office_edit(db,key)['source']
        return self.file(source,include_deleted=True)

    def complete_office(self, key, state, raw=None):
        with self.write() as (db,published):
            edit = self.require_office_edit(db,key)
            if edit['state'] != 'editing':
                return
            result = None
            if raw is not None:
                source = db.execute('''SELECT v.name,v.extension,v.attachment,a.entry,a.current_version,
                    e.deleted_at,a.deleted_at AS attachment_deleted_at
                    FROM study_versions v JOIN study_attachments a ON a.id=v.attachment
                    JOIN study_entries e ON e.id=a.entry WHERE v.id=?''',(edit['source'],)).fetchone()
                promote = (source['current_version']==edit['source'] and
                           not source['deleted_at'] and not source['attachment_deleted_at'])
                file = (source['name'],source['extension'],raw)
                result = self.add_file(db,published,source['entry'],file,timestamp(),source['attachment'],promote=promote)
                state = 'saved' if promote else 'history'
            db.execute('UPDATE study_office_edits SET state=?,result=? WHERE id=?',(state,result,key))
