"""从干净候选目录生成 GitHub Release 附件，可选用上一份正式 ZIP 制作增量包。"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pengpeng.portable_update_format import (CERT, CHUNK, MANAGED, PREFIX, PRODUCT, asset_name,
                                            file_digest, members, read_manifest, signature, validate_name)
from pengpeng.updates import version_tuple


def marked_version(data):
    line = data.decode('utf-8-sig').splitlines()[0]
    version = line.removeprefix('砰砰解析台 ')
    if version == line or version.startswith('v'):
        raise ValueError('VERSION.txt 中没有程序版本')
    version_tuple(version)
    return version


def inspect_base(path):
    """基线来自已经分发的完整 ZIP，不能用同标签的源码重打包替代。"""
    with ZipFile(path) as base:
        table = members(base)
        version = marked_version(base.read(table['VERSION.txt']))
        before = {}
        for name, entry in table.items():
            with base.open(entry) as stream:
                before[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return version, before


def _asset(p):
    return {'name': p.name, 'size': p.stat().st_size, 'sha256': file_digest(p)}


def make(candidate, output, *, base=None, additional_bases=(), cert=CERT):
    candidate, output, cert = Path(candidate).resolve(), Path(output).resolve(), Path(cert)
    if output.is_relative_to(candidate):
        raise ValueError('附件输出不能写回待发行的目录')
    version = marked_version((candidate / 'VERSION.txt').read_bytes())
    package_cert = candidate / '_internal/pengpeng/update-signer.cer'
    if not package_cert.is_file() or package_cert.read_bytes() != cert.read_bytes():
        raise ValueError('候选内嵌公钥与本次发行身份不一致，请重新构建')
    if any(p.name not in MANAGED for p in candidate.iterdir()):
        raise ValueError('候选含 workspace、更新备份或其他非发行内容，请用全新的构建目录')
    # 每个实际分发过的版本有自己的文件清单，不能拿“相似”基线拼一个通用补丁。
    baselines = {}
    for archive in ([base] if base else []) + list(additional_bases):
        previous, before = inspect_base(archive)
        if version_tuple(previous) >= version_tuple(version):
            raise ValueError('目标版本必须高于补丁基线')
        if previous in baselines:
            raise ValueError(f'重复的基线版本：{previous}')
        baselines[previous] = before
    names = [asset_name(version), 'update.json']
    names.extend(asset_name(version, previous) for previous in baselines)
    output.mkdir(parents=True, exist_ok=True)
    if any((output / n).exists() for n in names):
        raise ValueError('输出目录已有同名发布附件，请使用新的空目录')
    # 候选在打包过程中逐字节校验；既不签工作树文件列表，也不发布打包一半的 ZIP。
    with tempfile.TemporaryDirectory(prefix='candidate-', dir=output) as temp:
        tmp = Path(temp)
        full = tmp / names[0]
        after = {}
        with ZipFile(full, 'w', ZIP_DEFLATED) as z:
            for p in sorted(candidate.rglob('*')):
                if p.resolve() != p:
                    raise ValueError(f'发行目录不接受链接：{p}')
                if not p.is_file():
                    continue
                n = validate_name(p.relative_to(candidate).as_posix())
                h = hashlib.sha256()
                with p.open('rb') as src, z.open(PREFIX + n, 'w', force_zip64=True) as dst:
                    while block := src.read(CHUNK):
                        h.update(block)
                        dst.write(block)
                after[n] = h.hexdigest()
        # 这个文件也是给手动解压用户用的，不能让它描述另一份构建的内容。
        expected = {line[66:]: line[:64] for line in
                    (candidate / 'SHA256SUMS.txt').read_text('utf-8-sig').splitlines()}
        if expected != {n: h for n, h in after.items() if n != 'SHA256SUMS.txt'}:
            raise ValueError('候选与 SHA256SUMS.txt 不一致，请在干净候选重新运行 prepare_release.py')
        manifest = {'product': PRODUCT, 'version': version, 'files': after,
                    'full': _asset(full), 'patches': {}}
        for previous, before in baselines.items():
            patch = tmp / asset_name(version, previous)
            with ZipFile(full) as z, ZipFile(patch, 'w', ZIP_DEFLATED) as out:
                for n, digest in after.items():
                    if before.get(n) != digest:
                        with z.open(PREFIX + n) as src, out.open(PREFIX + n, 'w', force_zip64=True) as dest:
                            shutil.copyfileobj(src, dest, CHUNK)
            manifest['patches'][previous] = _asset(patch)
        payload = json.dumps(manifest, separators=(',', ':'), sort_keys=True).encode('utf-8')
        signed = {'payload': base64.b64encode(payload).decode(),
                  'signature': signature(payload, cert, sign=True).decode('ascii')}
        raw = json.dumps(signed, separators=(',', ':')).encode('ascii')
        read_manifest(raw, cert)
        (tmp / 'update.json').write_bytes(raw)
        # 保留老版本文档中的手动校验入口；也便于发布者核对 GitHub 附件摘要。
        sums = full.name + '.sha256'
        if (output / sums).exists():
            raise ValueError('已有同名的 ZIP 校验文件')
        (tmp / sums).write_text(f"{manifest['full']['sha256']}  {full.name}\n", 'utf-8')
        names.append(sums)
        for n in names:
            (tmp / n).rename(output / n)
    return manifest


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('candidate', type=Path, help='包含 EXE、_internal、VERSION.txt 的干净候选目录')
    ap.add_argument('--output', type=Path, required=True, help='存放附件的新目录')
    ap.add_argument('--base', type=Path, action='append', default=[],
                    help='实际分发的完整 ZIP；可重复指定，为各起始版本生成独立补丁')
    ap.add_argument('--cert', type=Path, default=CERT, help='发行签名的公钥证书')
    args = ap.parse_args()
    result = make(args.candidate, args.output, additional_bases=args.base, cert=args.cert)
    print(f"v{result['version']}：完整包 {result['full']['size']:,} 字节")
    for v, a in result['patches'].items():
        print(f"  从 v{v} 增量更新：{a['size']:,} 字节")
    print(f'附件目录：{args.output.resolve()}')
