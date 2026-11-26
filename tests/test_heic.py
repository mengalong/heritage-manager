"""Run after installing requirements: python tests/test_heic.py."""
import io, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.image_helpers import HEIF_AVAILABLE, valid, checked_image
from server import validate_bytes
from PIL import Image
if not HEIF_AVAILABLE:
    raise SystemExit('未安装 pillow-heif；无法执行真实 HEIC 测试')
with tempfile.TemporaryDirectory() as t:
    p = Path(t) / 'IMG_8868.HEIC.heic'
    Image.new('RGB', (120,80), 'red').save(p, format='HEIF')
    raw=p.read_bytes()
    assert validate_bytes(raw)=='.heic'
    assert valid(p)
    out=checked_image(raw,Path(t)/'word.jpg')
    with Image.open(out) as im:
        assert im.format=='JPEG' and im.size==(120,80)
    assert p.read_bytes()==raw
print('PASS: HEIC 解码、上传校验、JPEG转换、原图保留')
