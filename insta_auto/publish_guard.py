"""Publication policy and durable, per-surface idempotency (no network here)."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import subprocess
import tempfile
import unicodedata
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

from . import threads_policy

KST = ZoneInfo('Asia/Seoul')
THREADS_START = datetime(2026, 12, 7, tzinfo=KST)
SLIDES = tuple(f'slide_{i:02d}.jpg' for i in range(1, 6))
SURFACES = ('ig_carousel', 'ig_reel', 'ig_story', 'ig_story_video', 'threads')
log = logging.getLogger('insta_auto')
class Hold(RuntimeError):
    """Cannot safely publish; operator review required."""


class CheckpointError(RuntimeError):
    """Stop the entire run if a durable state write cannot be confirmed."""


def norm(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', str(value)).casefold() if c.isalnum())


def hash_bytes(b):
    return hashlib.sha256(b).hexdigest()


def pixel_digest(source):
    # Include dimensions so a different layout of identical byte values is distinct.
    with Image.open(source) as image:
        rgb = image.convert('RGB')
        h = hashlib.sha256(f'{rgb.width}x{rgb.height}:RGB:'.encode('ascii'))
        h.update(rgb.tobytes())
        return h.hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def parse_time(value):
    if not isinstance(value, str) or not re.match(r'^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}', value):
        raise Hold('slot/시간은 문자열이어야 합니다')
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as e:
        raise Hold('시간 형식 오류: ' + value) from e
    return dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)


def slot_time(post):
    mode = post.get('publish_mode', 'immediate')
    if mode == 'immediate':
        if post.get('slot') is not None:
            raise Hold('즉시 게시에는 slot을 쓰지 않습니다. 명시 예약은 publish_mode=scheduled')
        return None
    if mode != 'scheduled' or not post.get('slot'):
        raise Hold('명시 예약은 publish_mode=scheduled 및 slot 필요')
    return parse_time(post['slot'])


def required(post, effective):
    keys = ['ig_carousel']
    if post.get('reel', {}).get('enabled', True):
        keys.append('ig_story_video' if post.get('reel', {}).get('as') == 'story' else 'ig_reel')
    if post.get('story', {}).get('enabled', False):
        keys.append('ig_story')
    if effective.astimezone(KST) >= THREADS_START and threads_policy.enabled(post):
        keys.append('threads')
    return keys


def topic_terms(slide):
    return {norm(v) for v in [slide['topic_title'], *slide.get('topic_aliases', [])] if norm(v)}


def overlap(a, b):
    # Conservative literal similarity, not semantic equivalence. Short words exact only.
    return any(x == y or (min(len(x), len(y)) >= 4 and (x in y or y in x)) for x in a for y in b)


def structure(post):
    if post.get('_publish_blocked'):
        raise Hold('게시 보류 표시가 남아 있습니다')
    if post.get('policy_version') != 2:
        raise Hold('구버전 게시물: 자동게시 금지, 5주제 형식 재검수 필요')
    slot_time(post)
    if post.get('feed_format', 'carousel') != 'carousel':
        raise Hold('피드는 5장 캐러셀만 허용')
    slides = post.get('slides')
    if not isinstance(slides, list) or len(slides) != 5:
        raise Hold('서로 다른 주제 5개 필요')
    if not isinstance(post.get('bundle_title'), str) or not norm(post['bundle_title']):
        raise Hold('bundle_title 필요')
    seen_ids, seen_terms = set(), set()
    for sl in slides:
        if not isinstance(sl, dict) or sl.get('type') == 'cover':
            raise Hold('독립 정보 카드 5장만 허용')
        ident = sl.get('topic_id', '')
        title, category = sl.get('topic_title'), sl.get('topic_category')
        aliases = sl.get('topic_aliases', [])
        if not isinstance(ident, str) or not re.fullmatch(r'[a-z0-9][a-z0-9._-]{2,127}', ident):
            raise Hold('고정 topic_id 필요 (ASCII 소문자·숫자·._-)')
        if not isinstance(title, str) or not norm(title) or not isinstance(category, str) or not norm(category):
            raise Hold('각 카드의 topic_title, topic_category 필요')
        if not isinstance(aliases, list) or any(not isinstance(x, str) or not norm(x) for x in aliases):
            raise Hold('topic_aliases는 빈 문자열 없는 배열')
        terms = topic_terms(sl)
        if ident in seen_ids or overlap(seen_terms, terms):
            raise Hold('캐러셀 내부 주제 중복: ' + title)
        seen_ids.add(ident); seen_terms.update(terms)
    reel = post.get('reel', {})
    if reel.get('enabled', True) and (reel.get('as', 'reels') not in ('reels', 'story') or reel.get('share_to_feed', False) is not False):
        raise Hold('릴스는 릴스 탭에만 게시')
    return slides


def bundle_id(post):
    return 'bundle:' + hash_bytes(canonical(sorted(s['topic_id'] for s in structure(post))))


def payload(post, post_dir, plan, saved_hashes=None):
    out = post_dir / 'out'
    found = sorted(p.name for p in out.glob('slide_*.jpg'))
    if found != list(SLIDES):
        raise Hold('slide_01.jpg~slide_05.jpg 정확히 5장 필요')
    names = [*SLIDES, 'caption.txt']
    if 'threads' in plan: names.append('threads.txt')
    if 'ig_reel' in plan or 'ig_story_video' in plan: names.append('reel.mp4')
    if 'ig_story' in plan: names.append('story.jpg')
    hashes = {}
    for name in names:
        if name == 'threads.txt' and threads_policy.PAUSED and saved_hashes is not None:
            hashes[name] = saved_hashes[name]
            continue
        path = out / name
        if not path.is_file() or not path.stat().st_size:
            raise Hold('파일 없음/빈 파일: ' + name)
        # streaming hash avoids loading videos into memory
        with path.open('rb') as f:
            h = hashlib.sha256()
            for chunk in iter(lambda: f.read(1024 * 1024), b''): h.update(chunk)
        hashes[name] = h.hexdigest()
    if len({hashes[n] for n in SLIDES}) != 5:
        raise Hold('동일 이미지 반복')
    # Preserve the original payload fingerprint including file bytes and slide order.
    fingerprint = hash_bytes(canonical({'post': post, 'files': hashes}))
    pixels = [pixel_digest(out / name) for name in SLIDES]
    if len(set(pixels)) != len(SLIDES):
        raise Hold('동일 이미지 반복 (픽셀 일치)')
    hashes['_rgb'] = pixels
    return fingerprint, hashes


def read_state(path):
    if not path.exists(): return {}
    st = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(st, dict) or any(not isinstance(x, dict) for x in st.values()):
        raise Hold('게시 기록 형식 오류')
    return st


def atomic_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.published-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False, indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def git_checkpoint(path):
    """Commit and push before any irreversible publish. Never overwrite/rebase on conflict."""
    root = path.resolve().parent.parent
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('PUBLISH_CHECKPOINT') != 'git-main':
        raise Hold('실게시에는 단일 Actions workflow와 durable checkpoint 필요')
    if os.environ.get('GITHUB_REF') != 'refs/heads/main':
        raise Hold('main 브랜치에서만 게시 허용')
    rel = path.resolve().relative_to(root).as_posix()
    if rel != 'state/published.json': raise Hold('예상하지 못한 state 경로')
    def git(*args, **kwargs):
        return subprocess.run(['git', '-C', str(root), *args], check=True, **kwargs)
    git('add', '--', rel)
    rc = subprocess.run(['git','-C',str(root),'diff','--cached','--quiet','--',rel]).returncode
    if rc not in (0, 1): raise Hold('git diff 실패')
    if rc == 1:
        git('commit', '--only', '-m', 'publication checkpoint [skip ci]', '--', rel)
    # Even an already committed checkpoint must be confirmed pushed.
    git('push', 'origin', 'HEAD:refs/heads/main')


def read_history(path):
    if not path.is_file(): raise Hold('history.csv 접근 불가: 게시 차단')
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ['생성일','분류','제목']:
            raise Hold('history.csv 헤더 오류')
        rows = []
        for row in reader:
            if None in row or any(not row.get(k) for k in reader.fieldnames):
                raise Hold('history.csv 행 오류')
            rows.append(row)
        return rows


def history_terms(rows):
    # Legacy format includes both bundle and bundle > child rows. Both block new creation.
    return {norm(p) for row in rows for p in row['제목'].split('>') if norm(p)}


@lru_cache(maxsize=1)
def legacy_catalog():
    # Immutable image bytes at the commits that first recorded the feed IDs.
    # Folders may since have been replaced or removed from the current checkout.
    return json.loads(Path(__file__).with_name('legacy_publications.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=128)
def legacy_from_git(folder, feed_id):
    """Recover legacy posts first published between the catalog snapshot and rollout."""
    if not re.fullmatch(r'[a-zA-Z0-9_.-]+', folder) or not str(feed_id).isdigit():
        raise Hold('미매핑 과거 기록: ' + folder)
    root = Path(__file__).resolve().parent.parent

    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.DEVNULL)

    try:
        commits = git('log', '--reverse', '--format=%H', '-S', '"' + str(feed_id) + '"',
                      '--', 'state/published.json').decode().splitlines()
        for rev in commits:
            record = json.loads(git('show', rev + ':state/published.json')).get(folder, {})
            if feed_id not in (record.get('ig_image'), record.get('ig_carousel')):
                continue
            base = 'content/' + folder + '/'
            manifest = json.loads(git('show', rev + ':' + base + 'post.json'))
            files = git('ls-tree', '-r', '--name-only', rev, '--', base + 'out').decode().splitlines()
            images = [f for f in files if re.fullmatch(r'slide_[0-9]+[.]jpg', Path(f).name)]
            if not images:
                break
            titles = [manifest.get('bundle_title'), manifest.get('caption', {}).get('hook')]
            for slide in manifest['slides']:
                titles.extend(slide.get(k) for k in ('topic_title', 'heading', 'title', 'alt'))
            file_hashes, rgb_hashes = [], []
            for file in images:
                data = git('show', rev + ':' + file)
                file_hashes.append(hash_bytes(data))
                rgb_hashes.append(pixel_digest(io.BytesIO(data)))
            return {'titles': [t for t in titles if t], 'image_sha256': file_hashes,
                    'rgb_sha256': rgb_hashes}
    except (subprocess.CalledProcessError, KeyError, ValueError) as exc:
        raise Hold('과거 게시 원본 조회 실패: ' + folder) from exc
    raise Hold('미매핑 과거 기록: ' + folder)


def check_history(post, rows, entry=None):
    # A row identifies a planned/recorded topic, never a successful API call.
    # Explicit references let an approved bundle use its own production rows.
    fields = ('생성일', '분류', '제목')
    refs = post.get('history_rows', [])
    if not isinstance(refs, list) or any(
        not isinstance(r, dict) or set(r) != set(fields)
        or not all(isinstance(r[k], str) and r[k].strip() for k in fields) for r in refs
    ):
        raise Hold('history_rows에는 원본 CSV의 날짜·분류·제목을 입력하세요')
    bundle = post['bundle_title']
    terms = {norm(bundle)}.union(*(topic_terms(s) for s in post['slides']))
    permitted = {norm(bundle)} | terms | {
        norm(bundle + ' > ' + term)
        for slide in post['slides'] for term in [slide['topic_title'], *slide.get('topic_aliases', [])]
    }
    own = {tuple(r[k] for k in fields) for r in refs}
    present = {tuple(r[k] for k in fields) for r in rows}
    if not own <= present or any(norm(title) not in permitted for _, _, title in own):
        raise Hold('history_rows와 승인한 주제 또는 원본 CSV가 일치하지 않습니다')
    if entry and entry.get('_history_date'):
        date = entry['_history_date']
        own.add((date, '혼합 캐러셀', bundle))
        own.update((date, s['topic_category'], bundle + ' > ' + s['topic_title']) for s in post['slides'])
    for row in rows:
        if tuple(row[k] for k in fields) not in own and overlap(terms, history_terms([row])):
            raise Hold('history.csv 제작 이력 주제 중복: ' + row['제목'] + ' (게시 여부는 미확정)')


def validate_new(post, state, rows, hashes):
    ids = {s['topic_id'] for s in post['slides']}
    terms = {norm(post['bundle_title'])}.union(*(topic_terms(s) for s in post['slides']))
    images = {hashes[n] for n in SLIDES}
    catalog = legacy_catalog()
    pixels = set(hashes.get('_rgb', []))
    historical = list(catalog.items())
    for key, entry in state.items():
        if not key.startswith('bundle:'):
            feed_id = entry.get('ig_image') or entry.get('ig_carousel')
            if key not in catalog or (feed_id and catalog[key]['feed_id'] != feed_id):
                historical.append((key, legacy_from_git(key, feed_id)))
            continue
        if not all(x in entry for x in ('_topics', '_bundle_title', '_hashes', '_plan', '_payload')):
            raise Hold('게시 기록 필수 필드 누락: ' + key)
        old_terms = {norm(entry['_bundle_title'])}.union(*(topic_terms(s) for s in entry['_topics']))
        if ids.intersection(s['topic_id'] for s in entry['_topics']) or overlap(terms, old_terms):
            raise Hold('게시 또는 처리 중인 묶음과 주제 중복: ' + key)
        if (images.intersection(entry['_hashes'][n] for n in SLIDES)
                or pixels.intersection(entry['_hashes'].get('_rgb', []))):
            raise Hold('기존 카드 이미지 재사용: ' + key)
    for key, item in historical:
        if overlap(terms, {norm(t) for t in item['titles']}):
            raise Hold('과거 게시 주제 중복: ' + key)
        if images.intersection(item['image_sha256']) or pixels.intersection(item['rgb_sha256']):
            raise Hold('과거 게시 이미지 재사용: ' + key)
    check_history(post, rows)


def active_plan(entry):
    return [k for k in entry['_plan'] if k != 'threads' or not threads_policy.PAUSED]


def pending(entry):
    return [k for k in active_plan(entry) if not entry.get(k)]


def retryable(entry):
    if entry.get('_blocked'): return []
    return [k for k in pending(entry) if k not in entry.get('_attempts', {}) and k not in entry.get('_holds', {})]


def result(entry, key, errors=None, dry_run=False):
    return {'bundle_id': key, 'required': active_plan(entry),
            'paused': [k for k in entry['_plan'] if k not in active_plan(entry) and not entry.get(k)],
            'published': {k: entry[k] for k in entry['_plan'] if entry.get(k)},
            'pending': pending(entry), 'complete': not pending(entry), 'dry_run': dry_run,
            'ambiguous': sorted(entry.get('_attempts', {})), 'holds': entry.get('_holds', {}),
            'blocked': entry.get('_blocked'), 'errors': errors or {}}


def publish(post_dir, state_path, history_path, adapter, *, now, dry_run=True, checkpoint=None):
    """adapter: ready(surface), preflight(surface, post, entry), prepare(surface, saved), send(surface, container).
    A publish attempt must be durably reserved BEFORE send. Any uncertain response is held.
    Adapter.prepare may create containers but cannot publish public content.
    """
    post = json.loads((post_dir / 'post.json').read_text(encoding='utf-8'))
    if not dry_run and not state_path.is_file():
        raise Hold('실게시: 기존 state/published.json 누락')
    state = read_state(state_path)
    if post_dir.name in legacy_catalog() or (post_dir.name in state and not post_dir.name.startswith('bundle:')):
        raise Hold('과거 게시 폴더: 기존 기록 유지, 자동 재게시/Threads 소급 금지')
    structure(post)
    if post.get('approved') is not True: raise Hold('approved=true 필요')
    if not dry_run and checkpoint is None: raise Hold('durable checkpoint 필요')
    key = bundle_id(post)
    existing = state.get(key)
    if any(record.get('_folder') == post_dir.name and other != key for other, record in state.items()):
        raise Hold('기존 게시 폴더의 주제 묶음 변경')
    scheduled = slot_time(post)
    if scheduled and now < scheduled: raise Hold('명시 예약시각 이전: 게시 금지')
    if not existing and scheduled and now >= scheduled + timedelta(hours=3):
        raise Hold('신규 예약 유예 3시간 경과: 재검수 필요')
    plan = existing['_plan'] if existing else required(post, scheduled or now)
    fp, hashes = payload(post, post_dir, plan, existing['_hashes'] if existing else None)
    if existing:
        if existing['_payload'] != fp: raise Hold('동일 주제 묶음의 승인본 변경: 원본 복구/검수 필요')
        entry = existing
    else:
        rows = read_history(history_path)
        validate_new(post, state, rows, hashes)
        entry = {'_plan': plan, '_payload': fp, '_hashes': hashes, '_bundle_title': post['bundle_title'],
                 '_topics': [{k: s[k] for k in ('topic_id','topic_title','topic_category','topic_aliases') if k in s} for s in post['slides']],
                 '_started_at': now.isoformat(), '_folder': post_dir.name, '_attempts': {}, '_holds': {}}
        state[key] = entry
    def save():
        if not dry_run:
            try:
                atomic_state(state_path, state)
                checkpoint(state_path)
            except Exception as e:
                raise CheckpointError('게시 기록 영속화 실패: 전체 실행 중단') from e
    if existing and not retryable(entry): return result(entry, key, dry_run=dry_run)
    if existing:
        check_history(post, read_history(history_path), entry)
    if not existing: save()  # reserve topics, including concurrent different folders
    errors, runnable = {}, []
    # All ready channels' recent posts are checked before first public side effect.
    for surface in retryable(entry):
        try:
            adapter.ready(surface)
            adapter.preflight(surface, post, entry)
            runnable.append(surface)
        except Hold as e:
            entry['_holds'][surface] = str(e)
            if not any(entry.get(k) for k in plan): entry['_blocked'] = str(e)
            save()
        except Exception as e:
            errors[surface] = f'preflight: {type(e).__name__}'
    if entry.get('_blocked'): return result(entry, key, errors, dry_run)
    for surface in runnable:
        container_key = '_' + surface + '_container'
        try:
            # Persist container as soon as it is ready; re-use on safe retries.
            cid = adapter.prepare(surface, entry.get(container_key))
            if not isinstance(cid, str) or not cid: raise RuntimeError('missing container ID')
        except Hold as e:
            entry['_holds'][surface] = str(e)
            save()
            continue
        except Exception as e:
            errors[surface] = f'prepare: {type(e).__name__}'
            continue
        entry[container_key] = cid
        entry['_attempts'][surface] = {'container': cid, 'at': now.isoformat()}
        save()  # durable write-ahead marker; never retry an uncertain public send
        try:
            remote_id = adapter.send(surface, cid)
            if not isinstance(remote_id, str) or not remote_id: raise RuntimeError('missing publication ID')
        except Exception as e:
            errors[surface] = f'publish outcome unknown: {type(e).__name__}'
            continue
        entry[surface] = remote_id
        entry['_attempts'].pop(surface)
        entry.setdefault('_history_date', now.astimezone(KST).date().isoformat())
        save()  # if push fails, durable prior attempt still prevents a duplicate
    return result(entry, key, errors, dry_run)


def due_posts(content_dir, state_path, now, grace=timedelta(hours=3)):
    state = read_state(state_path)
    found, seen = [], set()
    for pj in sorted(content_dir.glob('*/post.json')):
        if pj.parent.name in state or pj.parent.name in legacy_catalog(): continue  # legacy folder; no retroactive retry
        try:
            p = json.loads(pj.read_text(encoding='utf-8'))
            if not isinstance(p, dict) or p.get('approved') is not True:
                continue
            key = bundle_id(p)
            scheduled = slot_time(p)
        except (Hold, ValueError, OSError, TypeError, AttributeError) as e:
            log.warning('승인본 자동게시 제외 %s: %s', pj.parent.name, e)
            continue
        if key in seen: continue
        if key in state:
            if retryable(state[key]) and (scheduled is None or now >= scheduled):
                try:
                    fp, _ = payload(p, pj.parent, state[key]['_plan'], state[key]['_hashes'])
                except (Hold, OSError) as e:
                    log.warning('원본 승인본 파일 오류 %s: %s', pj.parent.name, e)
                    continue
                if fp != state[key]['_payload']:
                    log.warning('변경된 복제 승인본 제외: %s', pj.parent.name)
                    continue
                found.append(pj.parent); seen.add(key)
        elif scheduled and scheduled <= now < scheduled + grace:
            found.append(pj.parent); seen.add(key)
        elif scheduled and now >= scheduled + grace:
            log.warning('예약 최초 실행 유예 만료: %s (재검수 필요)', pj.parent.name)
        # New immediate items require explicit dispatch; cron must not publish all approvals.
    return found


def pending_report(state_path):
    return {key: {'pending': pending(e), 'retryable': retryable(e), 'ambiguous': sorted(e.get('_attempts', {})), 'holds': e.get('_holds', {}), 'blocked': e.get('_blocked')}
            for key, e in read_state(state_path).items() if key.startswith('bundle:') and pending(e)}
