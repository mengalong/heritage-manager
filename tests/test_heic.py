"""Run after installing requirements: python tests/test_heic.py."""
import hashlib
import io
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.image_helpers import HEIF_AVAILABLE, valid, checked_image
from core.museum_visits import HEIC_JPEG_DIR, VisitLibrary
from server import validate_bytes, workshop_jpeg, workshop_photo_valid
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

    root = Path(t)
    source = root / '参观照片'
    source.mkdir()
    heic = source / '展签.HEIC'
    exif = Image.Exif()
    exif[36867] = '2026:11:05 13:54:43'
    Image.new('RGB',(3000,1500),'green').save(heic,format='HEIF',exif=exif)
    Image.new('RGB',(180,120),'blue').save(source/'文物.jpg')
    raw_heic = heic.read_bytes()
    library = VisitLibrary(root/'文博足迹')
    token = library.scan(source)['token']
    cache = library.root / HEIC_JPEG_DIR / (hashlib.sha256(raw_heic).hexdigest()+'.jpg')

    def import_visit(exhibition):
        visit = library.save_visit({'venue':'测试馆','exhibition':exhibition,'date':'2026-11-05'})['id']
        library.start_import({'visit':visit,'token':token,'files':[0,1],'auto_analysis':False})
        for _ in range(200):
            batch, = library.imports(visit)
            if batch['state']=='done':
                return visit,batch
            time.sleep(.025)
        raise AssertionError('参观照片导入超时')

    visit,batch = import_visit('通史展')
    assert all(row['state']=='imported' and not row['error'] for row in batch['files'])
    with Image.open(cache) as preview:
        assert preview.format=='JPEG' and preview.size==(2600,1300)
    photos = {photo['original']:photo for photo in library.detail(visit)['photos']}
    picked = [photo['id'] for photo in photos.values()]
    assert photos['展签.HEIC']['captured']=='2026-11-05T13:54:43'
    original,extension = library.photo_path(photos['展签.HEIC']['id'])
    assert extension=='.heic' and original.read_bytes()==raw_heic and heic.read_bytes()==raw_heic
    ready_at = cache.stat().st_mtime_ns
    preview_id=photos['展签.HEIC']['id']
    with patch.object(library,'jpeg',side_effect=AssertionError('预览应读取已缓存的 JPEG')):
        assert library.heic_preview(preview_id,original)==cache.read_bytes()
    job = library.create_doubao_job({'visit':visit,'photos':picked})
    inputs = {photo['original']:Path(photo['path']) for photo in job['photos']}
    assert inputs['展签.HEIC']==cache and inputs['文物.jpg'].is_relative_to(library.root/'原图')
    assert {Path(folder['path']) for folder in job['input_directories']}=={cache.parent,library.root/'原图'}
    assert str(cache) in job['prompt'] and str(original) not in job['prompt']
    assert cache.stat().st_mtime_ns==ready_at
    _,batch = import_visit('重用原图')
    assert all(row['state']=='reused' and not row['error'] for row in batch['files'])
    assert list(cache.parent.iterdir())==[cache] and cache.stat().st_mtime_ns==ready_at
    cache.unlink()
    with patch.object(library,'heic_jpeg',side_effect=OSError('测试缓存写入失败')):
        _,batch = import_visit('缓存失败')
        row = next(row for row in batch['files'] if row['name']=='展签.HEIC')
        assert row['state']=='reused' and 'JPEG 准备失败' in row['error']
        assert original.read_bytes()==raw_heic
    legacy_job = library.create_doubao_job({'visit':visit,'photos':[photos['展签.HEIC']['id']]})
    assert cache.is_file() and legacy_job['photos'][0]['path']==str(cache)
    assert legacy_job['input_directories']==[{'path':str(cache.parent),'kind':'JPEG 处理图'}]
    expected=cache.read_bytes()
    cache.unlink()
    with patch.object(library,'write_jpeg_cache',side_effect=OSError('测试缓存只读')):
        assert library.heic_preview(preview_id,original)==expected and not cache.exists()
    assert library.heic_preview(preview_id,original)==expected and cache.read_bytes()==expected
    with patch.object(library,'jpeg',wraps=library.jpeg) as convert:
        for large, size in [(False,(420,210)),(True,(840,420))]:
            thumbnail=library.thumbnail(preview_id,original,large=large)
            assert convert.call_args.args==(cache,)
            with Image.open(io.BytesIO(thumbnail)) as image:
                assert image.format=='JPEG' and image.size==size
            convert.reset_mock()
            assert library.thumbnail(preview_id,original,large=large)==thumbnail
            convert.assert_not_called()
    (library.root/'缩略图缓存'/(cache.stem+'.jpg')).unlink()
    cache.write_bytes(b'broken JPEG')
    with patch.object(library,'jpeg',wraps=library.jpeg) as convert:
        library.thumbnail(preview_id,original)
        assert [call.args[0] for call in convert.call_args_list]==[cache,original]

    assert workshop_photo_valid(heic)
    with patch('server.valid',side_effect=AssertionError('原图未变时应复用校验结果')):
        assert workshop_photo_valid(heic)
    large=workshop_jpeg(heic,False)
    with patch.object(Image,'open',wraps=Image.open) as open_image:
        thumbnail=workshop_jpeg(heic,True)
        assert open_image.call_count==1 and open_image.call_args.args[0].getvalue()==large
        open_image.reset_mock()
        assert workshop_jpeg(heic,True)==thumbnail
        open_image.assert_not_called()
    replacement=heic.with_name('replacement.heic')
    Image.new('RGB',(180,120),'blue').save(replacement,format='HEIF')
    replacement.replace(heic)
    with Image.open(io.BytesIO(workshop_jpeg(heic,True))) as image:
        assert image.size==(180,120)
    heic.write_bytes(b'broken HEIC')
    assert not workshop_photo_valid(heic)
print('PASS: HEIC 导入准备 JPEG、原图和拍摄时间保留、任务复用与缺失恢复')
