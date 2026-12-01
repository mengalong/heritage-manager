"""Exercise the browser bridge with a local webpage and synthetic photos."""

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import doubao_bridge as bridge


WORK_PAGE = """
<button data-testid="workspace-switch-chip">豆包</button>
<button id="work">工作</button>
<button data-testid="upload_file_button" aria-haspopup="menu" data-state="closed">添加附件</button>
<div role="option" id="choose" hidden>上传文件或图片</div>
<input type="file" multiple accept="image/jpeg" hidden>
<div class="ProseMirror" contenteditable="true" style="min-height:30px"></div>
<div id="attachments"></div>
<p id="uploading" hidden>上传中</p>
<button data-testid="chat_input_send_button" aria-label="发送" disabled>发送</button>
<button id="stop" hidden>停止生成</button>
<pre id="reply"></pre>
<script>
const get = selector => document.querySelector(selector);
const chip = get('[data-testid=workspace-switch-chip]');
const editor = get('[contenteditable]');
const choose = get('#choose');
const files = get('input');
const send = get('[data-testid=chat_input_send_button]');
const attachment = get('[data-testid=upload_file_button]');
get('#work').onclick = () => { chip.textContent = '豆包工作'; };
attachment.onkeydown = event => {
  if (event.key === 'ArrowDown') {
    choose.hidden = false;
    attachment.dataset.state = 'open';
  }
};
choose.onclick = () => {
  files.click();
  choose.hidden = true;
  attachment.dataset.state = 'closed';
};
files.onchange = () => {
  get('#uploading').hidden = false;
  setTimeout(() => {
    get('#attachments').replaceChildren(...Array.from(files.files, file => {
      const card = document.createElement('button');
      card.dataset.testid = 'attachment-image-card';
      card.setAttribute('aria-label', file.name);
      card.textContent = file.name;
      return card;
    }));
    get('#uploading').hidden = true;
    send.disabled = false;
  }, 700);
};
send.onclick = () => {
  const batchId = editor.textContent.match(/批次编号：([0-9a-f]+)/)[1];
  const pending = editor.textContent.includes('测试续读');
  const temporary = editor.textContent.includes('测试临时会话');
  const answer = {batch_id: batchId, result: {names: Array.from(files.files, file => file.name)}};
  get('#stop').hidden = false;
  history.pushState(null, '', temporary ? '/chat/local_test' : '/chat/task');
  if (temporary) return;
  localStorage.setItem('taskResult', JSON.stringify(answer));
  localStorage.setItem('submissions', String(Number(localStorage.getItem('submissions') || '0') + 1));
  if (!pending) {
    get('#reply').textContent = JSON.stringify(answer).slice(0, -1);
    setTimeout(() => {
      get('#reply').textContent = JSON.stringify(answer, null, 2);
      get('#stop').hidden = true;
    }, 600);
  }
};
if (location.pathname === '/chat/task') {
  get('#reply').textContent = localStorage.getItem('taskResult');
}
</script>
"""


class BrowserBridgeTests(unittest.TestCase):
    def test_reply_matches_only_current_complete_batch(self):
        batch = 'abc'
        reply = {'batch_id': batch, 'result': {'name': '三羊铜罍'}}
        stale = json.dumps({'batch_id': 'old', 'result': {}})
        live = json.dumps(reply, ensure_ascii=False)
        self.assertIsNone(bridge.extract_reply(stale + '\n' + live[:-1], batch))
        self.assertEqual(bridge.extract_reply(f'{stale}\n```json\n{live}\n```', batch), reply)

    def test_upload_copy_keeps_orientation_and_excludes_exif(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / '展签.jpg'
            original = Image.new('RGB', (32, 16), 'white')
            exif = original.getexif()
            exif[274] = 6
            original.save(source, exif=exif)
            outfile, = bridge.prepare_images([source], root)
            self.assertEqual(outfile.name, 'P001.jpg')
            with Image.open(outfile) as converted:
                self.assertEqual(converted.size, (16, 32))
                self.assertFalse(converted.getexif())

    @unittest.skipUnless(find_spec('playwright') and Path('/Applications/Google Chrome.app').exists(),
                         '需要 Playwright 和 Google Chrome')
    def test_batch_upload_and_resume_in_chrome(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                text = WORK_PAGE
                if self.path == '/guest/':
                    text += '<button data-testid="to_login_button">登录</button>'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, format, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as folder:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            root = Path(folder)
            profile = root / 'profile'
            profile.mkdir()
            photos = [root / '全景.png', root / '展签.png']
            for path in photos:
                Image.new('RGB', (16, 16), 'white').save(path)
            try:
                with patch.object(bridge, 'HOME_URL', base + '/chat/'):
                    result = bridge.recognize(photos, profile, timeout=10)
                    self.assertEqual(result['result']['names'], ['P001.jpg', 'P002.jpg'])
                    self.assertEqual(result['photos'], {'P001': str(photos[0]), 'P002': str(photos[1])})
                    self.assertEqual(result['conversation_url'], base + '/chat/task')
                    with self.assertRaises(bridge.BridgeError) as failure:
                        bridge.recognize(photos, profile, instructions='测试续读', timeout=2)
                    self.assertEqual(failure.exception.stage, 'reply')
                    details = failure.exception.details
                    self.assertTrue(details['send_clicked'])
                    resumed = bridge.read(details['conversation_url'], details['batch_id'], profile, 10, False)
                    self.assertEqual(resumed['result'], result['result'])
                    with bridge.browser(profile, headed=False) as page:
                        page.goto(base + '/chat/')
                        self.assertEqual(page.evaluate("localStorage.getItem('submissions')"), '2')
                    with self.assertRaises(bridge.BridgeError) as failure:
                        bridge.recognize(photos, profile, instructions='测试临时会话', timeout=2)
                    self.assertEqual(failure.exception.stage, 'delivery')
                    self.assertTrue(failure.exception.details['send_clicked'])
                    with self.assertRaises(bridge.BridgeError) as cannot_resume:
                        bridge.read(base + '/chat/local_test', details['batch_id'], profile, 10, False)
                    self.assertIn('正式会话', str(cannot_resume.exception))
                with patch.object(bridge, 'HOME_URL', base + '/guest/'):
                    with self.assertRaises(bridge.BridgeError) as failure:
                        bridge.recognize(photos, profile, timeout=5)
                    self.assertEqual(failure.exception.stage, 'login')
            finally:
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    unittest.main()
