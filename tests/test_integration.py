"""Offline end-to-end test. Synthetic images ONLY in a temporary project.
Run: python tests/test_integration.py
Optional: --legacy-fixture /path/to/real-v1.7.2-source (read-only; copied for tests).
"""
import argparse, base64, csv, io, json, re, shutil, subprocess, sys, tempfile, time, zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
from PIL import Image
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import requests

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
from core.image_helpers import IMAGE_META_FIELDS
from core.image_search import Candidate, REFERENCE_HOSTS, MEDIA_HOSTS, PublicSources, checked_url
from core import image_search

def pic(color,fmt='PNG'):
    b=io.BytesIO();Image.new('RGB',(120,80),color).save(b,fmt);return b.getvalue()

def mpo_picture():
    buf=io.BytesIO()
    image=Image.new('RGB',(120,80),'purple')
    image.save(buf,format='MPO',save_all=True,append_images=[Image.new('RGB',image.size,'yellow')])
    return buf.getvalue()

class FixtureSearchSources:
    reference_hosts=media_hosts=REFERENCE_HOSTS|MEDIA_HOSTS

    def __init__(self, extra_hosts=()):
        pass

    def close(self):
        pass

    def reference(self, url):
        checked_url(url,self.reference_hosts)
        return [],''

    def met(self, object_id):
        return []

    def details(self, url):
        if url=='https://zh.wikipedia.org/wiki/Test_object':
            return {'出土 / 发现时间':'1952年6月15日','出土地 / 发现地':'资料页记载出土地'}
        checked_url(url,self.reference_hosts)
        return {'图片名称':'馆藏中文图名','尺寸':'高 12 厘米','材质':'详情补填材质',
                '年代 / 制作时间':'资料记载年代'} if url.endswith('orange') else {}

    def find_details(self,term,language):
        assert (term,language)==('测试文物2','zh')
        return [{'url':'https://zh.wikipedia.org/wiki/Test_object','title':'测试档案','summary':'用于核对的文物条目'}]

    def commons(self, term, limit):
        if term=='测试文物1':
            time.sleep(1.5)
        elif term not in ('测试文物2','备用检索名'):
            return []
        return [
            Candidate('https://upload.wikimedia.org/yellow','https://commons.wikimedia.org/wiki/File:yellow',
                      'Wikimedia Commons','按名称检索的候选',{'图片名称':'Unrelated object'}),
            Candidate('https://upload.wikimedia.org/pink','https://commons.wikimedia.org/wiki/File:pink',
                      'Wikimedia Commons','按名称检索的候选',{'图片名称':term+' 缩略图'}),
        ]+[
            Candidate('https://upload.wikimedia.org/'+color,'https://commons.wikimedia.org/wiki/File:'+color,
                      '模拟开放来源','请核对归属',{'图片名称':color,'说明':term+' 来源图注',
                                              '馆藏机构':'来源馆藏','材质':'待核实材质','许可':'CC BY 4.0'})
            for color in ('cyan','purple','orange')
        ]

    def image(self, url):
        color=url.rsplit('/',1)[-1]
        if color=='pink':
            return pic(color)
        buf=io.BytesIO()
        Image.new('RGB',(960,640),color).save(buf,format='PNG')
        return buf.getvalue()

def verify_search_providers():
    assert image_search.candidate_title('测试文物 · 候选图 2','测试文物')=='测试文物'
    assert image_search.candidate_title('原始中文图名','测试文物')=='原始中文图名'
    assert image_search.candidate_title('Original photo','Artifact')=='Original photo'
    assert image_search.search_terms('普克亚纳礼仪建筑及出土器物',['huaca pucllana site museum'])[1]=='huaca pucllana'
    client=PublicSources()
    try:
        client.fetch=lambda url,*args: (
            url,'text/html; charset=UTF-8',b'<title>Maiz - Museo Larco</title>'
            b'<meta property="og:image" content="/object.webp"><meta property="og:description" content="Cultural object">'
            b'<main><table><tr><th>Material</th><td>Ceramica</td></tr></table>'
            b'<dl><dt>Dimensions</dt><dd>12 cm</dd><dt>Discovery date</dt><dd>1902</dd>'
            b'<dt>Notes</dt><dd>With broken rim</dd></dl>'
            b'<img src="/thumb.jpg" srcset="/thumb.jpg 300w, /angle.jpg 1024w" alt="Left view"><img src="/logo.png" alt="logo"></main>')
        pictures,title=client.reference('https://coleccion.museolarco.org/detail/7')
        assert title=='Maiz' and len(pictures)==2 and pictures[0].meta['说明']=='Cultural object'
        assert pictures[0].meta['材质']=='Ceramica' and client.details('https://coleccion.museolarco.org/detail/7')['尺寸']=='12 cm'
        assert pictures[0].meta['出土 / 发现时间']=='1902' and pictures[0].meta['备注']=='With broken rim'
        assert not client.details('https://www.chnmuseum.cn/news/')
        assert pictures[1].image_url=='https://coleccion.museolarco.org/angle.jpg'
        client.json=lambda url: {'query':{'pages':[{
            'title':'File:Artifact.jpg','index':1,
            'imageinfo':[{'url':'https://upload.wikimedia.org/artifact.jpg','mime':'image/jpeg',
                          'descriptionurl':'https://commons.wikimedia.org/wiki/File:Artifact.jpg',
                          'extmetadata':{'ImageDescription':{'value':'<p>Front view</p>'},
                                         'LicenseShortName':{'value':'CC BY 4.0'}}}],
        }]}}
        candidate,=client.commons('测试',3)
        assert candidate.meta['图片名称']=='Artifact' and candidate.meta['说明']=='Front view'
        assert candidate.meta['许可']=='CC BY 4.0' and candidate.source_url.endswith('/wiki/File:Artifact.jpg')
        def statement(value):
            return {'mainsnak':{'datavalue':{'value':value}}}
        linked={'M7':{'statements':{'P180':[statement({'id':'Q101'})]}},
                'Q101':{'labels':{'zh':{'value':'彩陶盆'}},'claims':{
                    'P217':[statement('物件 123')],'P186':[statement({'id':'Q102'})],
                    'P189':[statement({'id':'Q103'})],
                    'P575':[statement({'time':'+1952-06-15T00:00:00Z','precision':11})],
                    'P571':[statement({'time':'+0601-01-01T00:00:00Z','precision':7})],
                }}, 'Q102':{'labels':{'zh':{'value':'陶土'}}}, 'Q103':{'labels':{'zh':{'value':'遗址'}}}}
        def wiki_api(url):
            args=parse_qs(urlsplit(url).query)
            if 'list' in args:
                assert args['srsearch']==['彩陶']
                return {'query':{'search':[{'title':'彩陶 盆','snippet':'<span>陶器</span>图录'}]}}
            if 'pageprops' in args.get('prop',[]):
                assert args['titles']==['彩陶_盆']
                return {'query':{'pages':[{'pageprops':{'wikibase_item':'Q101'}}]}}
            return {'entities':{key:linked[key] for key in args['ids'][0].split('|')}}
        client.json=wiki_api
        fields={'图片名称':'彩陶盆','馆藏编号':'物件 123','材质':'陶土',
                '出土地 / 发现地':'遗址','出土 / 发现时间':'1952年6月15日',
                '文物详情页':'https://www.wikidata.org/wiki/Q101'}
        assert client.depicted_object(7)==fields
        match,=client.find_details('彩陶','zh')
        assert match['summary']=='陶器 图录' and client.details(match['url'])==fields
        linked['M7']['statements']['P180'].append(statement({'id':'Q103'}))
        assert not client.depicted_object(7)
        with patch.object(image_search,'ARTIFACT_SEARCH_SECONDS',0):
            pictures,notes=image_search.discover({'name':'测试文物2'},3,FixtureSearchSources(),None)
            assert not pictures and any('时间上限' in note for note in notes)
        try:
            checked_url('https://commons.wikimedia.org@127.0.0.1/test',client.media_hosts)
        except ValueError:
            pass
        else:
            raise AssertionError('不应允许伪装成可信域名的本机 URL')
    finally:
        client.close()

def package_zip(files):
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:
        for name,raw in files.items():z.writestr(name,raw)
    return base64.b64encode(b.getvalue()).decode()

def metadata_json(**values):
    return json.dumps({key:values.get(key,'') for key in IMAGE_META_FIELDS},ensure_ascii=False,indent=2).encode()

def fixture(old):
    old.mkdir();doc=Document();doc.add_heading('测试手册（模拟数据）',0);doc.add_heading('01 测试文明',2)
    records=[]
    for k in range(1,4):
        aid=f'AM{k:04d}';name=f'测试文物{k}';heading=f'01.{k}　{name}';p=doc.add_heading(heading,3)
        start=OxmlElement('w:bookmarkStart');start.set(qn('w:id'),str(k));start.set(qn('w:name'),aid)
        end=OxmlElement('w:bookmarkEnd');end.set(qn('w:id'),str(k));p._p.insert(1,start);p._p.insert(2,end)
        doc.add_paragraph('仅为程序测试的模拟案例。')
        records.append({'artifact_id':aid,'name':name,'heading':heading,'civilization':'测试文明','legacy_number':f'01.{k}','urls':[],'met_ids':[]})
        d=old/'manual_images'/(aid+'_'+name);d.mkdir(parents=True);(d/'artifact.json').write_text(json.dumps({'artifact_id':aid,'name':name},ensure_ascii=False),encoding='utf-8')
    doc.save(old/'原始手册.docx');(old/'manifest.json').write_text(json.dumps(records,ensure_ascii=False),encoding='utf-8')
    d=old/'manual_images/AM0001_测试文物1';(d/'01.jpg').write_bytes(pic('red','JPEG'));(d/'01.txt').write_text('图片来源：TEST\n许可：测试专用\n',encoding='utf-8');(old/'output/v17_render_cache').mkdir(parents=True);(old/'output/历史成果.txt').write_text('history');(old/'output/v17_render_cache/old.jpg').write_bytes(pic('red','JPEG'))
    with (old/'manual.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['永久ID','文物或遗址','文件路径']);w.writerow(['AM0001','测试文物1',str(d/'01.jpg')]);w.writerow(['AM0002','测试文物2','/external/sample.jpg'])
    return old/'原始手册.docx'

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--legacy-fixture',type=Path);ap.add_argument('--browser',action='store_true',help='额外测试真实浏览器；需要 playwright 与 Chromium');args=ap.parse_args()
    verify_search_providers()
    with tempfile.TemporaryDirectory(prefix='heritage-test-') as td:
        td=Path(td);app=td/'应用程序 with spaces';shutil.copytree(HERE,app,ignore=shutil.ignore_patterns('__pycache__','projects','deliverables','文博足迹','.git'))
        old=td/'旧项目';src_doc=fixture(old);before={p.relative_to(old):p.read_bytes() for p in old.rglob('*') if p.is_file()}
        def run(script,*params,ok=True):
            r=subprocess.run([sys.executable,str(app/script),*map(str,params)],cwd=td,text=True,capture_output=True,timeout=120)
            assert (r.returncode==0)==ok, r.stdout+r.stderr
            return r.stdout+r.stderr
        assert '1.9.0' in run('build.py','--version')
        run('migrate_project.py','--source',old,'--dry-run');assert not (app/'projects/ancient_america').exists()
        run('migrate_project.py','--source',old);p=app/'projects/ancient_america';assert (p/'documents/原始手册.docx').read_bytes()==src_doc.read_bytes();assert (p/'manifest.json').read_bytes()==(old/'manifest.json').read_bytes()
        assert all((old/k).read_bytes()==v for k,v in before.items());assert (p/'output/历史成果.txt').exists();assert (p/'cache/render/old.jpg').exists()
        rows=list(csv.DictReader((p/'manual.csv').open(encoding='utf-8-sig')));assert rows[0]['文件路径'].startswith('manual_images/') and rows[1]['文件路径']=='/external/sample.jpg'
        run('migrate_project.py','--source',old,ok=False);assert '正常 3 / 3' in run('build.py','--project','ancient_america','--check')
        run('build.py','--project','ancient_america','--offline','--prefix','测试');assert (p/'output/测试_图像补充版.docx').exists();assert (p/'output/测试_文物资源索引.xlsx').exists()
        run('build.py','--create-project','ancient_china','--name','中华文明（测试）','--id-prefix','CN');cn=app/'projects/ancient_china';cndoc=cn/'documents/手册.docx';d=Document(cndoc);d.add_heading('01 测试',2);d.add_heading('01.1　测试中国文物',3);d.save(cndoc)
        run('build.py','--project','ancient_china','--register','--heading','01.1　测试中国文物');assert 'CN0001' in run('build.py','--project','ancient_china','--check');assert 'ancient_china' in run('build.py','--list-projects')
        moved=td/'移动后的通用目录';app.rename(moved);app=moved;p=app/'projects/ancient_america';cn=app/'projects/ancient_china'
        assert '正常 3 / 3' in run('build.py','--project','ancient_america','--check');assert '正常 3 / 3' in run('build.py','--project-dir',p,'--check')
        # Original migrated project data is retained and all IDs stay unchanged.
        server_stub='import sys,runpy; import server; server.image_search.PublicSources=runpy.run_path(sys.argv.pop(1))["FixtureSearchSources"]; server.main()'
        proc=subprocess.Popen([sys.executable,'-c',server_stub,str(app/'tests/test_integration.py'),'--port','0','--no-browser'],cwd=app,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        try:
            url=proc.stdout.readline().strip();assert url.startswith('http://127.0.0.1:'),url
            ss=requests.Session();ss.trust_env=False
            page=ss.get(url,timeout=10);assert page.status_code==200 and page.headers.get('Cache-Control')=='no-store'
            assert 'V1.9.0' in page.text
            token=re.search(r"token='([^']+)'",page.text)[1];headers={'X-Heritage-Token':token,'Origin':url}
            def get(action,**params):
                return ss.get(url+'/api/'+action,params={'project':'ancient_america',**params},timeout=30)
            def post(route,ok=True,**data):
                r=ss.post(url+'/api/'+route,json={'project':'ancient_america',**data},headers=headers,timeout=30);assert (r.status_code==200)==ok, r.text;return r.json()
            def wait(j):
                for _ in range(240):
                    r=get('job',id=j).json()
                    if r['state']!='running':assert r['state']=='done',r;return r
                    time.sleep(.25)
                raise AssertionError('任务超时')
            def items(**kw):return get('items',**kw).json()['items']
            def first():return items()[0]
            assert len(get('projects').json())==2 and len(first()['photos'])==1
            fields=get('items').json()['image_fields'];assert [x['key'] for x in fields]==list(IMAGE_META_FIELDS) and '许可' not in [x['key'] for x in fields]
            assert len(items(project='ancient_china'))==1 and items(project='ancient_china')[0]['id']=='CN0001'
            aid='AM0001';f={'name':'test.png','data':base64.b64encode(pic('blue')).decode()}
            assert ss.post(url+'/api/upload',json={'project':'ancient_america','id':aid,'files':[f]}).status_code==403
            assert ss.get(url+'/api/photo',params={'project':'ancient_america','id':aid,'file':'../../manifest.json'}).status_code==400
            out=post('upload',id=aid,files=[f],meta={'图片来源':'TEST-2'});assert out[0]['new'] and out[0]['title']=='test';fn=out[0]['name'];assert len(first()['photos'])==2
            uploaded=next(x for x in first()['photos'] if x['name']==fn);assert uploaded['meta']['图片名称']=='test'
            batch=[{'name':'01_遗迹航拍图.png','data':base64.b64encode(pic('yellow')).decode()},{'name':'02-器型线描图.png','data':base64.b64encode(pic('purple')).decode()}]
            result=post('upload',id='AM0002',files=batch);assert [x['title'] for x in result]==['遗迹航拍图','器型线描图']
            second=items()[1];assert [x['meta']['图片名称'] for x in second['photos']]==['遗迹航拍图','器型线描图']
            for x in second['photos']:post('delete',id='AM0002',file=x['name'])
            assert not items()[1]['photos']
            fallback=post('upload',id='AM0002',files=[{'name':'01.png','data':base64.b64encode(pic('orange')).decode()}]);assert fallback[0]['title']=='测试文物2'
            post('delete',id='AM0002',file=fallback[0]['name']);assert not items()[1]['photos']
            post('info',id='AM0002',info={'collection':'人工确认馆藏','urls':[],'met_ids':[]})
            old_meta=json.loads(metadata_json(**{'图片名称':'旧版档案'}))
            del old_meta['备注']
            old_package=package_zip({'old.png':pic('cyan'),'old.json':json.dumps(old_meta).encode()})
            assert post('package-preview',id='AM0002',data=old_package)['images'][0]['title']=='旧版档案'
            package_data=package_zip({'01_遗址航拍图.png':pic('cyan'),'01_遗址航拍图.json':metadata_json(**{'图片名称':'遗址航拍图','图片来源':'测试资料包','说明':'遗址整体环境。\n\n第二段说明保留。','文物类型':'遗址','出土地 / 发现地':'测试遗址'}),'02_陶碗.png':pic('magenta'),'02_陶碗.json':metadata_json(**{'图片名称':'陶碗正面','文物类型':'陶碗','材质':'陶土'})})
            preview=post('package-preview',id='AM0002',data=package_data);assert [x['title'] for x in preview['images']]==['遗址航拍图','陶碗正面'] and preview['images'][0]['metadata_file']=='01_遗址航拍图.json'
            imported=post('package-import',id='AM0002',data=package_data);assert imported['new_images']==2 and imported['duplicates']==0
            second=items()[1];assert second['info']['collection']=='人工确认馆藏' and [x['meta']['图片名称'] for x in second['photos']]==['遗址航拍图','陶碗正面'] and second['photos'][0]['meta']['出土地 / 发现地']=='测试遗址' and second['photos'][0]['meta']['说明']=='遗址整体环境。\n\n第二段说明保留。' and second['photos'][1]['meta']['材质']=='陶土'
            for x in second['photos']:post('delete',id='AM0002',file=x['name'])
            assert not items()[1]['photos']
            selection_package=package_zip({
                f'{i:02d}.{ext}':data
                for i,color in enumerate(('cyan','magenta','orange'),1)
                for ext,data in (('png',pic(color)),('json',metadata_json(**{'图片名称':f'候选图片{i}'})))
            })
            preview=post('package-preview',id='AM0002',data=selection_package)['images']
            for candidate in preview:
                prefix,image_data=candidate['thumbnail'].split(',',1)
                assert prefix=='data:image/jpeg;base64'
                with Image.open(io.BytesIO(base64.b64decode(image_data))) as im:
                    assert im.format=='JPEG' and max(im.size)<=320
            assert not items()[1]['photos']
            prior=post('upload',id='AM0002',files=[
                {'name':f'{name}.png','data':base64.b64encode(pic(color)).decode()}
                for name,color in (('先删除','navy'),('原有图片','teal'))
            ])
            post('delete',id='AM0002',file=prior[0]['name'])
            for invalid in ([],['99.png'],['01.png','01.png']):
                post('package-import',ok=False,id='AM0002',data=selection_package,files=invalid)
            assert len(items()[1]['photos'])==1
            assert post('package-import',id='AM0002',data=selection_package,files=['03.png','01.png'])['new_images']==2
            photos=items()[1]['photos']
            assert [photo['meta']['图片名称'] for photo in photos]==['原有图片','候选图片3','候选图片1']
            wait(post('build',offline=True,prefix='资料包顺序')['job'])
            handbook=Document(p/'output/资料包顺序_图像补充版.docx')
            captions=[paragraph.text.split('  ',1)[-1] for paragraph in handbook.paragraphs if paragraph.text.startswith('图 01.2-')]
            assert captions==['原有图片','候选图片3','候选图片1'],captions
            for photo in photos:post('delete',id='AM0002',file=photo['name'])
            unsafe=package_zip({'01.png':pic('cyan'),'../01.json':metadata_json()});post('package-preview',ok=False,id='AM0002',data=unsafe)
            incomplete=package_zip({'01.png':pic('cyan'),'01.json':json.dumps({'图片名称':'缺字段'},ensure_ascii=False).encode()});post('package-preview',ok=False,id='AM0002',data=incomplete)
            mpo=mpo_picture()
            with Image.open(io.BytesIO(mpo)) as im:
                assert im.format=='MPO' and im.n_frames==2
            mpo_package=package_zip({'03_多图照片.jpg':mpo,'03_多图照片.json':metadata_json(**{'图片名称':'多图照片'})})
            assert post('package-preview',id='AM0002',data=mpo_package)['images'][0]['title']=='多图照片'
            assert post('package-import',id='AM0002',data=mpo_package)['new_images']==1
            mpo_file=items()[1]['photos'][0]['name']
            assert get('photo',id='AM0002',file=mpo_file).content==mpo
            assert get('photo',id='AM0002',file=mpo_file,thumb='1').headers['Content-Type']=='image/jpeg'
            post('delete',id='AM0002',file=mpo_file)
            unsupported=package_zip({'04_不支持.jpg':pic('red','GIF'),'04_不支持.json':metadata_json()})
            error=post('package-preview',ok=False,id='AM0002',data=unsupported)['error']
            assert '04_不支持.jpg' in error and 'GIF' in error, error
            assert post('upload',id=aid,files=[f])[0]['new']==False
            assert 'error' in post('upload',id=aid,files=[{'name':'bad.jpg','data':base64.b64encode(b'not an image').decode()}])[0]
            assert len(first()['photos'])==2
            post('order',id=aid,file=fn,delta=-1);assert first()['photos'][0]['name']==fn
            post('meta',id=aid,file=fn,meta={'图片名称':'局部细节图','图片来源':'核对测试','馆藏信息':'测试馆藏','说明':'局部纹饰细节。','文物类型':'陶器','制作者 / 创作者':'测试制作者','材质':'陶土','制作工艺':'手制、烧制','尺寸':'高 18 cm','保存状况':'基本完整','馆藏机构':'测试馆','馆藏地点 / 地址':'测试市测试路1号','馆藏编号':'TEST-001','出土地 / 发现地':'测试遗址一号探方','出土 / 发现时间':'1999年','发现 / 考古背景':'第三地层出土，由测试队发现。','流传与入藏信息':'2001年入藏测试馆。'});assert first()['photos'][0]['meta']['图片名称']=='局部细节图' and first()['photos'][0]['meta']['馆藏编号']=='TEST-001'
            assert get('photo',id=aid,file=fn,thumb='1').headers['Content-Type']=='image/jpeg'
            post('delete',id=aid,file=fn);assert len(first()['photos'])==1
            trash=get('trash',id=aid).json();assert trash;post('restore',id=aid,key=trash[0]['key'],file=fn);assert len(first()['photos'])==2
            # Replace original JPEG with PNG, retain stem/metadata, preserve original in trash.
            new=post('replace',id=aid,file='01.jpg',data=base64.b64encode(pic('green')).decode(),meta={'图片来源':'替换测试'})['name'];assert new=='01.png';assert len(first()['photos'])==2
            post('url',ok=False,id=aid,url='http://127.0.0.1:80/private',rights=True)
            post('info',id=aid,info={'civilization':'测试新分类','period':'测试期','collection':'测试馆','introduction':'这是一段用于生成手册的文物介绍。','urls':['https://example.invalid/test'],'met_ids':[],'notes':'TEST'})
            saved=first()['info'];assert saved['introduction']=='这是一段用于生成手册的文物介绍。' and saved['collection']=='测试馆'
            artifact=json.loads(next((p/'manual_images').glob('AM0001_*')).joinpath('artifact.json').read_text());assert artifact['collection']=='测试馆' and artifact['introduction']=='这是一段用于生成手册的文物介绍。'
            # Alternate Word source with intact bookmarks and re-numbered title.
            original=p/'documents/原始手册.docx';alt=p/'documents/另一个版本.docx';d=Document(original);h=next(x for x in d.paragraphs if x.style.name=='Heading 3');h.runs[0].text=h.runs[0].text.replace('01.1','88.1');d.save(alt)
            assert items(input='documents/另一个版本.docx')[0]['chapter']=='88.1';assert items()[0]['chapter']=='01.1'
            j=post('build',input='documents/另一个版本.docx',offline=True,prefix='网页测试',output='output/release',word='配图测试.docx')['job'];wait(j)
            output=p/'output/release';gen=Document(output/'配图测试.docx');caps=[x.text for x in gen.paragraphs if x.style.name=='Caption' and x.text.startswith('图 ')];assert len(caps)==2 and all(x.startswith('图 88.1-') and '来源' not in x for x in caps) and any('局部细节图' in x for x in caps),caps
            paragraphs=[x.text for x in gen.paragraphs];assert '这是一段用于生成手册的文物介绍。' in paragraphs and paragraphs.index('这是一段用于生成手册的文物介绍。')<paragraphs.index(caps[0])
            report=list(csv.DictReader((output/'网页测试_图片核对清单_v17.csv').open(encoding='utf-8-sig')));assert sum(x['状态']=='已嵌入' for x in report)==2
            assert zipfile.is_zipfile(output/'网页测试_文物图片及出处.zip');xlsx=output/'网页测试_文物资源索引.xlsx';html=(output/'网页测试_文物图鉴.html').read_text();assert xlsx.exists() and '出土地 / 发现地' in html and '测试遗址一号探方' in html
            with zipfile.ZipFile(xlsx) as z:assert '文物档案' in z.read('xl/workbook.xml').decode() and '图片档案' in z.read('xl/workbook.xml').decode() and '流传与入藏信息' in z.read('xl/sharedStrings.xml').decode()
            assert get('download',file='release/配图测试.docx').content==(output/'配图测试.docx').read_bytes();assert get('download',file='../manifest.json').status_code==400
            assert len(items(project='ancient_china')[0]['photos'])==0
            assert 'text/javascript' in ss.get(url+'/static/image-search.js',timeout=10).headers['Content-Type']
            assert ss.post(url+'/api/search-start',json={'ids':['AM0002']},timeout=10).status_code==403
            post('search-start',ok=False,ids=['AM9999'])
            post('search-start',ok=False,ids=['AM0002','AM0002'])
            post('search-start',ok=False,ids=['AM0002'],limit=11)
            def wait_search():
                for _ in range(80):
                    queue=get('search-queue').json()
                    if not queue['running']:
                        return {row['id']:row for row in queue['rows']}
                    time.sleep(.05)
                raise AssertionError('搜图任务超时')
            prior_names=[photo['name'] for photo in first()['photos']]
            post('search-start',ids=['AM0002','AM0001','AM0003'],limit=3)
            running=get('search-queue').json()
            assert running['batch_ids']==['AM0002','AM0001','AM0003'] and running['total']==3
            assert running['running'] and running['done']<running['total']
            assert [row['id'] for row in running['rows']]==running['batch_ids']
            queue=wait_search()
            final_progress=get('search-queue').json()
            assert final_progress['done']==final_progress['total']==3 and not final_progress['running']
            assert queue['AM0001']['state']=='review' and [photo['name'] for photo in first()['photos']]==prior_names
            assert queue['AM0002']['state']=='review' and queue['AM0002']['count']==3 and queue['AM0002']['pending']
            assert any('1 张缺少关联证据的图片、1 张低分辨率图片' in message
                       for message in queue['AM0002']['warnings'])
            assert queue['AM0003']['state']=='missing' and not items()[1]['photos']
            assert not get('search-queue',project='ancient_china').json()['rows']
            draft=get('search-draft',id='AM0002').json()
            one,two,three=draft['candidates']
            assert one['meta']['图片名称']=='测试文物2' and one['original_title']=='cyan'
            assert one['dimensions']==[960,640]
            assert three['meta']['图片名称']=='馆藏中文图名' and three['meta']['尺寸']=='高 12 厘米'
            assert three['thumbnail'].startswith('data:image/jpeg;base64,')
            assert get('search-photo',id='AM0002',revision=draft['revision'],file=two['id']).headers['Content-Type']=='image/jpeg'
            metadata=post('search-source-details',id='AM0002',revision=draft['revision'],candidate=three['id'],url=three['source'])
            assert metadata['fields']['尺寸']=='高 12 厘米'
            post('search-source-details',ok=False,id='AM0002',revision=draft['revision'],candidate=three['id'],url='https://127.0.0.1/private')
            params={'id':'AM0002','revision':draft['revision'],'candidate':three['id']}
            match,=post('search-find-details',keyword='测试文物2',**params)['results']
            discovered=post('search-source-details',url=match['url'],**params)['fields']
            assert discovered['出土 / 发现时间']=='1952年6月15日'
            # Emulate pending drafts that predate automatic metadata and title cleanup.
            for index in (1,2):
                path=p/'cache/image_search'/f'AM{index:04d}'/'draft.json'
                old=json.loads(path.read_text())
                orange=old['candidates'][-1]['meta']
                orange['图片名称']=f'测试文物{index} · 候选图 3'
                del orange['尺寸'],orange['年代 / 制作时间']
                path.write_text(json.dumps(old),encoding='utf-8')
            post('search-enrich')
            wait_search()
            progress=get('search-queue').json()
            assert progress['kind']=='enrich' and progress['fields_added']==4 and progress['titles_changed']==2
            refreshed=get('search-draft',id='AM0002').json()
            assert refreshed['revision']!=draft['revision']
            draft=refreshed
            one,two,three=draft['candidates']
            assert three['meta']['图片名称']=='馆藏中文图名' and three['meta']['尺寸']=='高 12 厘米'
            assert three['meta']['材质']=='待核实材质' and not items()[1]['photos']
            replacement=base64.b64encode(pic('darkgreen')).decode()
            assert post('search-replacement-preview',data=replacement)['preview'].startswith('data:image/jpeg;base64,')
            post('search-replacement-preview',ok=False,data=base64.b64encode(b'html').decode())
            post('search-review',ok=False,id='AM0002',revision='stale',action='accept',selected=[{'id':two['id']}])
            for invalid in ({'年代 / 制作时间':1880},{'许可':'人工覆盖'}):
                post('search-review',ok=False,id='AM0002',revision=draft['revision'],action='accept',
                     selected=[{'id':three['id'],'meta':invalid}])
            assert not items()[1]['photos']
            (Path(items()[1]['directory'])/'source.txt').write_text('材质：目录默认材质\n',encoding='utf-8')
            corrected={'图片名称':'经人工审核的第三张','说明':'人工修改第一段。\n\n第二段。',
                       '馆藏机构':'审核馆藏','材质':'','年代 / 制作时间':'西周',
                       '图片来源':'https://example.invalid/verified-source','出土地 / 发现地':'新补充的出土地',
                       '发现 / 考古背景':'出土记录第一段。\n\n第二段。','备注':'核对备注\n\n第二段',
                       '出土 / 发现时间':discovered['出土 / 发现时间']}
            saved=post('search-review',id='AM0002',revision=draft['revision'],action='accept',selected=[
                {'id':three['id'],'meta':corrected,'detail_url':match['url']},{'id':one['id']},
                {'id':two['id'],'meta':{'图片名称':'手动替换图'},'replacement':replacement},
            ])
            assert saved['new_images']==3 and wait_search()['AM0002']['state']=='imported'
            approved=items()[1]['photos']
            assert [photo['meta']['图片名称'] for photo in approved]==['经人工审核的第三张','测试文物2','手动替换图']
            assert all(approved[0]['meta'][field]==value for field,value in corrected.items())
            assert approved[0]['meta']['许可']=='CC BY 4.0'
            assert approved[0]['meta']['文物详情页']==match['url'] and approved[0]['meta']['原始图片标题']=='orange'
            assert approved[1]['meta']['馆藏机构']=='来源馆藏' and approved[1]['meta']['图片来源'].endswith('/wiki/File:cyan')
            assert '许可' not in approved[2]['meta'] and '图片来源' not in approved[2]['meta']
            assert get('photo',id='AM0002',file=approved[2]['name']).content==base64.b64decode(replacement)
            for photo in approved:post('delete',id='AM0002',file=photo['name'])
            existing_draft=get('search-draft',id='AM0001').json()
            candidate=existing_draft['candidates'][0]
            assert post('search-review',id='AM0001',revision=existing_draft['revision'],action='accept',selected=[
                {'id':candidate['id'],'title':'为已有文物补图'},
            ])['new_images']==1
            current=first()['photos']
            assert [photo['name'] for photo in current[:-1]]==prior_names
            assert current[-1]['meta']['图片名称']=='为已有文物补图'
            post('delete',id='AM0001',file=current[-1]['name'])
            post('search-start',ids=['AM0003'],limit=1,keyword='备用检索名')
            assert wait_search()['AM0003']['count']==1
            draft=get('search-draft',id='AM0003').json()
            post('search-review',id='AM0003',action='skip',revision=draft['revision'])
            assert wait_search()['AM0003']['state']=='skipped' and not items()[2]['photos']
            if args.browser:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as pw:
                    chromium=shutil.which('chromium') or shutil.which('google-chrome')
                    opts={'headless':True,'args':['--no-sandbox']}
                    if chromium:
                        opts['executable_path']=chromium
                    elif (sys.platform=='darwin' and not Path(pw.chromium.executable_path).is_file()
                          and Path('/Applications/Google Chrome.app').is_dir()):
                        opts['channel']='chrome'
                    browser=pw.chromium.launch(**opts);pg=browser.new_page(viewport={'width':1280,'height':900});errors=[];pg.on('pageerror',lambda e:errors.append(str(e)))
                    pg.goto(url);pg.get_by_role('heading',name='测试文物1',exact=True).wait_for(timeout=15000);pg.locator('#search').fill('测试文物2');pg.get_by_role('heading',name='测试文物2',exact=True).wait_for();pg.get_by_role('button',name='＋ 补充图片').click()
                    pg.locator('#files').set_input_files({
                        'name':'01_浏览器自动识别.png','mimeType':'image/png','buffer':pic('purple'),
                    })
                    assert pg.locator('[data-meta-key="图片名称"]').input_value()=='浏览器自动识别'
                    pg.locator('[data-meta-key="图片来源"]').fill('浏览器测试来源')
                    pg.locator('#saveEdit').click()
                    pg.locator('#edit').wait_for(state='hidden',timeout=10000)
                    pg.locator('article .status').filter(has_text='1 张').wait_for(timeout=10000)
                    captions=pg.locator('article figure figcaption > b')
                    captions.filter(has_text='浏览器自动识别').wait_for(timeout=10000)
                    pg.get_by_role('button',name='编辑信息').click()
                    pg.locator('[data-meta-key="图片名称"]').fill('保存后自动刷新名称')
                    pg.locator('#saveEdit').click()
                    pg.locator('#edit').wait_for(state='hidden',timeout=10000)
                    captions.filter(has_text='保存后自动刷新名称').wait_for(timeout=10000)
                    pg.locator('figure img').click()
                    preview=pg.locator('#preview')
                    preview.wait_for(state='visible')
                    preview.get_by_role('button',name='放大',exact=True).click()
                    assert preview.locator('#photoPercent').text_content()=='125%'
                    preview.get_by_role('button',name='向右旋转').click()
                    assert 'rotate(90deg)' in preview.locator('#zoomPhoto').get_attribute('style')
                    assert preview.locator('#photoPercent').text_content()=='125%'
                    preview.get_by_role('button',name='向左旋转').click()
                    assert 'rotate(0deg)' in preview.locator('#zoomPhoto').get_attribute('style')
                    preview.get_by_role('button',name='图片档案',exact=True).click()
                    preview.get_by_text('浏览器测试来源',exact=True).wait_for()
                    pg.locator('#closePreview').click()
                    assert not errors,errors
                    pg.locator('.project-menu-picker summary').click()
                    pg.locator('#project').select_option('ancient_china')
                    pg.locator('#search').fill('')
                    pg.get_by_role('heading',name='测试中国文物',exact=True).wait_for()
                    pg.locator('.appearance-menu summary').click()
                    pg.get_by_role('radio',name='原版暖白墨绿',exact=True).check()
                    assert pg.locator('html').get_attribute('data-appearance')=='classic'
                    pg.get_by_role('navigation',name='主要功能').get_by_role('link',name='文物图库').click()
                    pg.reload()
                    assert pg.locator('html').get_attribute('data-appearance')=='classic'
                    pg.locator('.appearance-menu summary').click()
                    title_sizes=[]
                    for slug,name in (('celadon','青瓷宋韵'),('catalog','典藏白'),('exhibition','深墨展厅')):
                        pg.get_by_role('radio',name=name,exact=True).check()
                        assert pg.locator('html').get_attribute('data-appearance')==slug
                        title_sizes.append(pg.locator('h1').evaluate("node => getComputedStyle(node).fontSize"))
                    assert len(set(title_sizes))==3,title_sizes
                    pg.keyboard.press('Escape')
                    assert not pg.locator('.appearance-menu').evaluate("menu => menu.open")
                    pg.reload()
                    assert pg.locator('html').get_attribute('data-appearance')=='exhibition'
                    post('study/save',theme='石峁',files=[
                        {'name':name,'data':base64.b64encode(pic(color)).decode()}
                        for name,color in [('城门.png','red'),('2026-11-05 135450.png','blue')]])
                    pg.goto(url+'/study')
                    pg.get_by_role('link',name='预览图片').first.click()
                    viewer=pg.locator('#studyViewer')
                    viewer.locator('#photoZoomIn').click()
                    viewer.get_by_role('button',name='图片详情').click()
                    panel=viewer.locator('#studyPhotoInfoPanel')
                    panel.get_by_text('城门.png',exact=True).wait_for()
                    assert viewer.locator('#photoPercent').text_content()=='125%'
                    stage=viewer.locator('#photoStage')
                    bounds=stage.bounding_box()
                    assert bounds['x']+bounds['width']<=panel.bounding_box()['x']+1
                    stage.click()
                    pg.mouse.move(bounds['x']+20,bounds['y']+20)
                    pg.mouse.down()
                    pg.mouse.move(bounds['x']+80,bounds['y']+60,steps=4)
                    pg.mouse.up()
                    assert viewer.is_visible()
                    pg.keyboard.press('ArrowRight')
                    panel.get_by_text('2026-11-05 13:54:50',exact=True).wait_for()
                    assert '城门.png' not in panel.inner_text()
                    viewer.locator('#zoomPhoto').wait_for()
                    stage.click(position={'x':10,'y':10})
                    viewer.wait_for(state='hidden')
                    assert not errors,errors
                    browser.close()
            print('PASS: 旧项目安全复制、路径移动、跨项目隔离、上传、去重、排序、出处、回收恢复、跨格式替换、书签/版本选择、Word/Excel/HTML/ZIP构建、输出下载、访问校验、批量搜图候选审核'+('、浏览器交互' if args.browser else ''))
        finally:proc.terminate();proc.wait(timeout=15)
        if args.legacy_fixture:
            legacy=args.legacy_fixture.resolve();new=td/'真实底表测试副本';run('migrate_project.py','--source',legacy,'--target',new)
            raw=json.loads((new/'manifest.json').read_text(encoding='utf-8-sig'))
            if not all(r.get('artifact_id') for r in raw):run('build.py','--project-dir',new,'--migrate')
            assert '正常 56 / 56' in run('build.py','--project-dir',new,'--check')
            d=next((new/'manual_images').glob('AM0003_*'));(d/'01.png').write_bytes(pic('orange'));run('build.py','--project-dir',new,'--offline','--prefix','验证')
            assert (new/'output/验证_图像补充版.docx').exists();print('PASS: 原始56条文物及手册迁移、书签核对和离线构建（测试副本）')

if __name__=='__main__':main()
