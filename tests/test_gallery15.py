"""0.15：独立分贝偏移、画廊索引恢复/筛选/导出来源回归。"""
from pathlib import Path
from types import SimpleNamespace
import json
import numpy as np
import pytest
import soundfile as sf
from PIL import Image
from pengpeng.audio_mix import mix_samples
from pengpeng.service import Service
from pengpeng.storage import Store
from pengpeng.gallery import ensure_schema, classify, scan_gallery, texture_header


def test_independent_gain_samples_and_limiter(tmp_path):
    main, a, b, output = [tmp_path / n for n in ('main.wav','a.wav','b.wav','out.wav')]
    for p, level in [(main,.1),(a,.2),(b,.3)]: sf.write(p,np.full(8000,level),8000,subtype='FLOAT')
    report=mix_samples(main,[{'path':a,'delay':0,'gain_db':-6},{'path':b,'delay':1,'gain_db':6}],output)
    samples,_=sf.read(output)
    assert samples[100]==pytest.approx(.1+.2*10**(-6/20),abs=.0001)
    assert samples[8100]==pytest.approx(.3*10**(6/20),abs=.0001)
    assert report['gain_db']==[0,-6,6]
    report=mix_samples(main,[{'path':b,'delay':0,'gain_db':12}],output)
    assert report['gain']<1 and max(abs(sf.read(output)[0]))<=.981


@pytest.mark.parametrize('value',[True,float('nan'),float('inf'),-31,13,'-2'])
def test_reject_invalid_gain(tmp_path,value):
    s=Service(tmp_path)
    with pytest.raises(ValueError): s.save_settings(paired_gain_db=value)
    assert s.settings['paired_gain_db']==-2


def test_gain_plan_precedence_restart_and_preview_cache(tmp_path):
    s=Service(tmp_path);s.cache=tmp_path/'cache';s.cache.mkdir()
    s.save_settings(paired_gain_db=-8,general_gain_db=3)
    s=Service(tmp_path);s.cache=tmp_path/'cache'
    assert s.settings['paired_gain_db']==-8
    s.card_audio=lambda *args:{'items':[
        {'id':'v','kind':'voice','name':'v','group':'play'},
        {'id':'p','kind':'sound','name':'p','group':'play'}]}
    s.general_audio=lambda *args:{'items':[
        {'id':'p','kind':'sound','name':'p','timing':{'resolved':True,'anchor':'card_event','seconds':.2}},
        {'id':'g','kind':'sound','name':'g'}], 'errors':[]}
    tracks=s.audio_plan('card','v',paired_audio=True,general_audio=True)['tracks']
    assert [(x['id'],x['gain_db']) for x in tracks]==[('p',-8),('g',3)]
    def audio(assetid,**kwargs):
        p=tmp_path/(assetid+'.wav')
        if not p.exists():sf.write(p,np.full(800,.1),8000)
        return {'samples':[{'path':str(p),'name':assetid}]}
    s.audio=audio
    first=s.playback_audio('v','card',paired_audio=True)
    s.save_settings(paired_gain_db=-3)
    second=s.playback_audio('v','card',paired_audio=True)
    assert first['samples'][0]['path']!=second['samples'][0]['path']
    s.root=tmp_path/'game';s.store=Store(tmp_path/'db')
    exported=s.export(assetids=['v'],context_cardid='card',mix_voice=True,paired_audio=True)
    assert not exported['errors']
    assert Path(exported['files'][0]).read_bytes()==Path(second['samples'][0]['path']).read_bytes()
    s.store.close()


def gallery_service(tmp_path):
    s=Service(tmp_path);s.store=Store(tmp_path/'db');s.root=tmp_path/'game'
    s.cache=tmp_path/'cache';s.cache.mkdir();ensure_schema(s.store)
    return s


def row(identity,name,width,height,category):
    return (identity,'bundle','cab',identity,name,'source/'+name,width,height,category,
            '横向' if width>height else '近方形','冰封王座 · 场景说明','global')


def test_gallery_filters_search_paging_and_favorites(tmp_path):
    s=gallery_service(tmp_path)
    with s.store.db:
        s.store.db.executemany('INSERT INTO gallery VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',[
            row('a','ICC_Background',2048,1024,'场景 / 背景'),
            row('b','Atlas',4096,4096,'图集 / 动画序列'),
            row('c','KeyArt',1024,1024,'宣传 / 加载画面')])
    assert s.list_gallery(category='绘画精选')['total']==2
    assert s.list_gallery(query='冰封王座 ICC',orientation='横向')['items'][0]['id']=='a'
    assert s.list_gallery(resolution=3840)['total']==1
    assert s.list_gallery(limit=1,offset=1,sort='pixels')['items'][0]['id']=='a'
    s.favorite('gallery','a')
    assert s.list_gallery(favorites=True)['total']==1
    assert s.list_gallery(category="' OR 1=1 --")['total']==0
    s.store.close()


def test_gallery_metadata_does_not_include_pixels():
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode
    children=[TypeTreeNode(1,'int',n,4,1,[]) for n in ['m_Width','m_Height','image data']]
    root=TypeTreeNode(0,'Texture2D','Base',-1,1,children)
    import struct
    from UnityPy.streams import EndianBinaryReader
    reader=EndianBinaryReader(struct.pack('<iii',2048,1024,0x12345678), endian='<')
    obj=SimpleNamespace(_get_typetree_node=lambda:root,reader=reader,assets_file=None,
                        reset=lambda:setattr(reader,'Position',0))
    assert texture_header(obj)==('',2048,1024)
    assert reader.Position==8  # 像素正文未读取：不仅检查节点结构，还检查实际流位置。
    assert len(root.m_Children)==3



def test_gallery_resume_and_failed_object_retry(tmp_path,monkeypatch):
    s=gallery_service(tmp_path);bundle=tmp_path/'bundle';bundle.write_bytes(b'fake')
    obj=SimpleNamespace(type=SimpleNamespace(name='Texture2D'),assets_file=SimpleNamespace(name='cab'),path_id=1)
    loads=[]
    def load(name):loads.append(name);return SimpleNamespace(container={},objects=[obj])
    s.reader=SimpleNamespace(source_paths=lambda:{'bundle':bundle},cache={},load=load)
    import pengpeng.gallery as gallery
    monkeypatch.setattr(gallery,'texture_header',lambda obj:('KeyArt',2048,1024))
    job=scan_gallery(s);next(job);job.close()
    assert not s.list_gallery()['indexed'] and s.list_gallery()['total']==1
    list(scan_gallery(s));assert len(loads)==1 and s.list_gallery()['indexed']
    bundle.write_bytes(b'changed')
    monkeypatch.setattr(gallery,'texture_header',lambda obj:(_ for _ in ()).throw(ValueError('坏纹理')))
    with pytest.raises(ValueError):list(scan_gallery(s))
    assert not s.list_gallery()['indexed'] and s.list_gallery()['errors']
    monkeypatch.setattr(gallery,'texture_header',lambda obj:('KeyArt',2048,1024))
    list(scan_gallery(s));assert s.list_gallery()['total']==1 and not s.list_gallery()['errors']
    s.store.close()


def test_gallery_export_keeps_dimensions_alpha_and_provenance(tmp_path):
    s=gallery_service(tmp_path)
    with s.store.db:s.store.db.execute('INSERT INTO gallery VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',row('a','KeyArt',1024,512,'宣传 / 加载画面'))
    obj=SimpleNamespace(type=SimpleNamespace(name='Texture2D'),assets_file=SimpleNamespace(name='cab'),path_id='a',
                        read=lambda:SimpleNamespace(image=Image.new('RGBA',(1024,512),(120,30,40,64))))
    s.reader=SimpleNamespace(load=lambda _:SimpleNamespace(objects=[obj]))
    result=s.export(gallery_id='a')
    with Image.open(result['files'][0]) as image:
        assert image.size==(1024,512) and image.getpixel((0,0))==(120,30,40,64)
    report=json.loads((Path(result['folder'])/'export-report.json').read_text('utf-8'))
    assert report['image_source']['cab']=='cab' and report['image_source']['source']=='source/KeyArt'
    rgb=s.export(gallery_id='a',gallery_rgb=True)
    with Image.open(rgb['files'][0]) as image: assert image.mode=='RGB'
    s.store.close()


def test_gallery_classification_explains_context():
    assert classify('EventSystem_FestivalOfLegends','','initial')[0]=='图集 / 动画序列'
    assert classify('GenFX_Starburst','','cardtexture')[0]=='特效纹理'
    assert '酒馆战棋' in classify('BaconLobby_KeyArt','','initial')[1]
    assert '暗影崛起' in classify('Adv_DAL_Streets_Illustration','','initial')[1]
