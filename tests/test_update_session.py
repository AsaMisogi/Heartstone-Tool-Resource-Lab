"""更新入口契约：不依赖网络、Qt 或游戏目录，测试每一次需要用户确认的状态切换。"""
from threading import Event
from time import monotonic, sleep

import pytest

from pengpeng.service import Service
from pengpeng.update_session import UpdateSession


class FakeUpdater:
    def __init__(self):
        self.kind = 'patch'
        self.downloads = []
        self.fail_launch = False
        self.cleanup = Event()

    def check(self, source):
        return {'available': True, 'latest': 'v1.0.0', 'kind': self.kind,
                'source': source, 'bytes': 123 if self.kind == 'patch' else 456}

    def prepare(self, progress):
        self.downloads.append(self.kind)
        progress(23, 123)
        if self.kind == 'patch':
            self.kind = 'full'
            return {**self.check('mirror'), 'ready': False}
        return {**self.check('mirror'), 'ready': True}

    def launch(self, workspace):
        if self.fail_launch:
            raise OSError('更新助手未启动')

    def discard(self):
        self.cleanup.set()


def finish(session):
    messages = []
    deadline = monotonic() + 3
    while session.future is not None:
        handoff = session.poll(messages.append)
        assert monotonic() < deadline
        sleep(.001)
    return messages, handoff


def test_manual_full_consent_and_restart(tmp_path):
    engine = FakeUpdater()
    session = UpdateSession(engine, tmp_path)
    version = {'latest': 'v1.0.0'}
    try:
        session.request(1, 'check_updates', {'source': 'mirror'})
        with pytest.raises(ValueError, match='正在进行'):
            session.request(2, 'check_updates', {})
        messages, handoff = finish(session)
        offer = messages[-1]['result']
        assert (offer['source'], offer['size']) == ('mirror', 123) and not handoff
        with pytest.raises(ValueError, match='重新检查'):
            session.request(3, 'download_update', {'latest': 'v0.9.0', 'kind': 'patch'})
        session.request(4, 'download_update', {**version, 'kind': 'patch'})
        messages, _ = finish(session)
        assert messages[0] == {'event': 'update_progress', 'request_id': 4, 'done': 23, 'total': 123}
        assert messages[-1]['result']['size'] == 456 and engine.downloads == ['patch']
        with pytest.raises(ValueError, match='校验'):
            session.request(5, 'install_update', version)
        with pytest.raises(ValueError, match='确认'):
            session.request(6, 'download_update', {**version, 'kind': 'patch'})
        session.request(7, 'download_update', {**version, 'kind': 'full'})
        assert finish(session)[0][-1]['result']['ready']
        engine.fail_launch = True
        session.request(8, 'install_update', version)
        assert finish(session) == ([{'id': 8, 'error': '更新助手未启动'}], False)
        engine.fail_launch = False
        session.request(9, 'install_update', version)
        assert finish(session)[1]
    finally:
        session.close()
    assert not engine.cleanup.is_set()  # 暂存已交给助手，旧进程不能收走它。


def test_close_cancels_active_transfer_then_discards(tmp_path):
    entered, release = Event(), Event()
    engine = FakeUpdater()

    def transfer(progress):
        entered.set()
        assert release.wait(3)
        progress(1, 2)
        pytest.fail('关闭后仍在下载')

    engine.prepare = transfer
    session = UpdateSession(engine, tmp_path)
    session.request(1, 'check_updates', {})
    finish(session)
    session.request(2, 'download_update', {'latest': 'v1.0.0', 'kind': 'patch'})
    assert entered.wait(3)
    session.close()
    release.set()
    assert engine.cleanup.wait(3)
    assert isinstance(session.future.exception(), InterruptedError)


def test_source_choice_persists_but_arbitrary_urls_are_not_sources(tmp_path):
    service = Service(tmp_path)
    assert service.settings['update_source'] == 'auto'
    service.save_settings(update_source='github', auto_check_updates=False)
    assert Service(tmp_path).settings['update_source'] == 'github'
    with pytest.raises(ValueError, match='镜像'):
        service.save_settings(update_source='https://example.com')


def test_failed_write_keeps_last_saved_source(tmp_path, monkeypatch):
    from pathlib import Path
    service = Service(tmp_path)
    def deny_replace(*_):
        raise PermissionError('目录只读')
    monkeypatch.setattr(Path, 'replace', deny_replace)
    with pytest.raises(PermissionError):
        service.save_settings(update_source='mirror')
    assert service.settings['update_source'] == Service(tmp_path).settings['update_source'] == 'auto'
