"""Offline regression tests: no real requests, no git writes, no secrets."""
import copy
import csv
import hashlib
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image

from insta_auto import publish_guard as G
from insta_auto import threads_policy


@pytest.fixture(autouse=True)
def publishing_policy_before_pause(monkeypatch):
    """Exercise normal channel behavior using only offline adapters and fake HTTP."""
    monkeypatch.setattr(threads_policy, 'PAUSED', False)

from insta_auto.history_sync import append_confirmed

BEFORE = datetime(2026,12,6,23,59,tzinfo=G.KST)
AFTER = datetime(2026,12,7,0,0,tzinfo=G.KST)

class Fake:
    def __init__(self, *, ready_fail=(), prepare_fail=(), send_fail=(), holds=()):
        self.ready_fail, self.prepare_fail, self.send_fail, self.holds = map(set,(ready_fail,prepare_fail,send_fail,holds))
        self.sent, self.prepared, self.checked = [],[],[]
    def ready(self,k):
        if k in self.ready_fail: raise RuntimeError('missing token')
    def preflight(self,k,p,e):
        self.checked.append(k)
        if k in self.holds: raise G.Hold('recent duplicate')
    def prepare(self,k,saved):
        self.prepared.append((k,saved))
        if k in self.prepare_fail: raise RuntimeError('container failed before publish')
        return saved or 'container-'+k
    def send(self,k,cid):
        self.sent.append(k)
        if k in self.send_fail: raise TimeoutError('may already be public')
        return 'remote-'+k


def make(root,name='first',*,prefix='new',approved=True,mode='immediate',slot=None,reel=True,threads=True,story=False):
    p=root/name
    (p/'out').mkdir(parents=True)
    titles=['두부 달걀전','시립과학관 관람','어린이 우산 안전','세탁기 통세척','사과 고르는 기준']
    # Different prefixes distinguish unrelated sets in tests.
    post={'policy_version':2,'bundle_title':prefix+' 혼합 주제 묶음','approved':approved,'publish_mode':mode,'feed_format':'carousel',
          'slides':[{'topic_id':f'{prefix}-topic-{i}','topic_title':prefix+' '+t,'topic_category':'육아','topic_aliases':[], 'type':'prebuilt','alt':'alt'} for i,t in enumerate(titles,1)],
          'reel':{'enabled':reel,'share_to_feed':False},'threads':{'enabled':threads},'story':{'enabled':story}}
    if slot is not None: post['slot']=slot
    write(p,post)
    for name in G.SLIDES:
        color = tuple(hashlib.sha256((prefix + name).encode()).digest()[:3])
        Image.new('RGB', (16, 16), color).save(p/'out'/name)
    for n in ['caption.txt','threads.txt','reel.mp4','story.jpg']:
        (p/'out'/n).write_bytes((prefix+n).encode())
    return p,post

def write(p,post): (p/'post.json').write_text(json.dumps(post,ensure_ascii=False),encoding='utf-8')

@pytest.fixture
def env(tmp_path):
    content=tmp_path/'content'; content.mkdir()
    state=tmp_path/'state.json'; G.atomic_state(state,{})
    hist=tmp_path/'history.csv'; hist.write_bytes('\ufeff생성일,분류,제목\r\n'.encode())
    return content,state,hist

def run(p,env,fake=None,now=AFTER,dry=False,checkpoint=None):
    _,s,h=env; fake=fake or Fake()
    return G.publish(p,s,h,fake,now=now,dry_run=dry,checkpoint=checkpoint or (lambda _:None))


def test_boundary_and_frozen_plan(env):
    p,_=make(env[0]); f=Fake(prepare_fail=['ig_reel'])
    r=run(p,env,f,BEFORE)
    assert r['required']==['ig_carousel','ig_reel'] and r['pending']==['ig_reel']
    f2=Fake(); r=run(p,env,f2,AFTER)
    assert r['complete'] and f2.sent==['ig_reel'] and 'threads' not in r['required']

def test_threads_start_and_all_five_images(env):
    p,_=make(env[0]); f=Fake(); r=run(p,env,f)
    assert r['complete'] and f.sent==['ig_carousel','ig_reel','threads']

def test_threads_disabled_and_optional_story(env):
    p,_=make(env[0],threads=False,reel=False,story=True); f=Fake(); r=run(p,env,f)
    assert r['complete'] and f.sent==['ig_carousel','ig_story']

def test_missing_threads_token_only_retry_threads(env):
    p,_=make(env[0]); f=Fake(ready_fail=['threads']); r=run(p,env,f)
    assert r['pending']==['threads'] and not r['complete']
    f=Fake(); r=run(p,env,f); assert r['complete'] and f.sent==['threads']

def test_reel_not_omitted_after_feed_threads_success(env):
    p,_=make(env[0]); f=Fake(prepare_fail=['ig_reel']); r=run(p,env,f)
    assert r['pending']==['ig_reel'] and r['published'].keys()=={'ig_carousel','threads'}
    assert G.due_posts(env[0],env[1],AFTER+timedelta(hours=5))==[p]
    f=Fake(); assert run(p,env,f)['complete'] and f.sent==['ig_reel']

def test_ambiguous_send_never_repeated(env):
    p,_=make(env[0]); f=Fake(send_fail=['threads']); r=run(p,env,f)
    assert r['ambiguous']==['threads'] and r['pending']==['threads']
    f=Fake(); r=run(p,env,f); assert f.sent==[] and not r['complete']
    assert G.due_posts(env[0],env[1],AFTER+timedelta(hours=5))==[]

def test_crash_after_public_send_leaves_durable_marker(env):
    p,_=make(env[0],reel=False,threads=False); durable={}; f=Fake()
    def checkpoint(path):
        nonlocal durable
        data=G.read_state(path); entry=next(iter(data.values()))
        if entry.get('ig_carousel'): raise OSError('push failed after send')
        durable=copy.deepcopy(data)
    with pytest.raises(G.CheckpointError): run(p,env,f,checkpoint=checkpoint)
    assert f.sent==['ig_carousel'] and next(iter(durable.values()))['_attempts'].get('ig_carousel')
    # Model a fresh checkout of remote state, not local unpushed success.
    G.atomic_state(env[1],durable); f=Fake(); r=run(p,env,f)
    assert f.sent==[] and r['ambiguous']==['ig_carousel']

def test_checkpoint_failure_before_send(env):
    p,_=make(env[0]); f=Fake()
    def checkpoint(path): raise OSError('non-fast-forward')
    with pytest.raises(G.CheckpointError): run(p,env,f,checkpoint=checkpoint)
    assert not f.sent and not f.prepared

def test_dry_run_no_state_history_write(env):
    p,_=make(env[0]); before=[x.read_bytes() for x in env[1:]]
    r=run(p,env,dry=True); assert r['complete'] and r['dry_run']
    assert [x.read_bytes() for x in env[1:]]==before

def test_renamed_folder_same_bundle(env):
    p,_=make(env[0]); r1=run(p,env)
    renamed=env[0]/'different-date-and-folder'; p.rename(renamed)
    f=Fake(); r2=run(renamed,env,f)
    assert r2['bundle_id']==r1['bundle_id'] and r2['complete'] and not f.sent

def test_partial_overlap_and_different_title_same_id(env):
    p,post=make(env[0]); run(p,env)
    q,new=make(env[0],'second',prefix='other'); new['slides'][0]['topic_id']=post['slides'][0]['topic_id']; write(q,new)
    with pytest.raises(G.Hold,match='중복'): run(q,env)

def test_different_id_same_title_normalized(env):
    p,post=make(env[0]); run(p,env)
    q,new=make(env[0],'second',prefix='other'); new['slides'][0]['topic_title']=post['slides'][0]['topic_title'].replace(' ',' · '); write(q,new)
    with pytest.raises(G.Hold,match='중복'): run(q,env)

def test_reordered_or_changed_pending_bundle_held(env):
    p,post=make(env[0]); run(p,env,Fake(ready_fail=['threads']))
    post['slides'].reverse(); write(p,post)
    with pytest.raises(G.Hold,match='승인본 변경'): run(p,env)

def test_history_bom_child_and_alias_overlap(env):
    p,post=make(env[0]); post['slides'][0]['topic_aliases']=['국립중앙박물관 어린이박물관']; write(p,post)
    with env[2].open('a',encoding='utf-8',newline='') as f: csv.writer(f).writerow(['2026-12-06','여행','박물관 묶음 > 국립중앙박물관 어린이박물관'])
    with pytest.raises(G.Hold,match='중복'): run(p,env)

def test_legacy_alias_and_no_backfill(env):
    name='2026-12-05_0730_humidifier'; G.atomic_state(env[1],{name:{'ig_carousel':G.legacy_catalog()[name]['feed_id'],'ig_story_video':'old-story'}})
    p,post=make(env[0],name=name)
    with pytest.raises(G.Hold,match='과거 게시 폴더'): run(p,env)
    q,new=make(env[0],'new-name',prefix='other'); new['slides'][0]['topic_title']='아기방 가습기 관리 5가지'; write(q,new)
    with pytest.raises(G.Hold,match='중복'): run(q,env)
    assert G.read_state(env[1])[name]=={'ig_carousel':G.legacy_catalog()[name]['feed_id'],'ig_story_video':'old-story'}

def test_unknown_legacy_fails_closed(env):
    G.atomic_state(env[1],{'unknown':{'ig_image':'old'}})
    p,_=make(env[0]);
    with pytest.raises(G.Hold,match='미매핑'): run(p,env)

def test_immediate_dispatch_and_explicit_schedule(env):
    p,_=make(env[0]); assert G.due_posts(env[0],env[1],AFTER)==[]
    q,_=make(env[0],'scheduled',prefix='scheduled',mode='scheduled',slot='2026-12-07 09:17')
    t=AFTER+timedelta(hours=9,minutes=17)
    assert G.due_posts(env[0],env[1],t-timedelta(minutes=1))==[]
    assert G.due_posts(env[0],env[1],t)==[q]
    assert G.due_posts(env[0],env[1],t+timedelta(hours=3))==[]
    with pytest.raises(G.Hold,match='예약시각 이전'): run(q,env,now=t-timedelta(minutes=1))
    assert run(p,env)['complete']

def test_approval_and_explicit_schedule_required(env):
    p,post=make(env[0],approved=False)
    with pytest.raises(G.Hold,match='approved'): run(p,env)
    post['approved']=True;post['slot']='2026-12-07 09:00';write(p,post)
    with pytest.raises(G.Hold,match='명시 예약'): run(p,env)

@pytest.mark.parametrize('change', ['six','four','single','duplicate_topic','duplicate_image','cover','shared_reel','legacy'])
def test_invalid_post_is_blocked(env,change):
    p,post=make(env[0])
    if change=='six': (p/'out'/'slide_06.jpg').write_bytes(b'extra')
    if change=='four': (p/'out'/'slide_05.jpg').unlink()
    if change=='single': post['feed_format']='single_image'
    if change=='duplicate_topic': post['slides'][1]['topic_id']=post['slides'][0]['topic_id']
    if change=='duplicate_image': (p/'out'/G.SLIDES[1]).write_bytes((p/'out'/G.SLIDES[0]).read_bytes())
    if change=='cover': post['slides'][0]['type']='cover'
    if change=='shared_reel': post['reel']['share_to_feed']=True
    if change=='legacy': post.pop('policy_version')
    write(p,post); f=Fake()
    with pytest.raises(G.Hold): run(p,env,f)
    assert not f.sent

def test_recent_duplicate_blocks_initial_bundle(env):
    p,_=make(env[0]); f=Fake(holds=['threads']); r=run(p,env,f)
    assert r['blocked'] and not f.sent and not r['complete']

def test_history_missing_fails_closed(env):
    p,_=make(env[0]); env[2].unlink(); f=Fake()
    with pytest.raises(G.Hold,match='history.csv 접근 불가'): run(p,env,f)
    assert not f.sent

def test_history_append_idempotent_preserves_bytes(env):
    p,_=make(env[0]); old=env[2].read_bytes()
    run(p,env,Fake(ready_fail=['threads']))
    assert append_confirmed(env[1],env[2])==6
    assert env[2].read_bytes().startswith(old)
    before=env[2].read_bytes(); assert append_confirmed(env[1],env[2])==0 and env[2].read_bytes()==before
    assert len(G.read_history(env[2]))==6


def test_pending_report_does_not_call_ambiguous_complete(env):
    p,_=make(env[0]); r=run(p,env,Fake(send_fail=['threads']))
    report=G.pending_report(env[1])[r['bundle_id']]
    assert report['pending']==['threads'] and report['retryable']==[] and report['ambiguous']==['threads']


def test_offline_reconciliation_verified_id(env):
    from insta_auto.reconcile_state import propose
    p,_=make(env[0]); r=run(p,env,Fake(send_fail=['threads']))
    state=G.read_state(env[1]); new=propose(state,r['bundle_id'],'threads',remote_id='123456789',evidence='가짜 테스트 검증 기록',now=AFTER)
    assert not G.pending(new[r['bundle_id']]) and state==G.read_state(env[1])


def test_offline_reconciliation_verified_not_sent(env):
    from insta_auto.reconcile_state import propose
    p,_=make(env[0]); r=run(p,env,Fake(send_fail=['threads']))
    state=G.read_state(env[1]); new=propose(state,r['bundle_id'],'threads',not_published=True,evidence='가짜 테스트 검증 기록',now=AFTER)
    assert G.retryable(new[r['bundle_id']])==['threads'] and '_threads_container' not in new[r['bundle_id']]
    assert state==G.read_state(env[1])


def test_due_uses_unchanged_copy_for_pending_bundle(env):
    p,post=make(env[0],name='z-original'); run(p,env,Fake(ready_fail=['threads']))
    q=env[0]/'a-changed-copy'; shutil.copytree(p,q)
    (q/'out'/'caption.txt').write_text('changed',encoding='utf-8')
    assert G.due_posts(env[0],env[1],AFTER)==[p]


def test_reviewed_production_row_does_not_confirm_or_bypass_publication(env):
    p, post = make(env[0])
    row = {'생성일': '2026-12-06', '분류': '육아', '제목': post['slides'][0]['topic_title']}
    with env[2].open('a', encoding='utf-8', newline='') as history:
        csv.writer(history).writerow(row.values())

    fake = Fake()
    with pytest.raises(G.Hold, match='게시 여부는 미확정'):
        run(p, env, fake)
    assert not fake.sent and not G.read_state(env[1])
    post['history_rows'] = [row]
    write(p, post)
    assert run(p, env, fake)['complete']
    assert fake.sent == ['ig_carousel', 'ig_reel', 'threads']

    q, other = make(env[0], 'later', prefix='another')
    other['slides'][0]['topic_title'] = row['제목']
    other['history_rows'] = [row]
    write(q, other)
    with pytest.raises(G.Hold, match='묶음과 주제 중복'):
        run(q, env)


def test_partial_retry_after_history_sync(env):
    p, _ = make(env[0])
    run(p, env, Fake(ready_fail=['threads']))
    assert append_confirmed(env[1], env[2]) == 6
    retry = Fake()
    assert run(p, env, retry)['complete'] and retry.sent == ['threads']


def test_metadata_only_change_blocks_same_pixels_across_bundles(env):
    p, _ = make(env[0])
    run(p, env)
    q, _ = make(env[0], 'renamed-and-retitled', prefix='fresh')
    original = (p/'out'/G.SLIDES[0]).read_bytes()
    # Insert a legal JPEG comment without recompressing the image.
    (q/'out'/G.SLIDES[3]).write_bytes(original[:2] + b'\xff\xfe\x00\x06memo' + original[2:])
    with pytest.raises(G.Hold, match='이미지 재사용'):
        run(q, env)


def test_archive_includes_removed_folder_and_launch_day_record(env):
    archive = G.legacy_catalog()
    single = archive['2026-12-06_1645_xmas-deals']
    carousel = archive['2026-12-06_1930_christmas-deals-carousel']
    assert single['feed_id'] != carousel['feed_id']
    assert len(single['image_sha256']) == 1 and len(carousel['image_sha256']) == 5
    assert set(single['rgb_sha256']).isdisjoint(carousel['rgb_sha256'])
    state = {'2026-12-07_0730_block-play': {'ig_image': '18162332953474233'}}
    p, post = make(env[0])
    _, hashes = G.payload(post, p, G.required(post, AFTER))
    G.validate_new(post, state, [], hashes)
    hashes[G.SLIDES[-1]] = single['image_sha256'][0]
    with pytest.raises(G.Hold, match='xmas-deals'):
        G.validate_new(post, state, [], hashes)


def test_utc_clock_at_korean_midnight(env):
    from datetime import timezone
    p, post = make(env[0])
    utc = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    assert 'threads' not in G.required(post, utc - timedelta(seconds=1))
    assert 'threads' in G.required(post, utc)


def test_new_bundle_cannot_reuse_partially_published_folder(env):
    p, post = make(env[0])
    run(p, env, Fake(send_fail=['threads']))
    for slide in post['slides']:
        slide['topic_id'] = 'changed-' + slide['topic_id']
    write(p, post)
    with pytest.raises(G.Hold, match='기존 게시 폴더'):
        run(p, env)


def test_invalid_manifest_does_not_hide_due_sibling(env):
    bad = env[0] / 'bad'
    bad.mkdir()
    (bad / 'post.json').write_text('{', encoding='utf-8')
    p, _ = make(env[0], mode='scheduled', slot='2026-12-07 00:00')
    assert G.due_posts(env[0], env[1], AFTER) == [p]


def test_pause_blocks_frozen_send_and_allows_remaining_instagram(env, monkeypatch):
    p, _ = make(env[0])
    r = run(p, env, Fake(ready_fail=['ig_reel', 'threads']))
    assert r['pending'] == ['ig_reel', 'threads']
    monkeypatch.setattr(threads_policy, 'PAUSED', True)
    (p/'out'/'threads.txt').unlink()
    assert G.due_posts(env[0], env[1], AFTER) == [p]
    f = Fake()
    r = run(p, env, f)
    assert r['paused'] == ['threads'] and r['complete']
    assert f.checked == f.sent == ['ig_reel']
    assert G.due_posts(env[0], env[1], AFTER) == []
    assert G.pending_report(env[1]) == {}
