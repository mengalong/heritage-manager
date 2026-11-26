"""Offline end-to-end test. Synthetic images ONLY in a temporary project.
Run: python tests/test_integration.py
Optional: --legacy-fixture /path/to/real-v1.7.2-source (read-only; copied for tests).
"""
import argparse, base64, csv, io, json, re, shutil, subprocess, sys, tempfile, time, zipfile
from pathlib import Path
from PIL import Image
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import requests

HERE=Path(__file__).resolve().parents[1]

def pic(color,fmt='PNG'):
    b=io.BytesIO();Image.new('RGB',(120,80),color).save(b,fmt);return b.getvalue()

def package_zip(manifest,files,extras=None):
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('heritage-package.json',json.dumps(manifest,ensure_ascii=False))
        for name,raw in files.items():z.writestr(name,raw)
        for name,raw in (extras or {}).items():z.writestr(name,raw)
    return base64.b64encode(b.getvalue()).decode()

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
    with tempfile.TemporaryDirectory(prefix='heritage-test-') as td:
        td=Path(td);app=td/'应用程序 with spaces';shutil.copytree(HERE,app,ignore=shutil.ignore_patterns('__pycache__','projects','.git'))
        old=td/'旧项目';src_doc=fixture(old);before={p.relative_to(old):p.read_bytes() for p in old.rglob('*') if p.is_file()}
        def run(script,*params,ok=True):
            r=subprocess.run([sys.executable,str(app/script),*map(str,params)],cwd=td,text=True,capture_output=True,timeout=120)
            assert (r.returncode==0)==ok, r.stdout+r.stderr
            return r.stdout+r.stderr
        assert '1.8.2' in run('build.py','--version')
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
        proc=subprocess.Popen([sys.executable,str(app/'server.py'),'--port','0','--no-browser'],cwd=td,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        try:
            url=proc.stdout.readline().strip();assert url.startswith('http://127.0.0.1:'),url
            ss=requests.Session();ss.trust_env=False
            page=ss.get(url,timeout=10);assert page.status_code==200 and page.headers.get('Cache-Control')=='no-store'
            token=re.search(r"token='([^']+)'",page.text)[1];headers={'X-Heritage-Token':token,'Origin':url}
            def get(action,**params):
                return ss.get(url+'/api/'+action,params={'project':'ancient_america',**params},timeout=30)
            def post(action,ok=True,**data):
                r=ss.post(url+'/api/'+action,json={'project':'ancient_america',**data},headers=headers,timeout=30);assert (r.status_code==200)==ok, r.text;return r.json()
            def wait(j):
                for _ in range(240):
                    r=get('job',id=j).json()
                    if r['state']!='running':assert r['state']=='done',r;return r
                    time.sleep(.25)
                raise AssertionError('任务超时')
            def items(**kw):return get('items',**kw).json()['items']
            def first():return items()[0]
            assert len(get('projects').json())==2 and len(first()['photos'])==1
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
            package_manifest={'schema_version':1,'artifact_id':'AM0002','artifact_name':'测试文物2','artifact':{'object_type':'陶碗','materials':'陶土','collection':'AI建议馆藏','findspot':'测试遗址','urls':['https://example.invalid/package'],'met_ids':[]},'images':[{'file':'images/01_遗址航拍图.png','title':'遗址航拍图','source':'测试资料包','description':'遗址整体环境。'},{'file':'images/02_陶碗.png','title':'陶碗正面','license':'测试专用'}]}
            package_data=package_zip(package_manifest,{'images/01_遗址航拍图.png':pic('cyan'),'images/02_陶碗.png':pic('magenta')})
            preview=post('package-preview',id='AM0002',data=package_data);assert preview['fields']['materials']=='陶土' and [x['title'] for x in preview['images']]==['遗址航拍图','陶碗正面']
            imported=post('package-import',id='AM0002',data=package_data,overwrite=False);assert imported['new_images']==2 and imported['duplicates']==0
            second=items()[1];assert second['info']['collection']=='人工确认馆藏' and second['info']['materials']=='陶土' and [x['meta']['图片名称'] for x in second['photos']]==['遗址航拍图','陶碗正面']
            for x in second['photos']:post('delete',id='AM0002',file=x['name'])
            assert not items()[1]['photos']
            unsafe=package_zip(package_manifest,{'images/01_遗址航拍图.png':pic('cyan'),'images/02_陶碗.png':pic('magenta')},{'../越界.txt':b'bad'});post('package-preview',ok=False,id='AM0002',data=unsafe)
            assert post('upload',id=aid,files=[f])[0]['new']==False
            assert 'error' in post('upload',id=aid,files=[{'name':'bad.jpg','data':base64.b64encode(b'not an image').decode()}])[0]
            assert len(first()['photos'])==2
            post('order',id=aid,file=fn,delta=-1);assert first()['photos'][0]['name']==fn
            post('meta',id=aid,file=fn,meta={'图片名称':'局部细节图','图片来源':'核对测试','馆藏信息':'测试馆藏'});assert first()['photos'][0]['meta']['图片名称']=='局部细节图'
            assert get('photo',id=aid,file=fn,thumb='1').headers['Content-Type']=='image/jpeg'
            post('delete',id=aid,file=fn);assert len(first()['photos'])==1
            trash=get('trash',id=aid).json();assert trash;post('restore',id=aid,key=trash[0]['key'],file=fn);assert len(first()['photos'])==2
            # Replace original JPEG with PNG, retain stem/metadata, preserve original in trash.
            new=post('replace',id=aid,file='01.jpg',data=base64.b64encode(pic('green')).decode(),meta={'图片来源':'替换测试'})['name'];assert new=='01.png';assert len(first()['photos'])==2
            post('url',ok=False,id=aid,url='http://127.0.0.1:80/private',rights=True)
            post('info',id=aid,info={'civilization':'测试新分类','period':'测试期','object_type':'陶器','creator':'测试制作者','materials':'陶土','techniques':'手制、烧制','dimensions':'高 18 cm','condition':'基本完整','collection':'测试馆','collection_location':'测试市测试路1号','accession_number':'TEST-001','findspot':'测试遗址一号探方','discovery_date':'1999年','discovery_context':'第三地层出土，由测试队发现。','provenance':'2001年入藏测试馆。','introduction':'这是一段用于生成手册的文物介绍。','urls':['https://example.invalid/test'],'met_ids':[],'notes':'TEST'})
            saved=first()['info'];assert saved['introduction']=='这是一段用于生成手册的文物介绍。' and saved['findspot']=='测试遗址一号探方' and saved['accession_number']=='TEST-001'
            artifact=json.loads(next((p/'manual_images').glob('AM0001_*')).joinpath('artifact.json').read_text());assert artifact['materials']=='陶土' and artifact['provenance']=='2001年入藏测试馆。'
            # Alternate Word source with intact bookmarks and re-numbered title.
            original=p/'documents/原始手册.docx';alt=p/'documents/另一个版本.docx';d=Document(original);h=next(x for x in d.paragraphs if x.style.name=='Heading 3');h.runs[0].text=h.runs[0].text.replace('01.1','88.1');d.save(alt)
            assert items(input='documents/另一个版本.docx')[0]['chapter']=='88.1';assert items()[0]['chapter']=='01.1'
            j=post('build',input='documents/另一个版本.docx',offline=True,prefix='网页测试',output='output/release',word='配图测试.docx')['job'];wait(j)
            output=p/'output/release';gen=Document(output/'配图测试.docx');caps=[x.text for x in gen.paragraphs if x.style.name=='Caption' and x.text.startswith('图 ')];assert len(caps)==2 and all(x.startswith('图 88.1-') and '来源' not in x for x in caps) and any('局部细节图' in x for x in caps),caps
            paragraphs=[x.text for x in gen.paragraphs];assert '这是一段用于生成手册的文物介绍。' in paragraphs and paragraphs.index('这是一段用于生成手册的文物介绍。')<paragraphs.index(caps[0])
            report=list(csv.DictReader((output/'网页测试_图片核对清单_v17.csv').open(encoding='utf-8-sig')));assert sum(x['状态']=='已嵌入' for x in report)==2
            assert zipfile.is_zipfile(output/'网页测试_文物图片及出处.zip');xlsx=output/'网页测试_文物资源索引.xlsx';html=(output/'网页测试_文物图鉴.html').read_text();assert xlsx.exists() and '出土地 / 发现地' in html and '测试遗址一号探方' in html
            with zipfile.ZipFile(xlsx) as z:assert '文物档案' in z.read('xl/workbook.xml').decode() and '流传与入藏信息' in z.read('xl/sharedStrings.xml').decode()
            assert get('download',file='release/配图测试.docx').content==(output/'配图测试.docx').read_bytes();assert get('download',file='../manifest.json').status_code==400
            assert len(items(project='ancient_china')[0]['photos'])==0
            if args.browser:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as pw:
                    chromium=shutil.which('chromium') or shutil.which('google-chrome');opts={'headless':True,'args':['--no-sandbox']}
                    if chromium:opts['executable_path']=chromium
                    browser=pw.chromium.launch(**opts);pg=browser.new_page(viewport={'width':1280,'height':900});errors=[];pg.on('pageerror',lambda e:errors.append(str(e)))
                    pg.goto(url);pg.get_by_role('heading',name='测试文物1',exact=True).wait_for(timeout=15000);pg.locator('#search').fill('测试文物2');pg.get_by_role('heading',name='测试文物2',exact=True).wait_for();pg.get_by_role('button',name='＋ 补充图片').click()
                    pg.locator('#files').set_input_files({'name':'01_浏览器自动识别.png','mimeType':'image/png','buffer':pic('purple')});assert pg.locator('#photoTitle').input_value()=='浏览器自动识别';pg.locator('#source').fill('浏览器测试来源');pg.locator('#saveEdit').click();pg.locator('#edit').wait_for(state='hidden',timeout=10000);pg.wait_for_function("document.querySelector('article .status').textContent.includes('1 张')");pg.get_by_text('浏览器自动识别',exact=True).wait_for(timeout=10000)
                    pg.get_by_role('button',name='编辑信息').click();pg.locator('#photoTitle').fill('保存后自动刷新名称');pg.locator('#saveEdit').click();pg.locator('#edit').wait_for(state='hidden',timeout=10000);pg.get_by_text('保存后自动刷新名称',exact=True).wait_for(timeout=10000);assert not errors,errors
                    pg.locator('#project').select_option('ancient_china');pg.locator('#search').fill('');pg.get_by_role('heading',name='测试中国文物',exact=True).wait_for();assert not errors,errors;browser.close()
            print('PASS: 旧项目安全复制、路径移动、跨项目隔离、上传、去重、排序、出处、回收恢复、跨格式替换、书签/版本选择、Word/Excel/HTML/ZIP构建、输出下载、访问校验'+('、浏览器交互' if args.browser else ''))
        finally:proc.terminate();proc.wait(timeout=15)
        if args.legacy_fixture:
            legacy=args.legacy_fixture.resolve();new=td/'真实底表测试副本';run('migrate_project.py','--source',legacy,'--target',new)
            raw=json.loads((new/'manifest.json').read_text(encoding='utf-8-sig'))
            if not all(r.get('artifact_id') for r in raw):run('build.py','--project-dir',new,'--migrate')
            assert '正常 56 / 56' in run('build.py','--project-dir',new,'--check')
            d=next((new/'manual_images').glob('AM0003_*'));(d/'01.png').write_bytes(pic('orange'));run('build.py','--project-dir',new,'--offline','--prefix','验证')
            assert (new/'output/验证_图像补充版.docx').exists();print('PASS: 原始56条文物及手册迁移、书签核对和离线构建（测试副本）')

if __name__=='__main__':main()
