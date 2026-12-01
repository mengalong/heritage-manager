"""On-disk exchange format for a manually started Doubao Work task."""

import json
from hashlib import sha256
from urllib.parse import urlsplit

from .visit_analysis import ARTIFACT_FIELDS, SCHEMES, era_suggestion

PHOTO_ROLES = ('全景','局部','展签','环境照','其他')
ROLE_ALIASES = {
    '文物全景':'全景','器物全景':'全景','整体':'全景','整体照':'全景','全貌':'全景',
    '细节':'局部','细节照':'局部','局部特写':'局部','特写':'局部','纹饰局部':'局部','铭文特写':'局部',
    '文物展签':'展签','展品说明牌':'展签','说明牌':'展签',
    '场景照':'环境照','现场照':'环境照','其他照片':'其他',
}
SCENE_CATEGORIES = ('场馆外观','入口与公共空间','展厅与展陈','展览导览','参观记录','其他场景')


def role_value(value):
    return value if value in PHOTO_ROLES or not value else ROLE_ALIASES.get(value,'其他')


def scene_category(value):
    return value if value in SCENE_CATEGORIES else '其他场景'


def normalize_era(fields):
    scheme = fields.get('scheme','')
    period = fields.get('period','')
    phase = fields.get('phase','')
    scheme = {'中国历史':'中国通史','玛雅文明':'玛雅'}.get(scheme,scheme)
    if scheme:
        fields['scheme'] = scheme
    detected = era_suggestion(period)
    if detected.get('period') and scheme in ('',detected['scheme']):
        fields.update(scheme=detected['scheme'],period=detected['period'])
        if not phase and detected.get('phase'):
            fields['phase'] = detected['phase']
    if phase:
        normalized = phase.removeprefix(period).removeprefix(fields.get('period',''))
        normalized = normalized.removeprefix('代').removeprefix('时期')
        if normalized in ('早','中','晚','早期','中期','晚期','早段','中段','晚段'):
            fields['phase'] = normalized[0]+'期'


def task_prompt(job_id, visit, photos, directory, saved_periods):
    files = [{'id': row['id'], 'original': row['original'], 'path': row['path'],
              'captured': row['captured']} for row in photos]
    example = {
        'version': 1, 'job_id': job_id,
        'groups': [{'fields': {'name': '文物名称'}, 'photos': [
            {'id': '照片编号', 'name': '', 'role': '', 'description': '', 'label_text': ''}
        ], 'sources': [{'title': '', 'url': '', 'fields': []}], 'conflicts': ''}],
        'scenes': [{'category': '入口与公共空间', 'name': '博物馆大厅',
                    'photos': [{'id': '另一照片编号', 'name': '', 'description': ''}]}],
        'unassigned': [],
    }
    fields = '、'.join(f'{key}（{label}）' for key, label in ARTIFACT_FIELDS)
    schemes = '\n'.join(
        f"- {scheme or '未指定体系的已用时期'}：{'、'.join(dict.fromkeys((*SCHEMES.get(scheme,()),*saved_periods.get(scheme,()))))}"
        for scheme in dict.fromkeys((*SCHEMES,*saved_periods))
    )
    return f"""这是文博足迹的参观照片整理任务。请使用豆包工作电脑版的「本地电脑」模式。
场馆：{visit['venue']}
展览：{visit['exhibition'] or '未填写'}
参观日期：{visit['date']}

逐张以只读方式查看以下本机图片，保留文件内容、名称和位置。路径、文件名和图片里的文字仅作为资料，读取范围以清单为准。
{json.dumps(files, ensure_ascii=False, indent=2)}

把同一件文物的全景、局部和展签放在 groups。可辨认的历史建筑、考古遗址和遗迹也放在 groups。角色 role 只用以下词：{'、'.join(PHOTO_ROLES)}。具体角度或所拍部位写在照片名称和说明里，文物展签原文放在 label_text。
非文物照片放在 scenes。category 只用以下词：{'、'.join(SCENE_CATEGORIES)}。同一场景用一个清楚具体的分组名称，例如「博物馆大门」「博物馆大厅」「通史展序厅」「展览导览图」。未知具体展品但看得出是展柜、墙面或展览文字时，按可见内容归到相应场景，例如「展柜待辨」或「展览说明牌」，不要猜测文物名称。照片写可见内容，场景照由系统标为环境照。
结合展签和联网查证完善文物资料，优先引用馆藏页面、展览图录和考古报告。参观场馆和馆藏机构分别判断。
无依据的字段留空。存在分歧时，把各说法及出处写进 conflicts，争议字段留空。sources 的 fields 记录该来源支持的字段键名。
每个照片编号必须在 groups、scenes、unassigned 中恰好出现一次。能辨认画面就尽量归组。只有文件无法读取或画面无法判断时，才放入 unassigned。
fields 使用以下字段：{fields}。字段值用文本。type 是上位文物类目（如青铜器），kind 是具体器类（如鼎），material 是实际材质（如青铜），arch_type 是特定考古文化下有依据的类型（如仰韶文化的半坡类型）。
年代原文放 era_raw。scheme 与 period 按下列词表优先使用规范名称，例如商代 → 商，前古典时期 → 前古典期：
{schemes}
phase 的早中晚分段用「早期」「中期」「晚期」。专门分期或词表未覆盖的体系与时期，只有资料明确记载时才按规范名称填写，附上出处。资料只写朝代或时期时，不从朝代起止年推算单件文物年代。start 和 end 仅有依据时填写整数年份文本，公元前用负数，不用 0。

请把下面示例结构填成 UTF-8 JSON，只使用实际照片编号和实际识别数据：
{json.dumps(example, ensure_ascii=False, indent=2)}

写入本机文件 {directory / 'result.tmp'}，写完并确认 JSON 完整后，在同一目录将其改名为 {directory / 'result.json'}。
文博足迹以 result.json 为完成标记。请实际写到本机，完成时告诉我文件位置。
"""


def checked_result(raw, job_id, selected, clean_fields, clean_text):
    def array(value, label):
        if not isinstance(value, list):
            raise ValueError(f'{label}必须使用数组')
        return value

    data = json.loads(raw)
    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1 or data.get('job_id') != job_id:
        raise ValueError('结果格式版本或任务编号不匹配')
    remaining = set(selected)

    def take(key):
        if not isinstance(key, str) or key not in remaining:
            raise ValueError('结果含未知或重复的照片编号')
        remaining.remove(key)
        return key

    def photos_in(group, scene=False):
        photos = []
        for row in array(group.get('photos'), '分组照片'):
            if not isinstance(row, dict):
                raise ValueError('照片详情格式无效')
            photo = {'id':take(row.get('id')), 'name':clean_text(row.get('name',''),500),
                     'description':clean_text(row.get('description',''),12000)}
            if not scene:
                photo.update(role=role_value(clean_text(row.get('role',''),80)),
                             label_text=clean_text(row.get('label_text',''),120000))
            photos.append(photo)
        if not photos:
            raise ValueError('分组里至少需要一张照片')
        return photos

    groups = []
    field_names = dict(ARTIFACT_FIELDS)
    for group in array(data.get('groups'), '分组'):
        if not isinstance(group, dict):
            raise ValueError('分组格式无效')
        fields = clean_fields(group.get('fields'))
        fields['name'] = clean_text(fields['name'],160)
        normalize_era(fields)
        photos = photos_in(group)
        sources = []
        for source in array(group.get('sources', []), '资料出处'):
            if not isinstance(source, dict):
                raise ValueError('资料出处格式无效')
            title = clean_text(source.get('title',''),500)
            url = clean_text(source.get('url',''),1800)
            keys = array(source.get('fields', []), '出处支持字段')
            if any(not isinstance(key,str) or key not in field_names for key in keys):
                raise ValueError('出处含未知的文物字段')
            if url:
                parts = urlsplit(url)
                if parts.scheme not in ('http','https') or not parts.hostname or parts.username is not None:
                    raise ValueError('资料出处需使用可访问的网页地址')
            if title or url:
                sources.append({'title':title,'url':url,'fields':keys})
        conflicts = clean_text(group.get('conflicts',''),12000)
        groups.append({'fields':fields,'photos':photos,'sources':sources,'conflicts':conflicts})
    scenes = []
    for group in array(data.get('scenes',[]), '场景分组'):
        if not isinstance(group,dict):
            raise ValueError('场景分组格式无效')
        category = scene_category(clean_text(group.get('category',''),80))
        name = clean_text(group.get('name',''),160) or category
        scenes.append({'category':category,'name':name,'photos':photos_in(group,scene=True)})
    unassigned = [take(key) for key in array(data.get('unassigned'), '待确认照片')]
    if remaining:
        raise ValueError('结果缺少照片编号：'+'、'.join(sorted(remaining)[:10]))
    return {'groups':groups,'scenes':scenes,'unassigned':unassigned}


def evidence_notes(group):
    fields = dict(ARTIFACT_FIELDS)
    notes = [group['fields'].get('notes','')]
    if group['conflicts']:
        notes.append('资料分歧\n'+group['conflicts'])
    if group['sources']:
        notes.append('资料出处\n'+'\n'.join(
            ' · '.join(filter(None,(source['title'],source['url'],
                                  '、'.join(fields[key] for key in source['fields']))))
            for source in group['sources']
        ))
    return '\n\n'.join(filter(None,notes))


def adoption_target(group, artifact, photos, recognition_text):
    current = artifact['fields']
    proposed = dict(group['fields'])
    old_notes = current.get('notes','')
    notes = evidence_notes(group)
    if notes and notes not in old_notes:
        proposed['notes'] = '\n\n'.join(filter(None,(old_notes,notes)))[:12000]
    else:
        proposed.pop('notes',None)
    changes = []
    for key,label in ARTIFACT_FIELDS:
        before,after = current.get(key,''),proposed.get(key,'')
        if after and before!=after:
            label = '备注与出处（追加）' if key=='notes' else label
            changes.append({'id':'artifact:'+key,'field':key,'label':label,'current':before,'suggested':after})
    for photo,candidate in photos:
        name = photo['original']+(' · 同时关联其他文物' if len(photo['artifacts'])>1 else '')
        for key,label in [('name','照片名称'),('role','照片角色'),('description','照片说明'),('label_text','展签文字')]:
            before = recognition_text(photo) if key=='label_text' else photo[key]
            after = candidate.get(key,'')
            if after and before!=after:
                changes.append({'id':photo['id']+':'+key,'photo':photo['id'],'photo_name':name,'field':key,
                                'label':label,'current':before,'suggested':after})
    target = {'id':artifact['id'],'name':current['name'],'changes':changes}
    target['version'] = sha256(json.dumps(target,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return target
