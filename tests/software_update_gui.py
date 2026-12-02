"""在真实兼容浏览器中点完更新流程；发行响应固定，不联网、不触碰当前安装。

运行：.venv/Scripts/python.exe tests/software_update_gui.py
"""
import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / '.cache' / 'qa-software-update'
SETUP = """
    const originalSettings = {game_path:'', auto_check_updates:false, update_source:'auto'};
    state.status = {ready:false, app_version:'0.16.0', settings:originalSettings};
    window.qa = {calls:[], fail:false, failSave:false, manual:false};
    const patch = {available:true, latest:'v0.17.0', current:'0.16.0', size:1468006,
                   source:'mirror', kind:'patch', url:'https://github.com/AsaMisogi/Heartstone-Tool-Resource-Lab/releases/tag/v0.17.0'};
    api = async (method, params) => {
      qa.calls.push([method, params]);
      if (method === 'save_settings') {
        if (qa.failSave) throw Error('测试：目录只读');
        return {...state.status.settings,...params};
      }
      if (method === 'check_updates') {
        if (qa.fail) throw Error('测试：未能连接');
        return qa.manual ? {...patch,kind:'manual',message:'安装目录缺少 VERSION.txt，请完整解压后使用。'} : patch;
      }
      if (method === 'download_update') return new Promise(resolve => {qa.finish = resolve});
      if (method === 'install_update') return {restarting:true};
      throw Error('意外调用：' + method);
    };
    window.expect = (condition,msg) => {if(!condition) throw Error(msg)};
    window.next = () => new Promise(resolve => setTimeout(resolve,0));
    await pengpeng.changeView('settings');
    const route = $('#update-source'), check = $('#check-updates');
    expect(route.value === 'auto', '默认线路');
    route.value='github'; await route.onchange(); renderSettings();
    expect($('#update-source').value === 'github', '切换页面后保留设置');
    qa.failSave = true; $('#update-source').value='mirror'; await $('#update-source').onchange();
    expect($('#update-source').value === 'github' && $('#update-status').textContent.includes('只读'), '保存失败时恢复原线路');
    qa.failSave = false; qa.fail = true; await $('#check-updates').onclick();
    expect(!$('#update-dialog').open && $('#update-status').textContent.includes('未能连接'), '网络失败应可见');
    qa.fail = false; qa.manual = true; await $('#check-updates').onclick();
    expect($('#update-dialog').open && $('#update-apply').hidden && !$('#update-download').hidden, '手动更新入口');
    expect($('#update-description').textContent.includes('缺少 VERSION.txt'), '检查时解释无法自动更新的原因');
    $('#update-close').click(); qa.manual=false;
    $('#update-source').value='mirror'; await $('#update-source').onchange();
    $('.software-update').scrollIntoView({block:'center'});
"""
STEPS = [
    ('settings', SETUP),
    ('offer', """
        await $('#check-updates').onclick();
        expect(qa.calls.at(-1)[1].source === 'mirror', '检查使用所选线路');
        expect($('#update-dialog').open && $('#update-size').textContent==='1.4 MiB', '补丁大小');
        expect(!qa.calls.some(x => x[0] === 'download_update'), '显示报价不能开始下载');
    """),
    ('progress', """
        $('#update-apply').click(); $('#update-apply').click();
        expect(qa.calls.filter(x => x[0]==='download_update').length===1, '避免重复下载');
        receive(JSON.stringify({event:'update_progress',done:524288,total:1468006,message:'正在下载补丁',source:'github'}));
        $('#update-close').click(); renderSettings(); $('#update-review').click();
        expect($('#update-dialog').open && $('#update-progress').value===524288 &&
               $('#update-route-name').textContent==='GitHub 直连', '后台下载与实际线路');
    """),
    ('manual-after-check', """
        qa.finish({ready:false,kind:'manual',size:0,message:'安装目录的 VERSION.txt 与程序不符，请将正式完整包解压到新目录'});
        await next();
        expect($('#update-apply').hidden && $('#update-package').hidden && $('#update-progress').hidden, '撤下不可用补丁');
        expect($('#update-description').textContent.includes('VERSION.txt 与程序不符') &&
               $('#update-download').href.endsWith('/tag/v0.17.0'), '显示手动更新的原因与正确发布页');
        $('#update-apply').click(); await next();
        expect(qa.calls.filter(x => x[0]==='download_update').length===1 &&
               !qa.calls.some(x=>x[0]==='install_update'), '手动更新不继续下载或安装');
    """),
    ('full-consent', """
        $('#update-close').click(); await $('#check-updates').onclick(); $('#update-apply').click();
        qa.finish({ready:false,available:true,kind:'full',size:387973120,latest:'v0.17.0',current:'0.16.0',
                   source:'mirror',message:'当前安装文件已更改。',url:$('#update-download').href});
        await next();
        expect($('#update-apply').textContent==='下载完整包' && $('#update-size').textContent==='370 MiB', '独立的整包报价');
        expect(qa.calls.filter(x => x[0]==='download_update').length===2 &&
               !qa.calls.some(x => x[0]==='download_update' && x[1].kind==='full'),'未授权整包');
    """),
    ('ready', """
        $('#update-apply').click();
        expect(qa.calls.at(-1)[1].kind==='full', '只在确认后下载完整包');
        qa.finish({ready:true}); await next();
        expect($('#update-apply').textContent==='重启并更新' && !qa.calls.some(x=>x[0]==='install_update'), '不自动重启');
    """),
    ('restart', """
        $('#update-apply').click(); await next();
        expect(qa.calls.at(-1)[0]==='install_update' && qa.calls.at(-1)[1].latest==='v0.17.0', '确认安装版本');
    """),
]


def main():
    app = QApplication([])
    view = QWebEngineView()
    # 仅离屏绘制本测试自己的窗口，截图不依赖前台，也不移动用户鼠标。
    view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    view.resize(1120, 780)
    view.show()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    steps = iter(STEPS)
    step = ''
    deadline = 0.0
    polling = False
    timer = QTimer()

    def advance():
        nonlocal step, deadline
        item = next(steps, None)
        if item is None:
            timer.stop(); app.exit(0)
            return
        step, script = item
        deadline = time.monotonic() + 15
        view.page().runJavaScript(
            'window.__done=null;(async()=>{' + script + '})().then(()=>window.__done={ok:true})'
            '.catch(e=>window.__done={error:String(e.stack || e)})'
        )

    def result(encoded):
        nonlocal polling
        polling = False
        if not encoded:
            return
        status = json.loads(encoded)
        if 'error' in status:
            print(step, status['error'], file=sys.stderr); timer.stop(); app.exit(1)
            return
        # JavaScript 已改变 DOM 后，Qt 合成器还要提交新帧，不能截到上一屏。
        polling = True
        def capture():
            nonlocal polling
            view.grab().save(str(OUTPUT / (step + '.png')))
            print(step, 'OK', flush=True)
            advance()
            polling = False
        QTimer.singleShot(300, capture)

    def poll():
        nonlocal polling
        if time.monotonic() > deadline:
            print(step, '等待界面超时', file=sys.stderr); timer.stop(); app.exit(1)
        elif not polling:
            polling = True
            view.page().runJavaScript('window.__done ? JSON.stringify(__done) : ""', result)

    def loaded(ok):
        if not ok:
            app.exit(1); return
        advance(); timer.start(200)

    timer.timeout.connect(poll)
    view.loadFinished.connect(loaded)
    view.load(QUrl.fromLocalFile(str(ROOT / 'pengpeng/web/index.html')))
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
