"""Integration tests to run after applying the patch in the pinned media checkout."""
import json
from pathlib import Path
from datetime import datetime

import pytest
from PIL import Image
from insta_auto import pipeline, config as C
from insta_auto.api import InstagramClient, ThreadsClient, ApiError
from insta_auto.captions import build_ig_caption, build_threads_text
from insta_auto import publish_guard as G
from insta_auto import threads_policy


@pytest.fixture(autouse=True)
def publishing_policy_before_pause(monkeypatch):
    """Exercise normal channel behavior using only offline adapters and fake HTTP."""
    monkeypatch.setattr(threads_policy, 'PAUSED', False)



@pytest.fixture
def fixture(tmp_path, monkeypatch):
    p=tmp_path/'content'/'v2'; out=p/'out'; out.mkdir(parents=True)
    state=tmp_path/'state.json'; G.atomic_state(state,{})
    history=tmp_path/'history.csv'; history.write_text('생성일,분류,제목\n',encoding='utf-8-sig')
    monkeypatch.setattr(pipeline,'STATE',state); monkeypatch.setenv('HISTORY_CSV',str(history))
    post={'policy_version':2,'bundle_title':'서로 다른 다섯 가지','approved':True,'feed_format':'carousel','reel':{'enabled':False},
          'slides':[{'topic_id':f'example-topic-{i}','topic_title':t,'topic_category':'생활','type':'prebuilt','alt':t} for i,t in enumerate(['두부전','시립미술관','우산 안전','욕실 청소','사과 고르는 법'],1)],
          'caption':{'hook':'다섯 가지를 확인해요','summary':'두부전 미술관 우산 청소 사과','hashtags':['a','b','c']},
          'threads':{'enabled':True,'text':'정리했어요✨\n01 · 두부전\n02 · 미술관\n03 · 우산\n04 · 청소\n05 · 사과\n저장해두세요\n#a #b #c'}}
    (p/'post.json').write_text(json.dumps(post,ensure_ascii=False),encoding='utf-8')
    for i,n in enumerate(G.SLIDES): Image.new('RGB',(1080,1080),(i*40,20,80)).save(out/n)
    (out/'caption.txt').write_text(build_ig_caption(post['caption']),encoding='utf-8')
    text,topic=build_threads_text(post['threads']); (out/'threads.txt').write_text(text+f'\n\n[topic_tag: {topic}]',encoding='utf-8')
    return p,state


def test_actual_pipeline_dry_run(fixture,monkeypatch):
    p,state=fixture
    # The real API clients must never touch HTTP during dry-run.
    def forbidden(*a,**kw): raise AssertionError('network forbidden')
    import requests
    monkeypatch.setattr(requests.Session,'request',forbidden)
    before=state.read_bytes()
    assert pipeline.check(p)==[]
    r=pipeline.publish_post(p,C.Settings(),now=datetime(2026,12,7,0,0,tzinfo=C.KST))
    assert r['complete'] and set(r['published'])=={'ig_carousel','threads'} and state.read_bytes()==before


def test_actual_pipeline_before_threads_start(fixture):
    p,_=fixture
    r=pipeline.publish_post(p,C.Settings(),now=datetime(2026,12,6,23,59,tzinfo=C.KST))
    assert r['complete'] and list(r['published'])==['ig_carousel']


@pytest.mark.parametrize('client,path',[(InstagramClient,'media_publish'),(ThreadsClient,'threads_publish')])
def test_non_idempotent_post_never_retries_5xx(client,path):
    calls=[]
    class Resp:
        status_code=503; content=b'1'
        def json(self):return {'error':{'message':'server error','code':1}}
    class Session:
        def request(self,method,url,**kw): calls.append(url);return Resp()
    c=client('https://invalid.test','fake-token','fake-user',False,session=Session())
    with pytest.raises(ApiError):c.publish('container')
    assert len(calls)==1 and calls[0].endswith(path)


@pytest.mark.parametrize("size", [(1080, 1080), (1080, 1350)])
def test_current_formats_and_disabled_threads(fixture, size):
    p, state = fixture
    post = json.loads((p/'post.json').read_text())
    post['threads'] = {'enabled': False, 'text': ''}
    (p/'post.json').write_text(json.dumps(post, ensure_ascii=False), encoding='utf-8')
    (p/'out'/'threads.txt').unlink()
    for i,n in enumerate(G.SLIDES): Image.new('RGB',size,(i*40,20,80)).save(p/'out'/n)
    assert pipeline.check(p) == []
    result = pipeline.publish_post(p,C.Settings(),now=datetime(2026,12,7,tzinfo=C.KST))
    assert result['complete'] and list(result['published']) == ['ig_carousel']


def test_mixed_aspect_ratio_rejected(fixture):
    p,_ = fixture
    Image.new('RGB',(1080,1350),'blue').save(p/'out'/G.SLIDES[0])
    assert any('비율' in problem for problem in pipeline.check(p))


def test_branch_live_blocked(fixture, monkeypatch):
    from insta_auto.__main__ import _live
    from types import SimpleNamespace
    monkeypatch.setenv('GITHUB_ACTIONS','true')
    monkeypatch.setenv('GITHUB_REF','refs/heads/review')
    with pytest.raises(SystemExit, match='main'):
        _live(SimpleNamespace(live=True),SimpleNamespace(live_publish=True))


def test_ig_403_does_not_guess_success():
    calls=[]
    class Resp:
        status_code=403; content=b'1'
        def json(self): return {'error': {'message':'request limit','code':4}}
    class Session:
        def request(self,method,url,**kw): calls.append((method,url)); return Resp()
    c=InstagramClient('https://invalid.test','fake','123',False,session=Session())
    with pytest.raises(ApiError): c.publish('container','same caption','CAROUSEL_ALBUM')
    assert [method for method, _ in calls] == ['POST', 'GET']


def test_story_and_reel_dry_run(fixture, monkeypatch):
    p, state=fixture
    post=json.loads((p/'post.json').read_text())
    post['reel']={'enabled':True,'share_to_feed':False}
    post['story']={'enabled':True}
    (p/'post.json').write_text(json.dumps(post,ensure_ascii=False),encoding='utf-8')
    # The simulated media file is never uploaded or decoded; metadata inspection stubbed for this API test.
    (p/'out'/'reel.mp4').write_bytes(b'fake video')
    Image.new('RGB',(1080,1920),'blue').save(p/'out'/'story.jpg')
    monkeypatch.setattr(pipeline,'video_metadata_report',lambda _: {})
    r=pipeline.publish_post(p,C.Settings(),now=datetime(2026,12,7,tzinfo=C.KST))
    assert r['complete'] and set(r['published'])=={'ig_carousel','ig_reel','ig_story','threads'}
    assert G.read_state(state)=={}


def test_prebuilt_build_keeps_reviewed_card_bytes(fixture):
    p, _ = fixture
    post = json.loads((p / 'post.json').read_text())
    for slide, name in zip(post['slides'], G.SLIDES):
        slide['image'] = 'out/' + name
    post['threads'] = {'enabled': False}
    (p / 'post.json').write_text(json.dumps(post), encoding='utf-8')
    before = [(p / 'out' / name).read_bytes() for name in G.SLIDES]
    assert pipeline.build(p) == p / 'out'
    assert [(p / 'out' / name).read_bytes() for name in G.SLIDES] == before
    assert pipeline.check(p) == []


def test_prelaunch_without_threads_copy_and_postlaunch_story_video(fixture, monkeypatch):
    p, _ = fixture
    post = json.loads((p / 'post.json').read_text())
    post['threads'] = {'enabled': True}
    post['reel'] = {'enabled': True, 'as': 'story', 'share_to_feed': False}
    (p / 'post.json').write_text(json.dumps(post), encoding='utf-8')
    (p / 'out' / 'threads.txt').unlink()
    (p / 'out' / 'reel.mp4').write_bytes(b'offline')
    monkeypatch.setattr(pipeline, 'video_metadata_report', lambda _: {})
    from types import SimpleNamespace
    monkeypatch.setattr('subprocess.run', lambda *a, **k: SimpleNamespace(stdout='15'))
    stamp = datetime(2026, 12, 6, 23, 59, tzinfo=C.KST)
    result = pipeline.publish_post(p, C.Settings(), now=stamp)
    assert set(result['published']) == {'ig_carousel', 'ig_story_video'}
    with pytest.raises(G.Hold, match='규칙 검사 실패'):
        pipeline.publish_post(p, C.Settings(), now=G.THREADS_START)


def test_rate_limit_recovers_one_verified_id_without_second_post(monkeypatch):
    from datetime import timezone
    c = InstagramClient('https://invalid.test', 'fake', '123', False)
    calls = []
    def reply(method, path, params):
        calls.append((method, path))
        if method == 'POST':
            raise ApiError('media_publish 실패 (403, code 4): rate limited')
        if path == 'container':
            return {'status_code': 'PUBLISHED'}
        return {'data': [{'id': '456', 'caption': 'exact', 'media_type': 'CAROUSEL_ALBUM',
                          'timestamp': datetime.now(timezone.utc).isoformat()}]}
    monkeypatch.setattr(c, '_req', reply)
    assert c.publish('container', 'exact', 'CAROUSEL_ALBUM') == '456'
    assert calls == [('POST', '123/media_publish'), ('GET', 'container'), ('GET', '123/media')]


def test_threads_recent_duplicate_is_found_before_container_creation(fixture, monkeypatch):
    from insta_auto.publisher_v2 import Adapter
    p, _ = fixture
    adapter = Adapter(p, C.Settings(threads_user_id='123', threads_token='fake'), dry_run=False)
    adapter.ready('threads')
    def recent(method, path, params):
        assert (method, path) == ('GET', '123/threads')
        return {'data': [{'id': '789', 'text': adapter.text}]}
    monkeypatch.setattr(adapter.th, '_req', recent)
    with pytest.raises(G.Hold, match='789'):
        adapter.preflight('threads', adapter.post, {'_plan': ['ig_carousel', 'threads']})
