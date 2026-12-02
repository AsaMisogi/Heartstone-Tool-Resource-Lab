"""启动真实便携 EXE，经应用界面和生产更新器分别检查两条公开 HTTPS 线路。

用于捕捉源码/模拟传输无法暴露的冻结数据依赖遗漏。只查版本，不下载或安装；
使用独立工作区，只向本次启动的测试进程开放临时本机调试端口。
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import urlopen, url2pathname

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pengpeng.portable_update_format import EXE, ps_executable
from tools.profile_scroll_paint import Protocol
from websockets.sync.client import connect


def wait(read, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := read():
            return value
        time.sleep(.15)
    raise TimeoutError('测试客户端或网络请求未完成')


def verify(install):
    exe = install / EXE
    version = (install / 'VERSION.txt').read_text('utf-8-sig').splitlines()[0].split()[-1]
    output = ROOT / '.cache/frozen-https'
    output.mkdir(parents=True, exist_ok=True)
    qa = Path(tempfile.mkdtemp(prefix=f'v{version}-', dir=output))
    ws = qa / 'workspace'
    ws.mkdir()
    (ws / 'settings.json').write_text(json.dumps({'auto_check_updates': False, 'update_source': 'mirror'}))
    with closing(socket.socket()) as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    # 用兼容引擎开放本机测试页面，避免 WebView2 的开发者工具策略影响验收。
    # 两种界面使用相同的 Python 更新器；不替换请求、CA、代理或响应。
    env = dict(os.environ, PENGPENG_RENDERER='qt', QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu',
               QTWEBENGINE_REMOTE_DEBUGGING=f'127.0.0.1:{port}')
    print(f'测试工作区：{qa}，本机调试端口 {port}', flush=True)
    results = {}
    expected = install / '_internal/pengpeng/web/index.html'
    with (qa / 'host.log').open('wb') as log:
        proc = subprocess.Popen([exe, '--workspace', ws], cwd=install, env=env,
                                stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    def page():
        if proc.poll() is not None:
            raise RuntimeError('程序在打开主窗口前退出：' + str(qa / 'host.log'))
        try:
            with urlopen(f'http://127.0.0.1:{port}/json', timeout=1) as response:
                pages = json.load(response)
        except OSError:
            return None
        return next((p for p in pages if p.get('type') == 'page' and urlsplit(p['url']).scheme == 'file'
                     and Path(url2pathname(urlsplit(p['url']).path)) == expected), None)

    try:
        with connect(wait(page)['webSocketDebuggerUrl'], max_size=None) as sock:
            ui = Protocol(sock)
            wait(lambda: ui.js("document.querySelector('#welcome')?.open"))
            ui.js("document.querySelector('#welcome-later').click()")
            wait(lambda: ui.js("!!document.querySelector('#check-updates')"))
            for route in ('mirror', 'github'):
                if ui.js("document.querySelector('#update-source').value") != route:
                    ui.js("""{const el=document.querySelector('#update-source');el.value='github';
                        el.dispatchEvent(new Event('change'));}""")
                    wait(lambda: ui.js("!document.querySelector('#check-updates').disabled"))
                ui.js("document.querySelector('#check-updates').click()")
                status = wait(lambda: ui.js("""!document.querySelector('#check-updates').disabled &&
                    document.querySelector('#update-status').textContent"""), 75)
                error = ui.js("document.querySelector('#update-status').classList.contains('update-error')")
                results[route] = {'ok': not error, 'status': status}
                ui.js("document.querySelector('#update-dialog')?.close()")
    finally:
        if proc.poll() is None:
            # 精确 PID 来自本次 Popen，只关闭自己新建的窗口。
            subprocess.run([ps_executable(), '-NoProfile', '-NonInteractive', '-Command',
                            f'[void](Get-Process -Id {proc.pid}).CloseMainWindow()'],
                           creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)
    result = {'version': version, 'install': str(install), 'workspace': str(ws), 'sources': results}
    (qa / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    if not all(v['ok'] for v in results.values()):
        raise RuntimeError('冻结客户端未能使用全部 HTTPS 线路')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('install', type=Path, help='已解压的便携版目录（包含 EXE）')
    verify(parser.parse_args().install.resolve())
