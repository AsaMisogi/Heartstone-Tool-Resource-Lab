"""在隔离目录演练：临时签名、真实 ZIP、实际 Windows 助手、重启确认与失败回退。

夹具 EXE 只记录本次启动的工作区和回执，不运行 Qt 或解析炉石。使用临时 QA
证书，结束时仅删除这枚测试私钥，不读取或修改正式发行身份。
"""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pengpeng.portable_update as u
from pengpeng.portable_update_format import EXE, PREFIX, file_digest, ps_executable, ps_environment
from tools.make_update import make


def powershell(*args):
    return subprocess.run([ps_executable(), '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
                           'Bypass', *map(str, args)], check=True, env=ps_environment())


def compile_fixture(folder):
    # 这是单用途的 GUI 替身：读写与实际宿主同样的 --workspace 参数、启动回执。
    source = folder / 'Probe.cs'
    exe = folder / 'Probe.exe'
    source.write_text("""using System;
using System.IO;
public class Probe {
    public static int Main(string[] args) {
        var root = AppDomain.CurrentDomain.BaseDirectory;
        if (args.Length != 2 || args[0] != "--workspace") return 3;
        string record = Environment.GetEnvironmentVariable("PENGPENG_UPDATE_RECEIPT");
        if (File.Exists(Path.Combine(root, "_internal", "fail-start"))) return 4;
        File.AppendAllText(Path.Combine(args[1], "launch.txt"), File.ReadAllLines(Path.Combine(root, "VERSION.txt"))[0] + "\\n");
        if (!String.IsNullOrEmpty(record)) File.WriteAllText(record, "ok");
        return 0;
    }
}""", 'ascii')
    compile_app = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    subprocess.run([compile_app, '/nologo', '/target:exe', '/out:' + str(exe), source], check=True)
    return exe


def bundle(folder, version, exe, cert, fails=False):
    runtime = folder / '_internal/pengpeng'
    runtime.mkdir(parents=True)
    shutil.copy2(cert, runtime / 'update-signer.cer')
    # 使用不可压缩的公共夹具文件，让“只下载改动”在大小上也可核对。
    shutil.copyfile(cert.parent / 'shared.bin', runtime / 'unchanged.bin')
    shutil.copy2(exe, folder / EXE)
    (folder / 'VERSION.txt').write_text('砰砰解析台 ' + version + '\n', 'utf-8')
    (runtime / ('old.txt' if version == '1.0.0' else 'new.txt')).write_text(version, 'ascii')
    if fails:
        (folder / '_internal/fail-start').touch()
    records = [f'{file_digest(p)}  {p.relative_to(folder).as_posix()}\n'
               for p in sorted(folder.rglob('*')) if p.is_file()]
    (folder / 'SHA256SUMS.txt').write_text(''.join(records), 'utf-8')


def drive(folder):
    """单独进程扮演旧宿主；助手确认已在等待后，自然退出，释放自己的 Job。"""
    from pengpeng.app import own_process_tree
    job = own_process_tree()
    if not job:
        raise RuntimeError('Windows Job 未启用，不能验证助手脱离行为')
    old = folder / '旧 安装'
    out = folder / 'attachments'
    cert = folder.parent / 'update-signer.cer'
    def local_release(url, route):
        if url == u.API:
            return io.BytesIO(b'{"tag_name":"v1.1.0","assets":[{"name":"update.json"}]}')
        return (out / url.rsplit('/', 1)[-1]).open('rb')
    u._fetch = local_release
    os.environ['PENGPENG_UPDATE_QA_NO_DIALOG'] = '1'
    client = u.PortableUpdater(old, '1.0.0', cert=cert)
    assert client.check('mirror')['kind'] == 'patch'
    assert client.prepare()['ready']
    client.launch(old / 'workspace')
    client.discard()  # 退出清理不能删除助手已接管的暂存。


def run_case(folder, cert, exe, fail):
    folder.mkdir()
    old, new = folder / '旧 安装', folder / '新 包'
    bundle(old, '1.0.0', exe, cert)
    bundle(new, '1.1.0', exe, cert, fail)
    base = folder / 'base.zip'
    with ZipFile(base, 'w') as z:
        for p in old.rglob('*'):
            if p.is_file():
                z.write(p, PREFIX + p.relative_to(old).as_posix())
    m = make(new, folder / 'attachments', base=base, cert=cert)
    (old / 'workspace').mkdir()
    (old / 'workspace/keep').write_text('keep', 'ascii')
    subprocess.run([sys.executable, '-X', 'utf8', __file__, '--drive', str(folder)], check=True)
    stage, = old.glob('.pengpeng-update-*')
    # 查看助手最终结果，不以 Popen 返回来声称“更新完成”。
    deadline = time.monotonic() + 30
    marker = stage / ('update-error.txt' if fail else 'started')
    journal = old / 'workspace/launch.txt'
    while not (marker.is_file() and journal.is_file()) and time.monotonic() < deadline:
        time.sleep(.1)
    if not marker.exists() or not journal.exists():
        raise RuntimeError('助手未完成；请查看 ' + str(stage))
    expected_version = '1.0.0' if fail else '1.1.0'
    assert (old / 'VERSION.txt').read_text('utf-8').splitlines()[0] == '砰砰解析台 ' + expected_version
    assert journal.read_text('utf-8').splitlines() == ['砰砰解析台 ' + expected_version]
    assert (old / 'workspace/keep').read_text() == 'keep'
    if fail:
        assert '恢复旧版' in marker.read_text('utf-8')
    else:
        assert (stage / 'previous/_internal/pengpeng/old.txt').is_file()
        assert not (old / '_internal/pengpeng/old.txt').exists()
    print(('回退' if fail else '安装') + f"：实际重启 {expected_version}，用户夹具保留；"
          f"补丁 {m['patches']['1.0.0']['size']:,} / 整包 {m['full']['size']:,} 字节")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--drive', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.drive:
        return drive(args.drive)
    cache = ROOT / '.cache'
    cache.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='portable-update-qa-', dir=cache))
    print('证据目录：' + str(folder), flush=True)
    exe = compile_fixture(folder)
    cert = folder / 'update-signer.cer'
    subject = 'CN=PengPeng Update QA ' + uuid.uuid4().hex
    (folder / 'shared.bin').write_bytes(os.urandom(1024 * 1024))
    try:
        powershell('-File', ROOT/'tools/Initialize-UpdateSigner.ps1', '-PublicCert', cert, '-Subject', subject)
        for name, fail in [('success', False), ('rollback', True)]:
            run_case(folder / name, cert, exe, fail)
    finally:
        if cert.exists():
            # 只按本次生成的随机主体与公钥双重匹配临时身份，禁止清理正式证书。
            command = """$ErrorActionPreference='Stop';
$c=[Security.Cryptography.X509Certificates.X509Certificate2]::new($env:PP_QA_CERT);
if ($c.Subject -ne $env:PP_QA_SUBJECT) { throw 'Unexpected QA signer' };
Remove-Item -LiteralPath ('Cert:\\CurrentUser\\My\\' + $c.Thumbprint) -DeleteKey"""
            subprocess.run([ps_executable(), '-NoProfile', '-NonInteractive', '-Command', command], check=True,
                           env={**ps_environment(), 'PP_QA_CERT': str(cert), 'PP_QA_SUBJECT': subject})


if __name__ == '__main__':
    main()
