"""发行包与客户端共用的格式：只管理程序资产，不接触 EXE 旁边的工作区。"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess

from .updates import version_tuple

PRODUCT = 'pengpeng/windows-x64/1'
EXE = '砰砰解析台.exe'
PREFIX = '砰砰解析台/'
MANAGED = frozenset(('_internal', EXE, '使用说明.txt', '更新说明.md', 'LICENSE',
                     'THIRD_PARTY_NOTICES.md', 'requirements.lock', 'PYTHON_LICENSE.txt',
                     'VERSION.txt', 'SHA256SUMS.txt', 'ENCYCLOPEDIA.md', 'GALLERY.md',
                     'LANGUAGES.md', 'PERFORMANCE.md', 'SCROLLING_AND_AUDIO.md'))
CHUNK = 1024 * 1024
BUNDLE = Path(__file__).resolve().parent
CERT = BUNDLE / 'update-signer.cer'


def validate_name(name):
    """连同 Windows 的盘符、备用数据流、尾部点/空格别名一起拒绝。"""
    parts = name.split('/')
    if (not parts or parts[0] not in MANAGED or (len(parts) > 1) != (parts[0] == '_internal')
            or any(not p or p in ('.', '..') or p[-1] in ' .' or PureWindowsPath(p).is_reserved()
                   or re.search(r'[<>:"\\|?*\x00-\x1f]', p) for p in parts)):
        raise ValueError(f'不是受管理的发行文件：{name}')
    return name


def members(archive):
    """仅接受项目的固定目录布局；避免 ZIP 路径或重复名字覆盖其他文件。"""
    entries = {}
    seen = set()
    for item in archive.infolist():
        if item.is_dir():
            continue
        if not item.filename.startswith(PREFIX):
            raise ValueError(f'ZIP 顶层目录应为 {PREFIX}')
        name = validate_name(item.filename[len(PREFIX):])
        if name.casefold() in seen:
            raise ValueError(f'ZIP 文件名重复：{name}')
        entries[name] = item
        seen.add(name.casefold())
    return entries


def file_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def asset_name(target, base=None):
    return (f'PengPengWorkbench-v{base}-to-v{target}.zip' if base
            else f'PengPengWorkbench-v{target}-windows-x64.zip')


def ps_executable():
    return str(Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe')


def ps_environment():
    # 由 PowerShell 7 启动开发版时，它的模块目录不能用于 Windows PowerShell 5.1。
    # 只让子进程按自己的版本重建默认模块路径，不改用户环境。
    return {k: v for k, v in os.environ.items() if k.upper() != 'PSMODULEPATH'}


def signature(payload, cert, sign=False, sig=b''):
    """签名使用 Windows 当前用户证书存储；验签只读取随程序安装的公钥。"""
    data = base64.b64encode(payload) + b'\n' + base64.b64encode(sig) + b'\n'
    proc = subprocess.run([ps_executable(), '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
                           'Bypass', '-File', str(BUNDLE / 'update-signature.ps1'),
                           str(cert), 'sign' if sign else 'verify'], input=data, capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW, timeout=30, env=ps_environment())
    if proc.returncode:
        raise ValueError('当前用户没有对应的发行签名私钥' if sign else '更新清单的发行签名无效')
    return proc.stdout.strip() if sign else None


def read_manifest(raw, cert):
    """先验证原始字节的签名，再从已认证的清单中选择文件和附件。"""
    try:
        wrapper = json.loads(raw)
        payload = base64.b64decode(wrapper['payload'], validate=True)
        sig = base64.b64decode(wrapper['signature'], validate=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('更新清单格式不正确') from exc
    signature(payload, cert, sig=sig)
    m = json.loads(payload)
    if m['product'] != PRODUCT:
        raise ValueError('更新不适用于 Windows x64 砰砰解析台')
    target = m['version']
    version_tuple(target)
    if not re.fullmatch(r'\d+\.\d+\.\d+', target):
        raise ValueError('更新版本无效')
    files = m['files']
    if not ({EXE, 'VERSION.txt', 'SHA256SUMS.txt'} <= files.keys()
            and any(k.startswith('_internal/') for k in files)):
        raise ValueError('更新缺少必要的程序文件')
    if len({p.casefold() for p in files}) != len(files):
        raise ValueError('发行文件名重复')
    for p, digest in files.items():
        validate_name(p)
        if not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('发行文件摘要无效')
    for base, asset in [(None, m['full']), *m['patches'].items()]:
        if base is not None and version_tuple(base) >= version_tuple(target):
            raise ValueError('补丁起止版本无效')
        if (asset['name'] != asset_name(target, base) or type(asset['size']) is not int
                or asset['size'] <= 0 or not re.fullmatch('[a-f0-9]{64}', asset['sha256'])):
            raise ValueError('更新附件信息无效')
    return m
