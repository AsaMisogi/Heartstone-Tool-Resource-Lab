"""0.15 本机集成验收：扫描高清索引，实际解码并导出完整 PNG。

所有测试设置、缓存、日志与导出均保存在 .cache/qa-15；游戏目录只读。
无本地客户端的环境请运行 tests/test_gallery15.py 的离线回归。
"""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
from pengpeng.service import Service


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game-path', default=r'F:\Games\Hearthstone')
    parser.add_argument('--workspace', type=Path, default=Path('.cache/qa-15/workspace'))
    args = parser.parse_args()
    service = Service(args.workspace)
    service.save_settings(game_path=args.game_path, online_transcripts=False,
                          speech_recognition=False, auto_check_updates=False, index_guide_seen=True)
    try:
        service.initialize()
        started = time.monotonic()
        for progress in service.scan('gallery'):
            if progress['done'] % 200 == 0:
                print(f"{progress['done']}/{progress['total']} · {progress['message']}", flush=True)
        elapsed = time.monotonic() - started
        result = service.list_gallery(locale='all')
        # 从客户端实际存在的绘画候选中选择，而非将不存在的素材伪造进索引。
        selected = service.list_gallery(category='绘画精选', locale='all')['items'][0]
        image = service.gallery_image(selected['id'])
        with Image.open(image['path']) as decoded:
            assert decoded.size == (selected['width'], selected['height'])
        exported = service.export(gallery_id=selected['id'])
        assert not exported['errors'] and len(exported['files']) == 1
        assert Path(exported['files'][0]).read_bytes() == Path(image['path']).read_bytes()
        assert exported['image_source']['cab'] == selected['cab']
        report = {'total': result['total'], 'bundles': result['bundles'], 'groups': result['groups'],
                  'errors': result['errors'], 'scan_seconds': round(elapsed, 2),
                  'sample': selected, 'export': exported['folder']}
        (service.workspace.parent / 'integration.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        if service.store:
            service.store.close()


if __name__ == '__main__':
    main()
