"""客户端补丁回归：地区美术与语言替换表可以共存，互不覆盖。"""
from types import SimpleNamespace

import pytest

from pengpeng.service import Service
from pengpeng.storage import Store
from pengpeng.unity import UnityReader


def catalog(kind, code, variant, bundle):
    data = {'m_assets': [{'baseGuid': 'base', 'guid': variant, 'bundleId': 0}],
            'm_bundleNames': [bundle]}
    return SimpleNamespace(container={
        f'Assets/AssetManifest/asset_catalog_{kind}_{code}.asset':
            SimpleNamespace(read_typetree=lambda: data)})


def test_region_is_not_a_language_and_keeps_base_reference():
    reader = UnityReader.__new__(UnityReader)
    reader.catalog, reader.locales = {'base': 'global.unity3d'}, {}
    manifests = {
        'asset_manifest_cn.unity3d': catalog('region', 'cn', 'cn-art', 'art_cn.unity3d'),
        'asset_manifest_zhcn.unity3d': catalog('locale', 'zhcn', 'cn-voice', 'voice_zhcn.unity3d')}
    reader.load = manifests.__getitem__
    for bundle in manifests:
        reader._read_variant_manifest(bundle)
    assert reader.catalog == {'base': 'global.unity3d', 'cn-art': 'art_cn.unity3d'}
    assert reader.locales == {'zhcn': {'base': ('cn-voice', 'voice_zhcn.unity3d')}}


def test_missing_catalog_names_the_unreadable_bundle():
    reader = UnityReader.__new__(UnityReader)
    reader.load = lambda _: SimpleNamespace(container={})
    with pytest.raises(ValueError, match='asset_manifest_zhcn.unity3d'):
        reader._read_variant_manifest('asset_manifest_zhcn.unity3d')


def test_status_lists_installed_files_once_per_refresh(tmp_path, monkeypatch):
    service = Service(tmp_path)
    service.root = service.cache = tmp_path
    service.store = Store(tmp_path / 'index.sqlite3')
    monkeypatch.setattr('pengpeng.service.catalog_options', lambda _: {})
    calls = []
    paths = {'art_global_cn-texture-0.unity3d', 'voice_zhcn-audio-0.unity3d'}

    def source_paths():
        calls.append(1)
        return paths

    service.reader = SimpleNamespace(source_paths=source_paths)
    try:
        for locale in ('zhcn', 'enus'):
            status = service.status()
            assert status['bundles'] == 2
            assert [row['code'] for row in status['locales'] if row['audioInstalled']] == [locale]
            paths.discard('voice_zhcn-audio-0.unity3d')
            paths.add('voice_enus-audio-0.unity3d')
        assert len(calls) == 2
    finally:
        service.store.close()
