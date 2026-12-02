"""离线更新回归：实际用两个版本的 ZIP，网络夹具只替换附件的传输。"""
import io
import json
from urllib.error import HTTPError, URLError
from zipfile import ZipFile

import pytest

import pengpeng.portable_update as updater
from pengpeng.portable_update_format import EXE, PREFIX, asset_name, file_digest, members, ps_executable
from tools import make_update


def inventory(root):
    rows = [f'{file_digest(p)}  {p.relative_to(root).as_posix()}\n' for p in sorted(root.rglob('*'))
            if p.is_file() and p.name != 'SHA256SUMS.txt']
    (root / 'SHA256SUMS.txt').write_text(''.join(rows), 'utf-8')


@pytest.fixture
def release(tmp_path, monkeypatch):
    old, new, out = (tmp_path / n for n in ('旧程序', '新程序', '发行附件'))
    cert = tmp_path / 'test.cer'
    cert.write_bytes(b'fixture public key')
    for root, version in [(old, '1.0.0'), (new, '1.1.0')]:
        runtime = root / '_internal/pengpeng'
        runtime.mkdir(parents=True)
        (runtime / 'update-signer.cer').write_bytes(cert.read_bytes())
        (root / EXE).write_bytes(b'fixture ' + version.encode())
        (runtime / 'same.bin').write_bytes(bytes(range(256)) * 100)
        (runtime / ('old' if root == old else 'new')).write_bytes(version.encode())
        (root / 'VERSION.txt').write_text('砰砰解析台 ' + version + '\n', 'utf-8')
        inventory(root)
    base = tmp_path / 'base.zip'
    with ZipFile(base, 'w') as z:
        for p in old.rglob('*'):
            if p.is_file():
                z.write(p, PREFIX + p.relative_to(old).as_posix())

    # 线上使用系统证书库。普通离线测试不需要在开发者机器上生成或持有任何私钥。
    import pengpeng.portable_update_format as fmt
    def signing(payload, cert, sign=False, sig=b''):
        import base64, hashlib
        import hmac
        digest = hmac.new(b'test only', payload, hashlib.sha256).digest()
        if sign:
            return base64.b64encode(digest)
        if not hmac.compare_digest(digest, sig):
            raise ValueError('invalid test signature')
    monkeypatch.setattr(fmt, 'signature', signing)
    monkeypatch.setattr(make_update, 'signature', signing)
    manifest = make_update.make(new, out, base=base, cert=cert)
    data = json.dumps({'tag_name': 'v1.1.0', 'assets': [{'name': 'update.json'}]}).encode()
    calls = []
    def fetch(url, route):
        calls.append((url, route))
        return io.BytesIO(data if url == updater.API else (out / url.rsplit('/', 1)[-1]).read_bytes())
    monkeypatch.setattr(updater, '_fetch', fetch)
    client = updater.PortableUpdater(old, '1.0.0', cert=cert)
    ws = old / 'workspace'
    ws.mkdir()
    (ws / 'keep').write_text('user')
    return client, calls, fetch, manifest, out


def test_patch_builds_whole_target_and_only_downloads_changes(release):
    client, calls, _, m, out = release
    offer = client.check()
    assert (offer['source'], offer['kind']) == ('mirror', 'patch')
    with ZipFile(out / m['patches']['1.0.0']['name']) as z:
        assert '_internal/pengpeng/same.bin' not in members(z)
    result = client.prepare()
    assert result['ready'] and result['bytes'] == m['patches']['1.0.0']['size']
    assert all(route == 'mirror' for _, route in calls)
    assert [u for u, _ in calls if u.endswith('.zip')] == [
        f"{updater.RELEASES_URL}/download/v1.1.0/{asset_name('1.1.0', '1.0.0')}"]
    actual = client.stage / 'next'
    assert {p.relative_to(actual).as_posix(): file_digest(p) for p in actual.rglob('*') if p.is_file()} == m['files']
    assert (client.root / 'workspace/keep').read_text() == 'user'
    client.discard()
    assert not list(client.root.glob(updater.STAGE_PREFIX + '*'))


def test_corrupt_baseline_requires_second_confirmation_for_full(release):
    client, calls, _, m, _ = release
    (client.root / '_internal/pengpeng/same.bin').write_bytes(b'user edit')
    client.check('github')
    next_offer = client.prepare()
    assert next_offer['kind'] == 'full' and not next_offer['ready']
    assert next_offer['bytes'] == m['full']['size']
    assert not any(url.endswith(m['full']['name']) for url, _ in calls)
    assert client.stage is None
    assert client.prepare()['ready']
    assert calls[-1][1] == 'github'
    assert (client.root / '_internal/pengpeng/same.bin').read_bytes() == b'user edit'


def test_mirror_transfer_failure_falls_back_only_in_auto(release, monkeypatch):
    client, calls, fetch, _, _ = release
    def invalid(url, route):
        stream = fetch(url, route)
        return io.BytesIO(b'wrong content') if route == 'mirror' and url.endswith('.zip') else stream
    monkeypatch.setattr(updater, '_fetch', invalid)
    client.check('mirror')
    with pytest.raises(ValueError, match='校验'):
        client.prepare()
    assert {r for _, r in calls} == {'mirror'} and client.stage is None
    client.check()
    assert client.prepare()['source'] == 'github'


def test_network_or_untrusted_manifest_does_not_report_no_update(release, monkeypatch):
    client, _, fetch, _, _ = release
    def invalid(url, route):
        if route == 'mirror':
            raise URLError('offline')
        stream = fetch(url, route)
        if url.endswith('update.json'):
            m = json.load(stream)
            m['signature'] = 'YWJj'
            return io.BytesIO(json.dumps(m).encode())
        return stream
    monkeypatch.setattr(updater, '_fetch', invalid)
    with pytest.raises(ValueError, match='invalid test signature'):
        client.check()
    assert not client.offer


def test_cancel_after_download_does_not_fallback_or_leave_stage(release):
    client, calls, _, _, _ = release
    client.check()
    def cancel(done, total):
        if total == 0:
            raise InterruptedError('cancel')
    with pytest.raises(InterruptedError):
        client.prepare(cancel)
    assert client.stage is None and all(r == 'mirror' for _, r in calls)


def test_source_checkout_and_old_release_remain_manual(release, monkeypatch):
    client, calls, _, _, _ = release
    assert updater.PortableUpdater(None, '1.0.0').check('github')['kind'] == 'manual'
    monkeypatch.setattr(updater, '_fetch', lambda url, route: io.BytesIO(b'{"tag_name":"v1.1.0"}'))
    assert client.check('mirror')['kind'] == 'manual'


@pytest.mark.parametrize('name', ['workspace/settings.json', '_internal/../workspace/x',
                                  '_internal/NUL.dll', '_internal/a:b', '_internal/x.'])
def test_zip_does_not_write_user_or_aliased_paths(name):
    stream = io.BytesIO()
    with ZipFile(stream, 'w') as z:
        z.writestr(PREFIX + name, b'no')
        with pytest.raises(ValueError):
            members(z)

def test_mirror_404_is_not_no_releases(release, monkeypatch):
    client, _, fetch, _, _ = release
    def absent(url, route):
        if route == 'mirror':
            raise HTTPError(url, 404, 'Not Found', {}, None)
        return fetch(url, route)
    monkeypatch.setattr(updater, '_fetch', absent)
    with pytest.raises(ValueError, match='404'):
        client.check('mirror')
    assert client.check('auto')['source'] == 'github'
    monkeypatch.setattr(updater, '_fetch', lambda url, route: absent(url, 'mirror'))
    assert not client.check('github')['available']


@pytest.mark.parametrize(('code', 'route'), [(403, 'github'), (429, 'mirror')])
def test_api_limited_uses_same_route_signed_latest(release, monkeypatch, code, route):
    client, _, fetch, manifest, _ = release
    calls = []
    latest = updater.RELEASES_URL + '/latest/download/update.json'

    def limited(url, source):
        calls.append((url, source))
        if url == updater.API:
            raise HTTPError(url, code, 'limited', {}, None)
        return fetch(url, source)

    monkeypatch.setattr(updater, '_fetch', limited)
    offer = client.check(route)
    assert calls == [(updater.API, route), (latest, route)]
    assert (offer['kind'], offer['latest'], offer['bytes']) == (
        'patch', 'v1.1.0', manifest['patches']['1.0.0']['size'])
    assert client.prepare()['ready']
    assert calls[-1] == (f"{updater.RELEASES_URL}/download/v1.1.0/{asset_name('1.1.0', '1.0.0')}", route)
    client.discard()

    # 通过可信版本作比较，并不赋予源码覆盖权；跨过基线也不能虚报有补丁。
    source = updater.PortableUpdater(None, '1.0.0', cert=client.cert)
    assert source.check(route)['kind'] == 'manual' and source.manifest is None
    source.current = '1.1.0'
    assert not source.check(route)['available']
    client.current = '0.9.0'
    (client.root / 'VERSION.txt').write_text('砰砰解析台 0.9.0\n', 'utf-8')
    assert client.check(route)['kind'] == 'full'


def test_limited_api_does_not_trust_broken_or_absent_latest(release, monkeypatch):
    client, _, fetch, _, _ = release
    calls = []
    def damaged(url, route):
        calls.append((url, route))
        if url == updater.API:
            raise HTTPError(url, 403, 'limited', {}, None)
        if route == 'mirror':
            forged = json.load(fetch(url, route))
            forged['signature'] = 'YWJj'
            return io.BytesIO(json.dumps(forged).encode())
        raise HTTPError(url, 404, 'Not Found', {}, None)
    monkeypatch.setattr(updater, '_fetch', damaged)
    with pytest.raises(ValueError, match='HTTP 403.*签名清单.*invalid test signature'):
        client.check('mirror')
    assert all(route == 'mirror' for _, route in calls) and not client.offer
    with pytest.raises(ValueError, match='签名清单.*404'):
        client.check('github')
    assert not client.offer and not client.manifest


def test_version_marker_checked_before_each_irreversible_step(release):
    client, calls, _, _, _ = release
    marker = client.root / 'VERSION.txt'
    original = marker.read_bytes()
    marker.unlink()
    assert client.check()['kind'] == 'manual'
    assert len(calls) == 1
    marker.write_bytes(original)
    client.check()
    marker.write_text('wrong')
    assert client.prepare()['kind'] == 'manual'
    assert not any(url.endswith('.zip') for url, _ in calls)
    marker.write_bytes(original)
    client.check()
    assert client.prepare()['ready']
    marker.unlink()
    with pytest.raises(ValueError, match='VERSION.txt'):
        client.launch(client.root / 'workspace')
    assert not (client.stage / 'waiting').exists()


def test_release_generator_refuses_live_directory(release, tmp_path):
    client, _, _, _, _ = release
    with pytest.raises(ValueError, match='workspace'):
        make_update.make(client.root, tmp_path/'bad-out', cert=client.cert)


def test_each_baseline_gets_its_own_patch(release, tmp_path):
    client, _, _, _, _ = release
    base = tmp_path / 'base.zip'
    earlier = tmp_path / 'earlier.zip'
    shared = '_internal/pengpeng/same.bin'
    with ZipFile(base) as src, ZipFile(earlier, 'w') as out:
        for name, entry in members(src).items():
            data = src.read(entry)
            if name == 'VERSION.txt':
                data = data.replace(b'1.0.0', b'0.9.0')
            elif name == shared:
                data = b'earlier bundled library'
            out.writestr(PREFIX + name, data)
    target, output = tmp_path / '新程序', tmp_path / '多基线'
    m = make_update.make(target, output, base=base, additional_bases=[earlier], cert=client.cert)
    assert set(m['patches']) == {'1.0.0', '0.9.0'}
    for v, asset in m['patches'].items():
        with ZipFile(output / asset['name']) as z:
            assert (shared in members(z)) == (v == '0.9.0')
    with pytest.raises(ValueError, match='重复'):
        make_update.make(target, output, base=base, additional_bases=[base], cert=client.cert)
