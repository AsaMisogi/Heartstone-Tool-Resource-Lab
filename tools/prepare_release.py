"""为 PyInstaller 输出补齐使用说明、许可、版本及 SHA-256 清单。"""
from pathlib import Path
import argparse
import hashlib
import shutil
import sys
import tomllib


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from pengpeng.portable_update_format import MANAGED
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=root / 'dist' / '砰砰解析台',
                        help='新构建的砰砰解析台目录（不是正在使用的客户端）')
    output = parser.parse_args().output.resolve()
    if not (output / '砰砰解析台.exe').is_file():
        raise SystemExit('请先运行 PyInstaller 构建。')
    extra = sorted(p.name for p in output.iterdir() if p.name not in MANAGED)
    if extra:
        raise SystemExit('不能从含用户数据或额外文件的目录发版：' + '、'.join(extra))
    for name in ('LICENSE', 'THIRD_PARTY_NOTICES.md', 'requirements.lock'):
        shutil.copy2(root / name, output / name)
    shutil.copy2(root / 'docs' / 'PORTABLE_README.txt', output / '使用说明.txt')
    # 将本次变更与数据来源说明随便携包提供，离线用户也能查看升级差异。
    version = tomllib.loads((root / 'pyproject.toml').read_text('utf-8'))['project']['version']
    major, minor, _ = version.split('.')
    shutil.copy2(root / 'docs' / f'RELEASE_{major}_{minor}.md', output / '更新说明.md')
    shutil.copy2(root / 'docs' / 'LANGUAGES.md', output / 'LANGUAGES.md')
    shutil.copy2(root / 'docs' / 'ENCYCLOPEDIA.md', output / 'ENCYCLOPEDIA.md')
    shutil.copy2(root / 'docs' / 'SCROLLING_AND_AUDIO.md', output / 'PERFORMANCE.md')
    shutil.copy2(root / 'docs' / 'SCROLLING_AND_AUDIO.md', output / 'SCROLLING_AND_AUDIO.md')
    shutil.copy2(root / 'docs' / 'GALLERY.md', output / 'GALLERY.md')
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    shutil.copy2(python_license, output / 'PYTHON_LICENSE.txt')
    (output / 'VERSION.txt').write_text(f'砰砰解析台 {version}\nWindows x64 portable\nPython {sys.version}\n', 'utf-8')
    manifest = output / 'SHA256SUMS.txt'
    files = sorted(p for p in output.rglob('*') if p.is_file() and p != manifest)
    lines = []
    for path in files:
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        lines.append(f'{digest}  {path.relative_to(output).as_posix()}\n')
    manifest.write_text(''.join(lines), 'utf-8')
    print(f'发行目录：{output}\n共 {len(files)} 个文件，可直接压缩整个目录。')


if __name__ == '__main__':
    main()
