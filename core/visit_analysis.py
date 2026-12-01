"""Chronological browsing and conservative, reviewable grouping suggestions."""

import re
from datetime import datetime
from itertools import groupby
from uuid import uuid4

SCHEMES = {
    '中国通史': (
        '史前','旧石器时代','新石器时代','夏','商','西周','春秋','战国','秦','西汉','东汉',
        '三国','西晋','东晋','南北朝','北魏','东魏','西魏','北齐','北周','隋','唐','五代十国','辽','北宋','西夏','金','南宋','元','明','清','近现代',
    ),
    '玛雅': ('前古典期','古典期','后古典期'),
}

# Approximate reference points for sorting undated objects, never written into their fields.
# https://www.metmuseum.org/toah/ht/05/eac.html
# https://resources.metmuseum.org/resources/metpublications/pdf/The_Arts_of_Korea_A_Resource_for_Educators.pdf#page=21
# https://www.metmuseum.org/essays/ancient-maya-painted-ceramic
PERIOD_YEARS = {
    '史前':-10001,'旧石器时代':-10000,'新石器时代':-8000,'夏':-2070,'商':-1600,
    '西周':-1046,'春秋':-770,'战国':-475,'秦':-221,'西汉':-206,'东汉':25,'三国':220,
    '西晋':265,'东晋':317,'南北朝':386,'北魏':386,'东魏':534,'西魏':535,'北齐':550,'北周':557,
    '隋':581,'唐':618,'五代十国':907,'辽':916,'北宋':960,'西夏':1038,'金':1115,'南宋':1127,
    '元':1271,'明':1368,'清':1644,'近现代':1840,'前古典期':-2000,'古典期':250,'后古典期':900,
}
PERIOD_ALIASES = {
    '旧石器':'旧石器时代','新石器':'新石器时代','前古典时期':'前古典期',
    '古典时期':'古典期','后古典时期':'后古典期',
}
PERIOD_FORMS = {
    scheme:{**{period:period for period in periods},**{
        period+suffix:period for period in periods if len(period)==1 for suffix in ('代','朝')
    },**{alias:period for alias,period in PERIOD_ALIASES.items() if period in periods}}
    for scheme,periods in SCHEMES.items()
}
PERIOD_LABELS = {
    scheme:re.compile(rf"({'|'.join(map(re.escape,sorted(forms,key=len,reverse=True)))})\s*(?:时期)?\s*(早期|中期|晚期)?\s*(.*)")
    for scheme,forms in PERIOD_FORMS.items()
}
YEAR_RANGE = re.compile(
    r'约?\s*(?P<era>公元前|公元|前)?\s*(?P<start>[0-9]{2,7})\s*(?P<unit>年)?'
    r'(?:\s*[-—–－至~～一]\s*(?P<end_era>公元前|公元|前)?\s*(?P<end>[0-9]{2,7})\s*(?P<end_unit>年)?)?'
)

ARTIFACT_FIELDS = [
    ('name','文物名称'),('era_raw','年代原文'),('scheme','分期体系'),('period','历史时期'),
    ('phase','细分年代'),('start','最早年份'),('end','最晚年份'),('culture','考古文化'),
    ('arch_type','考古类型'),('kind','器类'),('type','文物分类'),('material','材质'),
    ('collection','馆藏机构'),('catalog','馆藏编号'),('site','出土地或遗址'),
    ('discovered','出土或发现时间'),('maker','制作者'),('technique','制作工艺'),
    ('dimensions','尺寸'),('condition','保存状况'),('object_status','原件或复制品'),
    ('original_ref','对应原件'),('original_function','原用途'),
    ('inscription','铭文原文'),('inscription_reading','铭文释读'),
    ('context','考古背景'),('provenance','流传与入藏信息'),('description','文物说明'),('notes','备注'),
]
PINNED = ['period','type','material','collection']
PINNABLE = tuple(key for key,_ in ARTIFACT_FIELDS if key not in ('name','description','notes','inscription','inscription_reading'))
OBJECT_STATUSES = ('原件','复制品','复原件','拓片','模型','待鉴别')
NOTES_LIMIT = 16000
FACETS = ['scheme','period','phase','culture','arch_type','kind','type','material','collection','site','object_status']


def preserve_legacy_address(fields):
    address = fields.pop('address','')
    if not address or address==fields.get('collection'):
        return
    line = '历史馆藏地点或地址：'+address
    notes = fields.get('notes','')
    if line not in notes:
        fields['notes'] = '\n\n'.join(filter(None,(notes,line)))


def chronology(photos):
    known = iter(sorted((photo for photo in photos if photo['captured']),key=lambda photo:photo['captured']))
    return [next(known) if photo['captured'] else photo for photo in photos]


def seconds_apart(a,b):
    if not (a['captured'] and b['captured']):
        return None
    first = datetime.fromisoformat(a['captured']).replace(tzinfo=None)
    second = datetime.fromisoformat(b['captured']).replace(tzinfo=None)
    return abs((first-second).total_seconds())


def years_from_label(label):
    match = YEAR_RANGE.fullmatch(label.strip(' （）()'))
    if not match or not any(match[key] for key in ('era','unit','end_era','end_unit')):
        return {}
    start_era = match['era'] or ''
    end_era = match['end_era'] or start_era
    start = int(match['start']) * (-1 if start_era.endswith('前') else 1)
    end = int(match['end'] or match['start']) * (-1 if end_era.endswith('前') else 1)
    return {'start':str(start),'end':str(end)} if start and end and start <= end else {}


def era_suggestion(raw):
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    for line in lines[:12]:
        label = re.sub(r'^(?:制作年代|文物年代|年代|时期)\s*[:：]\s*','',line)
        if years := years_from_label(label):
            return {'era_raw':label,**years}
        for scheme,pattern in PERIOD_LABELS.items():
            match = pattern.fullmatch(label)
            if not match:
                continue
            period,phase,rest = match.groups()
            years = years_from_label(rest)
            if not rest or years or re.fullmatch(r'[（(].{1,38}[）)]',rest):
                return {'scheme':scheme,'period':PERIOD_FORMS[scheme][period],'phase':phase or '',
                        'era_raw':label,**years}
    return {}


def label_title(raw, confidence):
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if re.search(r'译文|注释',raw) and re.search(r'5G|评论|视频|拼音',raw):
        return ''
    dated = bool(era_suggestion(raw))
    if confidence < (.34 if dated else .56) or len(lines) < 2 or len(re.findall(r'[\u3400-\u9fff]',raw)) < 8:
        return ''
    for line in lines[:4]:
        han = re.findall(r'[\u3400-\u9fff]',line)
        if not 2 <= len(han) <= 24 or len(line) > 32:
            continue
        if re.search(r'[。；，,！!？?]|^\d[\s.、]|^辽金$',line):
            continue
        if re.search(r'展厅|展览|入口|出口|博物馆|章节|单元|序言|^[\d\s]+年|^(时代|年代|时期|馆藏)|^起源$|示意图$',line):
            continue
        if era_suggestion(line):
            continue
        return line
    return ''


def suggest_groups(photos, analyses):
    """Use short timed neighborhoods and visual matches; uncertain images stay unassigned."""
    anchors = {index:title for index,row in analyses.items()
               if (title:=label_title(row.get('text',''),row.get('confidence',0)))}
    groups = {index:{'id':uuid4().hex,'name':name,'anchor':photos[index]['id'],'photos':[],
                     'fields':era_suggestion(analyses[index].get('text',''))}
              for index,name in anchors.items() if not photos[index]['artifacts']}
    visual = {}
    for index,row in analyses.items():
        for match in row.get('matches',[]):
            other,distance = match['index'],match['distance']
            if distance <= .62 and index not in anchors and other not in anchors:
                visual.setdefault(index,[]).append(other)
                visual.setdefault(other,[]).append(index)
    assigned = dict((index,index) for index in groups)
    for index,photo in enumerate(photos):
        if photo['artifacts'] or index in anchors:
            continue
        nearby = []
        for anchor in groups:
            if abs(index-anchor) > 4:
                continue
            elapsed = seconds_apart(photo,photos[anchor])
            if elapsed is None or elapsed <= 55:
                nearby.append((abs(index-anchor),anchor))
        nearby.sort()
        if len(nearby)==1 or len(nearby)>1 and nearby[1][0]-nearby[0][0]>=2:
            assigned[index] = nearby[0][1]
    for index,photo in enumerate(photos):
        if index in assigned or index in anchors or photo['artifacts']:
            continue
        related = {assigned[other] for other in visual.get(index,[]) if other in assigned}
        if len(related)==1:
            anchor = related.pop()
            elapsed = seconds_apart(photo,photos[anchor])
            if abs(index-anchor)<=6 and (elapsed is None or elapsed<=95):
                assigned[index]=anchor
    for index,anchor in sorted(assigned.items()):
        groups[anchor]['photos'].append(photos[index]['id'])
    return list(groups.values())


def period_key(fields):
    scheme = fields.get('scheme','')
    period = fields.get('period','')
    sequence = SCHEMES.get(scheme,())
    phase = fields.get('phase','').removeprefix(period)
    phase_rank = {'早期':0,'中期':1,'晚期':2}.get(phase,3)
    rank = sequence.index(period) if period in sequence else len(sequence)
    return (scheme or '未知',rank,period,phase_rank)


def order_artifacts(items):
    """Order dated groups, preserving input order for overlapping date ranges."""
    result = []
    for _,group in groupby(sorted(items,key=period_key),key=period_key):
        dated,undated = [],[]
        for position,item in enumerate(group):
            if item.get('start') and item.get('end'):
                dated.append((int(item['start']),int(item['end']),position,item))
            else:
                undated.append(item)
        cluster = []
        latest = None
        for start,end,position,item in sorted(dated):
            if cluster and start > latest:
                result.extend(value for _,value in sorted(cluster))
                cluster = []
                latest = None
            cluster.append((position,item))
            latest = end if latest is None else max(latest,end)
        result.extend(value for _,value in sorted(cluster))
        result.extend(undated)
    return result
