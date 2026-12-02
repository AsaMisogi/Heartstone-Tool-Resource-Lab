"""在隔离安装中点击下载和重启，等真正的新版 EXE 打开工作区。

用法：python tools/verify_portable_upgrade.py 上一版完整.zip 已生成的签名附件目录
加 --live mirror 或 --live github：直接运行旧 EXE，沿指定线路下载已经发布的补丁。
截图、两次确认及传输记录写入 .cache/portable-upgrades 下的独立目录。
旧版没有更新器时，由当前源码宿主驱动旧版文件；测试不会给旧 EXE 增加功能。
"""
import argparse
import base64
import io
import json
import multiprocessing as mp
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import types
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import urlopen, url2pathname
from urllib.parse import urlsplit
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pengpeng.portable_update_format import CERT, EXE, members, ps_executable, read_manifest


def marked_version(root):
    return (root / 'VERSION.txt').read_text('utf-8-sig').splitlines()[0].removeprefix('砰砰解析台 ')


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def load_old_update_code(install):
    """离线预检用旧 EXE 的更新器和宿主字节码、旧包内的页面与助手，只替代传输。

    0.15 及更早的包没有更新器：保留原来用当前源码验证文件升级的开发入口。
    已发布且支持更新的版本则可再用 --live 完整运行旧 EXE，无需此适配。
    """
    from PyInstaller.archive.readers import CArchiveReader
    import pengpeng

    pyz = CArchiveReader(str(install / EXE)).open_embedded_archive('PYZ.pyz')
    if 'pengpeng.portable_update' not in pyz.toc:
        return '当前源码宿主（旧包没有更新器）'
    for name in ('updates', 'portable_update_format', 'portable_update', 'update_session', 'app'):
        fullname = 'pengpeng.' + name
        mod = types.ModuleType(fullname)
        mod.__package__ = 'pengpeng'
        # 与 PyInstaller 一致：以旧安装下的绝对路径寻找证书、PS 助手及界面。
        mod.__file__ = str(install / '_internal/pengpeng' / (name + '.py'))
        sys.modules[fullname] = mod
        setattr(pengpeng, name, mod)
        exec(pyz.extract(fullname), mod.__dict__)
    return '旧 EXE 字节码与随包更新组件'


def drive(qa, assets, target):
    """夹具仅代替公网附件传输和旧版本入口；桥、签名校验、安装助手均用生产代码。"""
    from PySide6.QtCore import QTimer, Qt
    import pengpeng

    # 源码宿主用兼容渲染器离屏截图；重启出的 EXE 仍采用用户真实的默认引擎。
    renderer = os.environ.get('PENGPENG_RENDERER')
    os.environ['PENGPENG_RENDERER'] = 'qt'
    # 失败从独立助手日志报告，避免测试弹出系统对话框等待人工确认。
    os.environ['PENGPENG_UPDATE_QA_NO_DIALOG'] = '1'
    os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
    root = qa / '安装 副本'
    version = marked_version(root)
    # 当前进程就是测试宿主；mp 的解析子进程不参与签名、下载或安装。
    pengpeng.__version__ = version
    print('离线更新器：', load_old_update_code(root), flush=True)
    from pengpeng import portable_update as update
    from pengpeng import app as desktop
    if renderer is None:
        os.environ.pop('PENGPENG_RENDERER')
    else:
        os.environ['PENGPENG_RENDERER'] = renderer
    downloads = []
    tag = 'v' + target

    def fetch(url, route):
        name = url.rsplit('/', 1)[-1]
        downloads.append({'url': url, 'route': route})
        write_json(qa / 'requests.json', downloads)
        if url == update.API:
            return io.BytesIO(json.dumps({'tag_name': tag, 'assets': [{'name': 'update.json'}]}).encode())
        if url != f'{update.RELEASES_URL}/download/{tag}/{name}' or Path(name).name != name:
            raise ValueError(f'意外的下载地址：{url}')
        return (assets / name).open('rb')

    real_window = desktop.Window
    failed = []

    def driven_window(workspace):
        window = real_window(workspace)
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        timer = QTimer(window)
        step, pending = 'welcome', False
        deadline = time.monotonic() + 240
        # 每一步都等真实按钮出现才点击，避免测试靠固定 sleep 猜测下载或重启是否完成。
        def poll():
            nonlocal pending
            if time.monotonic() > deadline:
                failed.append(f'界面阶段超时：{step}')
                timer.stop(); window.close()
                return
            if pending:
                return
            pending = True
            window.page.runJavaScript("""JSON.stringify({
                welcome:document.querySelector('#welcome')?.open,
                check:!!document.querySelector('#check-updates'),
                dialog:document.querySelector('#update-dialog')?.open,
                action:document.querySelector('#update-apply')?.textContent,
                error:document.querySelector('.update-error:not([hidden])')?.textContent
            })""", observed)

        def observed(encoded):
            nonlocal step, pending
            pending = False
            if not encoded:
                return
            state = json.loads(encoded)
            if state.get('error'):
                failed.append(state['error']); timer.stop(); window.close()
                return
            if step == 'welcome' and state.get('welcome'):
                step = 'settings'
                window.page.runJavaScript("document.querySelector('#welcome-later').click()")
            elif step == 'settings' and state['check']:
                step = 'offer'
                window.page.runJavaScript("document.querySelector('#check-updates').click()")
            elif (step == 'offer' and state['dialog'] and state['action'] == '下载补丁'
                  or step == 'ready' and state['action'] == '重启并更新'):
                name = step
                step = 'ready' if step == 'offer' else 'restart'
                # 按钮状态已更新后留一帧用于截图；无需让测试窗口抢前台或移动系统鼠标。
                def click():
                    window.grab().save(str(qa / (name + '.png')))
                    print('点击', state['action'], flush=True)
                    window.page.runJavaScript("document.querySelector('#update-apply').click()")
                QTimer.singleShot(250, click)

        timer.timeout.connect(poll)
        timer.start(150)
        return window

    sys.argv = [sys.argv[0], '--workspace', str(root / 'workspace')]
    with (patch.object(desktop, 'Window', driven_window),
          patch.object(update, 'portable_root', lambda: root),
          patch.object(update, '_fetch', fetch)):
        code = desktop.main()
    if failed:
        raise RuntimeError(failed[0])
    return code


def drive_live(qa, route, target):
    """实际旧 EXE 的黑盒流程：只在本机测试进程开启页面调试，按可见控件操作。

    不修改程序文件、更新请求或响应；两次点击前记录界面上的签名报价和线路。
    只允许操作这份隔离目录内的页面，调试端口不传给其他正在使用的程序。
    """
    from tools.profile_scroll_paint import Protocol
    from websockets.sync.client import connect
    install = qa / '安装 副本'
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = {**os.environ, 'PENGPENG_RENDERER': 'qt', 'QTWEBENGINE_CHROMIUM_FLAGS': '--disable-gpu',
           'QTWEBENGINE_REMOTE_DEBUGGING': f'127.0.0.1:{port}', 'PENGPENG_UPDATE_QA_NO_DIALOG': '1'}
    with (qa / 'host.log').open('wb') as log:
        proc = subprocess.Popen([str(install / EXE), '--workspace', str(install / 'workspace')],
                                env=env, cwd=install, stdout=log, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    expected = install / '_internal/pengpeng/web/index.html'
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            with urlopen(f'http://127.0.0.1:{port}/json', timeout=2) as response:
                pages = json.load(response)
        except (URLError, OSError):
            time.sleep(.2)
            continue
        page = next((p for p in pages if p.get('type') == 'page' and
                     urlsplit(p['url']).scheme == 'file' and
                     Path(url2pathname(urlsplit(p['url']).path)) == expected), None)
        if page:
            break
        time.sleep(.2)
    else:
        raise RuntimeError('旧 EXE 没有打开这次测试安装的页面，见 host.log')

    with connect(page['webSocketDebuggerUrl'], origin='http://localhost', max_size=None) as sock:
        ui = Protocol(sock)

        def until(expression, timeout=30):
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                error = ui.js("document.querySelector('.update-error:not([hidden])')?.textContent")
                if error:
                    raise RuntimeError(error)
                result = ui.js(expression)
                if result:
                    return result
                time.sleep(.2)
            raise TimeoutError('未等到界面状态：' + expression)

        until("document.querySelector('#welcome')?.open")
        ui.js("document.querySelector('#welcome-later').click()")
        until("!!document.querySelector('#check-updates')")
        if ui.js("document.querySelector('#update-source').value") != route:
            raise AssertionError('旧客户端没有使用指定的固定线路')
        ui.js("document.querySelector('#check-updates').click()")
        until("document.querySelector('#update-dialog')?.open || "
              "(!document.querySelector('#check-updates').disabled && document.querySelector('#update-status').textContent)")
        if (ui.js("document.querySelector('#update-apply').textContent") != '下载补丁' or
                'v' + target not in ui.js("document.querySelector('#update-description').textContent")):
            raise RuntimeError('当前线路未提供目标补丁：' +
                               ui.js("document.querySelector('#update-status').textContent"))
        for phase in ('offer', 'ready'):
            if phase == 'ready':
                until("document.querySelector('#update-apply').textContent === '重启并更新'", 300)
            evidence = ui.js("""Object.fromEntries(['description','kind','size','route-name'].map(
                k=>[k,document.querySelector('#update-'+k).textContent]))""")
            if evidence['route-name'] != {'mirror': '国内镜像', 'github': 'GitHub 直连'}[route]:
                raise AssertionError('报价或下载线路与固定选择不符：' + str(evidence))
            write_json(qa / (phase + '.json'), evidence)
            shot = ui.call('Page.captureScreenshot', {'format': 'png'})
            (qa / (phase + '.png')).write_bytes(base64.b64decode(shot['data']))
            ui.js("document.querySelector('#update-apply').click()")
    if proc.wait(timeout=25):
        raise RuntimeError('更新助手启动后，旧 EXE 未正常退出')


def close_test_window(install):
    """只正常关闭来自这套测试安装、持有这个工作区锁的进程，不按名称搜索或强杀。"""
    lock = install / 'workspace/desktop.lock'
    if not lock.is_file():
        return ''
    pid = int(lock.read_bytes().splitlines()[0])
    env = dict(os.environ, PP_QA_PID=str(pid), PP_QA_EXE=str(install / EXE))
    script = """
    $ErrorActionPreference='Stop'
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    $p=Get-Process -Id ([int]$env:PP_QA_PID)
    if ($p.Path -ne $env:PP_QA_EXE) {throw 'Unexpected test executable'}
    $p.MainWindowTitle
    if (!$p.CloseMainWindow() -or !$p.WaitForExit(20000)) {throw 'Test window did not close'}
    """
    return subprocess.run([ps_executable(), '-NoProfile', '-NonInteractive', '-Command', script],
                          env=env, check=True, stdout=subprocess.PIPE, encoding='utf-8',
                          creationflags=subprocess.CREATE_NO_WINDOW, timeout=30).stdout.strip()


def run(base, assets, route=None):
    m = read_manifest((assets / 'update.json').read_bytes(), CERT)
    output = ROOT / '.cache/portable-upgrades'
    output.mkdir(parents=True, exist_ok=True)
    qa = Path(tempfile.mkdtemp(prefix='run-', dir=output)).resolve()
    install = qa / '安装 副本'
    print('隔离验收目录：', qa, flush=True)
    with ZipFile(base) as archive:
        for path, item in members(archive).items():
            target = install / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as src, target.open('xb') as dest:
                shutil.copyfileobj(src, dest, 1024 * 1024)
    previous = marked_version(install)
    patch_info = m['patches'][previous]
    workspace = install / 'workspace'
    (workspace / 'exports').mkdir(parents=True)
    saved = workspace / 'exports/我的导出.txt'
    saved.write_text('保留用户数据', encoding='utf-8')
    write_json(workspace / 'settings.json', {'auto_check_updates': False, 'voice_page_size': 48,
                                            'update_source': route or 'auto'})
    title = ''
    try:
        if route:
            drive_live(qa, route, m['version'])
        else:
            with (qa / 'host.log').open('wb') as log:
                subprocess.run([sys.executable, '-X', 'utf8', __file__, '--drive', str(qa),
                                str(assets), m['version']], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                               check=True, timeout=280, creationflags=subprocess.CREATE_NO_WINDOW)
        stages = [p for p in install.glob('.pengpeng-update-*') if p.is_dir()]
        if len(stages) != 1:
            raise RuntimeError('界面退出但没有产生唯一的更新目录，见 host.log')
        stage = stages[0]
        deadline = time.monotonic() + 105
        while not (stage / 'started').is_file() or (stage / 'plan.json').exists():
            if (stage / 'update-error.txt').is_file():
                raise RuntimeError((stage / 'update-error.txt').read_text('utf-8-sig'))
            if time.monotonic() > deadline:
                raise TimeoutError(f'新版未完成启动：{stage}')
            time.sleep(.2)
        if marked_version(install) != m['version'] or marked_version(stage / 'previous') != previous:
            raise AssertionError('新程序或备份版本不正确')
        if (saved.read_text('utf-8') != '保留用户数据' or
                json.loads((workspace / 'settings.json').read_text('utf-8'))['voice_page_size'] != 48):
            raise AssertionError('用户设置或导出没有保留')
        if not route:
            requests = json.loads((qa / 'requests.json').read_text('utf-8'))
            if [r['url'].rsplit('/', 1)[-1] for r in requests if r['url'].endswith('.zip')] != [patch_info['name']]:
                raise AssertionError('预期只传输一份适用补丁')
    finally:
        title = close_test_window(install)
    if 'v' + m['version'] not in title:
        raise AssertionError(f'没有看到目标版本窗口：{title}')
    result = {'base': previous, 'target': m['version'], 'source': route or '本地附件',
              'window': title, 'backup': previous,
              'patch_bytes': patch_info['size'], 'full_bytes': m['full']['size'],
              'receipt': 'started', 'settings_preserved': True, 'export_preserved': True}
    write_json(qa / 'result.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    # 大体积隔离安装只在成功、且确定仍在本次专用目录内时回收；失败保留现场。
    if install.resolve().parent == qa and qa.parent == output.resolve():
        shutil.rmtree(install)


if __name__ == '__main__':
    mp.freeze_support()
    if sys.argv[1:2] == ['--drive']:
        sys.exit(drive(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('assets', type=Path)
    parser.add_argument('--live', choices=('mirror', 'github'),
                        help='发布后运行真实旧 EXE，通过固定线路验收；默认在发布前使用本地附件')
    args = parser.parse_args()
    run(args.base.resolve(), args.assets.resolve(), args.live)
