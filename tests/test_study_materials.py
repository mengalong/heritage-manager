"""Verify attachment history, failed uploads, and visit removal with an isolated library."""

import base64
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.museum_visits import VisitLibrary
from core.study_materials import StudyLibrary


def upload(name, contents=b'%PDF-1.7\n'):
    return {'name':name,'data':base64.b64encode(contents).decode()}


def office_file(name, entry):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw,'w') as archive:
        archive.writestr('[Content_Types].xml','test')
        archive.writestr(entry,'test')
    return upload(name,raw.getvalue())


class StudyMaterialsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.visits = VisitLibrary(Path(temporary.name)/'文博足迹')
        self.study = StudyLibrary(self.visits)

    def entry(self):
        entry, = self.study.index()['entries']
        return entry

    def test_versions_preserve_first_upload_and_visit_deletion_preserves_material(self):
        first = self.visits.save_visit({'venue':'石峁遗址','date':'2026-12-01'})['id']
        second = self.visits.save_visit({'venue':'其他场馆','date':'2026-12-02'})['id']
        original_time = '2026-12-13T04:00:00+00:00'
        revision_time = '2026-12-14T04:00:00+00:00'
        with patch('core.study_materials.timestamp',return_value=original_time):
            entry = self.study.save({'title':'石峁笔记','topic':'石峁','visits':[first],
                                     'files':[office_file('石峁笔记.docx','word/document.xml'),upload('阅读版.pdf'),
                                              office_file('讲解课件.pptx','ppt/presentation.xml')]})['id']
        word,pdf,slides = self.entry()['attachments']
        self.assertEqual(len(word['versions']),1)
        self.assertEqual(self.study.file(slides['versions'][0]['id'])[2],'.pptx')
        with patch('core.study_materials.timestamp',return_value=revision_time):
            self.study.add_files({'id':entry,'attachment':pdf['id'],'files':[upload('更新版.pdf',b'%PDF-1.7\nupdate')]})
        current,previous = self.entry()['attachments'][1]['versions']
        self.assertEqual((current['version'],current['uploaded_at'],previous['uploaded_at']),(2,revision_time,original_time))
        self.assertEqual(self.study.file(previous['id'])[0].read_bytes(),b'%PDF-1.7\n')
        self.study.restore_version({'id':entry,'version':previous['id']})
        restored,other = self.entry()['attachments'][1]['versions']
        self.assertEqual((restored['id'],other['id']),(previous['id'],current['id']))
        self.assertEqual(self.entry()['uploaded_at'],original_time)

        old_revision = self.entry()['revision']
        self.study.link_visit({'id':entry,'visit':second})
        self.study.link_visit({'id':entry,'visit':second})
        with self.assertRaisesRegex(ValueError,'资料已更新'):
            self.study.save({'id':entry,'title':'旧标题','revision':old_revision})
        self.study.save({'id':entry,'title':'修订标题','visits':[first,second],'revision':self.entry()['revision']})
        self.study.set_deleted({'id':entry},True)
        self.assertTrue(self.entry()['deleted_at'])
        self.study.set_deleted({'id':entry},False)

        plan = self.visits.preview_visit_removal(first)
        self.visits.delete_visit({'id':first,'revision':plan['revision'],'confirm':True})
        row = self.entry()
        self.assertEqual(row['visits'],[second])
        self.assertEqual(row['uploaded_at'],original_time)
        self.assertIsNone(row['deleted_at'])
        self.assertEqual(self.study.file(current['id'])[1],'更新版.pdf')

    def test_photo_info_reads_the_requested_original_version(self):
        raw = io.BytesIO()
        exif = Image.Exif()
        exif[36867] = '2025:11:05 13:54:43'
        Image.new('RGB',(101,77)).save(raw,'JPEG',exif=exif)
        name = '2026-12-01 125634.jpg'
        gif = io.BytesIO()
        Image.new('RGB',(12,20)).save(gif,'GIF')
        entry = self.study.save({'theme':'石峁','files':[
            upload(name,raw.getvalue()),upload('笔记.pdf'),upload('示意图.gif',gif.getvalue())]})['id']
        photo, document, diagram = self.entry()['attachments']
        action = {'id':entry,'attachment':photo['id']}
        revised = io.BytesIO()
        Image.new('RGB',(48,32)).save(revised,'JPEG')
        self.study.add_files({**action,'files':[upload('展板.jpg',revised.getvalue())]})
        current, previous = self.entry()['attachments'][0]['versions']
        self.assertEqual(self.study.photo_info(previous['id']),{
            'original':name,'extension':'.jpg','size':len(raw.getvalue()),'width':101,'height':77,
            'captured':'2025-11-05T13:54:43','time_source':'EXIF'})
        info = self.study.photo_info(current['id'])
        self.assertEqual((info['original'],info['width'],info['height'],info['captured']),('展板.jpg',48,32,''))
        self.assertEqual(self.study.photo_info(diagram['versions'][0]['id'])['extension'],'.gif')
        with self.assertRaisesRegex(ValueError,'不支持图片预览'):
            self.study.photo_info(document['versions'][0]['id'])
        self.study.set_attachment_deleted(action,True)
        with self.assertRaisesRegex(ValueError,'回收站'):
            self.study.photo_info(previous['id'])

    def test_png_metadata_above_decode_limit_keeps_exif_without_decoding_pixels(self):
        raw = io.BytesIO()
        exif = Image.Exif()
        exif[36867] = '2026:12:07 16:20:00'
        Image.new('RGB',(90,140)).save(raw,'PNG',exif=exif)
        self.study.save({'theme':'石峁','files':[upload('长图.png',raw.getvalue())]})
        version = self.entry()['attachments'][0]['versions'][0]
        with patch.object(Image,'MAX_IMAGE_PIXELS',100):
            info = self.study.photo_info(version['id'])
            self.assertEqual(Image.MAX_IMAGE_PIXELS,100)
        self.assertEqual((info['width'],info['height'],info['captured']),(90,140,'2026-12-07T16:20:00'))

    def test_upload_failure_does_not_leave_rows_or_files(self):
        with self.assertRaisesRegex(ValueError,'不是有效的 Office 文件'):
            self.study.save({'title':'混合文件','files':[upload('正常.pdf'),upload('损坏.docx')]})
        with patch.object(self.visits,'sync_directory',side_effect=[None,OSError('写入失败')]):
            with self.assertRaisesRegex(OSError,'写入失败'):
                self.study.save({'title':'混合文件','files':[upload('第一份.pdf'),upload('第二份.pdf')]})
        self.assertEqual(self.study.index()['entries'],[])
        self.assertEqual(list((self.visits.root/'学习资料'/'附件').iterdir()),[])

    def test_existing_topic_accepts_multiple_files_without_a_new_title(self):
        first = self.visits.save_visit({'venue':'石峁遗址','date':'2026-12-01'})['id']
        second = self.visits.save_visit({'venue':'其他场馆','date':'2026-12-02'})['id']
        before = self.study.save({'title':'参观笔记','topic':'石峁古城 A','visits':[first],
                                  'summary':'原有摘要','files':[upload('原有.pdf')]})['id']
        initial_time = self.entry()['uploaded_at']
        added = self.study.save({'theme':'石峁古城 Ａ','visits':[second],
                                 'files':[upload('笔记.pdf'),upload('参考.pdf')]})['id']
        self.assertEqual(before,added)
        row = self.entry()
        self.assertEqual((row['title'],row['summary'],row['uploaded_at']),('参观笔记','原有摘要',initial_time))
        self.assertEqual(len(row['attachments']),3)
        self.assertEqual(set(row['visits']),{first,second})

    def test_archives_and_other_formats_round_trip_as_original_files(self):
        compressed = io.BytesIO()
        with zipfile.ZipFile(compressed,'w') as archive:
            archive.writestr('笔记/摘要.txt','石峁古城')
        archive_bytes = compressed.getvalue()
        files = [('参考资料.ZIP',archive_bytes,'.zip'),('参考网页.html',b'<h1>Study notes</h1>','.html'),
                 ('README',b'No extension','')]
        entry = self.study.save({'theme':'石峁古城','files':[upload(name,raw) for name,raw,_ in files]})['id']
        attachments = self.entry()['attachments']
        for attachment,(name,raw,extension) in zip(attachments,files,strict=True):
            version, = attachment['versions']
            path,download_name,kind = self.study.file(version['id'])
            self.assertEqual((download_name,path.read_bytes(),kind),(name,raw,extension))
            self.assertEqual(path.name,version['id'])
        self.study.add_files({'id':entry,'attachment':attachments[0]['id'],'files':[upload('更新.zip',archive_bytes)]})
        current,previous = self.entry()['attachments'][0]['versions']
        self.assertEqual(self.study.file(current['id'])[1],'更新.zip')
        self.assertEqual(self.study.file(previous['id'])[1],'参考资料.ZIP')

    def test_trashing_one_attachment_preserves_siblings_and_history(self):
        entry = self.study.save({'theme':'石峁','files':[upload('笔记.pdf'),upload('展板.pdf')]})['id']
        note,board = self.entry()['attachments']
        self.study.add_files({'id':entry,'attachment':note['id'],'files':[upload('修订笔记.pdf')]})
        action = {'id':entry,'attachment':note['id']}
        self.study.set_attachment_deleted(action,True)
        deleted,sibling = self.entry()['attachments']
        self.assertTrue(deleted['deleted_at'])
        self.assertIsNone(self.entry()['deleted_at'])
        self.assertIsNone(sibling['deleted_at'])
        self.assertEqual(self.study.file(board['versions'][0]['id'])[1],'展板.pdf')
        for version in deleted['versions']:
            with self.assertRaisesRegex(ValueError,'回收站'):
                self.study.file(version['id'])
        with self.assertRaisesRegex(ValueError,'回收站'):
            self.study.add_files({**action,'files':[upload('新版本.pdf')]})
        self.study.set_attachment_deleted(action,False)
        restored = self.entry()['attachments'][0]
        self.assertIsNone(restored['deleted_at'])
        self.assertEqual([self.study.file(v['id'])[1] for v in restored['versions']],['修订笔记.pdf','笔记.pdf'])

    def test_existing_database_gains_attachment_trash_field(self):
        self.study.save({'theme':'旧资料','files':[upload('原件.pdf')]})
        attachment, = self.entry()['attachments']
        version, = attachment['versions']
        with self.visits.db() as db:
            db.execute('ALTER TABLE study_attachments DROP COLUMN deleted_at')
        self.study = StudyLibrary(self.visits)
        self.assertIsNone(self.entry()['attachments'][0]['deleted_at'])
        self.assertEqual(self.study.file(version['id'])[1],'原件.pdf')


if __name__=='__main__':
    unittest.main()
