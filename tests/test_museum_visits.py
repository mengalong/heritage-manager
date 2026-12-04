"""Isolated HTTP acceptance for visit import, review, search and handbook transfer."""
import io
import json
import re
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
from PIL import Image
from docx import Document

APP=Path(__file__).resolve().parents[1]


def image(path,color,exif=None):
    with Image.new('RGB',(180,120),color) as picture:
        out=io.BytesIO()
        picture.save(out,'PNG',exif=exif)
        path.write_bytes(out.getvalue())


def main():
    with tempfile.TemporaryDirectory(prefix='visits-test-') as work:
        root=Path(work)
        app=root/'应用程序'
        shutil.copytree(APP,app,ignore=shutil.ignore_patterns(
            '__pycache__','projects','deliverables','文博足迹','.git'))
        legacy=root/'旧项目'
        runpy.run_path(str(APP/'tests/test_integration.py'))['fixture'](legacy)
        subprocess.run([sys.executable,str(app/'migrate_project.py'),'--source',str(legacy)],
                       cwd=app,check=True,capture_output=True)
        source=root/'样片'
        source.mkdir()
        exif=Image.Exif()
        exif[36867]='2026:11:05 13:54:43'
        image(source/'01 展签.png','orange',exif)
        image(source/'2026-11-05 135450.png','green')
        image(source/'补充图.png','blue')
        image(source/'改动图.png','white')
        vision=root/'vision-fixture'
        vision.write_text('#!/bin/sh\ncat >/dev/null\nprintf \'%s\\n\' \'{"index":0,"text":"测试铜罍\\n北魏\\n器物测试说明","confidence":0.99}\'\n',
                          encoding='utf8')
        vision.chmod(0o755)
        script="""import server, sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from core import image_search
folder=Path(sys.argv.pop(1))
vision=Path(sys.argv.pop(1))
server.VISITS.choose=lambda:server.VISITS.scan(folder)
analyse=server.VISITS.analyse
def fixture_analysis(data,automatic=False):
    if automatic:
        with server.VISITS.db() as db:
            if server.VISITS.require_visit(db,data['visit'])['venue']!='联网验收馆':
                return {'ok':True}
    return analyse(data,automatic)
server.VISITS.analyse=fixture_analysis
server.VISITS.mac_tool=lambda:vision
class FixtureSources(image_search.PublicSources):
    def json(self,url):
        params=parse_qs(urlsplit(url).query)
        if params.get('list')==['search']:
            return {'query':{'search':[{'title':params['srsearch'][0],'snippet':'检索候选摘要'}]}}
        return {'query':{'pages':[{'title':params['titles'][0],'extract':'已读取的百科摘要'}]}}
    def fetch(self,url,hosts,limit,accept):
        image_search.checked_url(url,hosts)
        html='<title>测试铜罍 · 馆藏</title><main><table><tr><th>说明</th><td>馆方藏品资料</td></tr></table></main>'
        return url,'text/html',html.encode()
server.image_search.PublicSources=FixtureSources
server.main()
"""
        proc=subprocess.Popen([sys.executable,'-c',script,str(source),str(vision),'--port','0','--no-browser'],
                              cwd=app,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        try:
            url=proc.stdout.readline().strip()
            assert url.startswith('http://127.0.0.1:')
            ss=requests.Session()
            ss.trust_env=False
            page=ss.get(url+'/visits',timeout=10)
            token=re.search(r"heritageToken='([^']+)'",page.text)[1]
            headers={'X-Heritage-Token':token,'Origin':url}

            def get(name,**params):
                reply=ss.get(url+'/api/visits/'+name,params=params,timeout=15)
                reply.raise_for_status()
                return reply.json()

            def post(action,ok=True,**body):
                reply=ss.post(url+'/api/visits/'+action,json=body,headers=headers,timeout=15)
                assert (reply.status_code==200)==ok,reply.text
                return reply.json()

            def imported(vid):
                for _ in range(200):
                    current=get('imports',id=vid)[0]
                    if current['state'] not in ('queued','running'):
                        return current
                    time.sleep(.05)
                raise AssertionError('导入超时')

            assert get('list')==[]
            assert ss.post(url+'/api/visits/choose',json={},timeout=5).status_code==403
            vid=post('save-visit',venue='首都博物馆',date='2026-11-05',exhibition='通史展')['id']
            other=post('save-visit',venue='首都博物馆',date='2026-11-05',exhibition='玛雅展')['id']
            files=post('choose')
            by_name={row['name']:row for row in files['files']}
            assert by_name['01 展签.png']['time_source']=='EXIF',by_name
            assert by_name['2026-11-05 135450.png']['time_source']=='文件名'
            assert by_name['补充图.png']['time_source']=='导入顺序'
            image(source/'改动图.png','red')
            post('import',visit=vid,token=files['token'],files=[row['id'] for row in files['files']])
            batch=imported(vid)
            assert [item['state'] for item in batch['files']].count('imported')==3,batch
            assert any('预览后发生变更' in item['error'] for item in batch['files'])
            detail=get('detail',id=vid)
            first,second,third=[item['id'] for item in detail['photos']]
            photo=ss.get(url+'/api/visits/photo',params={'id':second,'thumb':1},timeout=5)
            assert photo.headers['Content-Type']=='image/jpeg'
            assert len(list((app/'文博足迹'/'缩略图缓存').glob('*.jpg')))==1
            post('import',visit=other,token=files['token'],files=[0,1])
            prior=imported(other)
            assert [item['state'] for item in prior['files']]==['reused','reused']
            with sqlite3.connect(app/'文博足迹'/'档案.sqlite3') as db:
                db.execute("UPDATE imports SET state='running' WHERE id=?",(prior['id'],))
                db.execute("UPDATE import_files SET state='pending' WHERE job=? AND position=1",(prior['id'],))
            assert get('imports',id=other)[0]['state']=='interrupted'
            post('resume',job=prior['id'],auto_analysis=False)
            resumed=imported(other)
            assert [item['state'] for item in resumed['files']]==['reused','reused']
            assert resumed['auto_analysis']==0
            assert len(get('detail',id=other)['photos'])==2
            assert len(list((app/'文博足迹'/'原图').rglob('*.png')))==3
            assert all(path.is_file() for path in source.iterdir())
            draft=post('save-groups',visit=vid,revision=0,groups=[
                {'id':'group-a','name':'测试鼎','photos':[first,second],'anchor':first},
                {'id':'group-b','name':'测试陶盆','photos':[third],'fields':{'period':'北魏'}},
            ])
            assert draft['revision']==1
            assert get('catalog')['saved_periods']=={'':['北魏']}
            post('save-groups',ok=False,visit=vid,revision=0,groups=[])
            aid=post('confirm',visit=vid,group='group-a',revision=1,fields={
                'name':'测试鼎','scheme':'中国通史','period':'西周','phase':'早期','kind':'鼎',
                'material':'青铜','description':'展签核对说明'})['id']
            archived='artifact:'+aid
            pending='draft:group-b'

            def move(source,target,pid=third,ok=True,detail=None,extra=()):
                detail=detail if detail is not None else get('detail',id=vid)
                return post('move-photos',ok=ok,visit=vid,**detail['draft'],target=target,
                            moves=[{'photo':pid,'source':source},*extra])

            state=move(pending,archived)
            assert state['draft']['groups'][0]['photos']==[]
            assert next(photo for photo in get('detail',id=vid)['photos'] if photo['id']==third)['artifacts']==[aid]
            move(archived,pending,ok=False,detail=detail)
            state=move(archived,pending)
            pottery=post('confirm',visit=vid,group='group-b',revision=state['draft']['revision'],fields={
                'name':'测试陶盆','period':'北魏','culture':'仰韶文化','arch_type':'半坡类型','material':'陶'})['id']
            assert get('catalog',period='西周')['saved_periods']=={'中国通史':['西周'],'':['北魏']}
            assert 'venue' not in get('catalog')['options']
            assert [x['id'] for x in get('catalog',period='西周',kind='鼎',material='青铜')['items']]==[aid]
            assert [x['id'] for x in get('catalog',culture='仰韶文化',arch_type='半坡类型',material='陶')['items']]==[pottery]
            assert not get('catalog',period='西周',material='陶')['items']
            post('set-links',ok=False,photo=second,artifacts=[aid,pottery])
            revisited=get('detail',id=other)
            repeat=revisited['photos'][0]['id']
            revisit_draft=post('save-groups',visit=other,revision=revisited['draft']['revision'],groups=[
                {'id':'revisit-a','name':'测试鼎','photos':[repeat]},
            ])
            original=get('artifact',id=aid)
            merge_request={'visit':other,'group':'revisit-a','revision':revisit_draft['revision'],'artifact':aid,
                           'fields':{'name':'测试鼎','dimensions':'口径 14 厘米','description':'本次其他说明'}}
            post('confirm',ok=False,**merge_request,merge={'fields':['dimensions'],'updated_at':'stale'})
            assert get('detail',id=other)['draft']['groups'][0]['photos']==[repeat]
            assert get('artifact',id=aid)==original
            post('confirm',ok=False,**merge_request,merge={
                'fields':['material'],'updated_at':original['artifact']['updated_at'],
            })
            assert post('confirm',**merge_request,merge={
                'fields':['dimensions'],'updated_at':original['artifact']['updated_at'],
            })['id']==aid
            merged=get('artifact',id=aid)
            assert merged['artifact']['dimensions']=='口径 14 厘米'
            assert merged['artifact']['description']=='展签核对说明'
            assert merged['artifact']['material']=='青铜'
            assert len(get('artifact',id=aid)['records'])==2
            assert {visit['id'] for visit in merged['artifact']['linked_visits']}=={vid,other}
            post('save-artifact',id=aid,fields={'dimensions':'口径 14.2 厘米'})
            for visit in (vid,other):
                shared=next(row for row in get('detail',id=visit)['artifacts'] if row['id']==aid)
                assert shared['dimensions']=='口径 14.2 厘米'
            post('save-photo',id=first,role='展签')
            post('save-photo',id=repeat,role='全景（含展签）')
            gallery=next(row for row in get('catalog',kind='鼎')['items'] if row['id']==aid)
            assert gallery['cover']==repeat and gallery['photo_count']==3 and not gallery['only_labels']
            assert gallery['latest_visit_date']==max(entry['visit']['date'] for entry in get('artifact',id=aid)['records'])
            pottery_group='artifact:'+pottery
            post('set-links',photo=second,artifacts=[pottery])
            before=get('detail',id=vid)
            assert next(photo for photo in before['photos'] if photo['id']==second)['artifacts']==[pottery]
            move(pottery_group,archived,ok=False,extra=[{'photo':repeat,'source':archived}])
            assert get('detail',id=vid)==before
            state=move(pottery_group,archived,pid=second)
            assert next(photo for photo in state['photos'] if photo['id']==second)['artifacts']==[aid]
            state=move(pottery_group,'ungrouped')
            assert pottery in {artifact['id'] for artifact in state['artifacts']}
            assert not any(pottery in photo['artifacts'] for photo in state['photos'])
            state=move('ungrouped',pottery_group)
            assert next(photo for photo in state['photos'] if photo['id']==third)['artifacts']==[pottery]
            # Move the photo out of its archive before it can join a draft.
            post('set-links',photo=second,artifacts=[pottery])
            before=get('detail',id=vid)
            before['draft']['groups'].append({'id':'group-c','name':'待核对'})
            post('save-groups',ok=False,visit=vid,revision=before['draft']['revision'],
                 groups=[{'id':'group-c','name':'待核对','photos':[second]}])
            state=move(pottery_group,'draft:group-c',pid=second,detail=before)
            assert not next(photo for photo in state['photos'] if photo['id']==second)['artifacts']
            assert state['draft']['groups'][0]['photos']==[second]
            state=move('draft:group-c',archived,pid=second)
            assert state['draft']['groups'][0]['photos']==[]
            post('set-links',photo=second,artifacts=[pottery])
            post('set-links',photo=repeat,artifacts=[pottery])
            before=get('detail',id=vid)
            post('unarchive-group',ok=False,visit=vid,artifact=pottery,revision=0,groups=[])
            conflicting=[*before['draft']['groups'],{'id':'already-pending','name':'待确认','photos':[third]}]
            post('unarchive-group',ok=False,visit=vid,artifact=pottery,
                 revision=before['draft']['revision'],groups=conflicting)
            assert get('detail',id=vid)==before
            returned=post('unarchive-group',visit=vid,artifact=pottery,**before['draft'])
            pending_id=returned['returned_group']
            pending_group=next(group for group in returned['draft']['groups'] if group['id']==pending_id)
            assert pending_group['name']=='测试陶盆' and pending_group['original_artifact']==pottery
            assert pending_group['photos']==[second,third]
            assert not next(photo for photo in returned['photos'] if photo['id']==second)['artifacts']
            assert [record['visit']['id'] for record in get('artifact',id=pottery)['records']]==[other]
            pending_group.pop('original_artifact')
            saved=post('save-groups',visit=vid,**returned['draft'])
            recovered=post('confirm-groups',visit=vid,revision=saved['revision'],ids=[pending_id])
            assert [record['id'] for record in recovered['artifacts'] if record['name']=='测试陶盆']==[pottery]
            returned=post('unarchive-group',visit=vid,artifact=pottery,**recovered['draft'])
            assert post('confirm',visit=vid,revision=returned['draft']['revision'],group=returned['returned_group'])['id']==pottery
            move(pottery_group,archived,pid=second)
            before=get('detail',id=vid)
            post('remove-archived-group',ok=False,visit=vid,artifact=pottery,revision=0,groups=[])
            assert get('detail',id=vid)==before
            removed=post('remove-archived-group',visit=vid,artifact=pottery,**before['draft'])
            assert all(artifact['id']!=pottery for artifact in removed['artifacts'])
            assert {photo['id']:photo['artifacts'] for photo in removed['photos']}=={first:[aid],second:[aid],third:[]}
            remaining=get('artifact',id=pottery)
            assert remaining['artifact']['name']=='测试陶盆'
            assert [record['visit']['id'] for record in remaining['records']]==[other]
            assert [visit['id'] for visit in remaining['artifact']['linked_visits']]==[other]
            assert '仍有关联照片' in remaining['artifact']['delete_blocker']
            post('delete-artifact',ok=False,id=pottery,updated_at=remaining['artifact']['updated_at'],
                 visits=[other],confirm=True)
            orphan='ab'*16
            database=app/'文博足迹'/'档案.sqlite3'
            with sqlite3.connect(database) as db:
                db.execute('INSERT INTO artifacts VALUES (?,?,?)',
                           (orphan,json.dumps({'name':'测试空档案'},ensure_ascii=False),''))
                db.execute('INSERT INTO visit_artifacts (visit,artifact) VALUES (?,?)',(vid,orphan))
            empty_archive=get('artifact',id=orphan)['artifact']
            assert not empty_archive['delete_blocker']
            assert [visit['id'] for visit in empty_archive['linked_visits']]==[vid]
            post('delete-artifact',ok=False,id=orphan,updated_at='')
            post('delete-artifact',ok=False,id=orphan,updated_at='旧资料',visits=[vid],confirm=True)
            post('delete-artifact',ok=False,id=orphan,updated_at='',visits=[],confirm=True)
            post('delete-artifact',id=orphan,updated_at='',visits=[vid],confirm=True)
            assert orphan not in [item['id'] for item in get('catalog')['items']]
            assert get('detail',id=vid)==removed
            assert len(list((app/'文博足迹'/'原图').rglob('*.png')))==3
            # Direct batch confirmation can consume legacy suggestions without reopening the editor.
            with sqlite3.connect(app/'文博足迹'/'档案.sqlite3') as db:
                db.execute('UPDATE photos SET analysis=? WHERE id=?',(
                    json.dumps({'text':'测试造像\n北魏（386—534年）\n展签说明'},ensure_ascii=False),third))
            draft=post('save-groups',visit=vid,revision=removed['draft']['revision'],groups=[
                {'id':'quick-a','name':'测试造像','photos':[third],'anchor':third},
                {'id':'quick-b','name':'测试附图','photos':[],'fields':{'period':'商','description':'手工说明'}},
                {'id':'quick-empty','name':'','photos':[]},
            ])
            assert draft['suggested_eras']['quick-a']['start']=='386'
            assert all(group['updated_at'] for group in draft['groups'])
            draft=move(archived,'draft:quick-b',pid=second)['draft']
            correction='测试造像\n北魏（405—406年）\n\n  人工校订说明  \n'
            post('save-photo',id=third,ocr_correction=correction)
            corrected=get('detail',id=vid)
            corrected_photo=next(photo for photo in corrected['photos'] if photo['id']==third)
            assert corrected_photo['meta']['ocr_correction']==correction
            assert '386—534' in corrected_photo['analysis']['text']
            assert corrected['suggested_eras']['quick-a']['start']=='405'
            post('save-photo',ok=False,id=third,ocr_correction=['无效'])
            post('save-photo',id=third,ocr_correction=None)
            restored=get('detail',id=vid)
            restored_photo=next(photo for photo in restored['photos'] if photo['id']==third)
            assert 'ocr_correction' not in restored_photo['meta'] and restored['suggested_eras']['quick-a']['start']=='386'
            post('save-photo',id=third,ocr_correction=correction)
            prior=get('detail',id=vid)
            post('confirm-groups',ok=False,visit=vid,revision=draft['revision'],ids=['quick-a','quick-empty'])
            assert get('detail',id=vid)==prior
            confirmed=post('confirm-groups',visit=vid,revision=draft['revision'],ids=['quick-a','quick-b'])
            groups={artifact['name']:artifact for artifact in confirmed['artifacts']}
            assert groups['测试造像']['period']=='北魏' and groups['测试造像']['end']=='406'
            assert groups['测试造像']['description'].endswith('人工校订说明') and groups['测试附图']['description']=='手工说明'
            assert groups['测试造像']['confirmed_at']==groups['测试附图']['confirmed_at']
            assert groups['测试造像']['updated_at']==groups['测试造像']['confirmed_at']
            assert [group['id'] for group in confirmed['draft']['groups']]==['quick-empty']
            post('confirm-groups',ok=False,visit=vid,revision=draft['revision'],ids=['quick-a'])
            post('save-artifact',id=groups['测试造像']['id'],fields={'material':'石灰岩'})
            updated=next(row for row in get('detail',id=vid)['artifacts'] if row['name']=='测试造像')
            assert updated['confirmed_at']==groups['测试造像']['confirmed_at'] and updated['updated_at']>=updated['confirmed_at']
            post('set-pinned',fields=['period','culture','collection'])
            assert get('catalog')['pinned']==['period','culture','collection']
            post('set-links',photo=second,artifacts=[aid])
            post('save-photo',id=second,name='鼎足局部',role='局部',description='照片说明')
            target=get('targets',project='ancient_america')[1]['id']
            photo_ids={'artifact':aid,'photos':[second,first],'project':'ancient_america','target':target}
            assert post('to-project',**photo_ids)=={'ok':True,'new_images':2,'duplicates':0}
            assert post('to-project',**photo_ids)['duplicates']==2
            current=ss.get(url+'/api/items',params={'project':'ancient_america'},timeout=5).json()
            selected=next(row for row in current['items'] if row['id']==target)['photos']
            assert [photo['meta']['图片名称'] for photo in selected]==['鼎足局部','测试鼎 · 展签']
            assert '通史展' in selected[0]['meta']['图片来源'] and '展签核对说明' in selected[0]['meta']['说明']
            gallery_page=ss.get(url+'/gallery',timeout=5)
            assert gallery_page.ok and '文物图库' in gallery_page.text
            response=ss.get(url+'/api/gallery-photos',timeout=5)
            response.raise_for_status()
            gallery_data=response.json()
            assert gallery_data['errors']==[]
            visits={photo['id']:photo for photo in gallery_data['photos'] if photo['source']=='visit'}
            assert set(visits)=={photo['id'] for visit in (vid,other) for photo in get('detail',id=visit)['photos']}
            assert visits[second]['name']=='鼎足局部' and visits[second]['visit']==vid
            assert visits[second]['original']=='2026-11-05 135450.png' and '测试鼎' in visits[second]['artifact_names']
            workshop=[photo for photo in gallery_data['photos'] if photo['source']=='workshop' and photo['artifact']==target]
            assert [(photo['project'],photo['file'],photo['name']) for photo in workshop]==[
                ('ancient_america',photo['name'],photo['meta']['图片名称']) for photo in selected]
            assert all(photo['artifact_names']==[next(row['name'] for row in current['items'] if row['id']==target)]
                       for photo in workshop)
            photo_info=get('photo-info',id=first)
            assert (photo_info['width'],photo_info['height'],photo_info['size'])==(180,120,(source/'01 展签.png').stat().st_size)
            assert photo_info['captured']=='2026-11-05T13:54:43' and photo_info['time_source']=='EXIF'
            handbook=ss.get(url+'/api/photo-info',params={'project':'ancient_america','id':target,
                            'file':selected[0]['name']},timeout=5).json()
            assert handbook['extension']=='.png' and handbook['width']==180 and handbook['size']>0
            previous=get('detail',id=vid)
            before_delete=next(photo for photo in previous['photos'] if photo['id']==second)
            post('delete-photo',ok=False,visit=other,id=second)
            post('delete-photo',visit=vid,id=second)
            assert get('deleted-photos',id=vid)[0]['id']==second
            assert all(photo['id']!=second for photo in get('detail',id=vid)['photos'])
            assert len(get('detail',id=other)['photos'])==2
            library=ss.get(url+'/api/gallery-photos',timeout=5).json()['photos']
            assert all(photo.get('id')!=second for photo in library)
            assert any(photo['source']=='workshop' and photo['file']==selected[0]['name'] for photo in library)
            post('restore-photo',visit=vid,id=second)
            assert get('deleted-photos',id=vid)==[]
            assert next(photo for photo in get('detail',id=vid)['photos'] if photo['id']==second)==before_delete
            run=subprocess.run([sys.executable,str(app/'build.py'),'--project','ancient_america',
                                '--offline','--prefix','足迹验证'],cwd=app,capture_output=True,text=True)
            assert run.returncode==0,run.stdout+run.stderr
            output=app/'projects'/'ancient_america'/'output'
            paragraphs=[p.text for p in Document(output/'足迹验证_图像补充版.docx').paragraphs]
            assert any('鼎足局部' in paragraph for paragraph in paragraphs),paragraphs
            assert '通史展' in (output/'足迹验证_文物图鉴.html').read_text(encoding='utf8')
            assert post('description-search',keyword='测试铜罍',language='zh')['results'][0]['summary']=='检索候选摘要'
            source_url='https://www.capitalmuseum.org.cn/collection/test'
            assert post('description-source',url=source_url)['summary']=='馆方藏品资料'
            post('description-source',ok=False,url='http://127.0.0.1')
            research_visit=post('save-visit',venue='联网验收馆',date='2026-11-05')['id']
            post('import',visit=research_visit,token=files['token'],files=[by_name['01 展签.png']['id']])
            imported(research_visit)
            if sys.platform!='darwin':
                post('analyse',visit=research_visit)
            for _ in range(100):
                auto=get('detail',id=research_visit)
                if auto['research'] and all(row['state']!='pending' for row in auto['research'].values()):
                    break
                time.sleep(.05)
            else:
                raise AssertionError('自动检索未结束')
            group=auto['draft']['groups'][0]
            assert group['name']=='测试铜罍' and not group['fields'].get('description')
            result=auto['research'][group['id']]['results'][0]
            assert result['summary']=='已读取的百科摘要' and result['loaded']
            confirmed=post('confirm-groups',visit=research_visit,revision=auto['draft']['revision'],ids=[group['id']])
            assert confirmed['artifacts'][0]['research']['results']==[result]
            assert '已读取的百科摘要' not in confirmed['artifacts'][0]['description']

            doubao_visit=post('save-visit',venue='联网验收馆',date='2026-11-06',exhibition='豆包整理验收')['id']
            post('import',visit=doubao_visit,token=files['token'],auto_analysis=False,
                 files=[by_name[name]['id'] for name in ('01 展签.png','2026-11-05 135450.png','补充图.png')])
            imported(doubao_visit)
            initial=get('detail',id=doubao_visit)
            assert initial['analysis'] is None
            assert initial['doubao_photo_states']=={}
            photo1,photo2,photo3=[photo['id'] for photo in initial['photos']]
            post('create-doubao-job',ok=False,visit=doubao_visit,photos=[photo1,first])
            job=post('create-doubao-job',visit=doubao_visit,photos=[photo2,photo1])
            assert get('detail',id=doubao_visit)['doubao_photo_states']=={photo1:'waiting',photo2:'waiting'}
            directory=Path(job['directory'])
            assert directory.parent.name=='AI整理任务'
            assert not list(directory.iterdir())
            originals=(app/'文博足迹'/'原图').resolve()
            with sqlite3.connect(app/'文博足迹'/'档案.sqlite3') as db:
                originals_by_id=dict(db.execute("""SELECT p.id,a.path FROM photos p
                                                   JOIN assets a ON p.asset=a.hash WHERE p.visit=?""",(doubao_visit,)))
            paths=[(app/'文博足迹'/originals_by_id[identifier]).resolve() for identifier in (photo1,photo2)]
            original_bytes=[path.read_bytes() for path in paths]
            assert Path(job['input_directory'])==originals
            assert [Path(photo['path']) for photo in job['photos']]==paths
            assert all(str(path) in job['prompt'] for path in (*paths,directory/'result.json'))
            prompt=job['prompt']
            assert re.findall(r'^## (.+)$',prompt,re.MULTILINE)==[
                '1. 任务目标','2. 输入资料','3. 识别与分组','4. 档案字段与证据','5. 照片与文物说明','6. 结果格式与写回']
            assert '支持本机文件读写' in prompt.split('## 2. 输入资料',1)[0]
            inputs,example=(json.loads(block) for block in re.findall(r'```json\n(.*?)\n```',prompt,re.DOTALL))
            assert [item['id'] for item in inputs]==['P001','P002']
            assert example['job_id']==job['id'] and example['version']==1
            assert '豆包整理验收' in job['prompt'] and 'collection（馆藏机构）' in job['prompt']
            assert 'object_status（原件或复制品）' in job['prompt'] and 'address（' not in job['prompt']
            fields = re.search(r'^fields 使用以下字段：(.+?)。',job['prompt'],re.MULTILINE)[1]
            assert fields=='、'.join(f'{key}（{label}）' for key,label in get('catalog')['fields'])
            assert all(f'{key}（' in fields for key in ('original_ref','original_function','inscription','inscription_reading'))
            assert '补充图.png' not in job['prompt']
            assert 'photos[].description 写逐图导读' in job['prompt']
            assert 'fields.description 写成便于复习的短导读，通常一段、100–160 字' in job['prompt']
            assert '全文不超过 200 字；证据少可以更短' in job['prompt']
            assert '详细考古背景、原用途、完整铭文及释读填对应字段' in job['prompt']
            assert '区分照片所见、展签记载与有出处的解释' in job['prompt']
            assert '同名或近名文物必须结合出土地、馆藏编号' in job['prompt']
            assert '### 核对同框展签' in job['prompt']
            assert '优先找器物旁编号与展签编号' in job['prompt']
            assert '距离最近、文字最清楚或位置在正下方，均不足以单独确认' in job['prompt']
            assert '包含展签的全景照仍按画面用途标记为全景' in job['prompt']
            assert '档案字段只填有证据的共通信息' in job['prompt']
            assert '石峁遗址皇城台出土的陶鹰与中国国家博物馆的仰韶文化陶鹰鼎是不同文物' in job['prompt']
            assert '不能当作单件文物的精确起止年份' in job['prompt']
            assert '填写便于检索和筛选的通行地点名，例如「石峁遗址」' in job['prompt']
            assert '台地、墓号、探方和堆积层等详细出土位置写入 context' in job['prompt']
            assert '已知日用 YYYY-MM-DD，只知月份用 YYYY-MM，只知年份用 YYYY' in job['prompt']
            assert '只知道考古项目何时启动，将其写入 context，discovered 留空' in job['prompt']

            def completed(job_info,state,visit_id=doubao_visit):
                for _ in range(100):
                    loaded=get('doubao-job',visit=visit_id,id=job_info['id'])
                    if loaded['state']==state:
                        return loaded
                    time.sleep(.06)
                raise AssertionError(f"豆包任务实际状态 {loaded['state']}，预期 {state}：{loaded['error']}")

            def reply(job_info,groups,unassigned,override=None,scenes=()):
                folder=Path(job_info['directory'])
                draft_path=folder/'result.tmp'
                draft_path.write_text(json.dumps({
                    'version':1,'job_id':override or job_info['id'],'groups':groups,'unassigned':unassigned,
                    **({'scenes':scenes} if scenes else {}),
                },ensure_ascii=False),encoding='utf-8')
                draft_path.replace(folder/'result.json')

            assert '场馆外观' in job['prompt'] and '前古典期' in job['prompt']
            assert '全景、局部、展签、环境照、其他' in job['prompt']
            sample={'fields':{'name':'三羊铜罍','period':'商代中期','era_raw':'商代中期','description':'文物说明\n\n第二段',
                              'discovered':'1973',
                              'object_status':'复制品','original_ref':'原件馆藏编号 A01','original_function':'盛酒',
                              'inscription':'第一行\n第二行','inscription_reading':'铭文释读'},
                    'photos':[{'id':'P001','role':'展签','label_text':'三羊铜罍\n商代'},
                              {'id':'P002','role':'整体照','name':'器物全景','description':'照片说明'}],
                    'sources':[{'title':'馆藏信息','url':source_url,'fields':['period','original_ref','inscription']}],
                    'conflicts':'商中期见馆藏说明，商晚期见展览图录。'}
            reply(job,[sample],[],override='另一个任务')
            assert '任务编号' in completed(job,'invalid')['error']
            assert get('detail',id=doubao_visit)['doubao_photo_states']=={photo1:'invalid',photo2:'invalid'}
            assert not get('detail',id=doubao_visit)['draft']['groups']
            reply(job,[sample],[])
            complete=completed(job,'done')
            assert complete['applied']==1 and complete['candidates']==0
            autoloaded=get('detail',id=doubao_visit)
            assert autoloaded['doubao_photo_states']=={photo1:'done',photo2:'done'}
            loaded_group=autoloaded['draft']['groups'][0]
            assert loaded_group['photos']==[photo1,photo2] and loaded_group['anchor']==photo1
            assert [loaded_group['fields'][key] for key in ('scheme','period','phase','era_raw')]==[
                '中国通史','商','中期','商代中期']
            assert 'start' not in loaded_group['fields'] and 'end' not in loaded_group['fields']
            assert '商中期' in loaded_group['fields']['notes'] and source_url not in loaded_group['fields']['notes']
            assert loaded_group['fields']['sources']==sample['sources']
            assert loaded_group['fields']['description']==sample['fields']['description']
            by_id={photo['id']:photo for photo in autoloaded['photos']}
            assert by_id[photo1]['meta']['doubao_label_text']=='三羊铜罍\n商代'
            assert (by_id[photo2]['name'],by_id[photo2]['description'],by_id[photo2]['role'])==(
                '器物全景','照片说明','全景')
            assert not by_id[photo3]['role']
            assert [path.name for path in directory.iterdir()]==['result.json']
            assert [path.read_bytes() for path in paths]==original_bytes
            confirmed_record,=post('confirm-groups',visit=doubao_visit,revision=autoloaded['draft']['revision'],
                                   ids=[loaded_group['id']])['artifacts']
            assert all(confirmed_record[key]==sample['fields'][key] for key in
                       ('object_status','original_ref','original_function','inscription','inscription_reading','description'))
            assert confirmed_record['sources']==sample['sources']
            assert [item['id'] for item in get('catalog',object_status='复制品')['items']]==[confirmed_record['id']]

            archived_task=post('create-doubao-job',visit=doubao_visit,photos=[photo1,photo2,photo3])
            reference_path=Path(archived_task['directory'])/'现有档案.json'
            references=json.loads(reference_path.read_text(encoding='utf-8'))
            reference,=references
            assert archived_task['reference_photos']==['P001','P002']
            assert reference['photos']==['P001','P002'] and reference['status']=='已归档'
            assert reference['fields']['description']==sample['fields']['description']
            assert 'notes' not in reference['fields'] and reference['sources']==sample['sources']
            assert str(reference_path) in archived_task['prompt']
            assert '同时核对已填写和未填写的字段' in archived_task['prompt']
            assert '必须把有证据的新值填到 fields 的对应字段' in archived_task['prompt']
            assert '将各件分别放进 groups' in archived_task['prompt']
            assert reference['fields']['name'] not in archived_task['prompt']
            assert reference['fields']['description'] not in archived_task['prompt']
            assert get('detail',id=doubao_visit)['doubao_photo_states']=={
                photo1:'waiting',photo2:'waiting',photo3:'waiting'}
            legacy_folder=app/'文博足迹'/'豆包任务'/archived_task['id']
            legacy_folder.parent.mkdir(parents=True,exist_ok=True)
            Path(archived_task['directory']).rename(legacy_folder)
            archived_task['directory']=str(legacy_folder)
            with sqlite3.connect(app/'文博足迹'/'档案.sqlite3') as db:
                request=json.loads(db.execute('SELECT request FROM doubao_jobs WHERE id=?',(archived_task['id'],)).fetchone()[0])
                request.pop('task_folder')
                for row in request['photos']:
                    original=app/'文博足迹'/row.pop('library_path')
                    row['file']=row['id']+'.jpg'
                    with Image.open(original) as picture:
                        picture.convert('RGB').save(legacy_folder/row['file'],'JPEG')
                db.execute('UPDATE doubao_jobs SET request=? WHERE id=?',
                           (json.dumps(request,ensure_ascii=False),archived_task['id']))
            legacy_job=get('doubao-job',visit=doubao_visit,id=archived_task['id'])
            assert legacy_job['input_directory']==legacy_job['directory']
            assert str(legacy_folder/'P001.jpg') in legacy_job['prompt']
            suggestion={**sample,'fields':{**sample['fields'],'name':'三羊罍候选名','collection':'候选馆藏','discovered':'1975',
                                           'description':'候选说明'},
                        'sources':[{'title':'馆藏机构档案','url':source_url+'-collection','fields':['collection']},
                                   {'title':'发掘报告','url':source_url+'-excavation','fields':['discovered']}],
                        'photos':[{'id':'P001','role':'展签','label_text':'新展签文字'},
                                  {'id':'P002','name':'候选全景名称','description':'候选照片说明'}]}
            reply(archived_task,[suggestion],['P003'])
            candidate=completed(archived_task,'done')
            assert candidate['candidates']==1 and candidate['unassigned']==1 and candidate['applied']==0
            assert '已归档' in candidate['result']['groups'][0]['candidate_reason']
            assert get('detail',id=doubao_visit)['doubao_photo_states']=={
                photo1:'done',photo2:'done',photo3:'unassigned'}
            assert get('detail',id=doubao_visit)['artifacts'][0]['name']=='三羊铜罍'
            for _ in range(20):
                if not list(legacy_folder.glob('P*.jpg')):
                    break
                time.sleep(.05)
            assert not list(legacy_folder.glob('P*.jpg'))
            assert [path.read_bytes() for path in paths]==original_bytes

            arguments={'visit':doubao_visit,'job':archived_task['id'],'group':0}
            preview=get('doubao-candidate',**arguments)
            target,=preview['targets']
            candidates={change['id']:change for change in target['changes']}
            assert candidates['artifact:name']['current']=='三羊铜罍'
            assert candidates['artifact:name']['suggested']=='三羊罍候选名'
            assert candidates['artifact:discovered']['current']=='1973'
            assert candidates['artifact:discovered']['suggested']=='1975'
            assert candidates['sources:collection']['requires']=='artifact:collection'
            assert candidates[photo2+':name']['current']=='器物全景'
            assert get('detail',id=doubao_visit)['doubao_jobs'][0]['adopted']==0
            selection=['artifact:collection','sources:collection','artifact:discovered',photo2+':name',photo1+':label_text']
            submit={**arguments,'target':target['id'],'version':target['version'],'changes':selection}
            post('adopt-doubao-result',ok=False,**{**submit,'target':aid})
            post('adopt-doubao-result',ok=False,**{**submit,'changes':['sources:collection']})
            post('save-artifact',id=target['id'],fields={'collection':'手工补过的馆藏'})
            post('adopt-doubao-result',ok=False,**submit)
            assert get('detail',id=doubao_visit)['artifacts'][0]['collection']=='手工补过的馆藏'
            updated_target,=get('doubao-candidate',**arguments)['targets']
            assert post('adopt-doubao-result',**{**submit,'version':updated_target['version']})['updated']==5
            after=get('detail',id=doubao_visit)
            saved_artifact,=after['artifacts']
            assert (saved_artifact['name'],saved_artifact['description'],saved_artifact['collection'])==(
                '三羊铜罍','文物说明\n\n第二段','候选馆藏')
            assert saved_artifact['discovered']=='1975'
            assert saved_artifact['sources']==sample['sources']+suggestion['sources']
            post('save-artifact',ok=False,id=target['id'],fields={
                'sources':[{'title':'无效链接','url':'javascript:alert(1)','fields':['period']}]})
            post('save-artifact',id=target['id'],fields={
                'sources':[{'title':'人工图录','url':'','fields':['inscription_reading','original_function']}]})
            assert get('artifact',id=target['id'])['artifact']['sources']==[
                {'title':'人工图录','url':'','fields':['inscription_reading','original_function']}]
            saved_photos={photo['id']:photo for photo in after['photos']}
            assert saved_photos[photo2]['name']=='候选全景名称'
            assert saved_photos[photo2]['description']=='照片说明'
            assert saved_photos[photo1]['meta']['ocr_correction']=='新展签文字'
            assert saved_photos[photo1]['meta']['doubao_label_text']=='三羊铜罍\n商代'
            assert saved_photos[photo1]['artifacts']==[target['id']] and not saved_photos[photo3]['artifacts']
            assert after['doubao_jobs'][0]['adopted']==1
            post('adopt-doubao-result',ok=False,**{**submit,'version':updated_target['version']})
            assert not get('doubao-candidate',**arguments)['targets']

            split_task=post('create-doubao-job',visit=doubao_visit,photos=[photo1,photo2])
            reply(split_task,[
                {'fields':{'name':'三羊铜罍'},'photos':[{'id':'P001'}]},
                {'fields':{'name':'另一件器物'},'photos':[{'id':'P002'}],
                 'conflicts':'原分组为三羊铜罍，P002 的器型与 P001 所见不同，建议分开。'},
            ],[])
            split_result=completed(split_task,'done')
            assert split_result['candidates']==2 and split_result['applied']==0
            assert split_result['result']['groups'][1]['conflicts'].endswith('建议分开。')
            still_archived=get('detail',id=doubao_visit)['photos'][:2]
            assert all(photo['artifacts']==[target['id']] for photo in still_archived)

            changing=post('create-doubao-job',visit=doubao_visit,photos=[photo3])
            current_draft=get('detail',id=doubao_visit)['draft']
            saved=post('save-groups',visit=doubao_visit,revision=current_draft['revision'],
                       groups=[{'id':'manual-group','name':'人工分组','photos':[photo3]}])
            reply(changing,[{'fields':{'name':'自动候选'},'photos':[{'id':'P001'}]}],[])
            assert completed(changing,'done')['candidates']==1
            assert get('detail',id=doubao_visit)['draft']['revision']==saved['revision']

            post('create-doubao-job',ok=False,visit=doubao_visit,photos=[photo1,photo3],review_photo=True)
            job_count=len(get('detail',id=doubao_visit)['doubao_jobs'])
            preview=get('ai-photo-prompt',visit=doubao_visit,photo=photo3)
            assert not Path(preview['directory']).exists()
            assert len(get('detail',id=doubao_visit)['doubao_jobs'])==job_count
            post('create-doubao-job',ok=False,visit=doubao_visit,photos=[photo1],
                 review_photo=True,preview_id=preview['id'])
            registration=dict(visit=doubao_visit,photos=[photo3],review_photo=True,preview_id=preview['id'])
            single=post('create-doubao-job',**registration)
            retry_single=post('create-doubao-job',**registration)
            assert single['id']==retry_single['id']==preview['id']
            assert single['prompt']==retry_single['prompt']==preview['prompt']
            assert len(get('detail',id=doubao_visit)['doubao_jobs'])==job_count+1
            assert single['review_photo'] and [p['photo'] for p in single['photos']]==[photo3]
            assert '只复核清单中的这一张照片' in single['prompt']
            assert '### 核对同框展签' in single['prompt']
            reference,=json.loads((Path(single['directory'])/'现有档案.json').read_text(encoding='utf-8'))
            assert reference=={'status':'待确认','photos':['P001'],'fields':{'name':'人工分组'}}
            reply(single,[{'fields':{'name':'识别候选'},'photos':[{'id':'P001','description':'单图复核说明'}]}],[])
            assert completed(single,'done')['candidates']==1
            before=get('detail',id=doubao_visit)
            assert before['draft']['revision']==saved['revision']
            assert not next(p for p in before['photos'] if p['id']==photo3)['description']
            arguments_single=dict(visit=doubao_visit,job=single['id'],group=0)
            single_target,=get('doubao-candidate',**arguments_single)['targets']
            assert single_target['id']=='draft:manual-group'
            change_id=photo3+':description'
            assert change_id in [change['id'] for change in single_target['changes']]
            assert post('adopt-doubao-result',**arguments_single,target=single_target['id'],
                        version=single_target['version'],changes=[change_id])['updated']==1
            after=get('detail',id=doubao_visit)
            assert after['draft']['groups']==before['draft']['groups']
            assert next(p for p in after['photos'] if p['id']==photo3)['description']=='单图复核说明'
            assert not get('doubao-candidate',**arguments_single)['targets']
            post('save-photo',id=photo3,description='')

            batch=post('create-doubao-job',visit=doubao_visit,photos=[photo3])
            reply(batch,[{'fields':{'name':'候选组名','technique':'手制'},'photos':[{'id':'P001'}],
                          'sources':[{'title':'AI 工艺来源','url':source_url,'fields':['technique']}]}],[])
            assert completed(batch,'done')['candidates']==1
            assert get('detail',id=doubao_visit)['draft']['groups']==saved['groups']
            arguments_batch={'visit':doubao_visit,'job':batch['id'],'group':0}
            batch_target,=get('doubao-candidate',**arguments_batch)['targets']
            editable={change['id']:change for change in batch_target['changes']}
            assert editable['artifact:catalog']['suggested'] is None
            edits={'artifact:name':'人工校订组名','artifact:technique':'人工核对工艺',
                   'artifact:catalog':'馆藏编号 023',photo3+':notes':'人工照片备注'}
            post('adopt-doubao-result',ok=False,**arguments_batch,target=batch_target['id'],
                 version=batch_target['version'],changes=['artifact:technique'],edits=edits)
            assert post('adopt-doubao-result',**arguments_batch,target=batch_target['id'],
                        version=batch_target['version'],changes=list(edits),edits=edits)['updated']==4
            updated=get('detail',id=doubao_visit)
            updated_draft=updated['draft']
            updated_group,=updated_draft['groups']
            assert updated_group['fields']['technique']=='人工核对工艺'
            assert updated_group['fields']['catalog']=='馆藏编号 023'
            assert not updated_group['fields'].get('sources')
            assert next(item for item in updated['photos'] if item['id']==photo3)['meta']['notes']=='人工照片备注'
            assert updated_group['name']==updated_group['fields']['name']=='人工校订组名'
            assert updated_group['photos']==[photo3]
            assert get('doubao-job',visit=doubao_visit,id=batch['id'])['result']['groups'][0]['fields']['name']=='候选组名'
            post('save-groups',visit=doubao_visit,revision=updated_draft['revision'],groups=[])
            scene_task=post('create-doubao-job',visit=doubao_visit,photos=[photo1,photo3])
            lobby={'category':'入口与公共空间','name':'博物馆大厅',
                   'photos':[{'id':'P001'},{'id':'P002','name':'大厅入口','description':'展厅指示牌'}]}
            reply(scene_task,[],['P002'],scenes=[lobby])
            assert '重复' in completed(scene_task,'invalid')['error']
            reply(scene_task,[],[],scenes=[lobby])
            scene_job=completed(scene_task,'done')
            assert (scene_job['scene_photos'],scene_job['scene_skipped'],scene_job['unassigned'])==(1,1,0)
            assert '已有文物分组' in scene_job['result']['scenes'][0]['skipped']['P001']
            scene_detail=get('detail',id=doubao_visit)
            scene_photo=next(photo for photo in scene_detail['photos'] if photo['id']==photo3)
            assert scene_photo['meta']['scene']=={'category':'入口与公共空间','name':'博物馆大厅'}
            assert (scene_photo['name'],scene_photo['role'],scene_photo['description'])==('大厅入口','环境照','展厅指示牌')
            assert scene_detail['doubao_photo_states'][photo3]=='done' and not scene_photo['artifacts']
            assert next(row for row in get('list') if row['id']==doubao_visit)['pending_count']==0
            scene_review={'visit':doubao_visit,'job':scene_task['id'],'version':scene_job['version'],
                          'scene':0,'name':'博物馆大门','category':'场馆外观'}
            selection={'id':'P002','current':{'scene':scene_photo['meta']['scene'],'name':scene_photo['name'],
                       'description':scene_photo['description'],'label_text':''},
                       'changes':{'description':'馆前入口说明','label_text':'馆门正门'}}
            post('review-doubao-scene',ok=False,**scene_review,
                 photos=[selection,{'id':'P001','current':{},'changes':{}}])
            assert get('doubao-job',visit=doubao_visit,id=scene_task['id'])['result']==scene_job['result']
            batch_scene={'visit':doubao_visit,'job':scene_task['id'],'version':scene_job['version']}
            post('confirm-doubao-scenes',ok=False,**{**batch_scene,'version':0})
            confirmed=post('confirm-doubao-scenes',**batch_scene)
            assert (confirmed['confirmed_groups'],confirmed['confirmed_photos'])==(1,1)
            assert confirmed['result']['scenes'][0]['reviewed']==['P002']
            confirmed_photo=next(photo for photo in confirmed['detail']['photos'] if photo['id']==photo3)
            assert confirmed_photo=={**scene_photo,'meta':{**scene_photo['meta'],'scene_manual':True}}
            assert post('confirm-doubao-scenes',**batch_scene)['confirmed_photos']==0
            reviewed=post('review-doubao-scene',**scene_review,photos=[selection])
            assert reviewed['result']['scenes'][0]['reviewed']==['P002']
            assert reviewed['result']['scenes'][0]['name']=='博物馆大厅'
            scene_photo=next(photo for photo in reviewed['detail']['photos'] if photo['id']==photo3)
            assert scene_photo['meta']['scene_manual'] and scene_photo['meta']['ocr_correction']=='馆门正门'
            assert scene_photo['description']=='馆前入口说明'
            post('review-doubao-scene',ok=False,**scene_review,photos=[selection])
            retry=post('create-doubao-job',visit=doubao_visit,photos=[photo3])
            reply(retry,[],[],scenes=[{**lobby,'photos':[{'id':'P001'}]}])
            retry_job=completed(retry,'done')
            assert retry_job['scene_skipped']==1
            scene_detail=get('detail',id=doubao_visit)
            assert scene_detail['photos'][2]['meta']['scene']['name']=='博物馆大门'
            moved=post('move-photos',visit=doubao_visit,**scene_detail['draft'],target='ungrouped',
                       moves=[{'photo':photo3,'source':'scene'}])
            assert not moved['photos'][2]['meta'].get('scene') and not moved['photos'][2]['role']
            assert post('confirm-doubao-scenes',visit=doubao_visit,job=retry['id'],
                        version=retry_job['version'])['confirmed_photos']==0

            revisit=post('save-visit',venue='测试馆',date='2026-11-07',exhibition='历史结果验收')['id']
            post('import',visit=revisit,token=files['token'],auto_analysis=False,
                 files=[by_name[name]['id'] for name in ('01 展签.png','2026-11-05 135450.png','补充图.png')])
            imported(revisit)
            task=post('create-doubao-job',visit=revisit,photos=[photo['id'] for photo in get('detail',id=revisit)['photos']])
            assert '展览展牌' in task['prompt'] and '历史主题' in task['prompt']
            initial_group={'fields':{'name':'首版分组'},'photos':[{'id':'P001'},{'id':'P002','name':'首版照片名称'}]}
            reply(task,[initial_group],['P003'])
            version1=completed(task,'done',revisit)
            assert version1['version']==1 and version1['versions'][0]['loaded_at'] and not version1['update_available']
            path=Path(task['directory'])/'result.json'
            path.write_text(json.dumps(json.loads(path.read_text(encoding='utf-8')),indent=2),encoding='utf-8')
            assert not get('detail',id=revisit)['doubao_jobs'][0]['update_available']
            board={'category':'展览展牌','name':'建都之始：辽金时期的北京',
                   'era':{'scheme':'中国通史','period':'辽金','era_raw':'公元916—1234年','start':'916','end':'1234'},
                   'photos':[{'id':'P002','name':'展牌全景','description':'辽金时期的北京','label_text':'建都之始\n\n辽金'}]}
            second_group={'fields':{'name':'修订分组','period':'商代'},'photos':[{'id':'P001'}]}
            reply(task,[second_group],['P003'],scenes=[board])
            state=get('detail',id=revisit)
            assert state['doubao_jobs'][0]['update_available']
            assert state['draft']['groups'][0]['name']=='首版分组'
            reloading={'visit':revisit,'job':task['id'],'version':1}
            new=post('reload-doubao-result',**reloading)
            assert new['changed'] and new['job']['version']==2 and not new['job']['update_available']
            before=get('doubao-job',visit=revisit,id=task['id'],version=1)
            assert before['result']['groups'][0]['fields']['name']=='首版分组'
            state=get('detail',id=revisit)
            assert state['draft']['groups'][0]['name']=='修订分组'
            signage=state['photos'][1]
            assert signage['meta']['scene']['era']==board['era'] and signage['name']=='展牌全景'
            assert signage['meta']['doubao_label_text']=='建都之始\n\n辽金'
            previous={'visit':revisit,'job':task['id'],'group':0,'result_version':1}
            draft_target,=get('doubao-candidate',**previous)['targets']
            assert draft_target['id'].startswith('draft:') and draft_target['name'].endswith('（待确认）')
            assert post('adopt-doubao-result',**previous,target=draft_target['id'],version=draft_target['version'],
                        changes=['artifact:name'])['updated']==1
            state=get('detail',id=revisit)
            assert state['draft']['groups'][0]['name']=='首版分组' and state['photos'][1]==signage
            reloading['version']=2
            assert not post('reload-doubao-result',**reloading)['changed']
            reply(task,[],[],override='错误任务')
            post('reload-doubao-result',ok=False,**reloading)
            assert get('doubao-job',visit=revisit,id=task['id'])['version']==2
            draft=state['draft']
            draft['groups'][0]['name']='已人工修改'
            post('save-groups',visit=revisit,**draft)
            post('save-photo',id=signage['id'],scene_name=board['name'],scene_category='展览展牌',
                 scene_era={**board['era'],'period':'金','start':'1115'})
            reply(task,[{**second_group,'fields':{'name':'三版建议'}}],['P003'],scenes=[board])
            revision=post('reload-doubao-result',**reloading)['job']
            assert revision['version']==3 and revision['candidates']==1 and revision['scene_skipped']==1
            state=get('detail',id=revisit)
            assert state['draft']['groups'][0]['name']=='已人工修改'
            assert state['photos'][1]['meta']['scene']['era']['period']=='金'
            legacy_reload={'visit':doubao_visit,'job':archived_task['id'],'version':1}
            reply(archived_task,[{**suggestion,'fields':{**suggestion['fields'],'collection':'也待人工采纳'}}],['P003'])
            assert post('reload-doubao-result',**legacy_reload)['job']['candidates']==1
            assert get('detail',id=doubao_visit)['artifacts'][0]['collection']=='候选馆藏'
            post('save-artifact',id=target['id'],fields={'collection':'新版档案机构','original_function':'后补的用途'})
            before_restore=get('detail',id=doubao_visit)
            history={**arguments,'result_version':1}
            historical_target,=get('doubao-candidate',**history)['targets']
            assert all('photo' not in change for change in historical_target['changes'])
            payload={**history,'target':historical_target['id'],'version':historical_target['version'],
                     'changes':['artifact:collection']}
            post('adopt-doubao-result',ok=False,**{**payload,'result_version':2})
            assert post('adopt-doubao-result',**payload)['updated']==1
            restored=get('detail',id=doubao_visit)
            restored_artifact=restored['artifacts'][0]
            assert restored_artifact['collection']=='候选馆藏' and restored_artifact['original_function']=='后补的用途'
            assert suggestion['sources'][0] in restored_artifact['sources']
            assert restored['photos']==before_restore['photos']
            assert get('doubao-job',visit=doubao_visit,id=archived_task['id'])['version']==2

            database=app/'文博足迹'/'档案.sqlite3'
            with sqlite3.connect(database) as db:
                db.execute('DELETE FROM doubao_result_versions WHERE job=?',(scene_task['id'],))
                db.execute("UPDATE artifacts SET fields=json_set(fields,'$.address','旧馆舍地址') WHERE id=?",(target['id'],))
                db.execute("INSERT OR REPLACE INTO settings VALUES ('pinned','[\"address\",\"collection\"]')")
                raw,=db.execute('SELECT groups FROM drafts WHERE visit=?',(doubao_visit,)).fetchone()
                old_group={'id':'legacy-address','name':'旧分组','fields':{'address':'旧草稿地址'},'photos':[photo3],'anchor':''}
                db.execute('UPDATE drafts SET groups=? WHERE visit=?',(json.dumps([*json.loads(raw),old_group]),doubao_visit))
            subprocess.run([sys.executable,'-c',
                            'from core.museum_visits import VisitLibrary; VisitLibrary("文博足迹").visits()'],
                           cwd=app,check=True)
            saved=get('artifact',id=target['id'])['artifact']
            assert 'address' not in saved and saved['collection']=='候选馆藏'
            assert '旧馆舍地址' in saved['notes']
            assert get('catalog')['pinned']==['collection']
            migrated=get('detail',id=doubao_visit)['draft']
            assert migrated['groups'][-1]['fields']=={'notes':'历史馆藏地点或地址：旧草稿地址'}
            assert migrated['revision']==moved['draft']['revision']
            baseline=get('doubao-job',visit=doubao_visit,id=scene_task['id'])
            assert baseline['versions']==[{'version':1,'loaded_at':''}] and not baseline['update_available']

            abandoned=post('create-doubao-job',visit=doubao_visit,photos=[photo1])
            abandoned_path=Path(abandoned['directory'])
            assert (abandoned_path/'现有档案.json').is_file()
            deletion={'visit':doubao_visit,'job':abandoned['id'],'state':'waiting','version':0,'confirm':True}
            post('delete-doubao-job',ok=False,**{**deletion,'confirm':False})
            post('delete-doubao-job',ok=False,**{**deletion,'visit':revisit})
            post('delete-doubao-job',ok=False,**{**deletion,'state':'done'})
            assert abandoned_path.is_dir()
            assert get('detail',id=doubao_visit)['doubao_photo_states'][photo1]=='waiting'
            parked_task=abandoned_path.with_suffix('.fixture')
            abandoned_path.rename(parked_task)
            abandoned_path.symlink_to(source,target_is_directory=True)
            assert post('delete-doubao-job',**deletion)=={'ok':True,'pending':1}
            assert abandoned_path.is_symlink() and (source/'01 展签.png').is_file()
            abandoned_path.unlink()
            parked_task.rename(abandoned_path)
            assert post('delete-doubao-job',**deletion)=={'ok':True,'pending':0}
            assert not abandoned_path.exists()
            prior=get('detail',id=doubao_visit)
            assert abandoned['id'] not in {job['id'] for job in prior['doubao_jobs']}
            assert prior['doubao_photo_states'][photo1]=='done'

            completed_deletion={**deletion,'job':archived_task['id'],'state':'done','version':2}
            assert post('delete-doubao-job',**completed_deletion)=={'ok':True,'pending':0}
            assert not Path(archived_task['directory']).exists()
            after_deletion=get('detail',id=doubao_visit)
            for key in ('photos','artifacts','draft'):
                assert after_deletion[key]==prior[key]
            assert [path.read_bytes() for path in paths]==original_bytes
            with sqlite3.connect(database) as db:
                assert not db.execute('SELECT 1 FROM doubao_result_versions WHERE job=?',(archived_task['id'],)).fetchone()

            remove_id=post('save-visit',venue='待清理参观',date='2026-11-07',notes='测试备注')['id']
            keep_id=post('save-visit',venue='保留参观',date='2026-11-08')['id']
            names=('专属原图.png','专属回收图.png','共用原图.png','共用回收图.png')
            for name,color in zip(names,('lime','cyan','magenta','navy')):
                image(source/name,color)
            extra=post('choose')
            selected={item['name']:item['id'] for item in extra['files']}
            post('import',visit=remove_id,token=extra['token'],auto_analysis=False,files=[selected[name] for name in names])
            assert imported(remove_id)['state']=='done'
            post('import',visit=keep_id,token=extra['token'],auto_analysis=False,files=[selected[name] for name in names[2:]])
            assert imported(keep_id)['state']=='done'
            mine={photo['original']:photo['id'] for photo in get('detail',id=remove_id)['photos']}
            kept={photo['original']:photo['id'] for photo in get('detail',id=keep_id)['photos']}
            with sqlite3.connect(database) as db:
                files={name:(sha,app/'文博足迹'/relative) for name,sha,relative in db.execute("""
                    SELECT p.original,a.hash,a.path FROM photos p JOIN assets a ON p.asset=a.hash WHERE p.visit=?
                """,(remove_id,))}
            thumb=ss.get(url+'/api/visits/photo',params={'id':mine[names[0]],'thumb':1},timeout=5)
            assert thumb.ok
            thumb_path=app/'文博足迹'/'缩略图缓存'/(files[names[0]][0]+'.jpg')
            assert thumb_path.is_file()
            post('delete-photo',visit=remove_id,id=mine[names[1]])
            post('delete-photo',visit=keep_id,id=kept[names[3]])
            draft=get('detail',id=remove_id)['draft']
            saved=post('save-groups',visit=remove_id,revision=draft['revision'],groups=[
                {'id':'remove-only','name':'专属档案','photos':[mine[names[0]]]},
                {'id':'remove-shared','name':'共用档案','photos':[mine[names[2]]]},
            ])
            outcome=post('confirm-groups',visit=remove_id,revision=saved['revision'],ids=['remove-only','remove-shared'])
            archives={artifact['name']:artifact['id'] for artifact in outcome['artifacts']}
            post('set-links',photo=kept[names[2]],artifacts=[archives['共用档案']])
            cleanup_task=post('create-doubao-job',visit=remove_id,photos=[mine[names[0]]])
            reply(cleanup_task,[],['P001'])
            assert completed(cleanup_task,'done',remove_id)['version']==1
            cleanup_dir=Path(cleanup_task['directory'])
            parked=cleanup_dir.with_suffix('.fixture')
            cleanup_dir.rename(parked)
            cleanup_dir.symlink_to(source,target_is_directory=True)
            plan=get('visit-removal',id=remove_id)
            assert (plan['photos'],plan['deleted'],plan['assets'],plan['archives'],plan['imports'],plan['jobs'])==(3,1,2,1,1,1)
            post('delete-visit',ok=False,id=remove_id,revision=plan['revision'])
            post('delete-visit',ok=False,id=remove_id,confirm=True,revision='stale')
            removed=post('delete-visit',id=remove_id,confirm=True,revision=plan['revision'])
            assert removed=={'ok':True,'pending':1} and cleanup_dir.is_symlink()
            assert remove_id not in {visit['id'] for visit in get('list')}
            remaining=get('artifact',id=archives['共用档案'])
            assert [visit['id'] for visit in remaining['artifact']['linked_visits']]==[keep_id]
            assert all(item['id']!=archives['专属档案'] for item in get('catalog')['items'])
            assert all(not files[name][1].exists() for name in names[:2]) and not thumb_path.exists()
            assert all(files[name][1].is_file() for name in names[2:])
            assert all((source/name).is_file() for name in names)
            cleanup_dir.unlink()
            parked.rename(cleanup_dir)
            assert post('delete-visit',id=remove_id,confirm=True)=={'ok':True,'pending':0}
            assert not cleanup_dir.exists()
            post('restore-photo',visit=keep_id,id=kept[names[3]])
            assert get('photo-info',id=kept[names[3]])['original']==names[3]
            with sqlite3.connect(database) as db:
                assert not db.execute('PRAGMA foreign_key_check').fetchall()
                assert not db.execute('SELECT 1 FROM visit_removals WHERE visit=?',(remove_id,)).fetchone()
                assert not db.execute('SELECT 1 FROM doubao_result_versions WHERE job=?',(cleanup_task['id'],)).fetchone()
            print('PASS: 文博足迹、豆包重载与历史版本、展牌年代归组、人工核对、旧地址迁移及彻底删除参观')
        finally:
            proc.terminate()
            proc.wait(timeout=15)


if __name__=='__main__':
    main()
