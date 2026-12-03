#!/usr/bin/env python3
"""Submit a photo batch through the Doubao Work web interface."""

import argparse
import fcntl
import json
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from PIL import Image, ImageOps

from core.image_helpers import HEIF_AVAILABLE
from core.visit_analysis import ARTIFACT_FIELDS


HOME_URL = 'https://www.doubao.com/chat/'
DEFAULT_PROFILE = Path.home() / 'Library' / 'Application Support' / 'Heritage Manager' / '豆包浏览器'
EDITOR = '[contenteditable=true].ProseMirror, textarea[placeholder*="发消息"]'
ATTACH_LABEL = re.compile(r'^(?:本地(?:文件|上传)|(?:上传|选择|添加)(?:本地)?(?:文件(?:或图片)?|照片|附件|图片(?:或文件)?))$')
SEND_LABEL = re.compile(r'^(?:发送(?:消息)?|提交(?:任务)?|开始(?:工作|任务))$')
STOP_LABEL = re.compile(r'^(?:停止|终止)(?:生成|回复|回答|任务|工作)$')


class BridgeError(Exception):
    def __init__(self, stage, message, **details):
        super().__init__(message)
        self.stage = stage
        self.details = details


@contextmanager
def browser(profile, headed):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise BridgeError('browser', '请先在 maya 环境安装 Playwright：python -m pip install -r requirements-browser.txt') from exc
    try:
        if not profile.exists() and not headed:
            raise BridgeError('login', '请先运行 login，在专用 Chrome 窗口登录豆包。')
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (profile / '.bridge.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise BridgeError('busy', '专用浏览器已有一个任务在运行。') from exc
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    str(profile), channel='chrome', headless=not headed, accept_downloads=False,
                )
                try:
                    yield context.pages[0] if context.pages else context.new_page()
                finally:
                    context.close()
    except Error as exc:
        raise BridgeError('browser', 'Chrome 或网页操作失败：' + str(exc).splitlines()[0]) from exc


def reject_auth_gate(page):
    login = page.get_by_test_id('to_login_button').or_(page.get_by_text('登录以解锁更多功能', exact=True))
    challenge = page.get_by_text(re.compile(r'^(?:请完成安全验证|请先完成验证|滑动完成验证)$'))
    if any_visible(login):
        raise BridgeError('login', '豆包需要登录。请先在专用 Chrome 窗口运行 login。')
    if any_visible(challenge):
        raise BridgeError('verification', '豆包要求完成网页验证。请打开专用浏览器处理。')


def any_visible(locator):
    return any(item.is_visible() for item in locator.all())


def visible_control(locator, stage, description):
    visible = [control for control in locator.all() if control.is_visible()]
    if len(visible) != 1:
        raise BridgeError(stage, f'未能唯一定位{description}，当前页面可能已更新。')
    return visible[0]


def assert_doubao_page(page):
    expected = urlsplit(HOME_URL)
    actual = urlsplit(page.url)
    if (actual.scheme, actual.netloc) != (expected.scheme, expected.netloc):
        raise BridgeError('browser', '页面跳转到了豆包工作入口之外，请检查浏览器。')


def wait_for_login(page):
    print('请在专用 Chrome 窗口登录豆包。完成后回到终端按回车。', file=sys.stderr)
    input()
    page.get_by_test_id('upload_file_button').first.wait_for(state='visible', timeout=20000)
    assert_doubao_page(page)
    reject_auth_gate(page)


def open_work(page, interactive_login=False):
    page.goto(HOME_URL, wait_until='domcontentloaded')
    attachment = page.get_by_test_id('upload_file_button')
    attachment.first.wait_for(state='visible', timeout=20000)
    if interactive_login:
        wait_for_login(page)
    reject_auth_gate(page)
    assert_doubao_page(page)
    work_mode = page.get_by_test_id('workspace-switch-chip').filter(has_text='工作')
    if not any_visible(work_mode):
        work_tab = visible_control(page.get_by_role('button', name='工作', exact=True), 'mode', '工作模式入口')
        work_tab.click(timeout=10000)
    work_mode.wait_for(state='visible', timeout=10000)
    page.locator(EDITOR).first.wait_for(state='visible', timeout=10000)
    reject_auth_gate(page)
    assert_doubao_page(page)


def prepare_images(paths, destination):
    if not paths:
        raise BridgeError('photos', '至少需要一张照片。')
    images = {}
    for index, source in enumerate(paths, 1):
        target = destination / f'P{index:03d}.jpg'
        try:
            if source.suffix.lower() in ('.heic', '.heif') and not HEIF_AVAILABLE:
                raise ValueError('当前环境未安装 HEIC 解码组件')
            with Image.open(source) as original:
                image = ImageOps.exif_transpose(original)
                image.thumbnail((2560, 2560), Image.Resampling.LANCZOS)
                if 'A' in image.getbands() or 'transparency' in image.info:
                    rgba = image.convert('RGBA')
                    opaque = Image.new('RGBA', rgba.size, 'white')
                    opaque.alpha_composite(rgba)
                    image = opaque
                image.convert('RGB').save(target, 'JPEG', quality=91)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise BridgeError('photos', f'无法读取照片 {source.name}：{exc}') from exc
        images[target] = source
    return images


def build_prompt(batch_id, images, instructions=None):
    fields = '、'.join(f'{key}（{label}）' for key, label in ARTIFACT_FIELDS)
    default = (
        '识别照片里的文物。把属于同一件文物的全景、局部和展签归在一起。查证资料时优先使用馆藏页面和图录。'
        '结果用 groups 和 unassigned 两个字段。每组返回 photos（元素含 id、role、description）、fields、'
        'sources（网址、标题、支持的字段）与 conflicts（有分歧的字段及各自出处）。'
        f'fields 可使用以下键：{fields}。无法证实的字段可以留空，无法归组的照片编号写入 unassigned。'
    )
    photo_ids = '、'.join(path.stem for path in images)
    return (
        f'{instructions or default}\n\n本批照片编号按上传顺序排列：{photo_ids}。批次编号：{batch_id}。'
        '请以一个完整 JSON 对象结束回复。第一个字段为 batch_id，值为上面的批次编号，'
        '第二个字段为 result，将完整识别结果和来源放在其中。'
    )


def open_file_chooser(page):
    from playwright.sync_api import TimeoutError

    start = visible_control(page.get_by_test_id('upload_file_button'), 'upload', '附件按钮')
    if start.get_attribute('aria-haspopup') == 'menu':
        option = page.get_by_role('option', name='上传文件或图片', exact=True)
        for _ in range(3):
            if start.get_attribute('data-state') != 'open':
                start.press('ArrowDown', timeout=5000)
            try:
                option.first.wait_for(state='visible', timeout=1500)
                break
            except TimeoutError:
                reject_auth_gate(page)
        if any_visible(option):
            try:
                with page.expect_file_chooser(timeout=5000) as chooser:
                    visible_control(option, 'upload', '上传文件或图片选项').click(timeout=5000)
                return chooser.value
            except TimeoutError as exc:
                raise BridgeError('upload', '豆包没有打开照片选择器。') from exc

    try:
        with page.expect_file_chooser(timeout=2000) as chooser:
            start.click(timeout=7000)
    except TimeoutError:
        reject_auth_gate(page)
        menu = page.get_by_role('menuitem', name=ATTACH_LABEL).or_(page.get_by_role('button', name=ATTACH_LABEL))
        options = page.locator(':not([data-testid="upload_file_button"])')
        menu = menu.and_(options)
        if not any_visible(menu):
            menu = page.get_by_text(ATTACH_LABEL, exact=True).and_(options)
        option = visible_control(menu, 'upload', '本地文件入口')
        try:
            with page.expect_file_chooser(timeout=7000) as chooser:
                option.click(timeout=5000)
        except TimeoutError as exc:
            reject_auth_gate(page)
            raise BridgeError('upload', '点击附件后未打开文件选择器。') from exc
    return chooser.value


def attach_images(page, files):
    files = list(files)
    chooser = open_file_chooser(page)
    if chooser.is_multiple():
        chooser.set_files(files, timeout=25000)
    else:
        chooser.set_files(files[0], timeout=25000)
        for file in files[1:]:
            open_file_chooser(page).set_files(file, timeout=25000)
    from playwright.sync_api import TimeoutError

    for file in files:
        card = page.get_by_test_id('attachment-image-card').and_(page.get_by_label(file.name, exact=True))
        try:
            card.wait_for(state='visible', timeout=20000)
        except TimeoutError as exc:
            reject_auth_gate(page)
            raise BridgeError('upload', f'没有看到照片 {file.name} 的附件卡片。') from exc


def send_prompt(page, prompt):
    editor = visible_control(page.locator(EDITOR), 'submit', '任务输入框')
    editor.fill(prompt, timeout=8000)
    send = page.get_by_test_id('chat_input_send_button').or_(page.get_by_role('button', name=SEND_LABEL))
    uploading = page.get_by_text(re.compile(r'^上传中(?:[.…]+)?$'))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        reject_auth_gate(page)
        if not any_visible(uploading):
            controls = [button for button in send.all() if button.is_visible() and button.is_enabled()]
            if len(controls) == 1:
                assert_doubao_page(page)
                controls[0].click(timeout=7000)
                return
        page.wait_for_timeout(400)
    raise BridgeError('submit', '未能确认照片上传完毕并定位发送按钮，任务未重发。')


def extract_reply(text, batch_id):
    marker = re.compile(r'\{\s*"batch_id"\s*:\s*"' + re.escape(batch_id) + r'"')
    for match in reversed(tuple(marker.finditer(text))):
        try:
            reply, _ = json.JSONDecoder().raw_decode(text, match.start())
        except ValueError:
            continue
        if 'result' in reply:
            return reply
    return None


def has_conversation_id(url):
    parts = urlsplit(url).path.strip('/').split('/')
    return len(parts) >= 2 and parts[0] in ('chat', 'work') and not parts[-1].startswith('local_')


def wait_for_reply(page, batch_id, timeout):
    deadline = time.monotonic() + timeout
    stop = page.get_by_role('button', name=STOP_LABEL)
    previous = None
    while time.monotonic() < deadline:
        assert_doubao_page(page)
        reject_auth_gate(page)
        # The batch key is unique to this submission and never appears as JSON in the sent prompt.
        # Code blocks are checked individually so line numbers or UI copy can stay outside the JSON.
        reply = extract_reply(page.locator('body').inner_text(timeout=5000), batch_id)
        if reply is None:
            for block in reversed(page.locator('pre, code').all_inner_texts()):
                reply = extract_reply(block, batch_id)
                if reply is not None:
                    break
        if reply is not None and reply == previous and not any_visible(stop):
            return {**reply, 'conversation_url': page.url}
        previous = reply
        page.wait_for_timeout(1000)
    if has_conversation_id(page.url):
        raise BridgeError('reply', '未拿到本批完整 JSON。可在豆包查看任务状态，或运行 read 继续取回结果。',
                          batch_id=batch_id, conversation_url=page.url)
    raise BridgeError('delivery', '网页没有返回可重开的会话。本次是否提交成功需要在豆包任务列表中确认。',
                      batch_id=batch_id, conversation_url=page.url)


def recognize(paths, profile=DEFAULT_PROFILE, instructions=None, timeout=300, headed=False, interactive_login=False):
    """Run one batch and return the response plus the local photo ID mapping."""
    with tempfile.TemporaryDirectory(prefix='heritage-doubao-') as folder:
        images = prepare_images(paths, Path(folder))
        mapping = {image.stem: str(source) for image, source in images.items()}
        batch_id = uuid4().hex
        with browser(profile, headed) as page:
            from playwright.sync_api import Error

            open_work(page, interactive_login)
            attach_images(page, images)
            submitted = False
            try:
                send_prompt(page, build_prompt(batch_id, images, instructions))
                submitted = True
                reply = wait_for_reply(page, batch_id, timeout)
            except BridgeError as exc:
                exc.details.setdefault('batch_id', batch_id)
                exc.details.setdefault('conversation_url', page.url)
                exc.details.setdefault('photos', mapping)
                exc.details.setdefault('send_clicked', submitted)
                raise
            except Error as exc:
                raise BridgeError('browser', '网页操作中断，先检查原任务状态。',
                                  batch_id=batch_id, conversation_url=page.url, photos=mapping,
                                  send_clicked=submitted) from exc
        reply['photos'] = mapping
        return reply


def login(profile):
    with browser(profile, headed=True) as page:
        page.goto(HOME_URL, wait_until='domcontentloaded')
        wait_for_login(page)
    return {'state': 'ready'}


def read(conversation_url, batch_id, profile, timeout, headed):
    current = urlsplit(conversation_url)
    expected = urlsplit(HOME_URL)
    if (current.scheme, current.netloc) != (expected.scheme, expected.netloc) or not has_conversation_id(conversation_url):
        raise BridgeError('reply', '请提供豆包返回的正式会话链接。')
    if not re.fullmatch(r'[0-9a-f]{32}', batch_id):
        raise BridgeError('reply', '批次编号格式无效。')
    with browser(profile, headed) as page:
        page.goto(conversation_url, wait_until='domcontentloaded')
        return wait_for_reply(page, batch_id, timeout)


def main():
    parser = argparse.ArgumentParser(description='通过豆包工作网页识图并取回结构化结果')
    parser.add_argument('--profile', type=Path, default=DEFAULT_PROFILE, help='专用 Chrome 数据目录')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('login', help='打开专用 Chrome，手动登录豆包')
    run_parser = commands.add_parser('run', help='上传一批照片并取回回复')
    run_parser.add_argument('photos', type=Path, nargs='+')
    run_parser.add_argument('--prompt-file', type=Path, help='自定义 UTF-8 提示词')
    run_parser.add_argument('--login-first', action='store_true', help='在同一个可见窗口登录后提交照片')
    read_parser = commands.add_parser('read', help='从已提交的会话继续读取结果')
    read_parser.add_argument('conversation_url')
    read_parser.add_argument('batch_id')
    for command in (run_parser, read_parser):
        command.add_argument('--timeout', type=int, default=300, help='等待回复的秒数')
        command.add_argument('--headed', action='store_true', help='显示 Chrome 窗口')
    args = parser.parse_args()
    try:
        if args.command == 'login':
            result = login(args.profile)
        elif args.timeout < 1:
            raise BridgeError('input', '等待时间至少为 1 秒。')
        elif args.command == 'read':
            result = read(args.conversation_url, args.batch_id, args.profile, args.timeout, args.headed)
        else:
            prompt = args.prompt_file.read_text(encoding='utf-8-sig').strip() if args.prompt_file else None
            result = recognize(args.photos, args.profile, prompt, args.timeout,
                               args.headed or args.login_first, args.login_first)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (BridgeError, OSError, EOFError, UnicodeError) as exc:
        error = {'stage': getattr(exc, 'stage', 'input'), 'message': str(exc), **getattr(exc, 'details', {})}
        print(json.dumps({'error': error}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
