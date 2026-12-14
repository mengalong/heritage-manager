"""Local ONLYOFFICE Docs connection for learning materials."""

import base64
import hashlib
import hmac
import http.client
import io
import json
import time
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlencode, urlsplit

from .study_materials import MAX_UPLOAD


ORIGIN = 'http://127.0.0.1:8780'
API_SCRIPT = ORIGIN+'/web-apps/apps/api/documents/api.js'
STORAGE_HOST = 'host.docker.internal'
FORMATS = {'.doc':'word','.docx':'word','.xls':'cell','.xlsx':'cell','.ppt':'slide','.pptx':'slide'}
EDIT_FORMATS = {'.docx':'word/document.xml','.xlsx':'xl/workbook.xml','.pptx':'ppt/presentation.xml'}


def encode_json(value):
    return base64.urlsafe_b64encode(json.dumps(value,separators=(',',':'),ensure_ascii=False).encode()).rstrip(b'=')


def decode_json(value):
    return json.loads(base64.urlsafe_b64decode(value+b'='*(-len(value)%4)))


class OnlyOffice:
    def __init__(self, secret):
        self.secret = secret.encode()

    @classmethod
    def load(cls, root):
        settings = Path(root)/'.env.onlyoffice'
        if not settings.is_file():
            return None
        for line in settings.read_text(encoding='utf-8').splitlines():
            name,_,value = line.partition('=')
            if name.strip()=='JWT_SECRET' and len(value.strip())>=32:
                return cls(value.strip())
        return None

    def sign(self, value):
        body = encode_json({'alg':'HS256','typ':'JWT'})+b'.'+encode_json(value)
        signature = base64.urlsafe_b64encode(hmac.digest(self.secret,body,'sha256')).rstrip(b'=')
        return (body+b'.'+signature).decode()

    def verify(self, authorization, operation):
        try:
            scheme,token = authorization.split()
            header,payload,signature = token.encode().split(b'.')
            expected = base64.urlsafe_b64encode(hmac.digest(self.secret,header+b'.'+payload,'sha256')).rstrip(b'=')
            if scheme.lower()!='bearer' or not hmac.compare_digest(signature,expected) or decode_json(header)['alg']!='HS256':
                raise ValueError()
            claims = decode_json(payload)
            data = claims['payload']
            if (not isinstance(data,dict) or claims.get('operation',operation)!=operation or
                ('exp' in claims and claims['exp']<=time.time()) or ('nbf' in claims and claims['nbf']>time.time())):
                raise ValueError()
            return data
        except (AttributeError,KeyError,TypeError,ValueError):
            raise PermissionError('ONLYOFFICE 请求签名无效') from None

    @staticmethod
    def storage_url(port, action, version=None):
        url = f'http://{STORAGE_HOST}:{port}/api/study/office/{action}'
        return url+'?'+urlencode({'id':version}) if version else url

    def configuration(self, library, version, mode, port):
        editing = mode=='edit'
        if mode not in ('view','edit'):
            raise ValueError('请选择预览或编辑')
        _,_,extension = library.file(version)
        if extension not in FORMATS or (editing and extension not in EDIT_FORMATS):
            raise ValueError('在线编辑支持 DOCX、XLSX、PPTX，旧版 Office 文件可预览')
        try:
            ready = self.read('/healthcheck',100,timeout=3)==b'true'
        except (OSError,ValueError,http.client.HTTPException):
            ready = False
        if not ready:
            raise ValueError('ONLYOFFICE 文档服务尚未启动，请稍后重试')
        source = library.start_office(version,editing=editing)
        editor = {
            'mode':mode,'lang':'zh-CN','user':{'id':'heritage-local','name':'本机用户'},
            'customization':{'autosave':True,'forcesave':False,'plugins':False,'macros':False},
        }
        if editing:
            editor['callbackUrl'] = self.storage_url(port,'callback')
        config = {
            'documentType':FORMATS[extension],'width':'100%','height':'100%',
            'document':{
                'fileType':extension[1:],'key':source['key'],'title':source['name'],
                'url':self.storage_url(port,'source',version),'permissions':{'edit':editing},
            },
            'editorConfig':editor,
        }
        config['token'] = self.sign({**config,'exp':int(time.time())+12*60*60})
        return {'config':config,'entry':source['entry']}

    @staticmethod
    def read(target, limit, *, timeout):
        # Connect only to the loopback document service. Redirects are rejected.
        connection = http.client.HTTPConnection('127.0.0.1',8780,timeout=timeout)
        try:
            connection.request('GET',target)
            response = connection.getresponse()
            size = response.getheader('Content-Length')
            if response.status != 200 or (size and int(size)>limit):
                raise ValueError('无法从 ONLYOFFICE 获取文件')
            raw = response.read(limit+1)
            if len(raw)>limit or (size and len(raw)!=int(size)):
                raise ValueError('ONLYOFFICE 返回的文件不完整或超过 100 MB')
            return raw
        finally:
            connection.close()

    def saved_document(self, url, extension):
        if not isinstance(url,str) or extension not in EDIT_FORMATS:
            raise ValueError('ONLYOFFICE 返回了无效文件')
        parts = urlsplit(url)
        path = unquote(parts.path)
        if (parts.scheme not in ('http','https') or not path.startswith('/cache/files/') or
            '\\' in path or any(piece in ('.','..') for piece in path.split('/'))):
            raise ValueError('ONLYOFFICE 返回了无效的保存地址')
        target = parts.path+('?' + parts.query if parts.query else '')
        raw = self.read(target,MAX_UPLOAD,timeout=30)
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                archive.getinfo('[Content_Types].xml')
                archive.getinfo(EDIT_FORMATS[extension])
        except (zipfile.BadZipFile,KeyError):
            raise ValueError('ONLYOFFICE 返回的文档无法读取') from None
        return raw

    def callback(self, library, authorization):
        data = self.verify(authorization,'callback')
        key,status = data.get('key'),data.get('status')
        if not isinstance(key,str) or not key.startswith('edit-') or type(status) is not int:
            raise ValueError('ONLYOFFICE 保存回调格式无效')
        if library.office_status(key)['state'] != 'editing':
            return
        if status==4:
            library.complete_office(key,'unchanged')
        elif status==3:
            library.complete_office(key,'error')
        elif status==2:
            _,_,extension = library.office_edit_source(key)
            if data.get('filetype',extension[1:]) != extension[1:]:
                raise ValueError('ONLYOFFICE 返回的文件格式与原件不同')
            raw = self.saved_document(data.get('url'),extension)
            library.complete_office(key,'saved',raw)
