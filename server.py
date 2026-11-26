#!/usr/bin/env python3
"""Heritage Manager local web UI (Python 3.12+; standard library HTTP server)."""
import argparse, base64, io, json, os, re, secrets, shutil, stat, subprocess, sys, tempfile, threading, time, webbrowser, mimetypes, zipfile
from pathlib import Path, PurePosixPath
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs, quote
from PIL import Image, ImageOps
from docx import Document
from core import engine as E
from core.projects import APP, config, project, projects, create, project_lock
from core.image_helpers import sha, valid, EXTS, require_heif

LOCK=threading.RLock(); TOKEN=secrets.token_urlsafe(32); JOBS={}; LIMIT=80*1024*1024
Image.MAX_IMAGE_PIXELS=50_000_000
OUTPUT_EXTS={'.docx','.xlsx','.zip','.csv','.html'}
PACKAGE_MANIFEST='heritage-package.json'

def setup(pid):
    p=project(pid); E.configure(p); rs=E.load(E.MAN); E.ensure_registry(rs); return p,rs

def item(rs,aid):
    r=next((r for r in rs if r['artifact_id']==aid),None)
    if r is None: raise ValueError('未知文物ID')
    return r

def component(name):
    if not isinstance(name,str) or not name or Path(name).name!=name or name in ('.','..') or name.startswith('.') or '\\' in name: raise ValueError('非法文件名')
    return name

def photo_path(r,name):
    component(name)
    if Path(name).suffix.lower() not in EXTS: raise ValueError('非法图片文件名')
    d=E.folder(r); p=d/name
    if p.is_symlink() or not p.is_file(): raise ValueError('图片不存在')
    return p

def input_doc(p,value=None):
    f=(p['root']/str(value)).resolve() if value else p['input']
    if not f.is_relative_to(p['root']) or f.suffix.lower()!='.docx' or not f.is_file(): raise ValueError('原稿必须为项目内的现有Word文件')
    if f.name.startswith('~$') or any(f.is_relative_to(p['paths'][k]) for k in ('output','images','cache','backup','trash')): raise ValueError('不能选择生成文件或资源/备份目录中的文件作为原稿')
    doc=Document(f)
    if doc.core_properties.identifier==E.GENERATED_ID or any(x.text.startswith('图像与出处　本次共嵌入') for x in doc.paragraphs): raise ValueError('请选择未插图的原稿')
    return f,doc

def document_options(p):
    files={p['input'],*p['root'].glob('*.docx')}
    d=p['root']/'documents'
    if d.exists():files.update(d.rglob('*.docx'))
    out=[]
    for f in sorted(files):
        if f.is_symlink():continue
        try:
            path,_=input_doc(p,str(f.relative_to(p['root'])));out.append(str(path.relative_to(p['root'])))
        except Exception:pass
    return list(dict.fromkeys(out))

def meta_from(data):
    return {k:str(data.get(k,'')).strip()[:4000] for k in ('图片名称','图片来源','馆藏信息','许可','说明')}

def inferred_image_name(filename,fallback=''):
    """Derive a readable image title from an uploaded client filename."""
    stem=Path(str(filename or '')).stem.strip()
    stem=re.sub(r'^[\s._-]*(?:\(?\d+(?:[._-]\d+)*\)?)[\s._-]+','',stem)
    stem=re.sub(r'[_-]+',' ',stem)
    stem=re.sub(r'\s+',' ',stem).strip()
    if re.fullmatch(r'\d+|(?:img|dscn?|pxl|photo|image|wechat|mmexport)\s*\d+',stem,re.I):stem=''
    return (stem or str(fallback or '').strip())[:4000]

def package_bytes(value):
    try:raw=base64.b64decode(value,validate=True)
    except Exception:raise ValueError('ZIP 数据编码无效')
    if not raw.startswith(b'PK') or len(raw)>55*1024*1024:raise ValueError('请选择不超过55MB的有效ZIP文件')
    return raw

def parse_package(raw,r):
    try:z=zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:raise ValueError('ZIP文件损坏或格式无效')
    with z:
        infos=z.infolist()
        if not 2<=len(infos)<=25:raise ValueError('资料包应包含1至20张图片和一份清单')
        names=[x.filename for x in infos]
        if len(names)!=len(set(names)):raise ValueError('ZIP中存在重名文件')
        total=0
        for x in infos:
            path=PurePosixPath(x.filename)
            mode=(x.external_attr>>16)&0o170000
            if path.is_absolute() or '..' in path.parts or '\\' in x.filename or not path.parts or x.flag_bits&1:raise ValueError('ZIP包含非法路径或加密文件')
            if mode==stat.S_IFLNK:raise ValueError('ZIP不能包含符号链接')
            if not x.is_dir():
                total+=x.file_size
                if x.file_size>20*1024*1024 and x.filename!=PACKAGE_MANIFEST:raise ValueError('资料包中单张图片不能超过20MB')
        if total>200*1024*1024:raise ValueError('ZIP解压后内容超过200MB')
        try:manifest_info=z.getinfo(PACKAGE_MANIFEST)
        except KeyError:raise ValueError(f'ZIP根目录缺少 {PACKAGE_MANIFEST}')
        if manifest_info.file_size>512*1024:raise ValueError('资料包清单超过512KB')
        try:manifest=json.loads(z.read(manifest_info).decode('utf-8-sig'))
        except Exception:raise ValueError('资料包清单不是有效的UTF-8 JSON')
        if not isinstance(manifest,dict) or manifest.get('schema_version')!=1:raise ValueError('资料包 schema_version 必须为 1')
        if manifest.get('artifact_id')!=r['artifact_id'] or manifest.get('artifact_name')!=r['name']:raise ValueError('资料包中的文物ID或名称与当前文物不一致')
        values=manifest.get('artifact',{})
        if not isinstance(values,dict):raise ValueError('artifact 必须是对象')
        artifact={k:str(values.get(k,'')).strip()[:(12000 if k in ('introduction','discovery_context','provenance') else 4000)] for k in E.ARTIFACT_TEXT_FIELDS}
        if artifact['image_url']:safe_url(artifact['image_url'])
        urls=[str(u).strip() for u in values.get('urls',[]) if str(u).strip()]
        if any(urlsplit(u).scheme not in ('http','https') or not urlsplit(u).netloc for u in urls):raise ValueError('资料包参考链接须为HTTP(S)网址')
        try:met_ids=[int(i) for i in values.get('met_ids',[])]
        except Exception:raise ValueError('Met对象编号必须为正整数列表')
        if any(i<=0 for i in met_ids):raise ValueError('Met对象编号必须为正整数列表')
        rows=manifest.get('images')
        if not isinstance(rows,list) or not 1<=len(rows)<=20:raise ValueError('images 必须包含1至20项')
        parsed=[];referenced={PACKAGE_MANIFEST}
        for row in rows:
            if not isinstance(row,dict):raise ValueError('每项图片信息必须是对象')
            name=str(row.get('file','')).strip();path=PurePosixPath(name)
            if len(path.parts)!=2 or path.parts[0]!='images' or Path(path.name).suffix.lower() not in EXTS:raise ValueError('图片必须放在 images/ 下并使用支持的图片扩展名')
            if name in referenced:raise ValueError('images 清单中存在重复文件')
            referenced.add(name)
            try:info=z.getinfo(name)
            except KeyError:raise ValueError('清单引用的图片不存在：'+name)
            image=z.read(info);ext=validate_bytes(image)
            meta={
                '图片名称':str(row.get('title','')).strip()[:4000] or inferred_image_name(path.name,r['name']),
                '图片来源':str(row.get('source','')).strip()[:4000],
                '馆藏信息':str(row.get('collection','')).strip()[:4000],
                '许可':str(row.get('license','')).strip()[:4000],
                '说明':str(row.get('description','')).strip()[:4000],
                '获取方式':'AI资料包导入'
            }
            parsed.append({'file':name,'bytes':image,'size':len(image),'format':ext.lstrip('.').upper(),'meta':meta})
        extras=[x for x in infos if not x.is_dir() and x.filename not in referenced and not x.filename.startswith('__MACOSX/')]
        if extras:raise ValueError('ZIP包含清单未引用的文件：'+extras[0].filename)
        return {'artifact':artifact,'urls':urls,'met_ids':met_ids,'images':parsed}

def package_summary(pkg,d):
    existing={sha(p.read_bytes()) for p in E.images(d)}
    fields={k:v for k,v in pkg['artifact'].items() if v}
    if pkg['urls']:fields['urls']=pkg['urls']
    if pkg['met_ids']:fields['met_ids']=pkg['met_ids']
    return {'fields':fields,'images':[{'file':x['file'],'title':x['meta']['图片名称'],'format':x['format'],'size':x['size'],'duplicate':sha(x['bytes']) in existing} for x in pkg['images']]}

def save_meta(p,m):
    dst=p.with_suffix('.txt')
    if dst.is_symlink():raise ValueError('拒绝写入符号链接')
    tmp=dst.with_name('.'+dst.name+'.'+secrets.token_hex(5))
    try:
        with tmp.open('x',encoding='utf-8') as f:
            for k,v in m.items():f.write(f'{k}：{str(v).replace(chr(10),"；")}\n')
        tmp.replace(dst)
    finally:tmp.unlink(missing_ok=True)

def validate_bytes(raw):
    if not raw or len(raw)>20*1024*1024:raise ValueError('单张图片大小上限20MB')
    require_heif(raw)
    with Image.open(io.BytesIO(raw)) as im:
        if im.width*im.height>50_000_000:raise ValueError('图片像素过大')
        fmt=im.format;im.verify()
    with Image.open(io.BytesIO(raw)) as im:im.load()
    ext={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp','TIFF':'.tiff','BMP':'.bmp','HEIF':'.heic','HEIC':'.heic'}.get(fmt)
    if not ext:raise ValueError('不支持的图片格式')
    return ext

def append_photo(r,raw,m):
    ext=validate_bytes(raw);d=E.folder(r,True)
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/('upload'+ext);p.write_bytes(raw);return E.copy_image(p,d,m)

def current_order(d):return [f.name for f in E.images(d)]
def save_order(d,names):E.save(d/'.image_order.json',names)

def trash_photo(f,root,aid):
    base=root/aid
    if base.is_symlink():raise ValueError('回收目录不能是符号链接')
    t=base/(time.strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(4));t.mkdir(parents=True)
    old=E.record_meta(f); side=f.with_suffix('.txt')
    # Copy a complete recoverable version first, then remove the live version.
    shutil.copy2(f,t/f.name)
    if side.is_file() and not side.is_symlink():shutil.copy2(side,t/side.name)
    else:save_meta(t/f.name,old)
    if (t/f.name).read_bytes()!=f.read_bytes():raise ValueError('回收备份校验失败')
    f.unlink()
    if side.exists() and not side.is_symlink():side.unlink()
    return t

def replace_photo(r,f,raw,m,root):
    ext=validate_bytes(raw);d=f.parent;dest=f.with_suffix(ext);order=current_order(d)
    if dest!=f and dest.exists():raise ValueError('相同序号的目标格式已存在')
    digest=sha(raw)
    if any(q!=f and sha(q.read_bytes())==digest for q in E.images(d)):raise ValueError('与该文物已有图片重复')
    old=E.record_meta(f);tmp=d/('.replace-'+secrets.token_hex(8));tmp.write_bytes(raw)
    try:
        t=trash_photo(f,root,r['artifact_id'])
        try:
            tmp.replace(dest);save_meta(dest,{**old,**m,'获取方式':'人工替换'})
            save_order(d,[dest.name if x==f.name else x for x in order]);return dest
        except Exception:
            dest.unlink(missing_ok=True);dest.with_suffix('.txt').unlink(missing_ok=True)
            shutil.copy2(t/f.name,f)
            side=t/f.with_suffix('.txt').name
            if side.exists():shutil.copy2(side,f.with_suffix('.txt'))
            save_order(d,order);raise
    finally:tmp.unlink(missing_ok=True)

def safe_url(url):
    u=urlsplit(url);hosts=config()['download']['allowed_hosts']
    if u.scheme!='https' or u.hostname not in hosts or u.username or u.password or u.port not in (None,443):raise ValueError('仅允许 config.toml 中的可信HTTPS图片域名')
    return url

def url_bytes(url):
    import requests
    with requests.Session() as s:
        s.trust_env=False
        with s.get(safe_url(url),timeout=(8,25),stream=True,allow_redirects=False,headers={'User-Agent':'HeritageManager/1.8','Accept':'image/*'}) as resp:
            if resp.status_code!=200:raise ValueError(f'图片请求失败：HTTP {resp.status_code}（不自动跟随跳转）')
            chunks=[];size=0
            for b in resp.iter_content(65536):
                size+=len(b)
                if size>20*1024*1024:raise ValueError('图片超过20MB')
                chunks.append(b)
            return b''.join(chunks)

def output_list(p):
    root=p['paths']['output']
    if not root.exists():return []
    files=[f for f in root.rglob('*') if f.is_file() and not f.is_symlink() and f.resolve().is_relative_to(root) and f.suffix.lower() in OUTPUT_EXTS and not any(k.startswith('.') for k in f.relative_to(root).parts)]
    files.sort(key=lambda f:f.stat().st_mtime,reverse=True)
    return [{'path':str(f.relative_to(root)),'size':f.stat().st_size,'time':time.strftime('%Y-%m-%d %H:%M',time.localtime(f.stat().st_mtime))} for f in files[:100]]

def busy():return any(j['state']=='running' for j in JOBS.values())

def job_start(p,extra):
    if busy():raise ValueError('已有构建任务运行中')
    jid=secrets.token_hex(8);job={'state':'running','log':[],'code':None};JOBS[jid]=job
    cmd=[sys.executable,str(APP/'build.py'),'--project-dir',str(p['root']),*extra]
    def worker():
        try:
            env={**os.environ,'PYTHONUNBUFFERED':'1'}
            with subprocess.Popen(cmd,cwd=p['root'],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',env=env) as proc:
                for line in proc.stdout:
                    with LOCK:job['log'].append(line.rstrip());job['log']=job['log'][-3000:]
                code=proc.wait()
            with LOCK:job.update(state='done' if code==0 else 'failed',code=code)
        except Exception as e:
            with LOCK:job['log'].append(str(e));job['state']='failed'
    threading.Thread(target=worker,daemon=True).start();return jid

class Handler(BaseHTTPRequestHandler):
    def reply(self,data,code=200,ctype='application/json; charset=utf-8',download=None):
        b=json.dumps(data,ensure_ascii=False).encode() if isinstance(data,(dict,list)) else data.encode() if isinstance(data,str) else data
        self.send_response(code);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Cross-Origin-Resource-Policy','same-origin');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if download:self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(download,safe=''))
        self.end_headers();self.wfile.write(b)
    def guard(self,post=False):
        host=self.headers.get('Host','');expected=f'127.0.0.1:{self.server.server_port}'
        if host not in (expected,f'localhost:{self.server.server_port}'):raise PermissionError('仅允许本机访问')
        if self.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):raise PermissionError('拒绝跨站请求')
        if post and (self.headers.get('X-Heritage-Token')!=TOKEN or self.headers.get('Origin') not in (None,'http://'+host)):raise PermissionError('请求校验失败')
    def do_GET(self):
        try:
            self.guard();u=urlsplit(self.path);q=parse_qs(u.query);pid=q.get('project',[None])[0]
            if u.path=='/':return self.reply((APP/'web/index.html').read_text(encoding='utf-8').replace('__TOKEN__',TOKEN),ctype='text/html; charset=utf-8')
            if u.path=='/api/projects':return self.reply([{'id':x['id'],'name':x['name']} for x in projects()])
            if u.path=='/api/job':
                with LOCK:return self.reply(JOBS.get(q.get('id',[''])[0],{'state':'unknown','log':[]}))
            with LOCK:
                p,rs=setup(pid)
                if u.path=='/api/items':
                    f,doc=input_doc(p,q.get('input',[None])[0]);rows,extras,unknown=E.assess(doc,rs)
                    data=[]
                    for x in rows:
                        r=x['r'];data.append({'id':x['aid'],'name':r['name'],'group':r.get('civilization',''),'chapter':x['idx'],'status':x['status'],'directory':str(x['d'] or ''),'urls':r.get('urls',[]),'info':{k:r.get(k,'' if k!='met_ids' else []) for k in (*E.ARTIFACT_TEXT_FIELDS,'met_ids')},'photos':[{'name':f.name,'meta':E.record_meta(f)} for f in x['pics']]})
                    return self.reply({'items':data,'input':str(f.relative_to(p['root'])),'documents':document_options(p),'output':str(p['paths']['output'].relative_to(p['root'])),'extras':extras,'unknown':unknown})
                if u.path=='/api/photo':
                    r=item(rs,q.get('id',[''])[0]);f=photo_path(r,q.get('file',[''])[0])
                    if q.get('thumb',['0'])[0]=='1' or f.suffix.lower() in ('.tif','.tiff','.heic','.heif'):
                        # TIFF display uses a JPEG preview; original is retained on disk.
                        with Image.open(f) as im:
                            im=ImageOps.exif_transpose(im);im.thumbnail((500,380) if q.get('thumb',['0'])[0]=='1' else (1800,1800));buf=io.BytesIO();im.convert('RGB').save(buf,'JPEG',quality=86)
                        return self.reply(buf.getvalue(),ctype='image/jpeg')
                    return self.reply(f.read_bytes(),ctype=mimetypes.guess_type(f.name)[0] or 'application/octet-stream')
                if u.path=='/api/trash':
                    aid=q.get('id',[''])[0];item(rs,aid);d=p['paths']['trash']/aid
                    return self.reply([{'key':t.name,'files':[f.name for f in E.images(t)]} for t in sorted(d.iterdir()) if t.is_dir() and not t.is_symlink()] if d.is_dir() and not d.is_symlink() else [])
                if u.path=='/api/outputs':return self.reply(output_list(p))
                if u.path=='/api/download':
                    root=p['paths']['output'];f=(root/q.get('file',[''])[0]).resolve()
                    if not f.is_relative_to(root) or not f.is_file() or f.suffix.lower() not in OUTPUT_EXTS:raise ValueError('成果文件不存在或路径无效')
                    return self.reply(f.read_bytes(),ctype='application/octet-stream',download=f.name)
            return self.reply({'error':'未知接口'},404)
        except PermissionError as e:self.reply({'error':str(e)},403)
        except Exception as e:self.reply({'error':str(e)},400)
    def do_POST(self):
        try:
            self.guard(True);n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=LIMIT:raise ValueError('请求为空或超过80MB')
            if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('仅接受JSON请求')
            data=json.loads(self.rfile.read(n));action=urlsplit(self.path).path
            with LOCK:
                if busy():raise ValueError('构建运行中，请完成后再修改图片')
                if action=='/api/create':return self.reply({'root':str(create(data['id'],data['name'],data.get('prefix','AR')))})
                p,rs=setup(data.get('project'))
                if action in ('/api/build','/api/register','/api/repair','/api/check'):
                    f,_=input_doc(p,data.get('input'));extra=['-i',str(f)]
                    if action=='/api/build':
                        if data.get('offline',True):extra.append('--offline')
                        if data.get('rights'):extra.append('--allow-rights-reserved')
                        if data.get('index'):extra.append('--index')
                        if data.get('prefix'):extra+=['--prefix',str(data['prefix'])]
                        base=p['paths']['output']
                        if data.get('output'):
                            base=(p['root']/str(data['output'])).resolve()
                            if not base.is_relative_to(p['paths']['output']):raise ValueError('Web输出目录必须位于配置的output下')
                            extra+=['--output-dir',str(base)]
                        if data.get('word') and not data.get('index'):
                            name=component(data['word'])
                            if Path(name).suffix.lower()!='.docx':raise ValueError('Word输出只接受.docx文件名')
                            extra+=['-o',str(base/name)]
                    elif action=='/api/check':extra.append('--check')
                    else:
                        heading=str(data.get('heading','')).strip()
                        if not heading:raise ValueError('请输入完整三级标题')
                        extra+=['--register' if action.endswith('register') else '--repair','--heading',heading]
                        if data.get('source'):extra+=['--source',str(data['source'])]
                        if action.endswith('repair'):
                            item(rs,data['id']);extra+=['--artifact-id',data['id']]+(['--accept-name-change'] if data.get('accept') else [])
                    return self.reply({'job':job_start(p,extra)})
                if action not in ('/api/upload','/api/url','/api/restore','/api/meta','/api/delete','/api/replace','/api/order','/api/info','/api/open-dir','/api/package-preview','/api/package-import'):return self.reply({'error':'未知接口'},404)
                with project_lock(p['root']):
                    rs=E.load(E.MAN);E.ensure_registry(rs)
                    r=item(rs,data['id']);m=meta_from(data.get('meta',{}));d=E.folder(r,action not in ('/api/package-preview','/api/package-import'))
                    if action in ('/api/package-preview','/api/package-import'):
                        pkg=parse_package(package_bytes(data.get('data','')),r)
                        if action=='/api/package-preview':return self.reply(package_summary(pkg,d))
                        overwrite=bool(data.get('overwrite'));old=dict(r);info=d/'artifact.json';old_info=E.load(info) if info.is_file() and not info.is_symlink() else None;created=[];updated=[]
                        E.backup(p['input'])
                        try:
                            new_count=0
                            for image in pkg['images']:
                                file,new=append_photo(r,image['bytes'],image['meta']);new_count+=new
                                if new:created.append(file)
                            for k,v in pkg['artifact'].items():
                                if v and (overwrite or not r.get(k)):r[k]=v;updated.append(k)
                            if pkg['urls']:
                                r['urls']=pkg['urls'] if overwrite else list(dict.fromkeys([*r.get('urls',[]),*pkg['urls']]));updated.append('urls')
                            if pkg['met_ids']:
                                r['met_ids']=pkg['met_ids'] if overwrite else list(dict.fromkeys([*r.get('met_ids',[]),*pkg['met_ids']]));updated.append('met_ids')
                            E.save(E.MAN,rs);E.folder(r,True)
                            return self.reply({'ok':True,'new_images':new_count,'duplicates':len(pkg['images'])-new_count,'updated_fields':list(dict.fromkeys(updated))})
                        except Exception:
                            for file in created:file.unlink(missing_ok=True);file.with_suffix('.txt').unlink(missing_ok=True)
                            r.clear();r.update(old);E.save(E.MAN,rs)
                            if old_info is None:info.unlink(missing_ok=True)
                            else:E.save(info,old_info)
                            raise
                    if action=='/api/open-dir':
                        if sys.platform=='darwin':subprocess.Popen(['open',str(d)])
                        else:raise ValueError('本功能仅在Mac上自动打开Finder；请复制目录路径')
                        return self.reply({'ok':True})
                    if action=='/api/info':
                        vals=data.get('info',{});new={k:str(vals.get(k,'')).strip()[:(12000 if k in ('introduction','discovery_context','provenance') else 4000)] for k in E.ARTIFACT_TEXT_FIELDS}
                        if new['image_url']:safe_url(new['image_url'])
                        urls=[str(u).strip() for u in vals.get('urls',[]) if str(u).strip()]
                        if any(urlsplit(u).scheme not in ('http','https') or not urlsplit(u).netloc for u in urls):raise ValueError('参考链接须为HTTP(S)网址')
                        ids=[int(i) for i in vals.get('met_ids',[])];
                        if any(i<=0 for i in ids):raise ValueError('Met馆藏对象编号必须为正整数')
                        E.backup(p['input']);r.update(new,urls=urls,met_ids=ids);E.folder(r,True);E.save(E.MAN,rs);return self.reply({'ok':True})
                    if action=='/api/upload':
                        files=data.get('files',[])
                        if not 1<=len(files)<=20:raise ValueError('每批1至20张')
                        result=[]
                        for f in files:
                            try:
                                title=str(f.get('title') or m.get('图片名称') or '').strip()[:4000] or inferred_image_name(f.get('name'),r['name'])
                                raw=base64.b64decode(f['data'],validate=True);file,new=append_photo(r,raw,{**m,'图片名称':title,'获取方式':'人工上传'});result.append({'name':file.name,'new':new,'title':title})
                            except Exception as ex:result.append({'error':str(ex),'input':f.get('name','')})
                        return self.reply(result)
                    if action=='/api/url':
                        if not data.get('rights'):raise ValueError('请确认有权使用该图片')
                        url=safe_url(data['url']);file,new=append_photo(r,url_bytes(url),{**m,'图片来源':m['图片来源'] or url,'获取方式':'人工URL导入'});return self.reply({'name':file.name,'new':new})
                    if action=='/api/restore':
                        key=component(data['key']);name=component(data['file']);t=p['paths']['trash']/r['artifact_id']/key;f=t/name
                        if not f.is_file() or f.is_symlink() or not f.resolve().is_relative_to(p['paths']['trash']):raise ValueError('回收图片不存在')
                        file,new=E.copy_image(f,d,E.record_meta(f));return self.reply({'name':file.name,'new':new})
                    f=photo_path(r,data['file'])
                    if action=='/api/meta':save_meta(f,{**E.record_meta(f),**m});return self.reply({'ok':True})
                    if action=='/api/delete':
                        names=current_order(d);trash_photo(f,p['paths']['trash'],r['artifact_id']);save_order(d,[n for n in names if n!=f.name]);return self.reply({'ok':True})
                    if action=='/api/replace':
                        raw=base64.b64decode(data['data'],validate=True);dest=replace_photo(r,f,raw,m,p['paths']['trash']);return self.reply({'name':dest.name})
                    if action=='/api/order':
                        names=current_order(d);i=names.index(f.name);delta=int(data['delta'])
                        if delta not in (-1,1) or not 0<=i+delta<len(names):raise ValueError('已到排序边界')
                        names[i],names[i+delta]=names[i+delta],names[i];save_order(d,names);return self.reply({'ok':True})
            return self.reply({'error':'未知接口'},404)
        except PermissionError as e:self.reply({'error':str(e)},403)
        except Exception as e:self.reply({'error':str(e)},400)

def main():
    a=argparse.ArgumentParser(description='Heritage Manager 1.8 本地Web服务');a.add_argument('--port',type=int,default=config()['server']['port']);a.add_argument('--no-browser',action='store_true');args=a.parse_args()
    s=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);url=f'http://127.0.0.1:{s.server_port}';print(url,flush=True)
    if not args.no_browser:webbrowser.open(url)
    try:s.serve_forever()
    except KeyboardInterrupt:pass
    finally:s.server_close()
if __name__=='__main__':main()
