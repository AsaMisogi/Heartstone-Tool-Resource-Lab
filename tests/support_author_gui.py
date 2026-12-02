"""使用真实 Qt 浏览器验证侧栏赞赏码与 Esc；不连游戏，也不打开支付链接。"""
import sys
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication


def main():
    app = QApplication([])
    view = QWebEngineView()
    view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    root = Path(__file__).resolve().parents[1]
    output = root / '.cache' / 'qa-support-author'
    output.mkdir(parents=True, exist_ok=True)

    def js(code):
        result = []
        view.page().runJavaScript(code, result.append)
        for _ in range(150):
            if result:
                return result[0]
            QTest.qWait(20)
        raise RuntimeError('等待浏览器响应超时')

    view.resize(1120, 780)
    view.show()
    loaded = QEventLoop()
    view.loadFinished.connect(loaded.quit)
    view.load(QUrl.fromLocalFile(str(root / 'pengpeng/web/index.html')))
    QTimer.singleShot(10000, loaded.quit)
    loaded.exec()
    for width, height in [(1120, 780), (780, 490)]:
        view.resize(width, height)
        QTest.qWait(150)
        assert js("""(() => {
          const b = $('#support-author'), r = b.getBoundingClientRect();
          return r.height > 0 && r.top >= $('.sidebar nav').getBoundingClientRect().bottom
            && r.bottom <= innerHeight && r.right <= $('.sidebar').getBoundingClientRect().right;
        })()"""), '侧栏按钮不可见或遮挡导航'
        js("$('#support-author').focus(); $('#support-author').click()")
        for _ in range(100):
            if js("$('#support-dialog img').naturalWidth === 1207"): break
            QTest.qWait(25)
        assert js("""(() => {
          const dialog = $('#support-dialog'), image = dialog.querySelector('img'), box = image.getBoundingClientRect();
          return dialog.open && image.naturalWidth === 1207 && image.naturalHeight === 1084
            && Math.abs(box.width/box.height-1207/1084)<.01 && box.width>=240
            && box.bottom <= innerHeight && box.right <= innerWidth;
        })()"""), '二维码未等比完整显示'
        QTest.qWait(260)
        view.grab().save(str(output / f'{width}x{height}.png'))
        if width == 1120:
            js("$('#support-dialog button').click()")
        else:
            QTest.keyClick(view.focusProxy(), Qt.Key.Key_Escape)
        QTest.qWait(100)
        assert js("!$('#support-dialog').open && document.activeElement.id === 'support-author'"), '关闭及焦点恢复失败'
        print(f'{width}x{height} OK')
    view.close()
    app.processEvents()


if __name__ == '__main__':
    sys.exit(main())
