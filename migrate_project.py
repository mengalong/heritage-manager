#!/usr/bin/env python3
import argparse,shutil,json,csv,sys,tempfile,hashlib
from pathlib import Path
from core.projects import workspace,valid_id,write_project

def digest(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()

def main():
    p=argparse.ArgumentParser(description='复制旧项目到新工作区；不修改旧项目，不覆盖目标。')
    p.add_argument('--source',required=True,type=Path);p.add_argument('--target',type=Path);p.add_argument('--project',default='ancient_america');p.add_argument('--name',default='古代美洲文明');p.add_argument('--input',type=Path,help='旧项目内的原始Word，相对于旧项目或绝对路径');p.add_argument('--dry-run',action='store_true');a=p.parse_args()
    src=a.source.expanduser().resolve();dst=(a.target.expanduser().resolve() if a.target else workspace()/valid_id(a.project));valid_id(a.project)
    if not src.is_dir() or not (src/'manifest.json').is_file():raise ValueError('旧项目或 manifest 不存在')
    if dst.exists() or dst.is_relative_to(src) or src.is_relative_to(dst):raise ValueError('目标已存在或源/目标嵌套，拒绝覆盖')
    raw=json.loads((src/'manifest.json').read_text(encoding='utf-8-sig')); migrated=all(r.get('artifact_id') for r in raw)
    if not migrated and any(r.get('artifact_id') for r in raw):raise ValueError('旧manifest部分含永久ID，需先核对，不进行迁移')
    if migrated and any(not __import__('re').fullmatch(r'AM\d{4,}',r['artifact_id']) for r in raw):raise ValueError('旧项目永久ID不是AM格式，请按新项目方式配置')
    if migrated and len({r['artifact_id'] for r in raw})!=len(raw):raise ValueError('旧manifest存在重复永久ID')
    docs=sorted(p for p in src.glob('*.docx') if not p.name.startswith('~$') and '图像补充版' not in p.name)
    if a.input:doc=(a.input if a.input.is_absolute() else src/a.input).resolve()
    elif len(docs)==1:doc=docs[0]
    else:raise ValueError('原稿数量不是1，请用 --input 明确指定：'+', '.join(x.name for x in docs))
    if not doc.is_relative_to(src) or not doc.is_file():raise ValueError('原稿必须在旧项目内')
    from docx import Document
    if Document(doc).core_properties.identifier=='ancient-america-generated-handbook':raise ValueError('不能迁移生成版作为原稿')
    print(f'源：{src}\n目标：{dst}\n原稿：{doc}\n文物：{len(raw)}；永久ID已初始化：{migrated}')
    ignore=shutil.ignore_patterns('.venv','venv','__pycache__','.git','.DS_Store','build.py','image_helpers.py','server.py','test_*.py','*.zip.tmp','project.toml','.heritage.lock')
    print('复制全部资料、旧图片、缓存和历史输出；旧程序保留在源目录。')
    relative=doc.relative_to(src); target_doc=Path('documents')/doc.name
    if relative!=target_doc and (src/target_doc).exists():raise ValueError('旧项目documents中已有同名原稿，请用 --input 指定或整理文件名')
    source_images=src/'manual_images';resources=[f for f in source_images.rglob('*') if f.is_file() and not f.is_symlink() and not f.name.startswith('.DS_Store')] if source_images.is_dir() else []
    resources=[f for f in resources if not any(ignore('',[part]) for part in f.relative_to(src).parts)]
    print(f'图片库普通文件：{len(resources)}；约 {sum(f.stat().st_size for f in resources)/1024/1024:.1f} MB（含出处文件）')
    if a.dry_run:return
    final=dst;final.parent.mkdir(parents=True,exist_ok=True)
    # Stage on the target filesystem, publish only after copying and validating.
    staging=Path(tempfile.mkdtemp(prefix='.heritage-import-',dir=final.parent));dst=staging/'project'
    try:
        shutil.copytree(src,dst,ignore=ignore,symlinks=True)
        if any((dst/k).is_symlink() for k in ('documents','manual_images','output','cache','backup','trash','manifest.json','manual.csv')):raise ValueError('旧项目核心路径为符号链接，请先转换为实际文件')
        (dst/'documents').mkdir(exist_ok=True);newdoc=dst/target_doc
        if relative!=target_doc:shutil.move(str(dst/relative),newdoc)
        if digest(newdoc)!=digest(doc) or digest(dst/'manifest.json')!=digest(src/'manifest.json'):raise ValueError('Word或主数据迁移校验失败')
        for f in resources:
            copied=dst/f.relative_to(src)
            if not copied.is_file() or copied.is_symlink() or digest(copied)!=digest(f):raise ValueError('图片库迁移校验失败：'+str(f.relative_to(src)))
        for d in ('manual_images','output','cache','backup','trash'):(dst/d).mkdir(exist_ok=True)
        # Convert only CSV absolute paths that pointed into old project. Keep external paths intact.
        cp=dst/'manual.csv'
        if cp.is_file():
            with cp.open(encoding='utf-8-sig',newline='') as f:r=csv.DictReader(f);fields=r.fieldnames;rows=list(r)
            for row in rows:
                v=row.get('文件路径','');p=Path(v).expanduser() if v else None
                if p and p.is_absolute():
                    resolved=p.resolve(strict=False)
                    if resolved.is_relative_to(src):row['文件路径']=str(resolved.relative_to(src))
            if fields:
                with cp.open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
        write_project(dst,a.project,a.name,'AM',str(newdoc.relative_to(dst)))
        old_cache=dst/'output/v17_render_cache';new_cache=dst/'cache/render'
        if old_cache.is_dir() and not old_cache.is_symlink():
            new_cache.mkdir(parents=True,exist_ok=True)
            for f in old_cache.iterdir():
                if f.is_file() and not f.is_symlink() and not (new_cache/f.name).exists():shutil.copy2(f,new_cache/f.name)
        links=[str(p.relative_to(dst)) for p in dst.rglob('*') if p.is_symlink()]
        if links:print('警告：以下符号链接保留但需手工核对可移植性：',links)
        if final.exists():raise ValueError('目标目录已存在，拒绝覆盖')
        dst.rename(final)
    finally:shutil.rmtree(staging,ignore_errors=True)
    print('迁移完成。原项目未删除。'+(' 执行 --check 检查书签。' if migrated else ' 先执行 build.py --migrate --dry-run，再正式迁移永久ID。'))
if __name__=='__main__':
    try:main()
    except (OSError,ValueError) as e:sys.exit(str(e))
