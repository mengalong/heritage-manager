"""Discover reviewable images from public reference pages and collection APIs."""

import json
import re
import time
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import quote, unquote, urljoin, urlencode, urlsplit

import requests
from PIL import Image

from .image_helpers import IMAGE_META_FIELDS, PUBLIC, sha

MET_API = 'https://collectionapi.metmuseum.org/public/collection/v1/objects/'
COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
WIKIDATA_API = 'https://www.wikidata.org/w/api.php'
WIKIPEDIA_HOSTS = {lang:f'{lang}.wikipedia.org' for lang in ('zh','en','es')}
WIKI_LANGUAGES = 'zh|zh-hans|zh-hant|en|es'
LARCO_HOST = 'coleccion.museolarco.org'
DESCRIPTION_HOSTS = {
    'www.capitalmuseum.org.cn','capitalmuseum.org.cn','www.dpm.org.cn','img.dpm.org.cn',
    'digitalarchive.npm.gov.tw','www.npm.gov.tw','www.shanghaimuseum.cn','shanghaimuseum.cn',
}
REFERENCE_HOSTS = {
    'whc.unesco.org', 'inah.gob.mx', 'www.inah.gob.mx', 'lugares.inah.gob.mx',
    'templomayor.inah.gob.mx', 'www.metmuseum.org', 'www.si.edu', 'www.beijing.gov.cn',
    'museos.cultura.pe', 'visitamiraflores.com', 'projects.mcah.columbia.edu',
    'coleccion.museolarco.org', 'academic.oup.com', 'revistas.pucp.edu.pe',
    'www.tandfonline.com', 'commons.wikimedia.org', 'www.chnmuseum.cn', 'chnmuseum.cn',
}
MEDIA_HOSTS = {
    'images.metmuseum.org', 'upload.wikimedia.org', 'thumb.wikimedia.org', 'ids.si.edu',
    'collectionapi.metmuseum.org', 'www.museolarco.org', 'www.wikidata.org',
}
IMAGE_LIMIT = 20 * 1024 * 1024
ARTIFACT_SEARCH_SECONDS = 45
MIN_IMAGE_LONG_EDGE = 800
MIN_IMAGE_SHORT_EDGE = 400
DIRECT_IMAGE_PROVIDERS = {'参考链接','已登记的官方图片','馆藏详情','Met 馆藏接口'}
MET_OBJECT = re.compile(r'/art/collection/search/(\d+)(?:/|$)')
PLACE_TITLE = re.compile(
    r'^(?:pre[- ]hispanic|ancient|historic|sacred|archaeological|pre[- ]columbian|lines)', re.I
)
HAN = re.compile(r'[\u3400-\u9fff\U00020000-\U0003134f]')
GENERIC_SEARCH_WORDS = set(
    'de del la el los las en y museo sitio arqueologico zona the of at and in from museum site '
    'history architecture archaeological ancient collection image photo file unesco world heritage '
    'cultura culture huaca templo temple pyramid piramide'.split()
)
DETAIL_LABELS = {
    '所属文明': ('所属文明','文化','culture','cultura'),
    '年代 / 制作时间': ('年代','制作时间','时期','date','period','época','periodo','cronología'),
    '文物类型': ('文物类型','器型','分类','object type','classification','tipo de objeto','forma'),
    '制作者 / 创作者': ('制作者','作者','artist','maker','artista','autor'),
    '材质': ('材质','材料','medium','material'),
    '制作工艺': ('制作工艺','工艺','technique','técnica','técnicas'),
    '尺寸': ('尺寸','规格','dimensions','measurements','medidas','dimensiones'),
    '保存状况': ('保存状况','condition','estado de conservación'),
    '馆藏机构': ('馆藏机构','收藏机构','museum','repository','museo'),
    '馆藏地点 / 地址': ('保存地点','馆藏地点','current location','ubicación actual'),
    '馆藏编号': ('馆藏编号','文物编号','accession number','inventory number','código','número de inventario'),
    '出土地 / 发现地': ('出土地','发现地','出土地点','发现地点','findspot','excavation site','sitio de hallazgo','lugar de hallazgo'),
    '出土 / 发现时间': ('出土时间','发现时间','出土日期','发现日期','excavation date','discovery date','date discovered','fecha de hallazgo','fecha de descubrimiento'),
    '发现 / 考古背景': ('考古背景','archaeological context','contexto arqueológico'),
    '流传与入藏信息': ('流传与入藏信息','provenance','historial de la pieza'),
    '备注': ('备注','附注','notes','remarks','notas','observaciones'),
}


def candidate_title(title,artifact_name,original_title=''):
    title=title.strip()
    legacy_prefix,separator,number=title.rpartition(' · 候选图 ')
    if separator and number.isdecimal() and legacy_prefix in (artifact_name,'文物'):
        title=original_title.strip() if original_title!=title else ''
    if HAN.search(title):
        return title
    if not title or HAN.search(artifact_name):
        return artifact_name or '图片'
    return title


def merge_candidate_details(candidate,fields):
    meta=candidate['meta']
    title=fields.get('图片名称','')
    if not HAN.search(candidate['original_title']) and HAN.search(title):
        meta['图片名称']=title
    additions={key:value for key,value in fields.items()
               if key in IMAGE_META_FIELDS and key not in ('图片名称','图片来源')
               and value and not meta.get(key)}
    meta.update(additions)
    if any(key!='说明' for key in additions):
        candidate['detail_url']=fields.get('文物详情页') or candidate['source']
    return len(additions)


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(value, limit=700):
    parser = TextParser()
    parser.feed(str(value or ''))
    return ' '.join(' '.join(parser.parts).split())[:limit]


class ReferencePage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.figures = []
        self.in_title = False
        self.in_content = 0
        self.title = ''
        self.cells = []
        self.rows = []
        self.capture = None
        self.text = []
        self.term = ''
        self.paragraph = None
        self.paragraphs = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'tr':
            self.cells = []
        elif tag in ('th','td','dt','dd') and self.capture is None:
            self.capture = tag
            self.text = []
        if tag == 'title':
            self.in_title = True
        elif tag in ('main', 'article', 'figure'):
            self.in_content += 1
        elif tag=='p' and self.in_content and len(self.paragraphs)<5:
            self.paragraph=[]
        elif tag == 'meta':
            key = attrs.get('property') or attrs.get('name')
            if key and attrs.get('content'):
                self.meta.setdefault(key.lower(), attrs['content'])
        elif tag == 'img' and self.in_content and attrs.get('alt') and len(self.figures) < 30:
            url = attrs.get('data-original') or attrs.get('data-src') or attrs.get('src')
            variants = []
            for item in (attrs.get('data-srcset') or attrs.get('srcset') or '').split(','):
                parts = item.split()
                if len(parts)==2 and re.fullmatch(r'\d+w',parts[1]):
                    variants.append((int(parts[1][:-1]),parts[0]))
            if variants:
                url = max(variants)[1]
            caption = plain_text(attrs['alt'])
            if url and caption and not re.search(r'logo|icon|placeholder|徽标|标志', url+' '+caption, re.I):
                self.figures.append((url, caption))

    def handle_endtag(self, tag):
        if tag == self.capture:
            value=plain_text(' '.join(self.text))
            if tag in ('th','td'):
                self.cells.append(value)
            elif tag=='dt':
                self.term=value
            elif self.term:
                self.rows.append((self.term,value))
                self.term=''
            self.capture=None
        elif tag=='tr' and len(self.cells) >= 2:
            self.rows.append((self.cells[0],self.cells[1]))
            self.cells=[]
        if tag == 'title':
            self.in_title = False
        elif tag in ('main', 'article', 'figure'):
            self.in_content = max(0, self.in_content-1)
        elif tag=='p' and self.paragraph is not None:
            self.paragraphs.append(' '.join(self.paragraph))
            self.paragraph=None

    def handle_data(self, data):
        if self.capture:
            self.text.append(data)
        if self.in_title:
            self.title += data
        if self.paragraph is not None:
            self.paragraph.append(data)

    @property
    def page_title(self):
        title = plain_text(self.meta.get('og:title') or self.title, 180)
        return re.sub(r'\s+(?:-|\||–)\s+(?:UNESCO World Heritage Centre|The Metropolitan Museum of Art|Museo Larco|Wikipedia|Wikimedia Commons).*$', '', title, flags=re.I)


@dataclass
class Candidate:
    image_url: str
    source_url: str
    provider: str
    evidence: str
    meta: dict


def catalog_fields(page,url):
    parsed=urlsplit(url)
    exact = ((parsed.hostname==LARCO_HOST and parsed.path.startswith('/detail/'))
             or (parsed.hostname in ('www.chnmuseum.cn','chnmuseum.cn')
                 and parsed.path.startswith('/zp/zpml/')))
    if not exact:
        return {}
    rows={label.rstrip('：: ').casefold():value for label,value in page.rows if value}
    fields={}
    for key,labels in DETAIL_LABELS.items():
        value=next((rows[label] for label in labels if label in rows),'')
        if value:
            fields[key]=value
    if parsed.hostname==LARCO_HOST:
        fields.setdefault('馆藏机构','Museo Larco')
        number=re.search(r'\bML\d{4,}\b',page.meta.get('og:image',''),re.I)
        if number:
            fields.setdefault('馆藏编号',number[0].upper())
    else:
        fields.setdefault('馆藏机构','中国国家博物馆')
    description=plain_text(page.meta.get('og:description'))
    if description:
        fields['说明']=description
    return fields


def heritage_reference(url):
    parsed=urlsplit(url)
    return ((parsed.hostname=='whc.unesco.org' and re.fullmatch(r'/[a-z]{2}/list/\d+/?',parsed.path))
            or (parsed.hostname in ('lugares.inah.gob.mx','museos.cultura.pe')
                and re.fullmatch(r'/(?:[a-z]{2}/)?node/\d+/?',parsed.path)))


def heritage_site_fields(page,url):
    if not heritage_reference(url):
        return {}
    summary=plain_text(page.meta.get('og:description') or page.meta.get('description'),400)
    if not summary or summary.casefold().startswith(('unesco world heritage centre','world heritage centre')):
        return {}
    return {'发现 / 考古背景':'出处页的背景资料：'+summary}


def met_fields(data):
    mapping={
        'title':'图片名称','accessionNumber':'馆藏编号','culture':'所属文明',
        'objectDate':'年代 / 制作时间','artistDisplayName':'制作者 / 创作者',
        'medium':'材质','dimensions':'尺寸','excavation':'发现 / 考古背景',
        'locus':'出土地 / 发现地','repository':'馆藏地点 / 地址',
    }
    fields={label:plain_text(data.get(key)) for key,label in mapping.items() if data.get(key)}
    fields['馆藏机构']='The Metropolitan Museum of Art'
    fields['文物类型']=plain_text(data.get('objectName') or data.get('classification'))
    fields['说明']='；'.join(plain_text(data[key]) for key in ('objectName','objectDate','medium') if data.get(key))
    fields['许可']=PUBLIC
    return fields


def claim_values(claims,property_id):
    statements=claims.get(property_id,[])
    preferred=[statement for statement in statements if statement.get('rank')=='preferred']
    return [value for statement in (preferred or statements)
            if statement.get('rank')!='deprecated'
            and (value:=statement.get('mainsnak',{}).get('datavalue',{}).get('value'))]


def claim_date(claims,property_id):
    dates=set()
    for value in claim_values(claims,property_id):
        if not isinstance(value,dict) or value.get('precision',0)<9:
            continue
        match=re.fullmatch(r'([+-])(\d+)-(\d{2})-(\d{2})T.*',value.get('time',''))
        if not match:
            continue
        sign,year,month,day=match.groups()
        parts=f'{"公元前" if sign=="-" else ""}{int(year)}年'
        if value['precision']>=10 and int(month):
            parts+=f'{int(month)}月'
        if value['precision']>=11 and int(day):
            parts+=f'{int(day)}日'
        dates.add(parts)
    return next(iter(dates)) if len(dates)==1 else ''


def entity_ids(values):
    return list(dict.fromkeys(value['id'] for value in values if isinstance(value,dict)
                              and re.fullmatch(r'Q\d+',str(value.get('id','')))))


def entity_label(entity,languages=('zh-hans','zh','zh-hant','en','es')):
    labels=entity.get('labels') or {}
    return next((labels[language]['value'] for language in languages if labels.get(language)), '')


def checked_url(url, hosts):
    if not isinstance(url,str) or not url or len(url)>8192:
        raise ValueError('无效的来源地址')
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in hosts or parsed.username
            or parsed.password or parsed.port not in (None, 443)):
        raise ValueError('仅访问受信任的公开 HTTPS 来源')
    return url


def wikipedia_article(url):
    try:
        checked_url(url,WIKIPEDIA_HOSTS.values())
        parsed=urlsplit(url)
        title=unquote(parsed.path).removeprefix('/wiki/')
        if parsed.path.startswith('/wiki/') and title and not (parsed.query or parsed.fragment):
            return parsed.hostname,title
    except (TypeError,ValueError):
        pass
    return None


class PublicSources:
    def __init__(self, extra_hosts=()):
        self.reference_hosts = REFERENCE_HOSTS | set(extra_hosts)
        self.media_hosts = self.reference_hosts | MEDIA_HOSTS | set(WIKIPEDIA_HOSTS.values())
        self.request_deadline = float('inf')
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers['User-Agent'] = 'HeritageManager/1.8 (https://github.com/mengalong/heritage-manager; personal heritage archive)'

    def close(self):
        self.session.close()

    def fetch(self, url, hosts, limit, accept):
        deadline = min(time.monotonic()+20,self.request_deadline)
        for _ in range(3):
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise ValueError('下载超时')
            checked_url(url, hosts)
            proxies = requests.utils.get_environ_proxies(url)
            with self.session.get(url, headers={'Accept': accept},
                                  timeout=(min(5,remaining),min(8,remaining)), proxies=proxies,
                                  stream=True, allow_redirects=False) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers['Location'])
                    continue
                response.raise_for_status()
                kind = response.headers.get('Content-Type','')
                byte_limit = IMAGE_LIMIT if 'image/*' in accept and kind.casefold().startswith('image/') else limit
                content = bytearray()
                for chunk in response.iter_content(65536):
                    content.extend(chunk)
                    if len(content) > byte_limit or time.monotonic() > deadline:
                        raise ValueError('响应过大或下载超时')
                return url, kind, bytes(content)
        raise ValueError('来源跳转次数过多')

    def json(self, url):
        _, _, body = self.fetch(url, self.media_hosts, 2*1024*1024, 'application/json')
        data = json.loads(body)
        if not isinstance(data, dict) or data.get('error'):
            raise ValueError('来源接口返回无效结果')
        return data

    def image(self, url):
        _, _, raw = self.fetch(url, self.media_hosts, IMAGE_LIMIT, 'image/*')
        return raw

    def reference(self, url):
        url, kind, raw = self.fetch(url, self.reference_hosts, 2*1024*1024, 'text/html,image/*')
        if kind.casefold().startswith('image/'):
            return [Candidate(url, url, '参考链接', '参考链接直接指向图片，请核对图像归属。', {})], ''
        if 'html' not in kind.casefold():
            return [], ''
        page = ReferencePage()
        page.feed(raw.decode('utf-8', errors='replace'))
        title = page.page_title
        lead = page.meta.get('og:image') or page.meta.get('twitter:image')
        fields = catalog_fields(page,url)
        exact_record = bool(fields)
        candidates = []
        if lead:
            meta = {'图片名称': title} if title else {}
            meta.update(fields)
            meta.update(heritage_site_fields(page,url))
            candidates.append(Candidate(
                urljoin(url, lead), url, '馆藏详情' if exact_record else '参考页面',
                '取自馆藏详情页。' if exact_record else '网页封面可能是背景图，请对照原页面确认。', meta,
            ))
        for image_url, caption in page.figures[:5]:
            candidates.append(Candidate(
                urljoin(url, image_url), url, '参考页面', '网页正文图片，请对照原页面确认。',
                {'图片名称': caption, '说明': caption},
            ))
        return candidates, title

    def details(self, url):
        if article:=wikipedia_article(url):
            host,title=article
            params={'action':'query','prop':'pageprops','ppprop':'wikibase_item','titles':title,
                    'redirects':1,'format':'json','formatversion':2}
            pages=self.json(f'https://{host}/w/api.php?'+urlencode(params)).get('query',{}).get('pages',[])
            object_id=pages[0].get('pageprops',{}).get('wikibase_item','') if pages else ''
            return self.entity_fields(object_id)
        checked_url(url,self.reference_hosts)
        parsed=urlsplit(url)
        met_id=MET_OBJECT.match(parsed.path) if parsed.hostname=='www.metmuseum.org' else None
        if met_id:
            data=self.json(MET_API+met_id[1])
            return met_fields(data) if data.get('objectID')==int(met_id[1]) else {}
        if parsed.hostname=='commons.wikimedia.org' and unquote(parsed.path).startswith('/wiki/File:'):
            params={
                'action':'query','titles':unquote(parsed.path).removeprefix('/wiki/'),
                'prop':'imageinfo','iiprop':'extmetadata','iiextmetadatalanguage':'zh',
                'iiextmetadatafilter':'ObjectName|ImageDescription','format':'json','formatversion':2,
            }
            data=self.json(COMMONS_API+'?'+urlencode(params))
            pages=data.get('query',{}).get('pages',[])
            images=pages[0].get('imageinfo') or [] if pages else []
            tags=images[0].get('extmetadata') or {} if images else {}
            fields={key:plain_text(tags.get(name,{}).get('value')) for name,key in
                    (('ObjectName','图片名称'),('ImageDescription','说明'))}
            if pages and type(pages[0].get('pageid')) is int:
                try:
                    related=self.depicted_object(pages[0]['pageid'])
                    fields.update(related)
                except (OSError,ValueError,KeyError,TypeError):
                    # Missing structured data should not discard the file caption.
                    pass
            return fields
        # General articles and search results are not object-level catalog records.
        if not ((parsed.hostname==LARCO_HOST and parsed.path.startswith('/detail/'))
                or heritage_reference(url)
                or (parsed.hostname in ('www.chnmuseum.cn','chnmuseum.cn') and parsed.path.startswith('/zp/zpml/'))):
            return {}
        final_url,kind,raw=self.fetch(url,self.reference_hosts,2*1024*1024,'text/html')
        if 'html' not in kind.casefold():
            return {}
        page=ReferencePage()
        page.feed(raw.decode('utf-8',errors='replace'))
        return catalog_fields(page,final_url) or heritage_site_fields(page,final_url)

    def depicted_object(self,page_id):
        media_id=f'M{page_id}'
        params={'action':'wbgetentities','ids':media_id,'props':'claims','format':'json'}
        media=self.json(COMMONS_API+'?'+urlencode(params)).get('entities',{}).get(media_id,{})
        represented=entity_ids(claim_values(media.get('statements') or media.get('claims') or {},'P180'))
        if len(represented)!=1:
            return {}
        return self.entity_fields(represented[0])

    def entity_fields(self,object_id):
        if not re.fullmatch(r'Q\d+',object_id):
            return {}
        params={'action':'wbgetentities','ids':object_id,'props':'labels|claims|descriptions',
                'languages':WIKI_LANGUAGES,'format':'json'}
        entity=self.json(WIKIDATA_API+'?'+urlencode(params)).get('entities',{}).get(object_id,{})
        claims=entity.get('claims') or {}
        site=bool(claim_values(claims,'P757'))
        if not site and not any(claim_values(claims,key) for key in ('P217','P195','P186','P189')):
            return {}
        fields={}
        chinese=entity_label(entity,('zh-hans','zh','zh-hant'))
        if chinese:
            fields['图片名称']=chinese
        properties={'P31':'文物类型','P2596':'所属文明'}
        if site:
            description=entity_label({'labels':entity.get('descriptions',{})})
            if description:
                fields['发现 / 考古背景']='条目所述的遗址背景：'+description
        else:
            inventory={value for value in claim_values(claims,'P217') if isinstance(value,str)}
            if len(inventory)==1:
                fields['馆藏编号']=inventory.pop()
            properties.update({'P186':'材质','P195':'馆藏机构','P276':'馆藏地点 / 地址',
                               'P170':'制作者 / 创作者','P189':'出土地 / 发现地','P2079':'制作工艺'})
            for prop,key in (('P571','年代 / 制作时间'),('P575','出土 / 发现时间')):
                if date:=claim_date(claims,prop):
                    fields[key]=date
        ids={prop:entity_ids(claim_values(claims,prop))[:6] for prop in properties}
        labels=list(dict.fromkeys(value for values in ids.values() for value in values))
        if labels:
            params.update(ids='|'.join(labels),props='labels')
            entities=self.json(WIKIDATA_API+'?'+urlencode(params)).get('entities',{})
            for prop,key in properties.items():
                if prop in ('P195','P276') and len(ids[prop])!=1:
                    continue
                value='、'.join(filter(None,(entity_label(entities.get(value,{})) for value in ids[prop])))
                if value:
                    fields[key]=value
        if fields:
            fields['文物详情页']='https://www.wikidata.org/wiki/'+object_id
        return fields

    def find_details(self,term,language):
        host=WIKIPEDIA_HOSTS.get(language)
        if not host:
            raise ValueError('请选择中文、英文或西班牙文维基百科')
        params={'action':'query','list':'search','srsearch':term,'srnamespace':0,
                'srlimit':5,'format':'json','formatversion':2}
        data=self.json(f'https://{host}/w/api.php?'+urlencode(params))
        results=[]
        for match in data.get('query',{}).get('search',[]):
            title=match.get('title')
            if title:
                results.append({'title':title,'summary':plain_text(match.get('snippet'),240),
                                'url':f'https://{host}/wiki/'+quote(title.replace(' ','_'),safe='')})
        return results

    def description_reference(self,url):
        if article:=wikipedia_article(url):
            host,title=article
            params={'action':'query','prop':'extracts','exintro':1,'explaintext':1,'exchars':420,
                    'titles':title,'redirects':1,'format':'json','formatversion':2}
            pages=self.json(f'https://{host}/w/api.php?'+urlencode(params)).get('query',{}).get('pages',[])
            if not pages or pages[0].get('missing'):
                raise ValueError('找不到此百科条目')
            page=pages[0]
            title=page['title']
            return {'title':title,'url':f'https://{host}/wiki/'+quote(title.replace(' ','_'),safe=''),
                    'summary':(page.get('extract') or '').strip()[:420]}

        hosts=self.reference_hosts | DESCRIPTION_HOSTS
        checked_url(url,hosts)
        url,kind,raw=self.fetch(url,hosts,2*1024*1024,'text/html,application/xhtml+xml')
        if 'html' not in kind.casefold():
            raise ValueError('此链接未提供可读取的网页摘要，请打开原网页查看')
        page=ReferencePage()
        page.feed(raw.decode('utf-8',errors='replace'))
        labels={'文物说明','文物說明','说明','說明','简介','簡介','介绍','介紹','description'}
        row=next((value for key,value in page.rows if key.rstrip('：: ').casefold() in labels and value),'')
        description=row or page.meta.get('og:description') or page.meta.get('description')
        if not description:
            description=next((value for value in page.paragraphs if len(value.strip())>=40),'')
        return {'title':page.page_title or urlsplit(url).hostname,'url':url,'summary':plain_text(description,420)}

    def met(self, object_id):
        data = self.json(MET_API+str(object_id))
        if data.get('objectID') != object_id or not data.get('isPublicDomain'):
            return []
        source = data.get('objectURL') or f'https://www.metmuseum.org/art/collection/search/{object_id}'
        fields = met_fields(data)
        primary = data.get('primaryImage') or data.get('primaryImageSmall')
        urls = [primary, *(data.get('additionalImages') or [])[:10]]
        return [Candidate(url,source,'Met 馆藏接口','通过馆藏对象号取得。',dict(fields)) for url in urls if url]

    def commons(self, term, limit):
        params = {
            'action':'query','generator':'search','gsrsearch':term,'gsrnamespace':6,
            'gsrlimit':min(20,limit*3),'prop':'imageinfo','iiprop':'url|extmetadata|mime|size','iiurlwidth':1800,
            'iiextmetadatafilter':'ImageDescription|ObjectName|LicenseShortName|LicenseUrl|Artist',
            'iiextmetadatalanguage':'zh',
            'format':'json','formatversion':2,
        }
        data = self.json(COMMONS_API+'?'+urlencode(params))
        pages = sorted(data.get('query',{}).get('pages',[]), key=lambda page: page.get('index',999))
        for page in pages:
            images = page.get('imageinfo') or []
            if not images:
                continue
            info = images[0]
            if info.get('mime') not in ('image/jpeg','image/png','image/webp','image/tiff'):
                continue
            tags = info.get('extmetadata') or {}

            def value(key):
                return plain_text(tags.get(key,{}).get('value'))

            license_name = value('LicenseShortName')
            source, url = info.get('descriptionurl'), info.get('url')
            if info.get('size',0)>IMAGE_LIMIT and info.get('thumburl'):
                url=info['thumburl']
            if not license_name or not source or not url:
                continue
            title = re.sub(r'\.[a-z0-9]+$', '', str(page.get('title','')).removeprefix('File:'), flags=re.I)
            meta = {
                '图片名称': value('ObjectName') or title, '说明': value('ImageDescription'),
                '许可': ' · '.join(filter(None,(license_name,value('LicenseUrl')))),
            }
            author = value('Artist')
            if author:
                meta['说明'] = '\n'.join(filter(None,(meta['说明'],'图片作者：'+author)))
            yield Candidate(url,source,'Wikimedia Commons','按名称检索的候选，请对照图像和原始说明。',meta)


def search_terms(name, titles):
    terms = [name]
    terms.extend(re.findall(r'\(([^()]*[A-Za-z][^()]*)\)', name.replace('（','(').replace('）',')')))
    for title in titles:
        short_title=re.sub(r'^museo de sitio\s+|\s+(?:site museum|archaeological site)$','',title,flags=re.I)
        if short_title!=title and search_tokens(short_title):
            terms.append(short_title)
        if PLACE_TITLE.match(title):
            short = re.split(r'\s+(?:of|at|in)\s+', title, maxsplit=1, flags=re.I)
            if len(short) > 1:
                terms.append(short[-1])
        if len(title) > 3 and not re.search(r'page not found|access denied|just a moment|forbidden',title,re.I):
            terms.append(title)
    return list(dict.fromkeys(term.strip()[:160] for term in terms if term.strip()))[:5]


def search_tokens(text):
    normalized=unicodedata.normalize('NFKD',text.casefold())
    normalized=''.join(char for char in normalized if not unicodedata.combining(char))
    return {word for word in re.findall(r'[a-z]{3,}|[\u3400-\u9fff]+',normalized)
            if word not in GENERIC_SEARCH_WORDS}


def candidate_priority(candidate,terms):
    if candidate.provider in DIRECT_IMAGE_PROVIDERS:
        return 3,0
    if '网页封面' in candidate.evidence:
        return 0,0
    text=' '.join((candidate.meta.get('图片名称') or '',(candidate.meta.get('说明') or '').split('\n图片作者：',1)[0]))
    words=search_tokens(text)
    matches=max((len(search_tokens(term)&words) for term in terms),default=0)
    if not matches and any(len(term)>=3 and HAN.search(term) and term in text for term in terms):
        matches=1
    return (2,matches) if matches else (0,0)


def discover(record, limit, client, validate, keyword=''):
    """Return staged bytes and provenance, never mutate a document or image library."""
    pictures, warnings, titles = [], [], []
    candidates, urls_seen, hashes = [], set(), set()
    failures = (requests.RequestException, ValueError, OSError, TypeError, KeyError, Image.DecompressionBombError)
    deadline = time.monotonic()+ARTIFACT_SEARCH_SECONDS
    client.request_deadline = deadline

    def within_budget():
        if time.monotonic() >= deadline:
            warnings.append('该文物已达到单次搜索时间上限，可单件重搜。')
            return False
        return True

    def probe(get_candidates, seconds=6):
        client.request_deadline=min(deadline,time.monotonic()+seconds)
        try:
            return get_candidates()
        finally:
            client.request_deadline=deadline

    def commons(term):
        try:
            candidates.extend(probe(lambda: list(client.commons(term,limit+2))))
        except failures as error:
            warnings.append(f'Wikimedia Commons：{error}')

    if keyword and within_budget():
        commons(keyword)

    object_ids = list(record.get('met_ids') or [])
    stored_url = record.get('image_url')
    references = (record.get('urls') or [])[:4]
    if stored_url and within_budget():
        source = next((url for url in references if urlsplit(url).hostname in client.reference_hosts),stored_url)
        candidates.append(Candidate(stored_url,source,'已登记的官方图片','原档案已登记该图片地址。',{
            '许可':record.get('license',''),'馆藏机构':record.get('collection',''),
        }))
    pages = []
    url_titles = []
    for url in references:
        parsed = urlsplit(url)
        met_id = MET_OBJECT.match(parsed.path) if parsed.hostname == 'www.metmuseum.org' else None
        if met_id:
            object_ids.append(int(met_id[1]))
        else:
            pages.append((url,parsed.hostname))
            # These official tourism pages use descriptive titles in their URL.
            if parsed.hostname in ('visitamiraflores.com','visitalima.pe'):
                slug=unquote(parsed.path.rstrip('/').rsplit('/',1)[-1]).replace('-',' ')
                if search_tokens(slug):
                    url_titles.append(slug)
    for object_id in list(dict.fromkeys(object_ids))[:3]:
        if not within_budget() or time.monotonic()>=deadline-16:
            break
        try:
            candidates.extend(probe(lambda: client.met(int(object_id))))
        except failures as error:
            warnings.append(f'Met 馆藏接口：{error}')
    for url,host in pages:
        if not within_budget() or time.monotonic()>=deadline-16:
            break
        try:
            found,title = probe(lambda: client.reference(url))
            if title:
                titles.append(title)
            candidates.extend(found)
        except failures as error:
            warnings.append(f'{host or "参考链接"}：{error}')
    terms=search_terms(record['name'],[*url_titles,*titles])
    queries=[*terms[1:],terms[0]] if terms and not keyword else []
    if queries and re.search(r'出土(?:器物|陶器|文物|遗物)',record['name']):
        alias=next((term for term in queries if not HAN.search(term) and search_tokens(term)),'')
        if alias:
            queries=[f'{alias} vasija'[:160],f'{alias} pottery'[:160],*queries]
    for term in queries:
        if not within_budget() or time.monotonic()>=deadline-9:
            break
        commons(term)

    evidence_terms=[keyword,*terms]
    ranked=[(candidate_priority(candidate,evidence_terms), candidate) for candidate in candidates]
    ranked.sort(key=lambda pair:pair[0],reverse=True)
    weak=len({candidate.image_url for priority,candidate in ranked if not priority[0]}
             - {candidate.image_url for priority,candidate in ranked if priority[0]})
    small=0
    for priority,candidate in ranked:
        if len(pictures)>=limit or not within_budget():
            break
        if not priority[0]:
            break
        url=candidate.image_url
        if url in urls_seen:
            continue
        urls_seen.add(url)
        try:
            checked_url(candidate.source_url,client.media_hosts)
            raw=probe(lambda: client.image(url),10)
            ext=validate(raw,IMAGE_LIMIT)
            with Image.open(BytesIO(raw)) as image:
                width,height=image.size
            if max(width,height)<MIN_IMAGE_LONG_EDGE or min(width,height)<MIN_IMAGE_SHORT_EDGE:
                small+=1
                continue
        except failures as error:
            warnings.append(f'{candidate.provider}图片下载或校验失败：{error}')
            continue
        digest=sha(raw)
        if digest in hashes:
            continue
        hashes.add(digest)
        meta={**candidate.meta,'图片来源':candidate.source_url,'获取方式':'批量搜图审核'}
        original_title=meta.get('图片名称') or ''
        meta['图片名称']=candidate_title(original_title,record['name'])
        pictures.append({
            'id':digest,'ext':ext,'raw':raw,'source':candidate.source_url,
            'provider':candidate.provider,'evidence':candidate.evidence,'meta':meta,
            'original_title':original_title,'dimensions':[width,height],
        })
    if weak or small:
        warnings.insert(0,f'已排除 {weak} 张缺少关联证据的图片、{small} 张低分辨率图片。')
    return pictures,list(dict.fromkeys(warnings))[:8]
