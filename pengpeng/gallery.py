"""高清画廊：独立、可续扫的纹理元数据索引，不解码低分辨率卡图。

只读取类型树到 m_Height 为止，避免扫描时解压像素正文。图片分类是可解释的
命名规则推断；资源包、容器路径、CAB 和 PathID 才是可核对的本地来源证据。
"""
import hashlib
import os
import re
import time

from PIL import Image
from UnityPy.helpers.TypeTreeNode import TypeTreeNode
from UnityPy.helpers import TypeTreeHelper

from .common import bundle_locale

VERSION = 3
MIN_EDGE = 1024


def ensure_schema(store):
    store.db.executescript('''
        CREATE TABLE IF NOT EXISTS gallery (
            id TEXT PRIMARY KEY, bundle TEXT, cab TEXT, pathid TEXT, name TEXT,
            source TEXT, width INTEGER, height INTEGER, category TEXT,
            orientation TEXT, annotation TEXT, locale TEXT);
        CREATE INDEX IF NOT EXISTS gallery_filter ON gallery(category,orientation,width,height);
        CREATE INDEX IF NOT EXISTS gallery_bundle ON gallery(bundle);
        CREATE TABLE IF NOT EXISTS gallery_bundles (name TEXT PRIMARY KEY, stamp TEXT, error TEXT);
    ''')
    # 用途规则可以独立升级；只重算已有元数据，不为分类改动重新读取游戏包。
    if store.get_meta('gallery_labels') != 2:
        with store.db:
            for row in store.db.execute('SELECT id,name,source,bundle FROM gallery').fetchall():
                category, annotation = classify(row['name'], row['source'], row['bundle'])
                store.db.execute('UPDATE gallery SET category=?,annotation=? WHERE id=?',
                                 (category, annotation, row['id']))
        store.set_meta('gallery_labels', 2)


def texture_header(obj):
    """按当前 Unity 类型树取前缀，不假设不同 Unity 版本的字段偏移相同。

    保留宽高之前的全部字段与对齐信息；新建根节点，不修改 UnityPy 共享类型树。
    如果将来格式变化或缺少宽高，显式报错，绝不把未验证尺寸当作高清图。
    """
    root = obj._get_typetree_node()
    children = []
    for child in root.m_Children:
        children.append(child)
        if child.m_Name == 'm_Height':
            break
    if not {'m_Width', 'm_Height'} <= {c.m_Name for c in children}:
        raise ValueError('纹理类型树缺少宽高字段')
    prefix = TypeTreeNode(root.m_Level, root.m_Type, root.m_Name, -1, root.m_Version, children)
    # ObjectReader.read_typetree 即使关闭长度校验，也会让 C 扩展预读整个对象。
    # 这里不传 byte_size，使用流式字段读取，确保像素正文不会被预读进内存。
    obj.reset()
    data = TypeTreeHelper.read_typetree(prefix, obj.reader, as_dict=True,
                                      assetsfile=obj.assets_file, check_read=False)
    return str(data.get('m_Name', '')), int(data['m_Width']), int(data['m_Height'])


def classify(name, source, bundle):
    """优先标记图集/材质，避免把大尺寸技术纹理误称为完整插画。"""
    text = (name + ' ' + source).lower()
    rules = [
        (r'atlas|spritesheet|sprite_sheet|framesheet|flipbook|eventsystem', '图集 / 动画序列'),
        (r'normalmap|normal_map|_normal\b|_mask\b|_spec\b|_rough|_height\b|_noise\b', '材质 / 蒙版'),
        (r'genfx|petfx|(?:^|_)fx_|glow|godrays|confetti|dissolve', '特效纹理'),
        (r'frame|button|spinner|loadingbar|icon|storymodecover|_table|textset|_remap|lettuce_board|taskboard|herotray|chalkboard|logo', '界面 / 模型贴图'),
        (r'wallpaper|keyart|key_art|splash|loading', '宣传 / 加载画面'),
        (r'fullart|full_art|portrait|illustration|cardart|card_art', '角色 / 完整绘画'),
        (r'background|backdrop|\bbg\b|_bg_|board|landscape|scenery', '场景 / 背景'),
        (r'banner|store|shop|marketing|promo|announcement', '商店 / 活动插画'),
    ]
    category = next((label for pattern, label in rules if re.search(pattern, text)), '其他高清图像')
    from .audio_library import SETS
    tokens = re.split(r'[_\- /]', name.upper())
    theme = next((SETS[t] for t in tokens if t in SETS), '')
    context = next((zh for token, zh in [('bacon', '酒馆战棋'), ('battleground', '酒馆战棋'),
        ('lettuce', '佣兵战纪'), ('mercenaries', '佣兵战纪'), ('adv_', '冒险模式'),
        ('pvpdrlobby', '对决模式'), ('store', '商店'), ('shop', '商店'),
        ('eventsystem', '活动界面'), ('pet', '宠物'), ('hero', '英雄外观')] if token in text), '')
    descriptions = {
        '图集 / 动画序列': '同一纹理可能包含多个界面部件或动画帧，并非单幅完整绘画',
        '材质 / 蒙版': '供材质着色与透明度控制使用的技术纹理',
        '特效纹理': '用于光效、粒子或场景特效的纹理',
        '界面 / 模型贴图': '用于界面部件或三维模型的表面贴图',
        '宣传 / 加载画面': '用于主题展示、模式入口或加载界面的插画',
        '角色 / 完整绘画': '角色肖像或插画纹理，可切换 RGB 检查透明蒙版下的绘画',
        '场景 / 背景': '用于场景、棋盘或界面背景的画面',
        '商店 / 活动插画': '用于商店、活动或公告展示的图像',
        '其他高清图像': '未从命名确认具体用途，保留原始名称与资源位置供核对'}
    prefix = ' · '.join(x for x in (theme, context) if x)
    return category, f'{prefix + " · " if prefix else ""}{descriptions[category]}。用途与主题依据命名推断。'


def scan_gallery(service):
    """每个资源包独立提交；包间让出队列，暂停后重用已完成包。"""
    store = service.store
    ensure_schema(store)
    files = sorted(service.reader.source_paths().items())
    active = {name for name, _ in files}
    with store.db:
        for row in store.db.execute('SELECT name FROM gallery_bundles').fetchall():
            if row[0] not in active:
                store.db.execute('DELETE FROM gallery WHERE bundle=?', (row[0],))
                store.db.execute('DELETE FROM gallery_bundles WHERE name=?', (row[0],))
    store.set_meta('last_gallery_scan', None)
    failures = 0
    for index, (bundle, path) in enumerate(files):
        stat = path.stat()
        stamp = f'{VERSION}:{stat.st_size}:{stat.st_mtime_ns}'
        old = store.db.execute('SELECT stamp,error FROM gallery_bundles WHERE name=?', (bundle,)).fetchone()
        if old and old['stamp'] == stamp and not old['error']:
            yield {'done': index + 1, 'total': len(files), 'message': '复用画廊索引 · ' + bundle}
            continue
        rows, errors = [], []
        try:
            if old:
                service.reader.cache.pop(bundle, None)
            env = service.reader.load(bundle)
            sources = {(p.assetsfile.name, p.path_id): key for key, p in env.container.items() if p.path_id}
            for obj in env.objects:
                if obj.type.name != 'Texture2D':
                    continue
                try:
                    name, width, height = texture_header(obj)
                    # 不上采样低清素材；保留长边至少 1024、短边至少 512 的原始纹理。
                    if max(width, height) < MIN_EDGE or min(width, height) < 512:
                        continue
                    cab = obj.assets_file.name
                    source = sources.get((cab, obj.path_id), '')
                    identity = hashlib.sha256(f'{bundle}:{cab}:{obj.path_id}'.encode()).hexdigest()[:32]
                    category, annotation = classify(name, source, bundle)
                    orientation = '横向' if width > height * 1.1 else '纵向' if height > width * 1.1 else '近方形'
                    rows.append((identity, bundle, cab, str(obj.path_id), name, source, width, height,
                                 category, orientation, annotation, bundle_locale(bundle)))
                except Exception as exc:
                    errors.append(f'{obj.path_id}: {exc}')
        except Exception as exc:
            errors.append(str(exc))
        with store.db:
            store.db.execute('DELETE FROM gallery WHERE bundle=?', (bundle,))
            store.db.executemany('INSERT OR REPLACE INTO gallery VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', rows)
            store.db.execute('INSERT OR REPLACE INTO gallery_bundles VALUES (?,?,?)',
                             (bundle, stamp, '\n'.join(errors)))
        failures += bool(errors)
        yield {'done': index + 1, 'total': len(files), 'message': f'画廊 · {bundle} · {len(rows)} 张高清图'}
    if failures:
        raise ValueError(f'画廊已保留成功结果；{failures} 个资源包有读取错误，可重新扫描重试。筛选区可查看错误。')
    store.set_meta('last_gallery_scan', time.strftime('%Y-%m-%d %H:%M:%S'))


def list_gallery(service, query='', category='', orientation='', resolution=1024, sort='art',
                 offset=0, limit=24, favorites=False, locale='all'):
    ensure_schema(service.store)
    resolution = int(resolution)
    if resolution not in (1024, 2048, 3840):
        raise ValueError('不支持的分辨率筛选')
    clauses, args = ['MAX(width,height)>=?'], [resolution]
    for word in query[:2000].split():
        clauses.append('(name LIKE ? OR source LIKE ? OR bundle LIKE ? OR annotation LIKE ?)')
        args.extend(['%' + word + '%'] * 4)
    if locale != 'all':
        clauses.append('locale IN (?,?)'); args.extend([locale, 'global'])
    if orientation:
        clauses.append('orientation=?'); args.append(orientation)
    if favorites:
        clauses.append("id IN (SELECT id FROM favorites WHERE kind='gallery')")
    db = service.store.db
    where = ' AND '.join(clauses)
    groups = [dict(r) for r in db.execute('SELECT category, COUNT(*) AS count FROM gallery WHERE ' + where +
                                         ' GROUP BY category ORDER BY category', args)]
    if category == '绘画精选':
        clauses.append("category IN ('宣传 / 加载画面','角色 / 完整绘画','场景 / 背景','商店 / 活动插画')")
    elif category:
        clauses.append('category=?'); args.append(category)
    where = ' AND '.join(clauses)
    total = db.execute('SELECT COUNT(*) FROM gallery WHERE ' + where, args).fetchone()[0]
    order = 'name COLLATE NOCASE,id' if sort == 'name' else 'width*height DESC,name,id'
    if sort == 'art':
        order = "CASE category WHEN '宣传 / 加载画面' THEN 0 WHEN '角色 / 完整绘画' THEN 1 WHEN '商店 / 活动插画' THEN 2 WHEN '场景 / 背景' THEN 3 ELSE 4 END," + order
    items = [dict(r) for r in db.execute("SELECT *,EXISTS(SELECT 1 FROM favorites f WHERE f.kind='gallery' AND f.id=gallery.id) AS favorite FROM gallery WHERE " +
        where + ' ORDER BY ' + order + ' LIMIT ? OFFSET ?', (*args, max(1, min(int(limit), 96)), max(0, int(offset))))]
    errors = [dict(r) for r in db.execute("SELECT name,error FROM gallery_bundles WHERE error!='' LIMIT 20")]
    return {'items': items, 'total': total, 'groups': groups, 'errors': errors,
            'indexed': bool(service.store.get_meta('last_gallery_scan')),
            'bundles': db.execute('SELECT COUNT(*) FROM gallery_bundles').fetchone()[0]}


def gallery_image(service, identity, thumbnail=False, rgb=False):
    """预览只缩小、不裁切；完整 PNG 导出保持原始像素，RGB 可揭示材质 Alpha 下的绘画。"""
    ensure_schema(service.store)
    row = service.store.db.execute('SELECT * FROM gallery WHERE id=?', (identity,)).fetchone()
    if row is None:
        raise ValueError('画廊资源不存在，请重新索引')
    stamp = service.store.db.execute('SELECT stamp FROM gallery_bundles WHERE name=?', (row['bundle'],)).fetchone()
    key = hashlib.sha256(f'{identity}:{stamp[0] if stamp else ""}:{bool(thumbnail)}:{bool(rgb)}'.encode()).hexdigest()
    path = service.cache / 'gallery' / (key + '.png')
    if not path.exists():
        env = service.reader.load(row['bundle'])
        obj = next((o for o in env.objects if o.assets_file.name == row['cab'] and str(o.path_id) == row['pathid']), None)
        if obj is None or obj.type.name != 'Texture2D':
            raise ValueError('原始纹理已变化，请重新索引')
        picture = obj.read().image
        if rgb:
            picture = picture.convert('RGB')
        if thumbnail:
            picture.thumbnail((640, 480), Image.Resampling.LANCZOS)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f'.{os.getpid()}.tmp')
        picture.save(temporary, format='PNG')
        picture.close()
        from .service import publish_cache
        publish_cache(temporary, path)
    return {**dict(row), 'path': str(path), 'url': path.as_uri(), 'rgb': bool(rgb), 'thumbnail': bool(thumbnail)}
