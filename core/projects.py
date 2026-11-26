import json, re, tomllib, shutil, csv, os, fcntl
from contextlib import contextmanager
from pathlib import Path
APP=Path(__file__).resolve().parents[1]
def read(p):
    with p.open('rb') as f:return tomllib.load(f)
def path(base,v):
    p=Path(v).expanduser();return (p if p.is_absolute() else base/p).resolve()
def config():return read(APP/'config.toml')
def workspace():return path(APP,config()['workspace']['projects_dir'])
def valid_id(s):
    if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]{0,63}',s):raise ValueError('项目ID无效')
    return s
def project(pid=None,external=None):
    root=Path(external).expanduser().resolve() if external else workspace()/valid_id(pid or config()['app']['default_project'])
    if not external and root.is_symlink():raise ValueError('工作区中的项目目录不能是符号链接；可通过 --project-dir 指定实际路径')
    root=root.resolve(); c=read(root/'project.toml'); p=c['project']; prefix=p.get('artifact_id_prefix','AM')
    valid_id(p['id'])
    if pid and p['id']!=pid:raise ValueError('项目ID与目录不一致')
    if not re.fullmatch('[A-Z]{1,12}',prefix):raise ValueError('ID前缀必须为大写字母')
    paths={k:path(root,c.get('paths',{}).get(k,v)) for k,v in {'manifest':'manifest.json','images':'manual_images','output':'output','cache':'cache','backup':'backup','trash':'trash','legacy_output':'output','manual':'manual.csv'}.items()}
    # Protect data and constrain web access to the project root.
    if any(not v.is_relative_to(root) for v in paths.values()):raise ValueError('项目内部数据路径必须位于项目根目录内')
    inp=path(root,c['document']['input'])
    if not inp.is_relative_to(root) or inp.suffix.lower()!='.docx':raise ValueError('默认Word须为项目根目录内的.docx文件')
    word=c['document'].get('output','')
    if word and (Path(word).name!=word or Path(word).suffix.lower()!='.docx'):raise ValueError('默认输出应为.docx文件名，不含目录')
    isolated=[paths[k] for k in ('images','output','cache','backup','trash')]
    if any(x==root or any(x!=y and (x.is_relative_to(y) or y.is_relative_to(x)) for y in isolated) for x in isolated) or len(set(isolated))!=len(isolated):raise ValueError('图片、输出、缓存、备份及回收目录必须互相独立')
    if any(inp.is_relative_to(x) or paths['manifest'].is_relative_to(x) for x in isolated):raise ValueError('原稿及主数据不得放在成果或资源目录中')
    return {'root':root,'id':p['id'],'name':p['name'],'id_prefix':prefix,'input':inp,'word_name':c['document'].get('output',''),'paths':paths,'config':c}
def projects():
    w=workspace();return [project(pid=d.name) for d in sorted(w.iterdir()) if d.is_dir() and not d.is_symlink() and (d/'project.toml').is_file()] if w.exists() else []

@contextmanager
def project_lock(root):
    # Advisory inter-process lock on macOS/Linux; a crashed process releases it.
    p=root/'.heritage.lock'
    if p.is_symlink():raise ValueError('项目锁不能是符号链接')
    with p.open('a+b') as f:
        try:fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('项目正被另一个构建或写入进程使用，请稍后重试')
        try:yield
        finally:fcntl.flock(f.fileno(),fcntl.LOCK_UN)
def write_project(root,pid,name,prefix,doc,output=''):
    q=lambda s:json.dumps(str(s),ensure_ascii=False)
    (root/'project.toml').write_text(f'''[project]\nid = {q(pid)}\nname = {q(name)}\nartifact_id_prefix = {q(prefix)}\n\n[paths]\nmanifest = "manifest.json"\nimages = "manual_images"\noutput = "output"\ncache = "cache"\nbackup = "backup"\ntrash = "trash"\nlegacy_output = "output"\nmanual = "manual.csv"\n\n[document]\ninput = {q(doc)}\noutput = {q(output)}\n\n[image]\nmax_width_cm = 12.45\nmax_height_cm = 7.11\n''',encoding='utf-8')
def create(pid,name,prefix):
    from docx import Document
    valid_id(pid)
    if not name.strip():raise ValueError("项目名称不能为空")
    if not re.fullmatch('[A-Z]{1,12}',prefix):raise ValueError('ID前缀必须为大写字母')
    root=workspace()/pid;root.mkdir(parents=True,exist_ok=False)
    for d in ('documents','manual_images','output','cache','backup','trash'):(root/d).mkdir()
    doc=Document();doc.add_heading(name,0);doc.save(root/'documents/手册.docx');(root/'manifest.json').write_text('[]',encoding='utf-8');write_project(root,pid,name,prefix,'documents/手册.docx');return root
