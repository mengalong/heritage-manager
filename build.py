#!/usr/bin/env python3
import argparse,sys
from core import engine
from core.projects import project,projects,create,project_lock

def main():
    p=argparse.ArgumentParser(add_help=False)
    g=p.add_mutually_exclusive_group();g.add_argument('--project');g.add_argument('--project-dir');p.add_argument('--list-projects',action='store_true');p.add_argument('--create-project');p.add_argument('--name');p.add_argument('--id-prefix',default='AR');a,rest=p.parse_known_args()
    if a.list_projects:
        for x in projects():print(x['id'],x['name'],x['root'])
        return
    if a.create_project:print(create(a.create_project,a.name or a.create_project,a.id_prefix));return
    if any(x in rest for x in ('-h','--help','-V','--version')):
        if '-h' in rest or '--help' in rest:print('项目参数：--project ID | --project-dir DIR | --list-projects | --create-project ID --name 名称 --id-prefix AR\n')
        engine.main(rest);return
    proj=project(a.project,a.project_dir)
    with project_lock(proj['root']):
        engine.configure(proj);engine.main(rest)
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError) as e:sys.exit('错误：'+str(e))
