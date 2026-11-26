#!/usr/bin/env python3
"""V1.6: incremental, multi-image handbook builder (Python 3.12)."""
import argparse, csv, hashlib, json, re, time, zipfile
from pathlib import Path
from io import BytesIO
import requests
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
    HEIF_AVAILABLE = True
except ImportError:
    HEIF_AVAILABLE = False

def require_heif(raw):
    # HEIF is an ISO BMFF container; recognize common brands even with odd filenames.
    if not HEIF_AVAILABLE and raw[4:8] == b'ftyp' and any(b in raw[8:64] for b in (b'heic', b'heix', b'hevc', b'hevx', b'mif1', b'msf1')):
        raise ValueError("HEIC/HEIF 解码组件未安装，请执行 python -m pip install pillow-heif 后重启服务")

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.text.paragraph import Paragraph

BASE = Path(__file__).resolve().parent
PUBLIC = 'The Met Open Access / Public Domain'
EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff', '.bmp', '.heic', '.heif'}

def sha(data): return hashlib.sha256(data).hexdigest()
def norm_id(s):
    m = re.fullmatch(r'(\d+)\.(\d+)', str(s).strip())
    return f'{int(m[1]):02d}.{int(m[2])}' if m else str(s).strip()
def read_csv(path):
    if not path.exists(): return []
    with path.open(encoding='utf-8-sig', newline='') as f:
        return [{k:(v or '').strip() for k,v in r.items() if k} for r in csv.DictReader(f)]
def valid(path):
    try:
        with Image.open(path) as im: im.verify()
        with Image.open(path) as im: im.load()
        return True
    except (OSError, ValueError): return False

def checked_image(data, dest):
    tmp = dest.with_suffix('.tmp')
    try:
        with Image.open(BytesIO(data)) as im:
            im.load(); im = ImageOps.exif_transpose(im)
            if 'A' in im.getbands() or 'transparency' in im.info:
                rgba = im.convert('RGBA'); bg = Image.new('RGBA', rgba.size, 'white'); bg.alpha_composite(rgba); im = bg
            im.convert('RGB').save(tmp, 'JPEG', quality=95)
        tmp.replace(dest)
    finally: tmp.unlink(missing_ok=True)
    return dest

def metadata(path):
    """Plain text (first line URL or free text) or keyed Chinese/English fields."""
    if not path.exists(): return {}
    if path.is_symlink(): raise ValueError('图片出处文件不能是符号链接')
    aliases = {'来源':'图片来源','图片来源':'图片来源','source':'图片来源','url':'图片来源','馆藏':'馆藏信息','馆藏信息':'馆藏信息','collection':'馆藏信息','许可':'许可','版权':'许可','license':'许可','图片名称':'图片名称','图注名称':'图片名称','title':'图片名称','说明':'说明','caption':'说明','获取方式':'获取方式'}
    result = {}; extra = []
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#'): continue
        m = re.match(r'^([^:：]+)[:：]\s*(.*)$', line)
        if m and m[1].strip().lower() in aliases: result[aliases[m[1].strip().lower()]] = m[2]
        elif not result.get('图片来源'): result['图片来源'] = line
        else: extra.append(line)
    if extra: result['说明'] = '；'.join([result.get('说明',''), *extra]).strip('；')
    return result

def after(p):
    e = OxmlElement('w:p'); p._p.addnext(e); return Paragraph(e,p._parent)
