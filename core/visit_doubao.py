"""On-disk exchange format for a manually started Doubao Work task."""

import json
from hashlib import sha256
from urllib.parse import urlsplit

from .visit_analysis import ARTIFACT_FIELDS, NOTES_LIMIT, OBJECT_STATUSES, SCHEMES, era_suggestion

PHOTO_ROLES = ('全景','局部','展签','环境照','其他')
ROLE_ALIASES = {
    '文物全景':'全景','器物全景':'全景','整体':'全景','整体照':'全景','全貌':'全景',
    '细节':'局部','细节照':'局部','局部特写':'局部','特写':'局部','纹饰局部':'局部','铭文特写':'局部',
    '文物展签':'展签','展品说明牌':'展签','说明牌':'展签',
    '场景照':'环境照','现场照':'环境照','其他照片':'其他',
}
SCENE_CATEGORIES = ('场馆外观','入口与公共空间','展厅与展陈','展览展牌','展览导览','参观记录','其他场景')
ERA_FIELDS = ('era_raw','scheme','period','phase','start','end')
STATUS_ALIASES = {'原品':'原件','真品':'原件','复制件':'复制品','仿制品':'复制品','复原品':'复原件'}
ARCHIVE_REFERENCE_FILE = '现有档案.json'


def merge_sources(*lists):
    sources = {}
    for entries in lists:
        for source in entries:
            key = source['url'] or source['title']
            item = sources.setdefault(key,{**source,'fields':[]})
            if not item['title']:
                item['title'] = source['title']
            item['fields'] = list(dict.fromkeys(item['fields']+source['fields']))
    return list(sources.values())


def without_source_fields(sources, removed):
    result = []
    for source in sources:
        remaining = [key for key in source['fields'] if key not in removed]
        if remaining or not source['fields']:
            result.append({**source,'fields':remaining})
    return result


def clean_sources(value, clean_text):
    if not isinstance(value,list):
        raise ValueError('资料出处必须使用数组')
    allowed = dict(ARTIFACT_FIELDS)
    sources = []
    for source in value:
        if not isinstance(source,dict):
            raise ValueError('资料出处格式无效')
        title = clean_text(source.get('title',''),500)
        url = clean_text(source.get('url',''),1800)
        keys = source.get('fields',[])
        if not isinstance(keys,list) or any(not isinstance(key,str) or key not in allowed and key!='address'
                                           for key in keys):
            raise ValueError('出处含未知的文物字段')
        if url:
            parts = urlsplit(url)
            if parts.scheme not in ('http','https') or not parts.hostname or parts.username is not None:
                raise ValueError('资料出处需使用可访问的网页地址')
        if title or url:
            sources.append({'title':title,'url':url,'fields':[key for key in keys if key in allowed]})
    return merge_sources(sources)


def role_value(value):
    return value if value in PHOTO_ROLES or not value else ROLE_ALIASES.get(value,'其他')


def scene_category(value):
    return value if value in SCENE_CATEGORIES else '其他场景'


def scene_metadata(scene):
    return {key:scene[key] for key in ('name','category','era') if scene.get(key)}


def scene_era(value, clean_fields):
    if not isinstance(value,dict):
        raise ValueError('场景年代格式无效')
    era = clean_fields({key:value[key] for key in ERA_FIELDS if key in value},require_name=False)
    normalize_era(era)
    return {key:value for key,value in era.items() if value}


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


def task_prompt(job_id, visit, photos, directory, saved_periods, *, review_photo=False, archive_reference=False):
    files = [{'id': row['id'], 'original': row['original'], 'path': row['path'],
              'captured': row['captured']} for row in photos]
    example = {
        'version': 1, 'job_id': job_id,
        'groups': [{'fields': {'name': '文物名称', 'description': ''}, 'photos': [
            {'id': '照片编号', 'name': '', 'role': '', 'description': '', 'label_text': ''}
        ], 'sources': [{'title': '', 'url': '', 'fields': []}], 'conflicts': ''}],
        'scenes': [{'category': '展览展牌', 'name': '建都之始：辽金时期的北京',
                    'era': {'era_raw': '公元916—1234年','scheme': '中国通史',
                            'period': '辽金','start': '916','end': '1234'},
                    'photos': [{'id': '另一照片编号', 'name': '', 'description': '', 'label_text': ''}]}],
        'unassigned': [],
    }
    fields = '、'.join(f'{key}（{label}）' for key, label in ARTIFACT_FIELDS)
    schemes = '\n'.join(
        f"- {scheme or '未指定体系的已用时期'}：{'、'.join(dict.fromkeys((*SCHEMES.get(scheme,()),*saved_periods.get(scheme,()))))}"
        for scheme in dict.fromkeys((*SCHEMES,*saved_periods))
    )
    scope = ('\n- 本次只复核清单中的这一张照片。结合画面、展签和可靠资料识别具体展品，'
             '写出这一张照片的说明。若仅能看出器类、葬式或画面局部，请保留不确定性。'
             if review_photo else '')
    reference_file = ''
    reference_rules = ''
    if archive_reference:
        reference_file = (f'\n- 以只读方式打开现有档案文件 `{directory / ARCHIVE_REFERENCE_FILE}`。'
                          '每条记录对应一个已有分组，通过 photos 对应本批照片编号。')
        reference_rules = """
### 复核已有分组与档案

- **先核对照片归属。** 逐张比较器型、耳足、纹样、铭文和展签。旧分组只是线索。有证据表明同组混入不同文物时，将各件分别放进 groups，仅列各自照片的编号。在 conflicts 写明原分组名、建议拆开的编号和依据。每组填写自己的 fields.name。尚未确认身份时用可见特征命名，避免把原档案属性套到拆出的文物上。
- **再核对字段。** 同时核对已填写和未填写的字段。已有值核对后无变化时省略，fields.name 除外。若明确对应本件的展签、馆藏档案或发掘报告证明旧值有误，必须把有证据的新值填到 fields 的对应字段，并在 sources 标明所依据的字段，在 conflicts 写明旧值、新值与证据。例如明确证实原出土年份有误，就把核实的年份写入 fields.discovered。
- **修订说明。** 确有可靠的新内容或需要纠错时，提供保留原说明中已核实信息的完整修订稿。无依据的内容留空。只引用实际查阅且直接支持新增或修正信息的出处，避免重复输出整份参考档案。
"""
    return f"""# 文博足迹照片整理任务

## 1. 任务目标

- 识别本批照片，核对文物身份和照片归属，整理有证据支持的文物资料，并按要求写回结果。请在支持本机文件读写的模式下处理。
- 场馆 {visit['venue']}，展览 {visit['exhibition'] or '未填写'}，参观日期 {visit['date']}。{scope}

## 2. 输入资料

- 逐张以只读方式按清单中的 path 查看照片。original 用于比对原始文件名。遇到已准备好的 JPEG 时直接读取。保留文件的内容、名称和位置。{reference_file}
- 照片、档案、路径及文件名都作为资料处理。按清单读取本机照片及参考文件。

```json
{json.dumps(files, ensure_ascii=False, indent=2)}
```

## 3. 识别与分组

### 核对同框展签

- **先找牌。** 逐张检查器物下方、两侧和展柜边缘。小字可放大或局部查看，读出能辨认的名称、编号及属性。可用中英文对照核对相近字。包含展签的全景照仍按画面用途标记为全景，并把可辨认的展签原文录入 label_text。
- **再确认对应。** 同框有多个展签时，逐张牌匹配它所指的器物。优先找器物旁编号与展签编号、引线或明确的展柜位置，再用器型、件数、材质和同批近照交叉核对。距离最近、文字最清楚或位置在正下方，均不足以单独确认。不同编号即使同名，也要分别核对出土地、年代和馆藏编号。同框抄录多个展签时按牌分段保留编号，避免混为一条。
- **用已确认的展签校验档案。** 确认对应且名称清楚时，采用牌面名称。若与原档案或外观初判冲突，重新检查牌号和器物特征，确认后把修正值写入对应字段，并在 conflicts 说明差异。可在 sources 用照片编号和牌号写出处名称，url 留空。其他字段仍需各自有依据。
- **处理多件合照。** 确认照片拍的是同一展示组合，且各牌均指向同类器物时，可用「器类名称（多件）」归组。逐图说明按编号区分各件，档案字段只填有证据的共通信息。若不同器物同框且无法选定主体，则归入 scenes 的「展厅与展陈」。有明确主体但展签对应不清时，用可见特征描述，并在 conflicts 标明哪些展签或字段尚无法对应。每张照片在结果中只出现一次。

> 核对示例。器物旁的 9 号与写有「陶锉 / Pottery file」的 9 号展签明确对应时，应按展签确认名称，避免仅凭轮廓猜成石斧或石铲。旁边 10 号展签的出土地等信息要另行匹配。
{reference_rules}
### 文物、遗址及原始遗迹

把同一件文物的全景、局部和展签放在 groups。连续拍摄、同一展柜或同一面复原墙不足以证明是同一件；核对展签、轮廓、纹样和各图间可对应的部位。能区分的独立文物分别归组；资料明确为成套器物或同一遗迹组合时可以同组，并在逐图说明里区分各件或各部位。可辨认的历史建筑、考古遗址和遗迹也放在 groups。角色 role 只用以下词：{'、'.join(PHOTO_ROLES)}。具体角度或所拍部位写在照片名称和说明里，文物展签原文放在 label_text。

### 场景和展览展牌

非文物照片放在 scenes。category 只用以下词：{'、'.join(SCENE_CATEGORIES)}。同一场景用一个清楚具体的分组名称，例如「博物馆大门」「博物馆大厅」「通史展序厅」「展览导览图」。未知具体展品但看得出是展柜、墙面或展览文字时，按可见内容归到相应场景，例如「展柜待辨」或「展览说明牌」，不要猜测文物名称。照片写可见内容，场景照由系统标为环境照。

墙面上的章节标题、历史背景板、遗址介绍板等放在 scenes 的「展览展牌」。先读标题、副标题、年代和正文，以展牌实际介绍的主题命名，例如「东胡林遗址与粟作起源」「建都之始：辽金时期的北京」。标题完整且含义明确时可直接用，标题太泛时根据正文补足主题。即使展牌提到某个遗址，也按展牌归类；实拍遗址和专门说明单件文物的展签仍按 groups 规则处理。同一块展牌的全图、局部和不同角度合并，主题不同的展牌分别归组。照片的 description 写简短摘要，label_text 抄录清晰可辨的展牌文字、保留段落，模糊或缺损处留空，禁止补写看不清的文字。

有历史主题的场景在 era 填所讲内容的年代，使用同一分期词表和字段，包括 era_raw、scheme、period、phase、start、end，与拍摄年份及制作展牌的时间分开。跨多个朝代时可保留原有合称，例如「辽金」，并记录展牌明确给出的起止年。「距今约11500—9500年」可保留为年代原文，只有能核实换算基准时才填公元年份。不明确的字段和无历史主题的场景留空。

只有文件无法读取或画面无法判断时，才把该照片放入 unassigned。

## 4. 档案字段与证据

### 资料核对

先核实照片对应哪一件文物，再补年代和考古分类。优先用已确认对应的展签或展柜资料，再查馆藏页面、展览图录和考古报告。同名或近名文物必须结合出土地、馆藏编号、尺寸、完整形制等可核对线索消歧，禁止仅凭名称、外观、参观场馆或搜索排名照搬资料。例如石峁遗址皇城台出土的陶鹰与中国国家博物馆的仰韶文化陶鹰鼎是不同文物。已确认的展签与检索结果的出土地或形制冲突时，该结果不能用来填写本件档案。

无依据的字段留空。来源相互矛盾且无法判定时，把各说法及出处写进 conflicts，争议字段留空。sources 的 fields 记录该来源直接支持的已填写字段键名。通用参考可以用空数组。

### 字段填写规则

fields 使用以下字段：{fields}。字段值用文本。type 是上位文物类目（如青铜器），kind 是具体器类（如鼎），material 是实际材质（如青铜），arch_type 是特定考古文化下有依据的类型（如仰韶文化的半坡类型）。

- site（出土地或遗址）填写便于检索和筛选的通行地点名，例如「石峁遗址」。遇到同名遗址，只加能消歧的地名；遗址名不明时，填写可证实的简短出土地。台地、墓号、探方和堆积层等详细出土位置写入 context，核对文物身份时仍使用这些线索。
- discovered（出土或发现时间）只写本件或明确对应批次的出土或发现日期。已知日用 YYYY-MM-DD，只知月份用 YYYY-MM，只知年份用 YYYY，已明确起止年份的出土区间用 YYYY–YYYY。字段里省略地点和发掘过程。如果只知道考古项目何时启动，将其写入 context，discovered 留空。
- collection（馆藏机构）有依据时填机构正式名称。借展或展示复制品时，不能把拍摄场馆直接当作馆藏机构。只知道地址、不知道机构时留空。
- object_status 判断画面所拍实物，使用「{'、'.join(OBJECT_STATUSES)}」。已知所拍为复制品、复原件、拓片或模型时，original_ref 写对应原件的名称、馆藏编号或可核实的馆藏链接。若原件与展出件的年代都可查证，年代字段用于原件的历史归类，展出件的制作时间另写入 notes 并注明。
- original_function 填有依据的原用途。inscription 抄录文物本体上的铭文并保留换行，inscription_reading 写释读、译文或解释。展签原文仍放在照片的 label_text。

### 年代与分期

年代原文 era_raw 只录入展签或可靠资料对该件或明确对应批次实际写出的年代表述，勿用推测的文化归属代替原文。culture 和 arch_type 需要能对应本件、出土层位或明确的发掘批次的资料支持；遗址有多个时期或文化时不能仅凭遗址名称推定归属。仅查到遗址整体活动年代时可写入考古背景，不能当作单件文物的精确起止年份。scheme 与 period 按下列词表优先使用规范名称，例如商代 → 商，前古典时期 → 前古典期：

{schemes}

phase 的早中晚分段用「早期」「中期」「晚期」。专门分期或词表未覆盖的体系与时期，只有资料明确记载时才按规范名称填写，附上出处。资料只写朝代或时期时，不从朝代起止年推算单件文物年代。start 和 end 仅有依据时填写整数年份文本，公元前用负数，不用 0。

## 5. 照片与文物说明

### 单张照片

照片说明 photos[].description 写逐图导读。指出「看哪里、能看见什么、这个角度说明什么」，通常用两到四句。把部位说清楚，例如中央、边沿、器内、转角或地层交界，并点出能辨认的形状、组合、方向、痕迹或构造。全景交代整体和相对位置；局部说明所拍部位及该细节如何帮助看懂整体；展签照提炼与文物最相关的信息，转录文字放在 label_text。同组照片各写各的，避免套用同一句图注。清晰度不足时说清哪一处看不清，按可见证据写。

### 整件文物

文物说明 fields.description 写成便于复习的短导读，通常一段、100–160 字。材料丰富时可写两段，全文不超过 200 字；证据少可以更短。先用一句交代它是什么，再挑一至两处有辨识度的细节，最后只补一条能解释这些细节的工艺、用途、铭文或考古背景。按器物特点选材，例如石雕的构图、铜器的铭文、遗址的地层，只写最有解释力的内容。

详细考古背景、原用途、完整铭文及释读填对应字段。文物说明中提到相关信息时，只留帮助读者理解器物的一点。省略逐项属性复述、重复的照片说明和通用评价。写入结果前检查篇幅，删去重复信息和无依据的推测，保留具体观察与能查证的结论。

区分照片所见、展签记载与有出处的解释。图像可见的形态可直接描述；正式纹样名称、象征意义、原用途、工艺判断、原始位置等要说明依据，使用外部材料时把实际查阅且直接支持说明的来源列入 sources，并在该来源的 fields 中标记 description。分清展厅复原陈列和文物原始环境，也分清拍摄角度、损坏痕迹和制作工艺。证据不足时用形态描述或明说尚不能判断，切勿补造寓意、年代、用途或出处。

> 写法示例。若照片可见一块长条石雕，中央为正面面形、两侧有弯转的凸起纹带，可以提示先看中央面形的眼与口，再沿两侧纹带看图案如何向边缘展开。具体纹样名称、象征含义及原安装位置需另有资料支持。

## 6. 结果格式与写回

用下面的结构生成 UTF-8 JSON。仅填本批实际照片编号和实际识别数据。

```json
{json.dumps(example, ensure_ascii=False, indent=2)}
```

1. 检查每个照片编号在 groups、scenes、unassigned 中恰好出现一次，并核对任务编号。
2. 写入本机文件 `{directory / 'result.tmp'}`，确认 JSON 完整后，在同一目录将其改名为 `{directory / 'result.json'}`。
3. 文博足迹以 result.json 为完成标记。请实际写到本机，完成时告知文件位置。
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
            label_text = clean_text(row.get('label_text',''),120000)
            if not scene:
                photo.update(role=role_value(clean_text(row.get('role',''),80)),
                             label_text=label_text)
            elif label_text:
                photo['label_text'] = label_text
            photos.append(photo)
        if not photos:
            raise ValueError('分组里至少需要一张照片')
        return photos

    groups = []
    for group in array(data.get('groups'), '分组'):
        if not isinstance(group, dict):
            raise ValueError('分组格式无效')
        data_fields = group.get('fields')
        if isinstance(data_fields,dict) and 'object_status' in data_fields:
            status = clean_text(data_fields['object_status'],80)
            if status and status not in OBJECT_STATUSES:
                data_fields = {**data_fields,'object_status':STATUS_ALIASES.get(status,'待鉴别')}
        fields = clean_fields(data_fields)
        fields['name'] = clean_text(fields['name'],160)
        normalize_era(fields)
        photos = photos_in(group)
        sources = clean_sources(group.get('sources',[]),clean_text)
        conflicts = clean_text(group.get('conflicts',''),12000)
        groups.append({'fields':fields,'photos':photos,'sources':sources,'conflicts':conflicts})
    scenes = []
    for group in array(data.get('scenes',[]), '场景分组'):
        if not isinstance(group,dict):
            raise ValueError('场景分组格式无效')
        category = scene_category(clean_text(group.get('category',''),80))
        name = clean_text(group.get('name',''),160) or category
        era = scene_era(group.get('era',{}),clean_fields)
        scenes.append({**scene_metadata({'category':category,'name':name,'era':era}),
                       'photos':photos_in(group,scene=True)})
    unassigned = [take(key) for key in array(data.get('unassigned'), '待确认照片')]
    if remaining:
        raise ValueError('结果缺少照片编号：'+'、'.join(sorted(remaining)[:10]))
    return {'groups':groups,'scenes':scenes,'unassigned':unassigned}


def evidence_notes(group):
    notes = [group['fields'].get('notes','')]
    if group['conflicts']:
        notes.append('资料分歧\n'+group['conflicts'])
    return '\n\n'.join(filter(None,notes))


def source_changes(current, proposed, sources):
    def display(items):
        return '\n'.join(' · '.join(filter(None,(item['title'],item['url']))) for item in items)

    previous = current.get('sources',[])
    for key,label in [('', '通用参考'),*ARTIFACT_FIELDS]:
        if key and not proposed.get(key):
            continue
        keys = [key] if key else []
        before = [{**source,'fields':keys} for source in previous if key in (source['fields'] or [''])]
        suggested = [{**source,'fields':keys} for source in sources if key in (source['fields'] or [''])]
        if not suggested:
            continue
        requires = 'artifact:'+key if key and current.get(key,'')!=proposed[key] else ''
        if not requires and merge_sources(before,suggested)==before:
            continue
        yield {'id':'sources:'+key,'field':'sources','label':label+'出处' if key else label,
               'current':display(before),'suggested':display(suggested),
               'source_entries':suggested,'requires':requires}


def adoption_target(group, artifact, photos, recognition_text, result_version=None):
    current = artifact['fields']
    proposed = dict(group['fields'])
    old_notes = current.get('notes','')
    notes = evidence_notes(group)
    if result_version is not None:
        if 'notes' in proposed or notes:
            proposed['notes'] = notes[:NOTES_LIMIT]
    elif notes and notes not in old_notes:
        proposed['notes'] = '\n\n'.join(filter(None,(old_notes,notes)))[:NOTES_LIMIT]
    else:
        proposed.pop('notes',None)
    changes = []
    for key,label in ARTIFACT_FIELDS:
        before,after = current.get(key,''),proposed.get(key,'')
        suggestion = after if key in proposed and (after or result_version is not None) and before!=after else None
        if key=='notes' and result_version is None and suggestion is not None:
            label = '备注（追加）'
        changes.append({'id':'artifact:'+key,'field':key,'label':label,'current':before,'suggested':suggestion})
    changes.extend(source_changes(current,proposed,group['sources']))
    for photo,candidate in photos:
        name = photo['original']+(' · 同时关联其他文物' if len(photo['artifacts'])>1 else '')
        for key,label in [('name','照片名称'),('role','照片角色'),('description','照片说明'),
                          ('label_text','展签文字'),('notes','照片备注')]:
            before = (recognition_text(photo) if key=='label_text' else
                      photo['meta'].get('notes','') if key=='notes' else photo[key])
            after = candidate.get(key,'')
            changes.append({'id':photo['id']+':'+key,'photo':photo['id'],'photo_name':name,'field':key,
                            'label':label,'current':before,'suggested':after if after and before!=after else None})
    target = {'id':artifact['id'],'name':current['name'],'changes':changes,
              'sources':current.get('sources',[]),'result_version':result_version}
    target['version'] = sha256(json.dumps(target,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return target
