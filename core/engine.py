#!/usr/bin/env python3
"""Heritage Manager document engine, derived from V1.7.2."""
import argparse, csv, html, json, os, re, shutil, sys, tempfile, zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from PIL import Image
import requests
from .image_helpers import sha, valid, metadata, read_csv, checked_image, after, norm_id, PUBLIC, EXTS, IMAGE_FORMAT_EXTENSIONS, IMAGE_META_SCHEMA, IMAGE_META_FIELDS

BASE=Path(__file__).resolve().parent
MAN=BASE/'manifest.json'; ROOT=BASE/'manual_images'; OUT=BASE/'output'
LEGACY_OUT=OUT
VERSION='1.9.0'
PREFIX=''
WORD_OUT=None
GENERATED_ID='ancient-america-generated-handbook'
ARTIFACT_TEXT_FIELDS=('civilization','period','collection','introduction','notes','license','image_url')
ARTIFACT_JSON_FIELDS=('artifact_id','name','legacy_number',*ARTIFACT_TEXT_FIELDS,'urls','met_ids')
ARTIFACT_LABELS=(('civilization','所属文明'),('period','年代'),('collection','馆藏机构'),('introduction','文物介绍'),('license','官方图片许可'),('image_url','官方原图地址'),('notes','内部资料备注'))
HTML_ARTIFACT_FIELDS=ARTIFACT_LABELS[1:4]

def output_file(name):
    return OUT/(PREFIX+'_'+name if PREFIX else name)

DEFAULT=BASE/'从文物读懂古代美洲文明_学习手册V1.1.docx'
ID_PREFIX='AM'; PROJECT_NAME='古代美洲'; CACHE=LEGACY_OUT/'v17_render_cache'; BACKUP=BASE/'backup'; MANUAL=BASE/'manual.csv'; WORD_NAME=''; MAX_W=4.9; MAX_H=2.8; ID=re.compile(r'AM\d{4,}$'); OLD=re.compile(r'(\d+\.\d+)(?:_(\d+))?$')

def configure(project):
    global BASE,MAN,ROOT,OUT,LEGACY_OUT,DEFAULT,ID,ID_PREFIX,PROJECT_NAME,CACHE,BACKUP,MANUAL,WORD_NAME,MAX_W,MAX_H
    BASE=project['root']; p=project['paths']; MAN=p['manifest']; ROOT=p['images']; OUT=p['output']; LEGACY_OUT=p['legacy_output']; DEFAULT=project['input']; ID_PREFIX=project['id_prefix']; ID=re.compile(re.escape(ID_PREFIX)+r'\d{4,}$'); PROJECT_NAME=project['name']; CACHE=p['cache']/'render'; BACKUP=p['backup']; MANUAL=p['manual']; WORD_NAME=project['word_name']; MAX_W=float(project['config'].get('image',{}).get('max_width_cm',12.45))/2.54; MAX_H=float(project['config'].get('image',{}).get('max_height_cm',7.11))/2.54
    if not 0<MAX_W<=6 or not 0<MAX_H<=8: raise ValueError('图片尺寸超出安全范围')

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def save(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    if p.is_symlink():raise ValueError('拒绝覆盖符号链接：'+str(p))
    fd,name=tempfile.mkstemp(prefix='.'+p.name+'.',suffix='.tmp',dir=p.parent);tmp=Path(name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(obj,f,ensure_ascii=False,indent=2)
        tmp.replace(p)
    finally:tmp.unlink(missing_ok=True)
def docsave(doc,p):
    p.parent.mkdir(parents=True,exist_ok=True)
    if p.is_symlink():raise ValueError('拒绝覆盖符号链接：'+str(p))
    fd,name=tempfile.mkstemp(prefix='.'+p.stem+'.',suffix='.docx',dir=p.parent);os.close(fd);tmp=Path(name)
    try:doc.save(tmp);tmp.replace(p)
    finally:tmp.unlink(missing_ok=True)
def split_heading(s):
    m=re.match(r'^\s*(\d+\.\d+)\s*[:：、.\s]*\s*(.+)$',s)
    return (norm_id(m[1]),m[2].strip()) if m else ('',s.strip())
def normalize(s): return re.sub(r'\s+','',s).casefold()
def safe(s): return re.sub(r'[\\/:*?"<>|\x00-\x1f]','_',s).strip(' .')[:100] or '未命名'
def headings(doc): return [p for p in doc.paragraphs if p.style.name=='Heading 3']
def starts(doc):
    return [x for x in doc.element.xpath('.//w:bookmarkStart') if ID.fullmatch(x.get(qn('w:name'),'') or '')]
def bookmark_names(p): return [x.get(qn('w:name')) for x in p._p.xpath('.//w:bookmarkStart') if ID.fullmatch(x.get(qn('w:name'),'') or '')]
def add_bookmark(doc,p,aid):
    if bookmark_names(p): raise ValueError('目标标题已有文物书签')
    if any(x.get(qn('w:name'))==aid for x in starts(doc)): raise ValueError('书签已存在')
    nums=[int(x.get(qn('w:id'))) for x in doc.element.xpath('.//w:bookmarkStart | .//w:bookmarkEnd') if (x.get(qn('w:id')) or '').isdigit()]
    n=str(max(nums,default=-1)+1); a=OxmlElement('w:bookmarkStart'); a.set(qn('w:id'),n);a.set(qn('w:name'),aid)
    b=OxmlElement('w:bookmarkEnd');b.set(qn('w:id'),n)
    pos=1 if p._p.pPr is not None else 0;p._p.insert(pos,a);p._p.insert(pos+1,b)
def backup(inp):
    dest=BACKUP/datetime.now().strftime('%Y%m%d_%H%M%S_%f');dest.mkdir(parents=True)
    for p in (inp,MAN,MANUAL,LEGACY_OUT/'image_cache.json',LEGACY_OUT/'图片核对清单.csv'):
        if p.exists(): shutil.copy2(p,dest/p.name)
    print('备份：',dest);return dest

def folders(aid):
    if not ROOT.exists(): return []
    matches=[p for p in ROOT.iterdir() if p.name==aid or p.name.startswith(aid+'_')]
    if any(p.is_symlink() for p in matches):raise ValueError('永久ID目录存在符号链接，请手工检查')
    return [p for p in matches if p.is_dir()]
def folder(r,create=False):
    fs=folders(r['artifact_id'])
    if len(fs)>1: raise ValueError('同一永久ID有多个目录，请人工合并')
    p=fs[0] if fs else ROOT/(r['artifact_id']+'_'+safe(r['name']))
    if p.is_symlink():raise ValueError('文物目录不能是符号链接')
    info=p/'artifact.json'
    if info.is_symlink():raise ValueError('artifact.json 不能是符号链接')
    if info.exists():
        obj=load(info)
        if obj.get('artifact_id')!=r['artifact_id']:raise ValueError('artifact.json 的永久ID冲突')
    else:obj={}
    if create:
        p.mkdir(parents=True,exist_ok=True)
        obj.update({k:r[k] for k in ARTIFACT_JSON_FIELDS if k in r});obj['bookmark']=r['artifact_id'];save(info,obj)
    return p

def images(p):
    if not p.is_dir():return []
    def key(x): return (0,int(x.stem)) if x.stem.isdigit() else (1,x.name.casefold())
    natural=sorted([x for x in p.iterdir() if x.is_file() and not x.is_symlink() and x.suffix.lower() in EXTS],key=key)
    order=p/'.image_order.json'
    if order.is_file() and not order.is_symlink():
        names=load(order)
        if not isinstance(names,list) or not all(isinstance(n,str) for n in names) or len(set(names))!=len(names):raise ValueError('图片排序文件格式错误')
        lookup={x.name:x for x in natural};return [lookup[n] for n in names if n in lookup]+[x for x in natural if x.name not in names]
    return natural
def write_meta(p,meta,*,preserve_empty=False):
    with p.open('x',encoding='utf-8') as f:
        json.dump({k:str(v) for k,v in meta.items() if preserve_empty or v!=''},f,ensure_ascii=False,indent=2)
def copy_image(src,dest,meta,*,fill_missing_meta=True,preserve_empty=False):
    if not valid(src): raise ValueError(f'图片无效：{src}')
    digest=sha(src.read_bytes())
    for p in images(dest):
        if sha(p.read_bytes())==digest:
            if fill_missing_meta and meta and not any(p.with_suffix(suffix).exists() for suffix in ('.json','.txt')):
                write_meta(p.with_suffix('.json'),meta,preserve_empty=preserve_empty)
            return p,False
    n=1
    used={int(p.stem) for p in dest.iterdir() if p.stem.isdigit()}
    while n in used:n+=1
    p=dest/f'{n:02d}{src.suffix.lower()}'
    with p.open('xb') as f:f.write(src.read_bytes())
    if meta:write_meta(p.with_suffix('.json'),meta,preserve_empty=preserve_empty)
    return p,True

def record_meta(p,common=None):
    return {**(common or {}),**metadata(p.parent/'source.txt'),**metadata(p.with_suffix('.txt')),**metadata(p.with_suffix('.json'))}
def old_official(r,hit):
    p=LEGACY_OUT/'文物图片'/Path(hit.get('图片文件') or '_missing').name
    if hit.get('文物或遗址')!=r['name'] or not hit.get('图片来源') or '_manual_' in p.name:return None
    if r.get('image_url'):
        if hit.get('图片来源')!=r['image_url']:return None
    elif not any(re.search(r'对象编号\s*'+str(x)+r'(?!\d)',hit.get('馆藏信息','')) for x in r.get('met_ids',[])):return None
    return p if valid(p) else None

def migration(args,doc,raw):
    if ID_PREFIX!='AM':raise ValueError('旧版编号迁移仅适用于原始古代美洲项目（AM）')
    baseline=load(Path(__file__).resolve().parent/'migration_baseline.json'); bynum={r['legacy_number']:r for r in baseline}
    if any(r.get('artifact_id') for r in raw): raise ValueError('已迁移；请勿重复初始化。使用 --check 或正常构建。')
    records=[]
    for old in raw:
        idx,name=split_heading(old['heading']); ref=bynum.get(idx)
        if not ref or normalize(name)!=normalize(ref['name']):raise ValueError(f'旧 manifest 编号与原始基线不一致：{old["heading"]}；请先人工核对，不会猜测迁移。')
        records.append({**ref,**old,'artifact_id':ref['artifact_id'],'name':ref['name'],'legacy_number':idx})
    if len({r['artifact_id'] for r in records})!=len(records):raise ValueError('旧 manifest 有重复条目')
    # Preserve even entries removed from the old manifest, retaining their original identity.
    existing={r['artifact_id'] for r in records};records.extend(r for r in baseline if r['artifact_id'] not in existing)
    if starts(doc): raise ValueError('原始文档已含 AM 书签；请检查是否迁移中断或选错文件。')
    hs=headings(doc); mapping={}; plans=[]; warnings=[]
    oldcache={}
    cp=LEGACY_OUT/'image_cache.json'
    if cp.exists():
        try:
            c=load(cp);oldcache=c.get('official',{}) if c.get('version')==2 else c
        except Exception as e:warnings.append(f'旧缓存读取失败：{e}')
    oldreport={r['章节编号']:r for r in read_csv(LEGACY_OUT/'图片核对清单.csv') if r.get('状态')=='已嵌入' and r.get('获取方式') not in ('人工图片','人工目录','人工缓存')}
    oldcache={**oldreport,**oldcache}
    for r in records:
        aid=r['artifact_id'];idx=r['legacy_number'];name=r['name']; dest=folder(r)
        matches=[p for p in hs if normalize(split_heading(p.text)[1])==normalize(name)]
        if len(matches)==1: mapping[aid]=matches[0]
        else:warnings.append(f'{aid} {name}：标题缺失或不唯一，保留资源但不绑定')
        if ROOT.exists():
            for p in sorted(ROOT.iterdir()):
                if not p.is_file() or p.suffix.lower() not in EXTS:continue
                m=OLD.fullmatch(p.stem)
                if m and norm_id(m[1])==idx:
                    plans.append((r,p,{**metadata(ROOT/f'{idx}.txt'),**metadata(p.with_suffix('.txt'))}))
        hit=oldcache.get(idx,{})
        p=old_official(r,hit)
        if p:plans.append((r,p,{**{k:hit.get(k,'') for k in ('图片来源','馆藏信息','许可')},'获取方式':'官方图片','说明':hit.get('图注','')}))
        for row in read_csv(MANUAL):
            if norm_id(row.get('章节编号',''))!=idx or not row.get('文件路径'):continue
            if normalize(row.get('文物或遗址',''))!=normalize(name):warnings.append(f'{idx} CSV 文物名称不匹配，跳过');continue
            p=Path(row['文件路径']).expanduser();p=p if p.is_absolute() else BASE/p
            plans.append((r,p,{**metadata(p.with_suffix('.txt')),**{k:row[k] for k in ('图片来源','馆藏信息','许可') if row.get(k)}}))
    for r,p,meta in plans:
        if not valid(p):warnings.append(f'无效/缺失图片：{p}')
    print(f'迁移预览：{len(records)} 个永久ID，{len(mapping)} 个标题，{len(plans)} 个候选图片（实际按哈希去重）')
    for r in records:
        aid=r['artifact_id']; print(f'  {r["legacy_number"]} → {aid} {r["name"]} | '+(mapping[aid].text if aid in mapping else '未绑定'))
    for r,p,_ in plans:print(f'  图片 {p.name} → {r["artifact_id"]}')
    for w in warnings:print('警告：',w)
    if args.dry_run:return
    b=backup(args.input);save(b/'迁移预览.json',{'bindings':{k:v.text for k,v in mapping.items()},'files':[(r['artifact_id'],str(p)) for r,p,_ in plans],'warnings':warnings})
    for r in records: folder(r,True)
    for r,p,meta in plans:
        if valid(p):copy_image(p,folder(r),meta)
    for aid,p in mapping.items():add_bookmark(doc,p,aid)
    # Save registry and doc as separate atomic files; backups permit recovery.
    save(MAN,records);docsave(doc,args.input)
    print('迁移完成；原编号图片、CSV 和旧缓存均保留。')

def assess(doc,records,*,image_valid=valid):
    known={r['artifact_id']:r for r in records}; hs=headings(doc); counts=Counter(x.get(qn('w:name')) for x in starts(doc)); anchors={}; rows=[]
    for p in hs:
        for aid in bookmark_names(p): anchors.setdefault(aid,[]).append(p)
    for r in records:
        aid=r['artifact_id']; ps=anchors.get(aid,[]); p=ps[0] if len(ps)==1 else None
        idx,name=split_heading(p.text) if p is not None else ('','')
        if counts[aid]>1 or len(ps)>1: status='重复书签'
        elif len(ps)==1 and len(bookmark_names(p))!=1:status='标题含多个文物书签'
        elif len(ps)==1 and normalize(name)!=normalize(r['name']):status='名称不一致，待确认'
        elif len(ps)==1:status='正常'
        elif counts[aid]:status='书签不在三级标题'
        else:status='缺失书签' if any(normalize(split_heading(x.text)[1])==normalize(r['name']) for x in hs) else '未定位（可能已移除）'
        try:
            d=folder(r); pics=[x for x in images(d) if image_valid(x)]; missing=sum(not record_meta(x).get('图片来源') for x in pics)
        except Exception as e:d=None; pics=[]; missing=0;status='目录冲突：'+str(e)
        rows.append(dict(r=r,aid=aid,p=p,idx=idx,status=status,d=d,pics=pics,missing=missing))
    extras=[p.text for p in hs if not bookmark_names(p)];unknown=[k for k in counts if k not in known]
    return rows,extras,unknown

def ensure_registry(records):
    ids=[r.get('artifact_id','') for r in records]
    if not all(ID.fullmatch(i) for i in ids) or len(set(ids))!=len(ids):raise ValueError('manifest 未迁移或永久ID无效/重复，请先执行 --migrate --dry-run')

def pick_heading(doc,title):
    matches=[p for p in headings(doc) if p.text==title]
    if len(matches)!=1:raise ValueError('必须指定唯一的完整三级标题（可从 --check 输出复制）')
    return matches[0]

def register(args,doc,records):
    title=args.heading or input('输入完整三级标题：').strip();p=pick_heading(doc,title)
    idx,name=split_heading(p.text)
    serial=BASE/'id_sequence.json'
    known=[r['artifact_id'] for r in records]
    for parent in (ROOT,BASE/'trash'):
        if parent.is_dir():known.extend(p.name.split('_',1)[0] for p in parent.iterdir() if p.is_dir())
    highest=max((int(i[len(ID_PREFIX):]) for i in known if ID.fullmatch(i)),default=0)
    if serial.exists():highest=max(highest,int(load(serial).get('last',0)))
    aid=args.artifact_id or f'{ID_PREFIX}{highest+1:04d}'
    if not ID.fullmatch(aid) or int(aid[len(ID_PREFIX):])<=highest:raise ValueError('新ID必须大于已分配的最大ID，不可复用')
    existing=bookmark_names(p)
    if existing and (existing!=[aid] or sum(x.get(qn('w:name'))==aid for x in starts(doc))!=1):raise ValueError('该标题的书签冲突；请核对')
    if not existing and any(x.get(qn('w:name'))==aid for x in starts(doc)):raise ValueError('新ID已在其他位置使用')
    if any(normalize(r['name'])==normalize(name) for r in records):raise ValueError('存在同名文物，请先核对并使用 --repair')
    group=''
    for x in doc.paragraphs:
        if x._p is p._p:break
        if x.style.name=='Heading 2':group=re.sub(r'^\s*\d+[.、：:\s]+','',x.text).strip()
    r={'artifact_id':aid,'name':name,'heading':title,'civilization':group,'legacy_number':'','urls':[args.source] if args.source else [],'met_ids':[]}
    backup(args.input)
    if not existing:add_bookmark(doc,p,aid)
    folder(r,True);records.append(r);save(MAN,records);docsave(doc,args.input);save(serial,{'last':int(aid[len(ID_PREFIX):])});print('已注册：',aid,folder(r))

def repair(args,doc,records):
    aid=args.artifact_id or input('永久ID：').strip();r=next((x for x in records if x['artifact_id']==aid),None)
    if not r:raise ValueError('未知永久ID')
    title=args.heading or input('输入完整三级标题：').strip();p=pick_heading(doc,title)
    if any(x!=aid for x in bookmark_names(p)):raise ValueError('标题已有其他文物书签')
    name=split_heading(p.text)[1]
    if normalize(name)!=normalize(r['name']) and not args.accept_name_change:raise ValueError('名称变化需人工确认并加 --accept-name-change')
    backup(args.input)
    for x in list(starts(doc)):
        if x.get(qn('w:name'))==aid:
            n=x.get(qn('w:id'))
            for e in doc.element.xpath('.//w:bookmarkEnd'):
                if e.get(qn('w:id'))==n:e.getparent().remove(e)
            x.getparent().remove(x)
    add_bookmark(doc,p,aid);r['name']=name;r['heading']=title;folder(r,True);save(MAN,records);docsave(doc,args.input);print('已修复：',aid,title)

def import_manual_csv(args,records):
    byid={r['artifact_id']:r for r in records}; count=0
    for row in read_csv(MANUAL):
        if not row.get('文件路径'):continue
        aid=row.get('永久ID','') or row.get('artifact_id','')
        if aid not in byid:
            print('跳过未登记永久ID的CSV行：',row.get('章节编号',''));continue
        r=byid[aid];name=row.get('文物或遗址','')
        if name and normalize(name)!=normalize(r['name']):print('跳过名称冲突：',aid,name);continue
        p=Path(row['文件路径']).expanduser();p=p if p.is_absolute() else BASE/p
        try:
            _,new=copy_image(p,folder(r,True),{**metadata(p.with_suffix('.txt')),**{k:row[k] for k in ('图片来源','馆藏信息','许可') if row.get(k)}});count+=new
        except Exception as e:print('导入失败：',aid,e)
    print('CSV 新增图片：',count)

def get_official(r,args,session):
    if args.offline:return None
    if not (r.get('image_url') or r.get('met_ids')):return None
    page=(r.get('urls') or [''])[0]
    if r.get('image_url'):
        url=r['image_url'];lic=r.get('license','许可未核实'); info=r.get('collection','')
        if lic!=PUBLIC and not args.allow_rights_reserved:raise ValueError('非开放授权，需确认许可并使用 --allow-rights-reserved')
    else:
        oid=r['met_ids'][0];resp=session.get(f'https://collectionapi.metmuseum.org/public/collection/v1/objects/{oid}',timeout=20);resp.raise_for_status();o=resp.json()
        if o.get('objectID')!=oid or not o.get('isPublicDomain'):raise ValueError('馆藏编号或开放许可未通过校验')
        url=o.get('primaryImage') or o.get('primaryImageSmall');lic=PUBLIC;info=f'{o.get("title","")}；馆藏号 {o.get("accessionNumber","")}；对象编号 {oid}'
    if not url:raise ValueError('无官方图片地址')
    resp=session.get(url,headers={'Referer':page,'Accept':'image/*','User-Agent':'Mozilla/5.0'},timeout=45);resp.raise_for_status()
    # Preserve original image bytes and format.
    from io import BytesIO
    with Image.open(BytesIO(resp.content)) as im:
        im.load()
        ext=IMAGE_FORMAT_EXTENSIONS.get(im.format)
    if not ext:raise ValueError('不支持的图片格式')
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/('official'+ext);p.write_bytes(resp.content)
        return copy_image(p,folder(r,True),{'图片来源':url,'馆藏信息':info,'许可':lic,'获取方式':'官方图片','说明':r.get('verification_note','')})[0]

def build(args,doc,records):
    OUT.mkdir(parents=True,exist_ok=True);cache=CACHE;cache.mkdir(parents=True,exist_ok=True);session=requests.Session();session.headers['User-Agent']='HeritageManager/1.8 (personal education)';reports=[];total=0;cases=0
    rows,_,_=assess(doc,records)
    for x in rows:
        r=x['r'];aid=x['aid'];status=x['status'];count=0;err=[]
        if status=='正常':
            try:
                d=folder(r,True); ps=[p for p in images(d) if valid(p)]
                if not args.offline and (not ps or args.refresh):
                    try:get_official(r,args,session)
                    except Exception as e:err.append(str(e))
                anchor=x['p'];introduction=str(r.get('introduction','')).strip()
                if introduction:
                    for text in re.split(r'\n\s*\n',introduction):
                        intro=after(anchor);intro.style='Normal';intro.alignment=WD_ALIGN_PARAGRAPH.JUSTIFY
                        intro.add_run(text.strip());anchor=intro
                seen=set()
                for p in images(d):
                    try:
                        raw=p.read_bytes();digest=sha(raw)
                        if digest in seen:continue
                        meta=record_meta(p)
                        if meta.get('获取方式')=='官方图片' and meta.get('许可')!=PUBLIC and not args.allow_rights_reserved:raise ValueError('官方非开放授权图片未启用许可开关')
                        dest=cache/f'{digest}.jpg'
                        if not valid(dest):checked_image(raw,dest)
                        with Image.open(dest) as im:w,h=im.size
                        q=after(anchor);q.alignment=WD_ALIGN_PARAGRAPH.CENTER;q.paragraph_format.keep_with_next=True
                        q.add_run().add_picture(str(dest),width=Inches(min(MAX_W,MAX_H*w/h)))
                        cap=after(q);cap.style='Caption';cap.alignment=WD_ALIGN_PARAGRAPH.CENTER
                        caption_name=meta.get('图片名称') or r['name']
                        rr=cap.add_run(f'图 {x["idx"] or aid}-{count+1:02d}  {caption_name}');rr.font.size=Pt(9);rr.font.color.rgb=RGBColor.from_string('333333');anchor=cap;seen.add(digest);count+=1
                        reports.append([aid,x['idx'],r['name'],'已嵌入',str(p.relative_to(BASE)),meta.get('图片来源',''),meta.get('许可',''),digest,''])
                    except Exception as e:err.append(f'{p.name}: {e}')
            except Exception as e:err.append(str(e))
        if err or not count:reports.append([aid,x['idx'],r['name'],status if status!='正常' else ('部分失败' if count else '待补图'),'','','','',' | '.join(err)])
        total+=count;cases+=bool(count);print(aid,r['name'],count,'张',status,' | '.join(err),flush=True)
    for p in doc.paragraphs:
        if p.text.startswith('图像与出处'):p.text=f'图像与出处　本次共嵌入{cases}个案例、{total}张图片。图片来源见配套图片核对清单及本地图鉴；人工照片由提供者核实。'
    dest=WORD_OUT;doc.core_properties.identifier=GENERATED_ID;docsave(doc,dest)
    report=output_file('图片核对清单_v17.csv')
    with report.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['永久ID','当前章节','文物或遗址','状态','图片文件','图片来源','许可','SHA256','错误']);w.writerows(reports)
    with zipfile.ZipFile(output_file('文物图片及出处.zip'),'w',zipfile.ZIP_DEFLATED) as z:
        z.write(report,report.name)
        added=set()
        for r in reports:
            if r[3]!='已嵌入':continue
            p=BASE/r[4]
            for q in (p,p.with_suffix('.json'),p.with_suffix('.txt'),p.parent/'source.txt',p.parent/'artifact.json',p.parent/'.image_order.json'):
                if q.exists() and q not in added:z.write(q,str(q.relative_to(BASE)));added.add(q)
    print(f'生成 {dest}：{cases} 个案例，{total} 张图片')

def index(doc,records):
    import xlsxwriter
    OUT.mkdir(parents=True,exist_ok=True); rows,extras,unknown=assess(doc,records)
    book=xlsxwriter.Workbook(str(output_file('文物资源索引.xlsx')),{'strings_to_formulas':False,'strings_to_urls':False});s=book.add_worksheet('文物资源');h=book.add_format({'bold':True,'bg_color':'#234C45','font_color':'white','text_wrap':True});body=book.add_format({'valign':'vcenter','text_wrap':True});link=book.add_format({'font_color':'#17654F','underline':1,'valign':'vcenter','text_wrap':True});warn=book.add_format({'font_color':'#9B3925','text_wrap':True,'valign':'vcenter'})
    cols=['永久ID','文物名称','所属文明','当前章节','有效图片数','图片目录','官方资料入口','书签状态','来源待补图片数']
    s.write_row(0,0,cols,h);s.set_row(0,28);s.freeze_panes(1,2);s.autofilter(0,0,len(rows),len(cols)-1)
    for j,w in enumerate([12,34,29,13,14,45,28,27,19]):s.set_column(j,j,w)
    esc=html.escape; cards=[];image_archive_rows=[]
    def rel(p):return quote(os.path.relpath(p,OUT).replace(os.sep,'/'),safe='/')
    for i,x in enumerate(rows,1):
        r=x['r'];d=x['d'];pics=x['pics'];aid=x['aid'];urls=r.get('urls',[]);status=x['status'];n=r['name'];s.set_row(i,38)
        s.write_row(i,0,[aid,n,r.get('civilization',''),x['idx'],len(pics)],body)
        if d and d.exists():s.write_url(i,5,'external:'+os.path.relpath(d,OUT),link,d.name)
        elif d:s.write(i,5,d.name,body)
        if urls and re.match(r'https?://',urls[0]):s.write_url(i,6,urls[0],link,'官方资料/参考入口')
        s.write(i,7,status,body if status=='正常' else warn);s.write(i,8,x['missing'],body)
        thumbs=[]
        for image_order,p in enumerate(pics,1):
            m=record_meta(p);src=rel(p);u=m.get('图片来源','');source=(f'<a href="{esc(u,quote=True)}">图片来源</a>' if re.match(r'https?://',u) else esc(u or '来源待补充'))
            image_archive_rows.append([aid,n,p.name,image_order]+[m.get(field['key'],'') for field in IMAGE_META_SCHEMA])
            # Browser-friendly thumbnail; full source file available through separate link.
            thumb_dir=OUT/'thumbnails';thumb_dir.mkdir(exist_ok=True);thumb=thumb_dir/(sha(p.read_bytes())+'.jpg')
            if not valid(thumb):
                from PIL import ImageOps
                with Image.open(p) as im:
                    im=ImageOps.exif_transpose(im);im.thumbnail((480,360));im.convert('RGB').save(thumb,'JPEG',quality=85)
            image_name=m.get('图片名称') or n
            details=''.join(f'<dt>{esc(field["label"])}</dt><dd>{esc(str(m.get(field["key"],"")))}</dd>' for field in IMAGE_META_SCHEMA if m.get(field['key']))
            thumbs.append(f'<figure><a href="{src}"><img loading="lazy" src="{rel(thumb)}" alt="{esc(image_name)}"></a><figcaption><strong>{esc(image_name)}</strong><br>{esc(p.name)} · {source}<br>{esc(m.get("馆藏信息",""))}'+(f'<details><summary>图片详细信息</summary><dl class="image-archive">{details}</dl></details>' if details else '')+'</figcaption></figure>')
        directory=f'<a href="{rel(d)}/">打开图片目录</a> · {esc(d.name)}' if d and d.exists() else '目录尚未创建'
        facts=''.join(f'<dt>{esc(label)}</dt><dd>{esc(str(r.get(key,"")))}</dd>' for key,label in HTML_ARTIFACT_FIELDS if r.get(key))
        cards.append(f'<article data-count="{len(pics)}" data-status="{esc(status)}" data-group="{esc(r.get("civilization",""))}"><div class="meta">{aid} · {esc(x["idx"] or "未定位")} · {esc(r.get("civilization",""))}</div><h2>{esc(n)}</h2><p class="status">{esc(status)} · {len(pics)} 张 · {x["missing"]} 张来源待补</p>'+('<dl class="archive">'+facts+'</dl>' if facts else '')+f'<p>{directory}</p><div class="photos">'+(''.join(thumbs) or '<p class="empty">暂无图片</p>')+'</div></article>')
    a=book.add_worksheet('关联异常');a.write_row(0,0,['类型','详情'],h);a.set_column(0,0,25);a.set_column(1,1,85);issues=[('未绑定三级标题',v) for v in extras]+[('未知书签',v) for v in unknown];issues += [(x['status'],x['aid']+' '+x['r']['name']) for x in rows if x['status']!='正常'];
    for i,row in enumerate(issues,1):a.write_row(i,0,row,body)
    archive=book.add_worksheet('文物档案');archive_cols=['永久ID','文物名称','当前章节']+[label for _,label in ARTIFACT_LABELS]+['参考链接','Met 对象编号'];archive.write_row(0,0,archive_cols,h);archive.freeze_panes(1,2);archive.autofilter(0,0,len(rows),len(archive_cols)-1)
    archive.set_column(0,2,18);archive.set_column(3,len(archive_cols)-1,24)
    for i,x in enumerate(rows,1):
        r=x['r'];archive.write_row(i,0,[x['aid'],r['name'],x['idx']]+[r.get(key,'') for key,_ in ARTIFACT_LABELS]+['\n'.join(r.get('urls',[])),', '.join(map(str,r.get('met_ids',[])))],body)
    image_archive=book.add_worksheet('图片档案');image_cols=['永久ID','文物名称','图片文件','图片顺序']+[field['label'] for field in IMAGE_META_SCHEMA];image_archive.write_row(0,0,image_cols,h);image_archive.freeze_panes(1,4);image_archive.autofilter(0,0,len(image_archive_rows),len(image_cols)-1);image_archive.set_column(0,3,18);image_archive.set_column(4,len(image_cols)-1,24)
    for i,row in enumerate(image_archive_rows,1):image_archive.write_row(i,0,row,body)
    book.close()
    groups=sorted({r.get('civilization','') for r in records if r.get('civilization')});options=''.join(f'<option>{esc(g)}</option>' for g in groups)
    head='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>古代美洲文物图鉴</title><style>body{background:#f6f5ef;color:#202824;font:16px/1.5 system-ui,sans-serif;margin:0}header{background:#234c45;color:#fff;padding:28px max(20px,5vw)}main{max-width:1280px;margin:auto;padding:22px}.controls{display:flex;gap:10px;flex-wrap:wrap;position:sticky;top:0;background:#f6f5ef;padding:12px 0;z-index:1}input,select{font:inherit;padding:10px;border:1px solid #9aa9a2;border-radius:6px;background:white}input{flex:1;min-width:160px}article{background:white;border:1px solid #d5dcd5;border-radius:9px;margin:16px 0;padding:20px}h1,h2,p{margin:0 0 10px}h2{font-size:21px}.meta{color:#35675a;font-weight:bold}.status{color:#71533f}.archive,.image-archive{display:grid;grid-template-columns:max-content 1fr;gap:5px 14px;padding:12px;background:#f7f7f2;border-radius:6px}.archive dt,.image-archive dt{font-weight:bold;color:#49675f}.archive dd,.image-archive dd{margin:0;white-space:pre-wrap}.image-archive{margin-top:7px;padding:8px}.photos{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:14px}figure{margin:0;background:#f3f4ef;border-radius:5px;overflow:hidden}img{width:100%;height:185px;object-fit:contain;background:#efefe9}figcaption{padding:8px;font-size:12px;overflow-wrap:anywhere}a{color:#17654f}article[hidden]{display:none}.empty{color:#7d7068}@media(max-width:600px){.archive,.image-archive{grid-template-columns:1fr}.archive dd,.image-archive dd{margin-bottom:6px}}</style><header><h1>古代美洲文物资源库</h1><p>永久 ID · 本地真实照片 · V__VERSION__</p></header><main><div class="controls"><input id="q" placeholder="搜索名称、ID、章节…"><select id="g"><option value="">全部文明</option>'''
    tail='''</main><script>const q=document.querySelector('#q'),g=document.querySelector('#g'),m=document.querySelector('#m'),n=document.querySelector('#n');function filter(){let count=0;document.querySelectorAll('article').forEach(a=>{let visible=a.textContent.toLowerCase().includes(q.value.toLowerCase())&&(!g.value||a.dataset.group===g.value)&&(m.value==='all'||(m.value==='yes'&&+a.dataset.count>0)||(m.value==='no'&&+a.dataset.count===0)||(m.value==='issue'&&a.dataset.status!=='正常'));a.hidden=!visible;count+=visible});n.textContent='显示 '+count+' 项'}q.oninput=g.onchange=m.onchange=filter;filter()</script></html>'''
    head=head.replace('__VERSION__',VERSION).replace('古代美洲文物图鉴',esc(PROJECT_NAME)+'文物图鉴').replace('古代美洲文物资源库',esc(PROJECT_NAME)+'文物资源库'); (output_file('文物图鉴.html')).write_text(head+options+'</select><select id="m"><option value="all">全部记录</option><option value="yes">有图</option><option value="no">缺图</option><option value="issue">关联异常</option></select></div><p id="n"></p>'+''.join(cards)+tail,encoding='utf-8')
    print('索引已生成：',output_file('文物资源索引.xlsx'),output_file('文物图鉴.html'))

def main(argv=None):
    global OUT, PREFIX, WORD_OUT
    ap=argparse.ArgumentParser(
        description='历史文化遗产资料管理工具 V'+VERSION+'：按永久ID和Word书签管理图片，生成配图手册、索引和图鉴。',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例：
  python build.py --offline --allow-rights-reserved
  python build.py -i 我的手册.docx -o 美洲文物图鉴.docx --offline
  python build.py --output-dir ./release --prefix 美洲文明V2 --offline
  python build.py --index --output-dir ./release --prefix 美洲文明V2
  python build.py --check
  python build.py --register --heading "99.1　新增文物"
  python build.py --repair --artifact-id AM0003 --heading "01.2　奥尔梅克4号巨型头像"

路径规则：-i、-o、--output-dir 的相对路径均相对于当前工作目录。
-o 指定完整Word路径；若只给文件名，也相对于当前工作目录。
--output-dir 指定Excel、HTML、ZIP、CSV及默认Word的输出目录。
--prefix 为上述配套文件统一加前缀，也用于未指定 -o 时的Word名称。
默认保持旧版输出目录和名称。已有同名输出会被替换，原稿不得作为输出。
项目由 --project 或 --project-dir 选择；默认路径来自 project.toml。原始图片库与缓存始终属于选定项目。""")
    ap.add_argument('-V','--version',action='version',version='%(prog)s '+VERSION,help='显示版本号并退出')
    paths=ap.add_argument_group('输入与输出')
    paths.add_argument('-i','--input',type=Path,default=DEFAULT,metavar='DOCX',help='原始未插图的Word路径（默认项目配置的原稿）')
    paths.add_argument('-o','--output',type=Path,metavar='DOCX',help='自定义最终Word文件路径，必须以.docx结尾')
    paths.add_argument('--output-dir',type=Path,metavar='DIR',help='配套成果输出目录（默认项目配置的输出目录）')
    paths.add_argument('--prefix',default='',metavar='NAME',help='统一输出文件名前缀，不含路径或扩展名')
    net=ap.add_argument_group('图片与网络')
    net.add_argument('--offline',action='store_true',help='完全离线，仅使用本地图片')
    net.add_argument('--refresh',action='store_true',help='尝试重新获取官方原图；保留原有图片，按字节去重')
    net.add_argument('--allow-rights-reserved',action='store_true',help='确认有权使用非开放授权官方图片后启用')
    modes=ap.add_mutually_exclusive_group()
    for flag,desc in [('migrate','将V1.6迁移到永久ID架构'),('check','检查书签及图片关联'),('register','注册新增文物'),('repair','修复或重新绑定书签'),('list','列出文物及图片数量'),('index','仅生成Excel索引和HTML图鉴'),('import-csv','导入按永久ID登记的CSV图片并更新索引')]:
        modes.add_argument('--'+flag,action='store_true',help=desc)
    detail=ap.add_argument_group('迁移、注册与修复选项')
    detail.add_argument('--dry-run',action='store_true',help='只预览迁移，不修改文件；配合 --migrate')
    detail.add_argument('--heading',help='完整的Word三级标题')
    detail.add_argument('--artifact-id',help='永久文物ID，例如 AM0003')
    detail.add_argument('--source',help='注册新文物的资料来源网址')
    detail.add_argument('--accept-name-change',action='store_true',help='修复时确认文物名称变更')
    args=ap.parse_args(argv);args.input=args.input.expanduser().resolve()
    if args.dry_run and not args.migrate:ap.error('--dry-run 仅用于 --migrate')
    if args.offline and args.refresh:ap.error('--offline 与 --refresh 不能同时使用')
    if args.output and any(getattr(args,k) for k in ('migrate','check','register','repair','list','index','import_csv')):ap.error('-o/--output 仅用于生成Word的正常构建模式')
    if args.prefix and (safe(args.prefix)!=args.prefix or args.prefix in ('.','..')):ap.error('--prefix 必须是有效的文件名前缀，不得包含路径')
    PREFIX=args.prefix
    OUT=args.output_dir.expanduser().resolve() if args.output_dir else OUT
    WORD_OUT=args.output.expanduser().resolve() if args.output else OUT/((PREFIX+'_图像补充版.docx') if PREFIX else (WORD_NAME or args.input.stem+'_图像补充版.docx'))
    if WORD_OUT.suffix.lower()!='.docx':ap.error('--output 必须以 .docx 结尾')
    if not args.input.is_file():ap.error(f'原始Word不存在：{args.input}')
    targets=[WORD_OUT]+[output_file(n) for n in ('图片核对清单_v17.csv','文物图片及出处.zip','文物资源索引.xlsx','文物图鉴.html')]
    for target in targets:
        t=target.resolve()
        if t==args.input:ap.error('输出文件不得覆盖原始Word')
        if any(t.is_relative_to(d.resolve()) for d in (ROOT,BACKUP,CACHE,BASE/'trash')):ap.error('输出文件不得放入图片、缓存、回收或备份目录')
    if '图像补充版' in args.input.stem:ap.error('请使用未插图的原始 Word，不要使用生成结果')
    records=load(MAN);doc=Document(args.input)
    if doc.core_properties.identifier==GENERATED_ID or any(p.text.startswith('图像与出处　本次共嵌入') for p in doc.paragraphs):ap.error('输入为程序已生成的配图手册，请使用原始Word')
    if not any(getattr(args,k) for k in ('migrate','check','register','repair','list')):
        print('原始Word：',args.input)
        print('成果目录：',OUT)
        if not (args.index or args.import_csv):print('输出Word：',WORD_OUT)
    if args.migrate:migration(args,doc,records);return
    ensure_registry(records)
    if args.import_csv:import_manual_csv(args,records);index(doc,records);return
    if args.register:register(args,doc,records);return
    if args.repair:repair(args,doc,records);return
    rows,extras,unknown=assess(doc,records)
    if args.check or args.list:
        for x in rows:print(x['aid'],x['idx'] or '-',x['r']['name'],len(x['pics']),'张',x['status'])
        for h in extras:print('未绑定标题：',h)
        for k in unknown:print('未知书签：',k)
        if ROOT.exists():
            for d in ROOT.iterdir():
                if d.is_dir() and not any(d in folders(r['artifact_id']) for r in records):print('未登记图片目录：',d.name)
        print('正常',sum(x['status']=='正常' for x in rows),'/',len(rows));return
    if not args.index:build(args,doc,records)
    index(doc,records)
if __name__=='__main__':
    try:main()
    except (ValueError,OSError) as e:print('错误：',e,file=sys.stderr);sys.exit(1)
