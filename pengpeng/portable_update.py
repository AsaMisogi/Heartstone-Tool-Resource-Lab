"""从正式 Release 准备便携版更新；网络、下载和校验均由调用方放在后台线程。"""
from __future__ import annotations

import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from .portable_update_format import (BUNDLE, CERT, CHUNK, EXE, MANAGED, members, ps_environment, ps_executable,
                                     read_manifest)
from .updates import REPOSITORY, RELEASES_URL, version_tuple

PROXY = 'https://gh-proxy.org/'
API = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
STAGE_PREFIX = '.pengpeng-update-'
LABEL = {'mirror': '国内镜像', 'github': 'GitHub'}


def portable_root():
    """源码工作区可检查版本，但不能当作免安装包被替换。"""
    if sys.platform == 'win32' and getattr(sys, 'frozen', False):
        exe = Path(sys.executable).resolve()
        if exe.name == EXE and (exe.parent / '_internal').is_dir():
            return exe.parent
    return None


def acknowledge_startup():
    """只有新 EXE 已显示主窗口，才确认此次安装。助手不能把创建进程当作成功。"""
    marker = os.environ.pop('PENGPENG_UPDATE_RECEIPT', '')
    root = portable_root()
    if marker and root:
        path = Path(marker)
        if (path.is_absolute() and path.parent.parent.resolve() == root
                and path.parent.name.startswith(STAGE_PREFIX) and path.name == 'started'):
            path.write_text('ok', encoding='ascii')


class BaselineMismatch(Exception):
    """本地可复用文件与目标签名不匹配；改报完整包大小，不自动下载。"""


class TransferError(ValueError):
    """当前线路未返回可验证的发布内容；自动模式可以改用另一线路。"""


def _fetch(url, route):
    request = Request((PROXY if route == 'mirror' else '') + url, headers={
        'User-Agent': 'PengPengWorkbench-Update', 'Accept': 'application/octet-stream' if
        not url.startswith('https://api.github.com/') else 'application/vnd.github+json'})
    return urlopen(request, timeout=12)


def _small(url, route, limit):
    with _fetch(url, route) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('版本信息超出大小限制')
    return data


def _routes(choice):
    if choice == 'auto':
        return ('mirror', 'github')
    if choice not in LABEL:
        raise ValueError('更新来源无效')
    return (choice,)


class PortableUpdater:
    def __init__(self, root, current, *, cert=CERT):
        self.root = Path(root).resolve() if root else None
        self.current = current
        self.cert = Path(cert)
        self.stage = self.manifest = None
        self.offer = {}

    def discard(self):
        """只丢弃本实例尚未交给助手的临时文件；不用通配符清理历史备份。"""
        if self.stage:
            shutil.rmtree(self.stage)
            self.stage = None

    def _valid_install(self):
        """冻结版需要能核对 EXE 版本与所在目录，缺少标记的散装副本只能手动更新。"""
        if not self.root:
            return False
        try:
            with (self.root / 'VERSION.txt').open(encoding='utf-8-sig') as stream:
                return stream.readline(256).rstrip('\r\n') == '砰砰解析台 ' + self.current
        except (OSError, UnicodeError):
            return False

    def _manual_install(self, offer):
        return {**offer, 'ready': False, 'kind': 'manual', 'bytes': 0,
                'message': '安装目录的 VERSION.txt 缺失或与程序不符，请将正式完整包解压到新目录'}

    def _check_route(self, route):
        # GitHub 的旧 Release 没有签名清单，仍可显示原有的正式发布页。
        try:
            data = json.loads(_small(API, route, 2 * CHUNK))
        except HTTPError as exc:
            if exc.code in (403, 429):
                # 下载公开 Release 附件不占匿名 API 配额。仍用当前线路及内置公钥，
                # 只认签名里的版本；既不绕过手动选源，也不把“请求受限”误报为最新版。
                reason = f'GitHub 版本接口受限（HTTP {exc.code}）'
                if not self.cert.is_file():
                    raise ValueError(f'{reason}，本构建没有发行公钥，无法验证最新清单') from exc
                try:
                    raw = _small(f'{RELEASES_URL}/latest/download/update.json', route, 4 * CHUNK)
                    manifest = read_manifest(raw, self.cert)
                except (OSError, HTTPException, ValueError, TypeError, KeyError) as err:
                    raise ValueError(f'{reason}，未能取得有效的最新签名清单：{err}') from err
                return self._release_offer('v' + manifest['version'], route, True, manifest)
            if exc.code != 404 or route != 'github':
                raise
            return {'available': False, 'current': self.current, 'kind': 'none', 'source': route,
                    'bytes': 0, 'message': '仓库尚未发布稳定版本'}
        if not isinstance(data, dict) or data.get('draft') or data.get('prerelease'):
            raise ValueError('未取得有效的正式发布')
        has_manifest = any(a.get('name') == 'update.json' for a in data.get('assets', []))
        return self._release_offer(data['tag_name'], route, has_manifest)

    def _release_offer(self, tag, route, has_manifest, manifest=None):
        """两个查询入口共用版本比较和报价规则。只给可更新的便携版保存安装清单。"""
        available = version_tuple(tag) > version_tuple(self.current)
        offer = {'available': available, 'current': self.current, 'latest': tag, 'source': route,
                 'url': f'{RELEASES_URL}/tag/{tag}', 'bytes': 0, 'kind': 'none', 'ready': False,
                 'message': f'没有比当前 v{self.current} 更新的正式版本'}
        if not available:
            return offer
        offer.update(kind='manual', message='发现新版，可前往正式发布页下载')
        if self.root is not None and not self._valid_install():
            return self._manual_install(offer)
        if self.root is None or not has_manifest:
            return offer
        if not self.cert.is_file():
            offer['message'] = '本构建未配置发行公钥，请从正式发布页手动更新'
            return offer
        if manifest is None:
            raw = _small(f'{RELEASES_URL}/download/{tag}/update.json', route, 4 * CHUNK)
            manifest = read_manifest(raw, self.cert)
        if manifest['version'] != tag.removeprefix('v'):
            raise ValueError('签名清单与正式发布版本不一致')
        self.manifest = manifest
        patch = manifest['patches'].get(self.current)
        offer.update(kind='patch' if patch else 'full', bytes=(patch or manifest['full'])['size'],
                     message='只下载有变动的程序文件' if patch else '此版本没有适用的增量包，可下载完整包')
        return offer

    def check(self, source='auto'):
        self.discard()
        self.offer, self.manifest, self.choice = {}, None, source
        errors = []
        for route in _routes(source):
            try:
                self.offer = self._check_route(route)
                return self.offer.copy()
            except (OSError, HTTPException, ValueError, TypeError, KeyError) as exc:
                errors.append(f'{LABEL[route]}：{exc}')
        raise ValueError('检查更新失败；' + '；'.join(errors))

    def _download(self, dest, asset, progress):
        url = f"{RELEASES_URL}/download/{self.offer['latest']}/{asset['name']}"
        errors = []
        for route in _routes(self.choice):
            digest, count = hashlib.sha256(), 0
            try:
                # 文件写入或磁盘空间错误应原样报告，不应为此重下另一路。
                with dest.open('wb') as out:
                    try:
                        response = _fetch(url, route)
                    except (OSError, HTTPException) as exc:
                        raise TransferError(str(exc)) from exc
                    with response:
                        while True:
                            try:
                                block = response.read(CHUNK)
                            except (OSError, HTTPException) as exc:
                                raise TransferError(str(exc)) from exc
                            if not block:
                                break
                            count += len(block)
                            if count > asset['size']:
                                raise TransferError('附件大于签名清单标注的大小')
                            digest.update(block)
                            out.write(block)
                            progress(count, asset['size'])
                if count != asset['size'] or digest.hexdigest() != asset['sha256']:
                    raise TransferError('附件不完整或校验失败')
                return route
            except TransferError as exc:
                errors.append(f'{LABEL[route]}：{exc}')
        raise ValueError('下载更新失败；' + '；'.join(errors))

    def _assemble(self, archive, stage, patch, progress):
        files = self.manifest['files']
        entries = members(archive)
        if not entries.keys() <= files.keys() or (not patch and entries.keys() != files.keys()):
            raise ValueError('附件内容与发行清单不一致')
        next_dir = stage / 'next'
        for name, expected in files.items():
            progress(0, 0)  # 下载已完成，磁盘校验继续响应取消。
            dest = next_dir / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if name in entries:
                with archive.open(entries[name]) as src, dest.open('xb') as out:
                    actual = _copy_digest(src, out, progress)
            else:
                local = self.root / name
                if not local.is_file() or local.resolve() != local:
                    raise BaselineMismatch()
                # 同卷优先硬链接；FAT/exFAT 等不支持硬链接时复制。两种情况都验真实字节。
                try:
                    os.link(local, dest)
                except OSError:
                    with local.open('rb') as src, dest.open('xb') as out:
                        actual = _copy_digest(src, out, progress)
                else:
                    with dest.open('rb') as src:
                        actual = _copy_digest(src, None, progress)
            if actual != expected:
                if name not in entries:
                    raise BaselineMismatch()
                raise ValueError(f'更新文件校验失败：{name}')
        first = (next_dir / 'VERSION.txt').read_text('utf-8-sig').splitlines()[0]
        if first != '砰砰解析台 ' + self.manifest['version']:
            raise ValueError('包内版本标记与签名清单不一致')

    def prepare(self, progress=None):
        if not self.root or not self.manifest or self.offer.get('kind') not in ('patch', 'full'):
            raise ValueError('请先检查可安装的新版本')
        self.discard()
        self.offer['ready'] = False
        if not self._valid_install():
            self.offer = self._manual_install(self.offer)
            return self.offer.copy()
        patch = self.offer['kind'] == 'patch'
        asset = self.manifest['patches'][self.current] if patch else self.manifest['full']
        progress = progress or (lambda done, total: None)
        self.stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=self.root))
        try:
            bundle = self.stage / 'download.zip'
            route = self._download(bundle, asset, progress)
            with ZipFile(bundle) as archive:
                self._assemble(archive, self.stage, patch, progress)
            bundle.unlink()
            self.offer.update(ready=True, source=route, message='校验完成，可以重启并更新')
        except BaselineMismatch:
            self.discard()
            self.offer.update(kind='full', bytes=self.manifest['full']['size'],
                              message='本机部分程序文件与基线不同，请确认是否改下完整包')
        except BaseException:
            self.discard()
            raise
        return self.offer.copy()

    def launch(self, workspace):
        """拿到助手持有安装锁的回执后才让宿主退出，避免启动失败却先关闭旧客户端。"""
        if not self.stage or not self.offer.get('ready'):
            raise ValueError('请先准备更新')
        if not self._valid_install():
            raise ValueError('安装目录的 VERSION.txt 缺失或已改变。请重新检查更新。')
        workspace = Path(workspace).resolve()
        if workspace.is_relative_to(self.root / '_internal') or workspace.is_relative_to(self.stage):
            raise ValueError('工作区位于待替换的程序目录内，请先移出再更新')
        stage = self.stage
        helper = stage / 'switch.ps1'
        shutil.copyfile(BUNDLE / 'update-switch.ps1', helper)
        # 仅由本地代码生成替换对象、启动参数与 PID；发布清单不能提供可执行命令。
        plan = {'base': self.current, 'managed': sorted(MANAGED),
                'arguments': subprocess.list2cmdline(['--workspace', str(workspace)])}
        (stage / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False), 'utf-8')
        waiting = stage / 'waiting'
        waiting.unlink(missing_ok=True)
        creation = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_BREAKAWAY_FROM_JOB
        with (stage / 'helper.log').open('wb') as logfile:
            process = subprocess.Popen([ps_executable(), '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
                                        'Bypass', '-File', str(helper), str(stage), str(os.getpid())],
                                       cwd=stage, stdin=subprocess.DEVNULL, stdout=logfile,
                                       stderr=logfile, creationflags=creation, env=ps_environment())
        deadline = time.monotonic() + 10
        while not waiting.exists():
            if process.poll() is not None or time.monotonic() >= deadline:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
                log = stage / 'update-error.txt'
                reason = log.read_text('utf-8-sig') if log.is_file() else '助手没有确认就绪'
                raise ValueError(f'无法启动更新助手：{reason}。请查看 {stage} 中的日志。')
            time.sleep(0.05)
        self.stage = None  # 助手接管；普通退出不能再删除此目录。


def _copy_digest(stream, out, progress):
    digest = hashlib.sha256()
    while block := stream.read(CHUNK):
        digest.update(block)
        if out is not None:
            out.write(block)
        progress(0, 0)
    return digest.hexdigest()
