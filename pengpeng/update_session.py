"""桌面端更新会话：网络和文件操作在后台串行执行；只有宿主能决定关闭窗口。"""
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, SimpleQueue
from threading import Event
from time import monotonic


UPDATE_METHODS = ('check_updates', 'download_update', 'install_update')


class UpdateSession:
    """在两种浏览器宿主之间共用同一份报价、下载结果和用户确认。

    页面只回传显示过的版本与包类型，不能指定下载地址、安装路径或启动命令。
    外部检查和下载不占用 Qt 线程，也不必等炉石解析进程空闲。
    """

    def __init__(self, updater, workspace):
        self.updater = updater
        self.workspace = workspace
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='portable-update')
        self.closed = Event()
        self.messages = SimpleQueue()
        self.future = None
        self.method = self.identity = None
        self.offer = {}
        self.handed_off = False

    @property
    def restarting(self):
        return self.handed_off or (self.method == 'install_update' and self.future is not None)

    def request(self, identity, method, params):
        """在界面线程调用；拒绝过期报价和连点，不排队重复安装。"""
        if self.closed.is_set() or self.handed_off:
            raise ValueError('程序即将退出')
        if self.future is not None:
            raise ValueError('更新操作正在进行，请稍候')
        if method == 'check_updates':
            source = params.get('source', 'auto')
            if source not in ('auto', 'mirror', 'github'):
                raise ValueError('请选择有效的更新来源')
            self.offer = {}
            job, args = self.updater.check, (source,)
        elif method in ('download_update', 'install_update'):
            if not self.offer.get('available') or params.get('latest') != self.offer.get('latest'):
                raise ValueError('更新版本已变化，请重新检查')
            if method == 'download_update':
                if (self.offer.get('ready') or self.offer.get('kind') not in ('patch', 'full')
                        or params.get('kind') != self.offer['kind']):
                    raise ValueError('请先确认当前版本的下载方式')
                job, args = self.updater.prepare, (self._progress(identity),)
            else:
                if not self.offer.get('ready'):
                    raise ValueError('请先下载并校验更新')
                job, args = self.updater.launch, (self.workspace,)
        else:
            raise ValueError('未知更新操作')
        self.method, self.identity = method, identity
        self.future = self.executor.submit(job, *args)

    def _progress(self, identity):
        # 网络分块可以非常密集；界面只需要每秒约八次进度和最后一次完成通知。
        last = 0.0

        def report(done, total):
            nonlocal last
            if self.closed.is_set():
                raise InterruptedError('窗口已关闭，取消下载')
            now = monotonic()
            if now - last >= 0.12 or (total > 0 and done == total):
                self.messages.put({'event': 'update_progress', 'request_id': identity,
                                   'done': done, 'total': total})
                last = now
        return report

    def poll(self, emit):
        """从 Qt 轮询器取走结果；返回 True 表示助手已经接管，窗口可以正常关闭。"""
        while True:
            try:
                emit(self.messages.get_nowait())
            except Empty:
                break
        if self.future is None or not self.future.done():
            return False
        future, self.future = self.future, None
        try:
            result = future.result()
            if self.method == 'install_update':
                self.handed_off = True
                result = {'message': '正在重启并更新'}
            else:
                self.offer = dict(result)
                result = {**self.offer, 'size': self.offer.get('bytes', 0)}
            emit({'id': self.identity, 'result': result})
        except Exception as exc:
            # 错误保留在发出请求的控件。失败的启动或下载不会导致窗口关闭。
            emit({'id': self.identity, 'error': str(exc) or type(exc).__name__})
        return self.handed_off

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        # 不在 GUI 线程递归删除暂存，也不与 prepare 同时清理。助手接手后的
        # 暂存由它管理；launch 与 close 紧邻时，updater.discard 也遵守此约定。
        if not self.handed_off:
            self.executor.submit(self.updater.discard)
        self.executor.shutdown(wait=False)
