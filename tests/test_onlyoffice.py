"""Verify that authenticated ONLYOFFICE saves integrate with attachment history."""

import base64
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.museum_visits import VisitLibrary
from core.onlyoffice import OnlyOffice
from core.study_materials import StudyLibrary


def document(text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer,'w') as archive:
        archive.writestr('[Content_Types].xml','test')
        archive.writestr('word/document.xml',text)
    return buffer.getvalue()


class OnlyOfficeTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.library = StudyLibrary(VisitLibrary(Path(temporary.name)/'文博足迹'))
        self.office = OnlyOffice('test-client-secret')
        self.original = document('original')
        self.library.save({'theme':'学习笔记','files':[self.upload(self.original)]})
        self.entry,self.attachment,self.version = self.state()

    @staticmethod
    def upload(raw):
        return {'name':'学习笔记.docx','data':base64.b64encode(raw).decode()}

    def state(self):
        entry, = self.library.index()['entries']
        attachment, = entry['attachments']
        return entry,attachment,attachment['versions'][0]

    def open(self, mode):
        with patch.object(self.office,'read',return_value=b'true'):
            return self.office.configuration(self.library,self.version['id'],mode,8765)['config']

    def callback(self, key, status, url='http://docs.example/cache/files/edited/output.docx'):
        return 'Bearer '+self.office.sign({
            'operation':'callback','payload':{'key':key,'status':status,'url':url,'filetype':'docx'},
        })

    def test_only_authenticated_edits_create_a_version_once(self):
        view = self.open('view')
        self.assertFalse(view['document']['permissions']['edit'])
        self.assertNotIn('callbackUrl',view['editorConfig'])
        key = self.open('edit')['document']['key']
        self.assertEqual(self.open('edit')['document']['key'],key)
        with self.assertRaises(PermissionError):
            self.office.callback(self.library,'Bearer invalid')
        result = document('edited')
        signed = self.callback(key,2)
        with patch.object(self.office,'read',return_value=result) as read:
            self.office.callback(self.library,signed)
            self.office.callback(self.library,signed)
            read.assert_called_once_with('/cache/files/edited/output.docx',100*1024*1024,timeout=30)
        _,attachment,current = self.state()
        self.assertEqual(len(attachment['versions']),2)
        self.assertTrue(current['edited'])
        self.assertEqual(self.library.file(current['id'])[0].read_bytes(),result)
        self.assertEqual(self.library.file(self.version['id'])[0].read_bytes(),self.original)

    def test_unchanged_document_and_concurrent_manual_upload(self):
        key = self.open('edit')['document']['key']
        self.office.callback(self.library,self.callback(key,4))
        self.assertEqual(self.library.office_status(key)['state'],'unchanged')
        self.assertEqual(len(self.state()[1]['versions']),1)

        key = self.open('edit')['document']['key']
        self.library.add_files({'id':self.entry['id'],'attachment':self.attachment['id'],
                                'files':[self.upload(document('manual'))]})
        with patch.object(self.office,'read',return_value=document('online')):
            self.office.callback(self.library,self.callback(key,2))
        self.assertEqual(self.library.office_status(key)['state'],'history')
        _,attachment,current = self.state()
        self.assertEqual(len(attachment['versions']),3)
        self.assertEqual(self.library.file(current['id'])[0].read_bytes(),document('manual'))

    def test_callback_cannot_fetch_outside_the_document_cache(self):
        key = self.open('edit')['document']['key']
        with patch.object(self.office,'read') as read:
            with self.assertRaisesRegex(ValueError,'无效的保存地址'):
                self.office.callback(self.library,self.callback(key,2,'http://127.0.0.1/admin'))
            read.assert_not_called()
        self.assertEqual(len(self.state()[1]['versions']),1)

    def test_edit_completed_after_file_deletion_stays_in_history(self):
        key = self.open('edit')['document']['key']
        action = {'id':self.entry['id'],'attachment':self.attachment['id']}
        self.library.set_attachment_deleted(action,True)
        result = document('edited while in trash')
        with patch.object(self.office,'read',return_value=result):
            self.office.callback(self.library,self.callback(key,2))
        saved = self.library.office_status(key)
        self.assertEqual(saved['state'],'history')
        self.assertTrue(self.state()[1]['deleted_at'])
        self.library.set_attachment_deleted(action,False)
        self.assertEqual(self.state()[2]['id'],self.version['id'])
        self.assertEqual(self.library.file(saved['version'])[0].read_bytes(),result)


if __name__=='__main__':
    unittest.main()
