"""0.15 本机桌面回归：高清画廊查看/导出、语言排序和独立音量偏移。

只操作自建窗口中的 DOM，隔离设置/缓存/导出至 .cache，不修改用户工作区。
PENGPENG_RENDERER=qt 可重复验证兼容引擎。每步结果和截图保存在 .cache/qa-15。
"""
import json
import ctypes
from ctypes import wintypes as wt
import multiprocessing as mp
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pengpeng.app import Window, own_process_tree
from pengpeng.service import Service
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication


STEPS = [
 ('gallery-grid', """async()=>{
   state.viewStates.gallery={};await changeView('gallery');
   if(state.category!=='绘画精选'||!document.querySelector('.gallery-tile'))throw Error('画廊默认分组或图片缺失');
   const deadline=Date.now()+20000;
   while(document.querySelectorAll('.gallery-thumb img').length<6&&Date.now()<deadline)await new Promise(r=>setTimeout(r,100));
   if(!document.querySelector('.gallery-thumb img'))throw Error('缩略图未加载');
   return {count:state.total,thumbnails:document.querySelectorAll('.gallery-thumb img').length};
 }"""),
 ('viewer', """async()=>{
   state.query='Adv_BTA_Keyart';document.querySelector('#search').value=state.query;await refresh();
   await document.querySelector('[data-gallery-open]').onclick();
   const d=document.querySelector('.gallery-viewer'),img=d.querySelector('img');
   const deadline=Date.now()+20000;while(img.hidden&&Date.now()<deadline)await new Promise(r=>setTimeout(r,100));
   if(img.hidden||img.naturalWidth<1024)throw Error('原图未加载');
   d.querySelector('[data-actual]').click();if(d.querySelector('[data-zoom]').textContent!=='100%')throw Error('100%失败');
   d.querySelector('[data-plus]').click();if(d.querySelector('[data-zoom]').textContent!=='125%')throw Error('放大失败');
   d.querySelector('[data-right]').click();if(Number(d.querySelector('[data-angle]').value)!==90)throw Error('旋转失败');
   const angle=d.querySelector('[data-angle]');angle.value=37;angle.onchange({target:angle});
   if(!img.style.transform.includes('37deg'))throw Error('任意角度失败');
   angle.value=0;angle.onchange({target:angle});d.querySelector('[data-fit]').click();
   const r=img.getBoundingClientRect(),stage=d.querySelector('.gallery-stage'),b=stage.getBoundingClientRect();
   if(r.width>b.width+1||r.height>b.height+1)throw Error('适应屏幕越界');
   const before=img.style.transform;stage.dispatchEvent(new WheelEvent('wheel',{deltaY:-80,clientX:b.left+b.width/2,clientY:b.top+b.height/2,cancelable:true,bubbles:true}));
   if(before===img.style.transform)throw Error('滚轮未缩放');
   d.querySelector('[data-actual]').click();
   stage.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}));
   if(!img.style.transform.includes('40px'))throw Error('键盘平移失败');
   d.querySelector('[data-fit]').click();
   window.__beforeDrag=img.style.transform;
   return {drag:true,x:b.left+b.width/2,y:b.top+b.height/2,width:img.naturalWidth,height:img.naturalHeight,zoom:d.querySelector('[data-zoom]').textContent};
 }"""),
 ('pointer-and-scale', """async()=>{
   const d=document.querySelector('.gallery-viewer'),img=d.querySelector('img');
   if(img.style.transform===window.__beforeDrag)throw Error('真实鼠标拖动没有移动图片');
   d.querySelector('[data-fit]').click();const stage=d.querySelector('.gallery-stage'),r=stage.getBoundingClientRect();
   const before=img.style.transform,scroll=document.scrollingElement.scrollTop;
   WheelScroll.input({x:r.left+r.width/2,y:r.top+r.height/2,dx:0,dy:100,precise:true});
   if(img.style.transform===before||document.scrollingElement.scrollTop!==scroll)throw Error('兼容滚轮未缩放或滚动了背景');
   host.setInterfaceScale(1.25);await new Promise(r=>setTimeout(r,300));
   d.querySelector('[data-fit]').click();const box=d.getBoundingClientRect();
   if(box.right>innerWidth+2||box.bottom>innerHeight+2)throw Error('125%大图窗口超出视口');
   host.setInterfaceScale(1);await new Promise(r=>setTimeout(r,200));
   d.querySelector('[data-fit]').click();
   return {drag:true,scaled:true,wheel:true};
 }"""),
 ('gallery-export', """async()=>{
   const d=document.querySelector('.gallery-viewer');
   await d.querySelector('[data-export-image]').onclick();
   const result=state.exports[0];
   if(!result?.files.length||result.errors.length)throw Error('PNG导出失败');
   const image=d.querySelector('img'),original=image.src;
   const rgb=d.querySelector('[data-rgb]');rgb.checked=!rgb.checked;await rgb.onchange();
   const deadline=Date.now()+20000;while(image.hidden&&Date.now()<deadline)await new Promise(r=>setTimeout(r,100));
   if(image.src===original||image.hidden)throw Error('RGB切换失败');
   d.close();
   state.query='';document.querySelector('#search').value='';state.filters.orientation='横向';
   await refresh();await changeView('cards');await changeView('gallery');
   if(state.filters.orientation!=='横向'||document.querySelector('[data-gallery-filter="orientation"]').value!=='横向')throw Error('画廊筛选记忆失败');
   return {export:result.folder};
 }"""),
 ('voice-gains-languages', """async()=>{
   await changeView('heroes');await showCard('EDR_000');await cardTab('voices');
   const locales=[...document.querySelector('#voice-locale').options].map(x=>state.status.locales.find(l=>l.code===x.value));
   let missing=false;for(const l of locales){if(!l.audioInstalled)missing=true;else if(missing)throw Error('已安装语言未置顶');}
   for(const [key,value] of [['paired_gain_db',-8],['general_gain_db',3]]){
     const input=document.querySelector(`[data-gain="${key}"]`);input.value=value;await input.onchange();
   }
   const settings=(await api('status')).settings;
   if(settings.paired_gain_db!==-8||settings.general_gain_db!==3)throw Error('音量偏移未保存');
   state.pairedAudio=true;state.generalAudio=true;
   const voice=state.voiceItems.find(x=>x.kind==='voice'&&x.group==='play');
   await playAsset(voice.id,true);await new Promise(r=>setTimeout(r,300));
   if(audio.paused||!audio.duration)throw Error('实际配套试听失败');
   const first=currentAudio.samples[0].path;
   const input=document.querySelector('[data-gain="paired_gain_db"]');input.value=-12;await input.onchange();
   await playAsset(voice.id);await new Promise(r=>setTimeout(r,300));
   if(currentAudio.samples[0].path===first)throw Error('新偏移复用了旧混音');
   const duration=audio.duration;stopPlayback();
   return {duration,paired:settings.paired_gain_db,general:settings.general_gain_db,installed:locales.filter(l=>l.audioInstalled).map(l=>l.code)};
 }"""),
 ('cancel-old-image', """async()=>{
   await changeView('gallery');state.query='';document.querySelector('#search').value='';await refresh();
   const request=document.querySelector('[data-gallery-open]').onclick();
   await new Promise(r=>setTimeout(r,0));
   document.querySelector('.gallery-viewer').close();await changeView('cards');await request;
   await new Promise(r=>setTimeout(r,100));
   if(document.querySelector('.gallery-viewer'))throw Error('关闭后出现旧大图');
   return {cancelled:true};
 }"""),
]


if __name__ == '__main__':
    mp.freeze_support()
    job = own_process_tree()
    output = Path('.cache/qa-15').resolve()
    output.mkdir(parents=True, exist_ok=True)
    work = output / 'workspace'
    service = Service(work)
    service.save_settings(game_path=r'F:\Games\Hearthstone', online_transcripts=False,
                          speech_recognition=False, auto_check_updates=False,
                          index_guide_seen=True, sync_voice_locale=True,
                          show_other_voice_locales=False)
    app = QApplication([])
    window = Window(work)
    window.show()
    window.raise_()
    window.activateWindow()
    engine = 'native' if window.native_browser else 'qt'
    user=ctypes.windll.user32
    original=wt.POINT()
    user.GetCursorPos(ctypes.byref(original))
    index = -1
    results = []
    failed = False
    busy = False
    deadline = time.monotonic() + 35

    def finish(error=None):
        global failed
        failed = bool(error)
        timer.stop()
        if error:
            results.append({'error': error})
            print('FAIL', error, flush=True)
        (output / f'{engine}.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), 'utf8')
        user.SetCursorPos(original.x, original.y)
        window.close()

    def advance():
        global index, deadline
        index += 1
        deadline = time.monotonic() + 150
        if index == len(STEPS):
            finish()
            return
        print('START', engine, STEPS[index][0], flush=True)
        window.page.runJavaScript('window.__qa15=null;(' + STEPS[index][1] +
            ')().then(result=>window.__qa15={result}).catch(e=>window.__qa15={error:e.stack})')

    def drag(result):
        """真实拖动 120 个逻辑像素；核对 HWND 防止向其他软件发输入。"""
        timer.stop()
        handle = int(window.winId())
        user.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
        user.WindowFromPoint.argtypes = [wt.POINT]
        user.WindowFromPoint.restype = wt.HWND
        user.GetAncestor.argtypes = [wt.HWND, wt.UINT]
        user.GetAncestor.restype = wt.HWND
        window.raise_()
        window.activateWindow()
        dpr = window.devicePixelRatioF()
        # Qt page zoom 已在 viewport 坐标中体现，但 QWebEngine 返回的 clientX
        # 是缩放前值；原生 CSS zoom 的 getBoundingClientRect 则已乘倍率。
        page_scale = 1 if window.native_browser else window.page.zoomFactor()
        def move(step):
            point = wt.POINT(round((result['x'] * page_scale - 150 * step / 12) * dpr),
                             round(result['y'] * page_scale * dpr))
            user.ClientToScreen(handle, ctypes.byref(point))
            if user.GetAncestor(user.WindowFromPoint(point), 2) != handle:
                finish('测试窗口被遮挡，停止发送鼠标输入')
                return
            user.SetCursorPos(point.x, point.y)
            if step == 0:
                user.mouse_event(0x0002, 0, 0, 0, 0)
            elif step == 12:
                user.mouse_event(0x0004, 0, 0, 0, 0)
        for step in range(13):
            QTimer.singleShot(150 + step * 30, lambda step=step: move(step) if not failed else None)
        def done():
            if failed:
                return
            advance()
            timer.start()
        QTimer.singleShot(850, done)

    def receive(encoded):
        global busy
        busy = False
        if not encoded:
            return
        data = json.loads(encoded)
        if data.get('error'):
            finish(data['error'])
            return
        window.page.runJavaScript('window.__qa15=null')
        results.append({'stage':STEPS[index][0], **data})
        print('PASS', STEPS[index][0], data['result'], flush=True)
        window.grab().save(str(output / f'{engine}-{STEPS[index][0]}.png'))
        if STEPS[index][0]=='viewer':
            drag(data['result'])
        else:
            advance()

    def poll():
        global busy
        if time.monotonic() > deadline:
            timer.stop()
            window.grab().save(str(output / f'{engine}-timeout.png'))
            window.page.runJavaScript("JSON.stringify({ready:!!window.pengpeng,toast:document.querySelector('#toast')?.textContent,body:document.body.innerText.slice(-2000)})",lambda v:print('STATE',v,flush=True))
            QTimer.singleShot(500,lambda:finish('等待界面超时'))
        elif busy:
            return
        elif index < 0:
            window.page.runJavaScript('!!window.pengpeng?.state.status?.ready', lambda ready: advance() if ready and index < 0 else None)
        else:
            busy = True
            window.page.runJavaScript('window.__qa15?JSON.stringify(__qa15):null', receive)

    timer = QTimer()
    timer.timeout.connect(poll)
    timer.start(250)
    app.exec()
    sys.exit(1 if failed else 0)
