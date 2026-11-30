"""Discover reviewable images from public reference pages and collection APIs."""

import json
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlencode, urlsplit

import requests
from PIL import Image

from .image_helpers import PUBLIC, sha

MET_API = 'https://collectionapi.metmuseum.org/public/collection/v1/objects/'
COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
REFERENCE_HOSTS = {
    'whc.unesco.org', 'inah.gob.mx', 'www.inah.gob.mx', 'lugares.inah.gob.mx',
    'templomayor.inah.gob.mx', 'www.metmuseum.org', 'www.si.edu', 'www.beijing.gov.cn',
    'museos.cultura.pe', 'visitamiraflores.com', 'projects.mcah.columbia.edu',
    'coleccion.museolarco.org', 'academic.oup.com', 'revistas.pucp.edu.pe',
    'www.tandfonline.com', 'commons.wikimedia.org',
}
MEDIA_HOSTS = {
    'images.metmuseum.org', 'upload.wikimedia.org', 'ids.si.edu',
    'collectionapi.metmuseum.org', 'www.museolarco.org',
}
IMAGE_LIMIT = 20 * 1024 * 1024
ARTIFACT_SEARCH_SECONDS = 45
MET_OBJECT = re.compile(r'/art/collection/search/(\d+)(?:/|$)')
PLACE_TITLE = re.compile(
    r'^(?:pre[- ]hispanic|ancient|historic|sacred|archaeological|pre[- ]columbian|lines)', re.I
)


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

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'title':
            self.in_title = True
        elif tag in ('main', 'article', 'figure'):
            self.in_content += 1
        elif tag == 'meta':
            key = attrs.get('property') or attrs.get('name')
            if key and attrs.get('content'):
                self.meta.setdefault(key.lower(), attrs['content'])
        elif tag == 'img' and self.in_content and attrs.get('alt') and len(self.figures) < 30:
            url = attrs.get('data-src') or attrs.get('src')
            caption = plain_text(attrs['alt'])
            if url and caption and not re.search(r'logo|icon|placeholder|徽标|标志', url+' '+caption, re.I):
                self.figures.append((url, caption))

    def handle_endtag(self, tag):
        if tag == 'title':
            self.in_title = False
        elif tag in ('main', 'article', 'figure'):
            self.in_content = max(0, self.in_content-1)

    def handle_data(self, data):
        if self.in_title:
            self.title += data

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


def checked_url(url, hosts):
    if not isinstance(url,str) or not url or len(url)>8192:
        raise ValueError('无效的来源地址')
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in hosts or parsed.username
            or parsed.password or parsed.port not in (None, 443)):
        raise ValueError('仅访问受信任的公开 HTTPS 来源')
    return url


class PublicSources:
    def __init__(self, extra_hosts=()):
        self.reference_hosts = REFERENCE_HOSTS | set(extra_hosts)
        self.media_hosts = self.reference_hosts | MEDIA_HOSTS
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
        host = urlsplit(url).hostname
        exact_record = host == 'coleccion.museolarco.org' and urlsplit(url).path.startswith('/detail/')
        candidates = []
        if lead:
            meta = {'图片名称': title} if title else {}
            if exact_record:
                meta.update({'说明': plain_text(page.meta.get('og:description')), '馆藏机构': 'Museo Larco'})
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

    def met(self, object_id):
        data = self.json(MET_API+str(object_id))
        if data.get('objectID') != object_id or not data.get('isPublicDomain'):
            return []
        source = data.get('objectURL') or f'https://www.metmuseum.org/art/collection/search/{object_id}'
        fields = {
            '图片名称': plain_text(data.get('title')),
            '说明': '；'.join(str(data[k]) for k in ('objectName','objectDate','medium') if data.get(k)),
            '馆藏机构': 'The Metropolitan Museum of Art',
            '馆藏编号': str(data.get('accessionNumber') or ''),
            '年代 / 制作时间': str(data.get('objectDate') or ''),
            '材质': str(data.get('medium') or ''),
            '许可': PUBLIC,
        }
        primary = data.get('primaryImage') or data.get('primaryImageSmall')
        urls = [primary, *(data.get('additionalImages') or [])[:10]]
        return [Candidate(url,source,'Met 馆藏接口','通过馆藏对象号取得。',dict(fields)) for url in urls if url]

    def commons(self, term, limit):
        params = {
            'action':'query','generator':'search','gsrsearch':term,'gsrnamespace':6,
            'gsrlimit':min(20,limit*3),'prop':'imageinfo','iiprop':'url|extmetadata|mime',
            'iiextmetadatafilter':'ImageDescription|LicenseShortName|LicenseUrl|Artist',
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
            if not license_name or not source or not url:
                continue
            title = re.sub(r'\.[a-z0-9]+$', '', str(page.get('title','')).removeprefix('File:'), flags=re.I)
            meta = {
                '图片名称': title, '说明': value('ImageDescription'),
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
        if PLACE_TITLE.match(title):
            short = re.split(r'\s+(?:of|at|in)\s+', title, maxsplit=1, flags=re.I)
            if len(short) > 1:
                terms.append(short[-1])
        if len(title) > 3 and not re.search(r'page not found|access denied|just a moment|forbidden',title,re.I):
            terms.append(title)
    return list(dict.fromkeys(term.strip()[:160] for term in terms if term.strip()))[:5]


def discover(record, limit, client, validate, keyword=''):
    """Return staged bytes and provenance, never mutate a document or image library."""
    pictures, warnings, titles = [], [], []
    urls_seen, hashes = set(), set()
    failures = (requests.RequestException, ValueError, OSError, TypeError, KeyError, Image.DecompressionBombError)
    deadline = time.monotonic()+ARTIFACT_SEARCH_SECONDS
    client.request_deadline = deadline

    def can_search():
        if len(pictures) >= limit:
            return False
        if time.monotonic() >= deadline:
            warnings.append('该文物已达到单次搜索时间上限，可单件重搜。')
            return False
        return True

    def add(candidates, quota=None):
        before = len(pictures)
        for candidate in candidates:
            if not can_search() or (quota is not None and len(pictures)-before >= quota):
                break
            url = candidate.image_url
            if url in urls_seen:
                continue
            urls_seen.add(url)
            try:
                checked_url(candidate.source_url,client.media_hosts)
                raw = client.image(url)
                ext = validate(raw,IMAGE_LIMIT)
            except failures as error:
                warnings.append(f'{candidate.provider}图片下载或校验失败：{error}')
                continue
            digest = sha(raw)
            if digest in hashes:
                continue
            hashes.add(digest)
            meta = {**candidate.meta,'图片来源':candidate.source_url,'获取方式':'批量搜图审核'}
            meta['图片名称'] = meta.get('图片名称') or record['name']
            pictures.append({
                'id':digest,'ext':ext,'raw':raw,'source':candidate.source_url,
                'provider':candidate.provider,'evidence':candidate.evidence,'meta':meta,
            })

    def commons(term):
        try:
            add(client.commons(term,limit-len(pictures)))
            return True
        except failures as error:
            warnings.append(f'Wikimedia Commons：{error}')
            return False

    if keyword and can_search():
        commons(keyword)

    object_ids = list(record.get('met_ids') or [])
    stored_url = record.get('image_url')
    references = (record.get('urls') or [])[:4]
    if stored_url and can_search():
        source = next((url for url in references if urlsplit(url).hostname in client.reference_hosts),stored_url)
        add([Candidate(stored_url,source,'已登记的官方图片','原档案已登记该图片地址。',{
            '许可':record.get('license',''),'馆藏机构':record.get('collection',''),
        })])
    pages = []
    for url in references:
        parsed = urlsplit(url)
        met_id = MET_OBJECT.match(parsed.path) if parsed.hostname == 'www.metmuseum.org' else None
        if met_id:
            object_ids.append(int(met_id[1]))
        else:
            pages.append((url,parsed.hostname))
    for object_id in list(dict.fromkeys(object_ids))[:3]:
        if not can_search():
            break
        try:
            add(client.met(int(object_id)))
        except failures as error:
            warnings.append(f'Met 馆藏接口：{error}')
    for url,host in pages:
        if not can_search():
            break
        try:
            candidates,title = client.reference(url)
            if title:
                titles.append(title)
            add(candidates,quota=min(2,max(1,limit//2)))
        except failures as error:
            warnings.append(f'{host or "参考链接"}：{error}')
    terms = [] if keyword else search_terms(record['name'],titles)
    for term in terms:
        if not can_search():
            break
        if not commons(term):
            break
    return pictures,list(dict.fromkeys(warnings))[:8]
