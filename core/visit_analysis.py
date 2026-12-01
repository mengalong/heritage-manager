"""Chronological browsing and conservative, reviewable grouping suggestions."""

import re
from datetime import datetime
from itertools import groupby
from uuid import uuid4

SCHEMES = {
    '中国通史': (
        '史前','旧石器时代','新石器时代','夏','商','西周','春秋','战国','秦','西汉','东汉',
        '三国','西晋','东晋','南北朝','隋','唐','五代十国','辽','北宋','西夏','金','南宋','元','明','清','近现代',
    ),
    '玛雅': ('前古典期','古典期','后古典期'),
}

ARTIFACT_FIELDS = [
    ('name','文物名称'),('era_raw','年代原文'),('scheme','分期体系'),('period','历史时期'),
    ('phase','细分年代'),('start','最早年份'),('end','最晚年份'),('culture','考古文化'),
    ('arch_type','考古类型'),('kind','器类'),('type','文物类型'),('material','材质'),
    ('collection','馆藏机构'),('catalog','馆藏编号'),('site','出土地或遗址'),
    ('discovered','出土或发现时间'),('maker','制作者'),('technique','制作工艺'),
    ('dimensions','尺寸'),('condition','保存状况'),('address','馆藏地点或地址'),
    ('context','考古背景'),('provenance','流传与入藏信息'),('description','文物说明'),('notes','备注'),
]
PINNED = ['period','type','material','collection']
FACETS = ['venue','scheme','period','phase','culture','arch_type','kind','type','material','collection','site']


def chronology(photos):
    known = iter(sorted((photo for photo in photos if photo['captured']),key=lambda photo:photo['captured']))
    return [next(known) if photo['captured'] else photo for photo in photos]


def seconds_apart(a,b):
    if not (a['captured'] and b['captured']):
        return None
    first = datetime.fromisoformat(a['captured']).replace(tzinfo=None)
    second = datetime.fromisoformat(b['captured']).replace(tzinfo=None)
    return abs((first-second).total_seconds())


def era_suggestion(raw):
    aliases = {'旧石器':'旧石器时代','新石器':'新石器时代','商朝':'商','夏朝':'夏','明代':'明','清代':'清',
               '商代':'商','秦代':'秦','唐代':'唐','元代':'元','前古典时期':'前古典期','后古典时期':'后古典期'}
    for scheme,periods in SCHEMES.items():
        variants = dict(aliases)
        variants.update((period,period) for period in periods if len(period)>1)
        pattern = '|'.join(re.escape(k) for k in sorted(variants,key=len,reverse=True) if variants[k] in periods)
        if not (match := re.search(pattern,raw)):
            continue
        phase = re.match(r'(早期|中期|晚期)',raw[match.end():])
        return {'scheme':scheme,'period':variants[match[0]],'phase':phase[0] if phase else '',
                'era_raw':match[0]+(phase[0] if phase else '')}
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
        if line in {period for values in SCHEMES.values() for period in values} or era_suggestion(line) and len(line)<=8:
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
