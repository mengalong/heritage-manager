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
IMAGE_FORMAT_EXTENSIONS = {
    'JPEG': '.jpg', 'MPO': '.jpg', 'PNG': '.png', 'WEBP': '.webp',
    'TIFF': '.tif', 'BMP': '.bmp', 'HEIF': '.heic', 'HEIC': '.heic',
}
EXTS = set(IMAGE_FORMAT_EXTENSIONS.values()) | {'.jpeg', '.mpo', '.tiff', '.heif'}
IMAGE_META_SCHEMA = (
    {'key':'图片名称','label':'图片名称（用于 Word 图注）','multiline':False,'placeholder':'如西墙壁画、人物局部'},
    {'key':'图片来源','label':'图片来源','multiline':False,'placeholder':'原始网址、出版物或拍摄者'},
    {'key':'馆藏信息','label':'馆藏信息（兼容旧资料）','multiline':False,'placeholder':'原有综合馆藏描述'},
    {'key':'说明','label':'图片说明','multiline':True,'placeholder':'客观描述画面内容及其与文物的关系'},
    {'key':'所属文明','label':'所属文明','multiline':False,'placeholder':''},
    {'key':'年代 / 制作时间','label':'年代 / 制作时间','multiline':False,'placeholder':''},
    {'key':'文物类型','label':'文物类型','multiline':False,'placeholder':'如壁画、陶器、石雕'},
    {'key':'制作者 / 创作者','label':'制作者 / 创作者','multiline':False,'placeholder':'未知请留空'},
    {'key':'材质','label':'材质','multiline':False,'placeholder':''},
    {'key':'制作工艺','label':'制作工艺','multiline':False,'placeholder':''},
    {'key':'尺寸','label':'尺寸','multiline':False,'placeholder':'如高 18 cm、宽 32 cm'},
    {'key':'保存状况','label':'保存状况','multiline':False,'placeholder':''},
    {'key':'馆藏机构','label':'馆藏机构','multiline':False,'placeholder':''},
    {'key':'馆藏地点 / 地址','label':'馆藏地点 / 地址','multiline':False,'placeholder':''},
    {'key':'馆藏编号','label':'馆藏编号','multiline':False,'placeholder':''},
    {'key':'出土地 / 发现地','label':'出土地 / 发现地','multiline':False,'placeholder':''},
    {'key':'出土 / 发现时间','label':'出土 / 发现时间','multiline':False,'placeholder':''},
    {'key':'发现 / 考古背景','label':'发现 / 考古背景','multiline':True,'placeholder':'遗址、探方、地层、发现者、坐标或发现方式'},
    {'key':'流传与入藏信息','label':'流传与入藏信息','multiline':True,'placeholder':'历次收藏、转让、捐赠或入藏经过'},
    {'key':'备注','label':'备注','multiline':True,'placeholder':'记录核对结果、资料差异或补充说明','package_optional':True},
)
IMAGE_META_FIELDS = tuple(x['key'] for x in IMAGE_META_SCHEMA)
PACKAGE_REQUIRED_FIELDS = tuple(x['key'] for x in IMAGE_META_SCHEMA if not x.get('package_optional'))
OPTIONAL_META_FIELDS = ('许可','获取方式','原始图片标题','文物详情页')
META_ALIASES = {k.casefold():k for k in (*IMAGE_META_FIELDS,*OPTIONAL_META_FIELDS)}
META_ALIASES.update({'来源':'图片来源','source':'图片来源','url':'图片来源','馆藏':'馆藏信息','collection':'馆藏信息','版权':'许可','license':'许可','图注名称':'图片名称','title':'图片名称','caption':'说明','年代':'年代 / 制作时间','时期':'年代 / 制作时间','创作者':'制作者 / 创作者','制作者':'制作者 / 创作者','馆藏地点':'馆藏地点 / 地址','收藏地址':'馆藏地点 / 地址','出土地':'出土地 / 发现地','发现地':'出土地 / 发现地','出土时间':'出土 / 发现时间','发现时间':'出土 / 发现时间','考古背景':'发现 / 考古背景','入藏信息':'流传与入藏信息'})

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

def parse_metadata_text(text,strict=False):
    """Parse keyed image metadata; strict mode requires the complete current schema."""
    result = {}; extra = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'): continue
        m = re.match(r'^([^:：]+)[:：]\s*(.*)$', line)
        alias=META_ALIASES.get(m[1].strip().casefold()) if m else None
        if alias:
            if strict and alias in result:raise ValueError('TXT字段重复：'+alias)
            result[alias]=m[2]
        elif strict:raise ValueError('TXT包含未知字段或无字段名内容：'+line[:80])
        elif not result.get('图片来源'): result['图片来源'] = line
        else: extra.append(line)
    if extra: result['说明'] = '；'.join([result.get('说明',''), *extra]).strip('；')
    if strict:
        missing=[k for k in PACKAGE_REQUIRED_FIELDS if k not in result]
        if missing:raise ValueError('TXT缺少字段：'+'、'.join(missing))
    return result

def metadata(path):
    """Read a legacy TXT sidecar or a JSON sidecar without flattening paragraphs."""
    if not path.exists(): return {}
    if path.is_symlink(): raise ValueError('图片出处文件不能是符号链接')
    if path.suffix.lower()=='.json':
        obj=json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(obj,dict):raise ValueError('图片JSON档案必须是对象')
        allowed={*IMAGE_META_FIELDS,*OPTIONAL_META_FIELDS}
        if any(k not in allowed for k in obj):raise ValueError('图片JSON档案包含未知字段')
        if any(not isinstance(v,str) for v in obj.values()):raise ValueError('图片JSON档案字段值必须是文本')
        return obj
    return parse_metadata_text(path.read_text(encoding='utf-8-sig'))

def after(p):
    e = OxmlElement('w:p'); p._p.addnext(e); return Paragraph(e,p._parent)
