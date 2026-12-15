#!/usr/bin/env python3
"""Heritage Manager local web UI (Python 3.12+; standard library HTTP server)."""
import argparse, base64, io, json, os, re, secrets, shutil, stat, subprocess, sys, tempfile, threading, time, webbrowser, mimetypes, zipfile
from functools import lru_cache
from pathlib import Path, PurePosixPath
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs, quote
from PIL import Image, ImageOps
from docx import Document
from core import engine as E
from core import image_search
from core.museum_visits import VisitLibrary, file_identity, inspect_image
from core.onlyoffice import API_SCRIPT as OFFICE_SCRIPT, ORIGIN as OFFICE_ORIGIN, OnlyOffice
from core.study_materials import (MAX_UPLOAD as STUDY_UPLOAD_LIMIT, StudyLibrary, INLINE_IMAGE_TYPES,
                                  CONVERTED_IMAGE_EXTENSIONS, PREVIEW_IMAGE_EXTENSIONS)
from core.projects import APP, config, project, projects, create, project_lock, workspace
from core.image_helpers import sha, valid, EXTS, require_heif, IMAGE_FORMAT_EXTENSIONS, IMAGE_META_SCHEMA, IMAGE_META_FIELDS, PACKAGE_REQUIRED_FIELDS

LOCK=threading.RLock(); TOKEN=secrets.token_urlsafe(32); JOBS={}
SEARCH_JOBS={}
VISITS=VisitLibrary(workspace().parent/'文博足迹')
STUDY=StudyLibrary(VISITS)
OFFICE=OnlyOffice.load(APP)
LIMIT=300*1024*1024
PACKAGE_LIMIT=200*1024*1024
PACKAGE_UNPACKED_LIMIT=1024*1024*1024
PACKAGE_ENTRY_LIMIT=2000
PACKAGE_IMAGE_LIMIT=50*1024*1024
Image.MAX_IMAGE_PIXELS=50_000_000
OUTPUT_EXTS={'.docx','.xlsx','.zip','.csv','.html'}

def setup(pid):
    p=project(pid); E.configure(p); rs=E.load(E.MAN); E.ensure_registry(rs); return p,rs

def gallery_photos():
    rows=VISITS.gallery_photos()
    errors=[]
    try:
        workspaces=projects()
    except (OSError,ValueError):
        return {'photos':rows,'errors':['无法读取图鉴工坊的项目列表。']}
    with LOCK:
        for workspace_project in workspaces:
            try:
                E.configure(workspace_project)
                records=E.load(E.MAN)
                E.ensure_registry(records)
            except (OSError,ValueError):
                errors.append('无法读取图鉴工坊项目「'+workspace_project['name']+'」。')
                continue
            unreadable=0
            for record in records:
                try:
                    photos=[{
                        'source':'workshop','project':workspace_project['id'],'artifact':record['artifact_id'],
                        'file':image.name,'name':E.record_meta(image).get('图片名称') or record['name'],
                        'context':workspace_project['name'],'artifact_names':[record['name']],
                    } for image in E.images(E.folder(record))]
                    rows.extend(photos)
                except (OSError,ValueError):
                    unreadable+=1
            if unreadable:
                errors.append(f"图鉴工坊项目「{workspace_project['name']}」有 {unreadable} 件文物的照片无法读取。")
    return {'photos':rows,'errors':errors}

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

@lru_cache(maxsize=4096)
def validate_workshop_photo(path, revision):
    return valid(path)

def workshop_photo_valid(path):
    try:
        return validate_workshop_photo(path,file_identity(path.stat()))
    except OSError:
        return False

@lru_cache(maxsize=128)
def workshop_photo_previews(path, revision):
    """Keep both JPEG sizes together for each unchanged source file."""
    return {}

def workshop_jpeg(path, thumbnail):
    previews=workshop_photo_previews(path,file_identity(path.stat()))
    variant='thumbnail' if thumbnail else 'preview'
    if variant in previews:
        return previews[variant]
    source=io.BytesIO(previews['preview']) if thumbnail and 'preview' in previews else path
    with Image.open(source) as image, io.BytesIO() as output:
        upright=ImageOps.exif_transpose(image)
        upright.thumbnail((500,380) if thumbnail else (1800,1800))
        upright.convert('RGB').save(output,'JPEG',quality=86)
        previews[variant]=output.getvalue()
    return previews[variant]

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
    values={}
    for field in IMAGE_META_SCHEMA:
        key=field['key']
        value=str(data.get(key,''))
        values[key]=value[:12000] if field['multiline'] else value.strip()[:4000]
    return values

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
    if not raw.startswith(b'PK') or len(raw)>PACKAGE_LIMIT:raise ValueError('请选择不超过200MB的有效ZIP文件')
    return raw

def parse_package(raw,r):
    try:z=zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:raise ValueError('ZIP文件损坏或格式无效')
    with z:
        infos=[x for x in z.infolist() if not x.is_dir() and not x.filename.startswith('__MACOSX/')]
        if not infos or len(infos)>PACKAGE_ENTRY_LIMIT or len(infos)%2:raise ValueError('资料包必须由同名图片和JSON成对组成，且文件数量不能异常')
        names=[x.filename.casefold() for x in infos]
        if len(names)!=len(set(names)):raise ValueError('ZIP中存在重名文件')
        total=0
        for x in infos:
            path=PurePosixPath(x.filename)
            mode=(x.external_attr>>16)&0o170000
            if path.is_absolute() or len(path.parts)!=1 or '..' in path.parts or '\\' in x.filename or x.flag_bits&1:raise ValueError('ZIP文件必须直接放在根目录，且不能包含非法路径或加密文件')
            if mode==stat.S_IFLNK:raise ValueError('ZIP不能包含符号链接')
            total+=x.file_size
            if x.file_size>PACKAGE_IMAGE_LIMIT:raise ValueError('资料包中单个文件不能超过50MB')
        if total>PACKAGE_UNPACKED_LIMIT:raise ValueError('ZIP解压后内容超过1GB安全上限')
        image_list=[x for x in infos if Path(x.filename).suffix.lower() in EXTS];meta_list=[x for x in infos if Path(x.filename).suffix.lower()=='.json']
        image_infos={Path(x.filename).stem.casefold():x for x in image_list};meta_infos={Path(x.filename).stem.casefold():x for x in meta_list}
        if len(image_list)+len(meta_list)!=len(infos) or len(image_infos)!=len(image_list) or len(meta_infos)!=len(meta_list) or len(image_infos)!=len(meta_infos) or set(image_infos)!=set(meta_infos) or not image_infos:raise ValueError('每张图片必须配有一个同名JSON，且不能包含其他文件')
        def pair_key(stem):
            m=re.match(r'^(\d+)',stem);return (0,int(m[1]),stem) if m else (1,0,stem)
        parsed=[]
        for stem in sorted(image_infos,key=pair_key):
            image_info=image_infos[stem];meta_info=meta_infos[stem]
            if meta_info.file_size>1024*1024:raise ValueError('单个JSON不能超过1MB')
            try:meta=json.loads(z.read(meta_info).decode('utf-8-sig'))
            except Exception:raise ValueError(meta_info.filename+' 不是有效的UTF-8 JSON')
            if not isinstance(meta,dict):raise ValueError(meta_info.filename+' 的顶层必须是JSON对象')
            missing=[k for k in PACKAGE_REQUIRED_FIELDS if k not in meta];unknown=[k for k in meta if k not in IMAGE_META_FIELDS]
            if missing:raise ValueError(meta_info.filename+' 缺少字段：'+'、'.join(missing))
            if unknown:raise ValueError(meta_info.filename+' 包含未知字段：'+'、'.join(unknown))
            if any(not isinstance(value,str) for value in meta.values()):raise ValueError(meta_info.filename+' 的字段值必须全部是文本')
            image=z.read(image_info)
            try:
                ext=validate_bytes(image,PACKAGE_IMAGE_LIMIT)
            except (ValueError, OSError, Image.DecompressionBombError) as exc:
                raise ValueError(f'{image_info.filename}：{exc}') from exc
            meta=meta_from(meta)
            meta['图片名称']=meta['图片名称'] or inferred_image_name(image_info.filename,r['name']);meta['获取方式']='图片资料包导入'
            parsed.append({'file':image_info.filename,'metadata_file':meta_info.filename,'bytes':image,'size':len(image),'format':ext.lstrip('.').upper(),'ext':ext,'meta':meta})
        return {'images':parsed}

def preview_jpeg(raw,size,quality=78):
    with Image.open(io.BytesIO(raw)) as image:
        image.thumbnail(size)
        thumbnail=ImageOps.exif_transpose(image).convert('RGB')
        with io.BytesIO() as buf:
            thumbnail.save(buf,'JPEG',quality=quality)
            return buf.getvalue()

def package_thumbnail(raw):
    return 'data:image/jpeg;base64,'+base64.b64encode(preview_jpeg(raw,(320,240))).decode('ascii')

def package_summary(pkg,d):
    existing={sha(p.read_bytes()) for p in E.images(d)}
    result=[]
    for image in pkg['images']:
        meta=image['meta']
        result.append({
            'file':image['file'],'metadata_file':image['metadata_file'],
            'title':meta['图片名称'],'description':meta['说明'],
            'filled_fields':sum(bool(meta.get(key)) for key in IMAGE_META_FIELDS),
            'format':image['format'],'size':image['size'],
            'duplicate':sha(image['bytes']) in existing,
            'thumbnail':package_thumbnail(image['bytes']),
        })
    return {'images':result}

def selected_package_images(images,files):
    by_name={image['file']:image for image in images}
    if not isinstance(files,list) or not files or len(files)>len(by_name):
        raise ValueError('请选择至少一张要导入的图片')
    if not all(isinstance(name,str) and name in by_name for name in files):
        raise ValueError('图片选择中包含不在资料包里的文件')
    if len(set(files))!=len(files):
        raise ValueError('图片选择中包含重复文件')
    return [by_name[name] for name in files]

def save_meta(p,m):
    dst=p.with_suffix('.json')
    if dst.is_symlink():raise ValueError('拒绝写入符号链接')
    tmp=dst.with_name('.'+dst.name+'.'+secrets.token_hex(5))
    try:
        with tmp.open('x',encoding='utf-8') as f:json.dump(m,f,ensure_ascii=False,indent=2)
        tmp.replace(dst)
    finally:tmp.unlink(missing_ok=True)

def validate_bytes(raw,max_bytes=20*1024*1024):
    if not raw or len(raw)>max_bytes:raise ValueError(f'单张图片大小上限{max_bytes//1024//1024}MB')
    require_heif(raw)
    with Image.open(io.BytesIO(raw)) as im:
        if im.width*im.height>50_000_000:raise ValueError('图片像素过大')
        fmt=im.format
        ext=IMAGE_FORMAT_EXTENSIONS.get(fmt)
        if not ext:raise ValueError(f'不支持的图片格式（{fmt or "未知"}）')
        im.verify()
    with Image.open(io.BytesIO(raw)) as im:im.load()
    return ext

def append_photo(r,raw,m,*,validated_ext=None,preserve_empty=False):
    ext=validated_ext or validate_bytes(raw);d=E.folder(r,True)
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/('upload'+ext);p.write_bytes(raw)
        return E.copy_image(p,d,m,fill_missing_meta=validated_ext is None,preserve_empty=preserve_empty)

def current_order(d):return [f.name for f in E.images(d)]
def save_order(d,names):E.save(d/'.image_order.json',names)

def import_image_rows(record,directory,images,*,preserve_empty=False):
    previous_order=current_order(directory)
    created=[]
    total=0
    try:
        for image in images:
            total+=1
            file,new=append_photo(record,image['bytes'],image['meta'],validated_ext=image['ext'],
                                  preserve_empty=preserve_empty)
            if new:
                created.append(file)
        if created:
            save_order(directory,previous_order+[file.name for file in created])
    except Exception:
        for file in created:
            file.unlink(missing_ok=True)
            file.with_suffix('.json').unlink(missing_ok=True)
        raise
    return {'ok':True,'new_images':len(created),'duplicates':total-len(created)}

def search_directory(project,aid):
    root=project['paths']['cache']/'image_search'
    directory=root/component(aid)
    if root.is_symlink() or directory.is_symlink():
        raise ValueError('搜图草稿目录不能是符号链接')
    return directory

def search_draft(project,aid):
    path=search_directory(project,aid)/'draft.json'
    if path.is_symlink():
        raise ValueError('搜图草稿不能是符号链接')
    return E.load(path) if path.is_file() else None

def search_candidate_file(directory,candidate_id):
    if not isinstance(candidate_id,str) or not re.fullmatch(r'[0-9a-f]{64}',candidate_id):
        raise ValueError('无效的候选图片编号')
    path=directory/(candidate_id+'.image')
    if path.is_symlink():
        raise ValueError('候选图片不能是符号链接')
    return path

def save_search_draft(project,aid,state,pictures,warnings):
    directory=search_directory(project,aid)
    previous=search_draft(project,aid)
    if not pictures and previous and previous['state']=='review' and state!='skipped':
        previous['warnings']=['本次重试没有新候选，保留上次待审核结果。',*warnings]
        E.save(directory/'draft.json',previous)
        return 'review'
    candidates=[]
    for picture in pictures:
        path=search_candidate_file(directory,picture['id'])
        path.parent.mkdir(parents=True,exist_ok=True)
        if not path.exists():
            with path.open('xb') as out:
                out.write(picture['raw'])
        candidates.append({key:value for key,value in picture.items() if key!='raw'})
    draft={'revision':secrets.token_hex(8),'state':state,'candidates':candidates,'warnings':warnings}
    E.save(directory/'draft.json',draft)
    retained={x['id'] for x in candidates}
    for candidate in (previous or {}).get('candidates',[]):
        if candidate['id'] not in retained:
            search_candidate_file(directory,candidate['id']).unlink(missing_ok=True)
    return state

def start_image_search(project,records,limit,keyword):
    previous=SEARCH_JOBS.get(project['root'])
    if previous and previous['running']:
        raise ValueError('当前项目已有搜图任务运行中')
    job={'running':True,'items':{r['artifact_id']:'queued' for r in records},'error':''}
    SEARCH_JOBS[project['root']]=job
    extra_hosts=config()['download'].get('allowed_hosts',[])
    def worker():
        client=None
        try:
            client=image_search.PublicSources(extra_hosts)
            for record in records:
                aid=record['artifact_id']
                with LOCK:
                    job['items'][aid]='searching'
                try:
                    photos,warnings=image_search.discover(record,limit,client,validate_bytes,keyword)
                    fetched={}
                    for candidate in photos:
                        if time.monotonic()>=client.request_deadline:
                            break
                        source=candidate['source']
                        if source not in fetched:
                            try:
                                fetched[source]=client.details(source)
                            except (ValueError,OSError,TypeError,KeyError) as exc:
                                fetched[source]={}
                                warnings.append(f'出处详情读取失败：{exc}')
                        image_search.merge_candidate_details(candidate,fetched[source])
                    state='review' if photos else 'failed' if warnings else 'missing'
                except Exception as exc:
                    photos,warnings,state=[],[str(exc)],'failed'
                with LOCK:
                    try:
                        job['items'][aid]=save_search_draft(project,aid,state,photos,warnings)
                    except Exception as exc:
                        job['items'][aid]='failed'
                        job['error']=f'{aid} 草稿保存失败：{exc}'
        except Exception as exc:
            with LOCK:
                job['error']=str(exc)
                for aid,state in job['items'].items():
                    if state in ('queued','searching'):
                        job['items'][aid]='failed'
        finally:
            if client:
                client.close()
            with LOCK:
                job['running']=False
    threading.Thread(target=worker,daemon=True).start()

def enrich_search_drafts(project,records):
    previous=SEARCH_JOBS.get(project['root'])
    if previous and previous['running']:
        raise ValueError('当前项目已有搜图任务运行中')
    work=[(record,draft) for record in records
          if (draft:=search_draft(project,record['artifact_id'])) and draft['state']=='review']
    if not work:
        raise ValueError('没有待审核的候选图片')
    job={'running':True,'items':{record['artifact_id']:'queued' for record,_ in work},
         'error':'','kind':'enrich','fields_added':0,'titles_changed':0}
    SEARCH_JOBS[project['root']]=job
    extra_hosts=config()['download'].get('allowed_hosts',[])

    def worker():
        client=None
        try:
            client=image_search.PublicSources(extra_hosts)
            fetched={}
            for record,draft in work:
                aid=record['artifact_id']
                with LOCK:
                    job['items'][aid]='searching'
                fields_added=titles_changed=0
                notes=[]
                candidates=search_candidates(draft,record)
                prior_titles={candidate['id']:candidate['meta'].get('图片名称','') for candidate in draft['candidates']}
                client.request_deadline=time.monotonic()+image_search.ARTIFACT_SEARCH_SECONDS
                for candidate in candidates.values():
                    old_meta=candidate['meta']
                    source=candidate['source']
                    try:
                        if source not in fetched:
                            fetched[source]=client.details(source)
                        fields=fetched[source]
                    except (ValueError,OSError,TypeError,KeyError) as exc:
                        fields={}
                        notes.append(f'出处详情读取失败：{exc}')
                    fields_added+=image_search.merge_candidate_details(candidate,fields)
                    if old_meta['图片名称']!=prior_titles[candidate['id']]:
                        titles_changed+=1
                with LOCK:
                    try:
                        latest=search_draft(project,aid)
                        if not latest or latest['revision']!=draft['revision']:
                            job['items'][aid]=(latest or {}).get('state','skipped')
                            continue
                        updated=list(candidates.values())
                        if updated!=draft['candidates'] or notes:
                            E.save(search_directory(project,aid)/'draft.json',{
                                **draft,'revision':secrets.token_hex(8),'candidates':updated,
                                'warnings':list(dict.fromkeys([*notes,*draft['warnings']]))[:8],
                            })
                        job['items'][aid]='review'
                        job['fields_added']+=fields_added
                        job['titles_changed']+=titles_changed
                    except OSError as exc:
                        job['items'][aid]='failed'
                        job['error']=f'{aid} 草稿保存失败：{exc}'
        except Exception as exc:
            with LOCK:
                job['error']=str(exc)
                for aid,status in job['items'].items():
                    if status in ('queued','searching'):
                        job['items'][aid]='failed'
        finally:
            if client:
                client.close()
            with LOCK:
                job['running']=False
    threading.Thread(target=worker,daemon=True).start()

def image_search_queue(project,records):
    job=SEARCH_JOBS.get(project['root'],{'running':False,'items':{},'error':''})
    registry={record['artifact_id']:record for record in records}
    recent=job['items']
    rows=[]
    for aid in dict.fromkeys([*recent,*registry]):
        if aid not in registry:
            continue
        record=registry[aid]
        draft=search_draft(project,aid)
        current=recent.get(aid)
        if current not in ('queued','searching'):
            current=(draft or {}).get('state') or current
        if current:
            rows.append({
                'id':aid,'name':record['name'],'state':current,
                'count':len(draft['candidates']) if draft else 0,
                'pending':bool(draft and draft['state']=='review'),
                'warnings':draft['warnings'] if draft else [],
            })
    done=sum(status not in ('queued','searching') for status in recent.values())
    return {'running':job['running'],'done':done,'total':len(recent),'batch_ids':list(recent),'rows':rows,'error':job['error'],
            'kind':job.get('kind','search'),'fields_added':job.get('fields_added',0),'titles_changed':job.get('titles_changed',0)}

def search_candidates(draft,record):
    result={}
    for candidate in draft['candidates']:
        source_meta=candidate['meta']
        title=source_meta.get('图片名称') or ''
        original=candidate.get('original_title',title)
        meta={**source_meta,'图片名称':image_search.candidate_title(title or original,record['name'],original)}
        result[candidate['id']]={**candidate,'original_title':original,'meta':meta}
    return result

def search_detail_links(record,candidate):
    links=[]
    for url in dict.fromkeys([candidate['source'],candidate.get('detail_url'),*(record.get('urls') or [])]):
        if not url:
            continue
        try:
            target=urlsplit(url)
            if target.scheme not in ('https','http') or not target.hostname or target.username or target.password:
                continue
            links.append(url)
        except (TypeError,ValueError):
            continue
    return links

def replacement_bytes(value):
    if not isinstance(value,str) or len(value)>4*((image_search.IMAGE_LIMIT+2)//3):
        raise ValueError('替换图片最大 20 MB')
    try:
        raw=base64.b64decode(value,validate=True)
    except (TypeError,ValueError) as exc:
        raise ValueError('无效的替换图片') from exc
    return raw,validate_bytes(raw,image_search.IMAGE_LIMIT)

def review_search_draft(project,record,data):
    aid=record['artifact_id']
    job=SEARCH_JOBS.get(project['root'])
    if job and job['items'].get(aid) in ('queued','searching'):
        raise ValueError('该文物正在搜图，请稍后审核')
    draft=search_draft(project,aid)
    if not draft or draft['state']!='review' or data.get('revision')!=draft['revision']:
        raise ValueError('候选草稿已更新，请重新打开审核')
    action=data.get('action')
    if action=='skip':
        save_search_draft(project,aid,'skipped',[],[])
        return {'ok':True}
    if action!='accept':
        raise ValueError('未知的审核操作')
    directory=search_directory(project,aid)
    candidates=search_candidates(draft,record)
    selected=data.get('selected')
    if not isinstance(selected,list) or not selected or len(selected)>len(candidates):
        raise ValueError('请选择至少一张候选图片')
    images=[]
    seen=set()
    for edit in selected:
        cid=edit.get('id') if isinstance(edit,dict) else None
        if not isinstance(cid,str) or cid not in candidates or cid in seen:
            raise ValueError('选择中有未知或重复的候选图片')
        seen.add(cid)
        candidate=candidates[cid]
        changes=edit.get('meta',{})
        if not isinstance(changes,dict) or any(key not in IMAGE_META_FIELDS for key in changes):
            raise ValueError('审核资料包含未知或不可编辑的图片字段')
        changes=changes.copy()
        for old_key,field in (('title','图片名称'),('description','说明')):
            if old_key in edit:
                changes.setdefault(field,edit[old_key])
        if any(not isinstance(value,str) for value in changes.values()):
            raise ValueError('审核资料的图片字段值必须是文字')
        replaced='replacement' in edit
        if replaced:
            raw,ext=replacement_bytes(edit['replacement'])
            meta=meta_from(changes)
        else:
            raw=search_candidate_file(directory,cid).read_bytes()
            if sha(raw)!=cid:
                raise ValueError('候选图片已变更，请重新搜图')
            ext=candidate['ext']
            meta=meta_from({**candidate['meta'],**changes})
        meta['图片名称']=meta['图片名称'] or record['name']
        meta={key:value for key,value in meta.items() if value or key in changes}
        meta['获取方式']='批量搜图审核（人工替换）' if replaced else '批量搜图审核'
        detail_url=edit.get('detail_url')
        if detail_url:
            if detail_url not in search_detail_links(record,candidate) and not image_search.wikipedia_article(detail_url):
                raise ValueError('无法核对所选文物详情页')
            meta['文物详情页']=detail_url
        elif not replaced and (candidate.get('detail_url') or candidate['provider'] in ('馆藏详情','Met 馆藏接口')):
            meta['文物详情页']=candidate.get('detail_url') or candidate['source']
        if not replaced:
            if candidate['meta'].get('许可'):
                meta['许可']=candidate['meta']['许可']
            original=candidate.get('original_title')
            if original and original!=meta['图片名称']:
                meta['原始图片标题']=original
        images.append({'bytes':raw,'ext':ext,'meta':meta})
    result=import_image_rows(record,E.folder(record),images,preserve_empty=True)
    E.save(directory/'draft.json',{
        'revision':secrets.token_hex(8),'state':'imported',
        'candidates':[],'warnings':[],
    })
    for cid in candidates:
        search_candidate_file(directory,cid).unlink(missing_ok=True)
    return result

def trash_photo(f,root,aid):
    base=root/aid
    if base.is_symlink():raise ValueError('回收目录不能是符号链接')
    t=base/(time.strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(4));t.mkdir(parents=True)
    old=E.record_meta(f); sides=[x for x in (f.with_suffix('.json'),f.with_suffix('.txt')) if x.is_file() and not x.is_symlink()]
    # Copy a complete recoverable version first, then remove the live version.
    shutil.copy2(f,t/f.name)
    if sides:
        for side in sides:shutil.copy2(side,t/side.name)
    else:save_meta(t/f.name,old)
    if (t/f.name).read_bytes()!=f.read_bytes():raise ValueError('回收备份校验失败')
    f.unlink()
    for side in sides:side.unlink()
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
            dest.unlink(missing_ok=True);dest.with_suffix('.json').unlink(missing_ok=True);dest.with_suffix('.txt').unlink(missing_ok=True)
            shutil.copy2(t/f.name,f)
            for suffix in ('.json','.txt'):
                side=t/f.with_suffix(suffix).name
                if side.exists():shutil.copy2(side,f.with_suffix(suffix))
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
    def reply(self,data,code=200,ctype='application/json; charset=utf-8',download=None,policy=None):
        b=json.dumps(data,ensure_ascii=False).encode() if isinstance(data,(dict,list)) else data.encode() if isinstance(data,str) else data
        self.send_response(code);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Cross-Origin-Resource-Policy','same-origin');self.send_header('Content-Security-Policy',policy or "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if download:self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(download,safe=''))
        self.end_headers();self.wfile.write(b)
    def guard(self,post=False):
        host=self.headers.get('Host','');expected=f'127.0.0.1:{self.server.server_port}'
        if host not in (expected,f'localhost:{self.server.server_port}'):raise PermissionError('仅允许本机访问')
        if self.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):raise PermissionError('拒绝跨站请求')
        if post and (self.headers.get('X-Heritage-Token')!=TOKEN or self.headers.get('Origin') not in (None,'http://'+host)):raise PermissionError('请求校验失败')
    def study_file(self, version, download, *, include_deleted=False, preview_image=False, thumbnail=False):
        path,name,extension=STUDY.file(version,include_deleted=include_deleted)
        content_type=None
        if preview_image and not download:
            if extension not in PREVIEW_IMAGE_EXTENSIONS:
                raise ValueError('此文件格式不支持图片预览')
            if thumbnail or extension in CONVERTED_IMAGE_EXTENSIONS:
                with path.open('rb') as stream:require_heif(stream.read(64))
                return self.reply(VISITS.jpeg(path,thumbnail=thumbnail),ctype='image/jpeg')
            content_type=INLINE_IMAGE_TYPES[extension]
        elif extension=='.pdf' and not download:
            content_type='application/pdf'
        with path.open('rb') as stream:
            self.send_response(200)
            self.send_header('Content-Type',content_type or 'application/octet-stream')
            self.send_header('Content-Length',str(os.fstat(stream.fileno()).st_size))
            self.send_header('Content-Disposition',('inline' if content_type else 'attachment')+"; filename*=UTF-8''"+quote(name,safe=''))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Cross-Origin-Resource-Policy','same-origin')
            self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'self'")
            self.end_headers()
            try:shutil.copyfileobj(stream,self.wfile)
            except (BrokenPipeError,ConnectionResetError):pass
    def do_GET(self):
        try:
            u=urlsplit(self.path);q=parse_qs(u.query);pid=q.get('project',[None])[0]
            if u.path=='/api/study/office/source':
                if not OFFICE:raise PermissionError('ONLYOFFICE 未配置')
                version=q.get('id',[None])[0]
                claim=OFFICE.verify(self.headers.get('Authorization',''),'download')
                if not version or claim.get('url')!=OFFICE.storage_url(self.server.server_port,'source',version):
                    raise PermissionError('附件请求与签名不符')
                return self.study_file(version,True,include_deleted=True)
            self.guard()
            if u.path in ('/','/visits','/gallery','/study','/study/image'):
                template={'/':'index.html','/visits':'visits.html','/gallery':'gallery.html',
                          '/study':'study.html','/study/image':'study.html'}[u.path]
                page=(APP/'web'/template).read_text(encoding='utf-8')
                return self.reply(page.replace('__TOKEN__',TOKEN).replace('__VERSION__',E.VERSION),ctype='text/html; charset=utf-8')
            if u.path in ('/study/office','/study/pdf'):
                page=(APP/'web'/'study-office.html').read_text(encoding='utf-8')
                office=u.path=='/study/office'
                policy=(f"default-src 'self'; script-src 'self' {OFFICE_ORIGIN}; frame-src {OFFICE_ORIGIN}; "
                        "style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'") if office else None
                script=f'<script src="{OFFICE_SCRIPT}" defer></script>' if office else ''
                return self.reply(page.replace('__TOKEN__',TOKEN).replace('<!-- OFFICE_SCRIPT -->',script),
                                  ctype='text/html; charset=utf-8',policy=policy)
            if u.path in ('/static/visits.js','/static/visits.css','/static/site-header.css','/static/gallery.js','/static/photo-info.js',
                          '/static/appearance.js','/static/dialogs.js',
                          '/static/progressive-gallery.js','/static/study.css','/static/study.js','/static/study-office.js'):
                path=APP/'web'/u.path.rsplit('/',1)[1]
                kind='text/css' if path.suffix=='.css' else 'text/javascript'
                return self.reply(path.read_bytes(),ctype=kind+'; charset=utf-8')
            if u.path.startswith('/api/visits/'):
                return self.visit_get(u.path.removeprefix('/api/visits/'),{key:values[0] for key,values in q.items()})
            if u.path=='/api/study':
                return self.reply(STUDY.index())
            if u.path=='/api/study/office/status':
                return self.reply(STUDY.office_status(q.get('id',[None])[0]))
            if u.path=='/api/study/file':
                return self.study_file(q.get('id',[None])[0],q.get('download',['0'])[0]=='1',
                                       preview_image=q.get('preview',[''])[0]=='image',
                                       thumbnail=q.get('thumb',['0'])[0]=='1')
            if u.path=='/api/study/photo-info':
                return self.reply(STUDY.photo_info(q.get('id',[None])[0]))
            if u.path=='/api/study/file-info':
                _,name,extension=STUDY.file(q.get('id',[None])[0])
                return self.reply({'name':name,'extension':extension,'preview_image':extension in PREVIEW_IMAGE_EXTENSIONS})
            if u.path=='/api/gallery-photos':
                return self.reply(gallery_photos())
            if u.path=='/static/image-search.js':
                return self.reply((APP/'web/image-search.js').read_bytes(),ctype='text/javascript; charset=utf-8')
            if u.path=='/api/projects':return self.reply([{'id':x['id'],'name':x['name']} for x in projects()])
            if u.path=='/api/job':
                with LOCK:return self.reply(JOBS.get(q.get('id',[''])[0],{'state':'unknown','log':[]}))
            if u.path in ('/api/photo','/api/photo-info'):
                with LOCK:
                    _,rs=setup(pid)
                    r=item(rs,q.get('id',[''])[0]);f=photo_path(r,q.get('file',[''])[0])
                if u.path=='/api/photo-info':
                    extension,captured,source,(width,height)=inspect_image(f,f.name)
                    return self.reply({'original':f.name,'extension':extension,'captured':captured,'time_source':source,
                                       'width':width,'height':height,'size':f.stat().st_size})
                thumbnail=q.get('thumb',['0'])[0]=='1'
                if thumbnail or f.suffix.lower() in ('.tif','.tiff','.heic','.heif'):
                    return self.reply(workshop_jpeg(f,thumbnail),ctype='image/jpeg')
                ctype='image/jpeg' if f.suffix.lower()=='.mpo' else mimetypes.guess_type(f.name)[0]
                return self.reply(f.read_bytes(),ctype=ctype or 'application/octet-stream')
            with LOCK:
                p,rs=setup(pid)
                if u.path=='/api/search-queue':
                    return self.reply(image_search_queue(p,rs))
                if u.path in ('/api/search-draft','/api/search-photo'):
                    record=item(rs,q.get('id',[''])[0])
                    aid=record['artifact_id']
                    draft=search_draft(p,aid)
                    if not draft or draft['state']!='review':
                        raise ValueError('没有可审核的候选图片')
                    directory=search_directory(p,aid)
                    if u.path=='/api/search-photo':
                        cid=q.get('file',[''])[0]
                        if (q.get('revision',[''])[0]!=draft['revision']
                                or not any(candidate['id']==cid for candidate in draft['candidates'])):
                            raise ValueError('候选图片已变更，请重新打开审核')
                        raw=search_candidate_file(directory,cid).read_bytes()
                        return self.reply(preview_jpeg(raw,(1800,1800),quality=88),ctype='image/jpeg')
                    return self.reply({
                        **draft,'candidates':[
                            {**candidate,'detail_links':search_detail_links(record,candidate),
                             'thumbnail':package_thumbnail(search_candidate_file(directory,candidate['id']).read_bytes())}
                            for candidate in search_candidates(draft,record).values()
                        ],
                    })
                if u.path=='/api/items':
                    f,doc=input_doc(p,q.get('input',[None])[0])
                    rows,extras,unknown=E.assess(doc,rs,image_valid=workshop_photo_valid)
                    data=[]
                    for x in rows:
                        r=x['r'];data.append({'id':x['aid'],'name':r['name'],'group':r.get('civilization',''),'chapter':x['idx'],'status':x['status'],'directory':str(x['d'] or ''),'urls':r.get('urls',[]),'info':{k:r.get(k,'' if k!='met_ids' else []) for k in (*E.ARTIFACT_TEXT_FIELDS,'met_ids')},'photos':[{'name':f.name,'meta':E.record_meta(f)} for f in x['pics']]})
                    return self.reply({'items':data,'image_fields':[dict(x) for x in IMAGE_META_SCHEMA],'input':str(f.relative_to(p['root'])),'documents':document_options(p),'output':str(p['paths']['output'].relative_to(p['root'])),'extras':extras,'unknown':unknown})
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
            action=urlsplit(self.path).path
            n=int(self.headers.get('Content-Length','0'))
            if action=='/api/study/office/callback':
                if not OFFICE:raise PermissionError('ONLYOFFICE 未配置')
                if not 0<n<=256*1024:raise ValueError('ONLYOFFICE 回调大小无效')
                self.rfile.read(n)
                OFFICE.callback(STUDY,self.headers.get('Authorization',''))
                return self.reply({'error':0})
            self.guard(True)
            if action.startswith('/api/study/') and n>4*((STUDY_UPLOAD_LIMIT+2)//3)+64*1024:
                raise ValueError('每次上传的附件总大小不能超过 100 MB')
            if not 0<n<=LIMIT:raise ValueError('请求为空或超过300MB')
            if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('仅接受JSON请求')
            data=json.loads(self.rfile.read(n))
            if action.startswith('/api/study/'):
                if not isinstance(data,dict):raise ValueError('资料请求格式无效')
                return self.study_post(action.removeprefix('/api/study/'),data)
            if action.startswith('/api/visits/'):
                return self.visit_post(action.removeprefix('/api/visits/'),data)
            if action=='/api/search-replacement-preview':
                raw,_=replacement_bytes(data.get('data'))
                return self.reply({'preview':'data:image/jpeg;base64,'+base64.b64encode(preview_jpeg(raw,(1600,1600))).decode('ascii')})
            if action in ('/api/search-source-details','/api/search-find-details'):
                with LOCK:
                    p,rs=setup(data.get('project'))
                    record=item(rs,data['id'])
                    draft=search_draft(p,record['artifact_id'])
                    if not draft or draft['state']!='review' or data.get('revision')!=draft['revision']:
                        raise ValueError('候选草稿已更新，请重新打开审核')
                    candidate=search_candidates(draft,record).get(data['candidate'])
                    url=data.get('url')
                    if not candidate:
                        raise ValueError('没有找到当前候选图')
                    if (action=='/api/search-source-details' and url not in search_detail_links(record,candidate)
                            and not image_search.wikipedia_article(url)):
                        raise ValueError('只能读取当前文物或候选图的参考页面')
                client=image_search.PublicSources(config()['download'].get('allowed_hosts',[]))
                try:
                    if action=='/api/search-find-details':
                        term=data.get('keyword','')
                        if not isinstance(term,str) or len(term)>160 or not term.strip():
                            raise ValueError('请输入 1 至 160 字的文物名称或别名')
                        return self.reply({'results':client.find_details(term.strip(),data.get('language','zh'))})
                    values=client.details(url)
                    return self.reply({'fields':{key:value for key,value in values.items()
                                                 if key in IMAGE_META_FIELDS and key!='图片名称' and value}})
                finally:
                    client.close()
            with LOCK:
                if action=='/api/search-enrich':
                    p,rs=setup(data.get('project'))
                    enrich_search_drafts(p,rs)
                    return self.reply({'ok':True})
                if action=='/api/search-start':
                    p,rs=setup(data.get('project'))
                    ids=data.get('ids')
                    limit=data.get('limit',5)
                    keyword=data.get('keyword','')
                    if (not isinstance(ids,list) or not 1<=len(ids)<=100
                            or not all(isinstance(aid,str) for aid in ids) or len(set(ids))!=len(ids)):
                        raise ValueError('请选择 1 至 100 个不同的文物')
                    if type(limit) is not int or not 1<=limit<=10:
                        raise ValueError('每件候选数须为 1 至 10 的整数')
                    if not isinstance(keyword,str) or len(keyword)>160 or (keyword.strip() and len(ids)!=1):
                        raise ValueError('自定义检索词仅用于单件重搜，最多 160 字')
                    available={record['artifact_id']:record for record in rs}
                    if any(aid not in available for aid in ids):
                        raise ValueError('所选文物不在当前项目，请刷新列表')
                    selected=[available[aid] for aid in ids]
                    for record in selected:
                        E.folder(record)
                    start_image_search(p,selected,limit,keyword.strip())
                    return self.reply({'ok':True})
                if busy():raise ValueError('构建运行中，请完成后再修改图片')
                if action=='/api/create':return self.reply({'root':str(create(data['id'],data['name'],data.get('prefix','AR')))})
                p,rs=setup(data.get('project'))
                if action=='/api/search-review':
                    with project_lock(p['root']):
                        return self.reply(review_search_draft(p,item(E.load(E.MAN),data['id']),data))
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
                        images=pkg['images']
                        if 'files' in data:
                            images=selected_package_images(images,data['files'])
                        return self.reply(import_image_rows(r,d,images))
                    if action=='/api/open-dir':
                        if sys.platform=='darwin':subprocess.Popen(['open',str(d)])
                        else:raise ValueError('本功能仅在Mac上自动打开Finder；请复制目录路径')
                        return self.reply({'ok':True})
                    if action=='/api/info':
                        vals=data.get('info',{});new={k:str(vals.get(k,r.get(k,''))).strip()[:(12000 if k=='introduction' else 4000)] for k in E.ARTIFACT_TEXT_FIELDS}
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

    def study_post(self,action,data):
        if action=='office/open':
            if not OFFICE:raise ValueError('当前未配置 ONLYOFFICE，可返回下载原件')
            return self.reply(OFFICE.configuration(STUDY,data.get('id'),data.get('mode'),self.server.server_port))
        if action=='save':return self.reply(STUDY.save(data))
        if action=='attachments':return self.reply(STUDY.add_files(data))
        if action=='restore-version':return self.reply(STUDY.restore_version(data))
        if action=='link-visit':return self.reply(STUDY.link_visit(data))
        if action in ('trash-file','restore-file'):return self.reply(STUDY.set_attachment_deleted(data,action=='trash-file'))
        if action in ('trash','restore'):return self.reply(STUDY.set_deleted(data,action=='trash'))
        return self.reply({'error':'未知学习资料接口'},404)

    def visit_get(self,action,query):
        if action=='list':
            return self.reply(VISITS.visits())
        if action=='detail':
            return self.reply(VISITS.detail(query.get('id')))
        if action=='visit-removal':
            return self.reply(VISITS.preview_visit_removal(query.get('id')))
        if action=='imports':
            return self.reply(VISITS.imports(query.get('id')))
        if action=='deleted-photos':
            return self.reply(VISITS.deleted_photos(query.get('id')))
        if action=='photo-info':
            return self.reply(VISITS.photo_info(query.get('id')))
        if action=='ai-photo-prompt':
            return self.reply(VISITS.preview_ai_photo_prompt(query.get('visit'),query.get('photo')))
        if action=='doubao-job':
            version = int(query['version']) if 'version' in query else None
            return self.reply(VISITS.doubao_job(query.get('visit'),query.get('id'),version))
        if action=='doubao-candidate':
            version = int(query['result_version']) if 'result_version' in query else None
            return self.reply(VISITS.doubao_adoption(query.get('visit'),query.get('job'),int(query.get('group','-1')),version))
        if action=='source-photo':
            image=VISITS.source_path(query.get('token'),int(query['index']))
            return self.reply(VISITS.jpeg(image,thumbnail=True),ctype='image/jpeg')
        if action=='photo':
            pid=query.get('id')
            image,ext=VISITS.photo_path(pid)
            thumb=query.get('thumb')
            if thumb in ('1','gallery'):
                return self.reply(VISITS.thumbnail(pid,image,large=thumb=='gallery'),ctype='image/jpeg')
            if ext in ('.jpg','.png','.webp'):
                return self.reply(image.read_bytes(),ctype=mimetypes.guess_type('photo'+ext)[0])
            if ext in ('.heic','.heif'):
                return self.reply(VISITS.heic_preview(pid,image),ctype='image/jpeg')
            return self.reply(VISITS.jpeg(image),ctype='image/jpeg')
        if action=='catalog':
            return self.reply(VISITS.catalog(query))
        if action=='artifact':
            return self.reply(VISITS.artifact_detail(query.get('id')))
        if action=='targets':
            with LOCK:
                p,rs=setup(query.get('project'))
                return self.reply([{'id':r['artifact_id'],'name':r['name']} for r in rs])
        return self.reply({'error':'未知文博足迹接口'},404)

    def visit_post(self,action,data):
        if action in ('description-search','description-source'):
            if action=='description-search':
                keyword=data.get('keyword')
                if not isinstance(keyword,str) or not keyword.strip() or len(keyword)>160:
                    raise ValueError('请输入不超过 160 字的文物名称或关键词')
            client=image_search.PublicSources(config()['download'].get('allowed_hosts',[]))
            client.request_deadline=time.monotonic()+16
            try:
                if action=='description-search':
                    return self.reply({'results':client.find_details(keyword.strip(),data.get('language','zh'))})
                return self.reply(client.description_reference(data.get('url')))
            except OSError:
                raise ValueError('暂时无法连接资料来源，可使用浏览器打开来源或搜索链接') from None
            finally:
                client.close()
        if action=='save-visit':
            return self.reply(VISITS.save_visit(data))
        if action=='choose':
            return self.reply(VISITS.choose())
        if action=='import':
            return self.reply(VISITS.start_import(data))
        if action=='resume':
            return self.reply(VISITS.resume(data['job'],data.get('auto_analysis')))
        if action=='to-project':
            images=VISITS.project_images(data)
            with LOCK:
                if busy():
                    raise ValueError('构建运行中，请完成后再修改图片')
                p,rs=setup(data['project'])
                with project_lock(p['root']):
                    record=item(E.load(E.MAN),data['target'])
                    return self.reply(import_image_rows(record,E.folder(record),images))
        if action=='unarchive-group':
            return self.reply(VISITS.remove_archived_group(data,return_to_review=True))
        operations={
            'delete-visit':VISITS.delete_visit,
            'create-doubao-job':VISITS.create_doubao_job,
            'delete-doubao-job':VISITS.delete_doubao_job,
            'reload-doubao-result':VISITS.reload_doubao_result,
            'adopt-doubao-result':VISITS.adopt_doubao_result,
            'review-doubao-scene':VISITS.review_doubao_scene,
            'confirm-doubao-scenes':VISITS.confirm_doubao_scenes,
            'analyse':VISITS.analyse,'save-groups':VISITS.save_groups,'confirm':VISITS.confirm,'confirm-groups':VISITS.confirm_groups,
            'move-photos':VISITS.move_photos,'remove-archived-group':VISITS.remove_archived_group,
            'save-artifact':VISITS.save_artifact,'delete-artifact':VISITS.delete_artifact,'save-photo':VISITS.save_photo,
            'delete-photo':VISITS.delete_photo,'restore-photo':VISITS.restore_photo,
            'set-links':VISITS.set_links,'set-pinned':VISITS.set_pinned,
        }
        if action in operations:
            return self.reply(operations[action](data))
        return self.reply({'error':'未知文博足迹接口'},404)

def main():
    a=argparse.ArgumentParser(description='Heritage Manager 1.8 本地Web服务');a.add_argument('--port',type=int,default=config()['server']['port']);a.add_argument('--no-browser',action='store_true');args=a.parse_args()
    s=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);url=f'http://127.0.0.1:{s.server_port}';print(url,flush=True)
    stop=threading.Event()
    threading.Thread(target=VISITS.watch_doubao_jobs,args=(stop,),daemon=True).start()
    if not args.no_browser:webbrowser.open(url)
    try:s.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        stop.set()
        s.server_close()
if __name__=='__main__':main()
