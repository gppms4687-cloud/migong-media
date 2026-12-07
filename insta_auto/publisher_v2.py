"""Adapter for the existing Meta clients; actual sends are guarded by publish_guard."""
from __future__ import annotations

import json

from .api import InstagramClient, ThreadsClient
from .captions import build_ig_caption, build_threads_text
from .hosting import MediaHost
from .publish_guard import Hold, SLIDES, norm, topic_terms


class Adapter:
    def __init__(self, post_dir, settings, dry_run):
        self.post_dir = post_dir
        self.out = post_dir / 'out'
        self.post = json.loads((post_dir / 'post.json').read_text(encoding='utf-8'))
        self.s = settings
        self.dry_run = dry_run
        self.ig = InstagramClient(settings.ig_base, settings.ig_token, settings.ig_user_id, dry_run)
        self.th = ThreadsClient(settings.threads_base, settings.threads_token, settings.threads_user_id, dry_run)
        self.host = MediaHost(settings, dry_run)
        self.coupang = self.post.get('coupang', {}).get('enabled', False)
        self.caption = build_ig_caption(self.post['caption'], self.coupang)
        self.text, self.topic = None, None
        # Compare rendered copy with validated data; don't send stale caption files.
        if (self.out / 'caption.txt').read_text(encoding='utf-8').strip() != self.caption.strip():
            raise Hold('caption.txt와 승인본 캡션 불일치')
    def _threads_text(self):
        self.text, self.topic = build_threads_text(self.post['threads'], self.coupang)
        expected = self.text + f'\n\n[topic_tag: {self.topic}]'
        if (self.out / 'threads.txt').read_text(encoding='utf-8').strip() not in (self.text.strip(), expected.strip()):
            raise Hold('threads.txt와 승인본 본문 불일치 (build 후 검수)')

    def ready(self, surface):
        if surface == "threads": self._threads_text()
        if self.dry_run: return
        if surface == 'threads':
            if not (self.s.threads_token and self.s.threads_user_id):
                raise RuntimeError('Threads credential missing')
        elif not (self.s.ig_token and self.s.ig_user_id):
            raise RuntimeError('Instagram credential missing')

    def preflight(self, surface, post, entry):
        if self.dry_run: return
        if surface in ('ig_story', 'ig_story_video'):
            # Stories have no stable caption to compare; still require recent IG read.
            res = self.ig._req('GET', f'{self.ig.uid}/stories', {'fields':'id,media_type,timestamp','limit':25})
        elif surface == 'threads':
            res = self.th._req('GET', f'{self.th.uid}/threads', {'fields':'id,text,timestamp,media_type','limit':25})
        else:
            res = self.ig._req('GET', f'{self.ig.uid}/media', {'fields':'id,caption,timestamp,media_type,media_product_type','limit':25})
        if not isinstance(res.get('data'), list):
            raise RuntimeError('recent lookup failed')
        if surface in ('ig_story', 'ig_story_video'): return
        expected = norm(self.text if surface == 'threads' else self.caption)
        terms = set().union(*(topic_terms(s) for s in post['slides']))
        terms.add(norm(post['bundle_title']))
        own_ids = {str(entry[k]) for k in entry['_plan'] if entry.get(k)}
        for media in res['data']:
            if str(media.get('id')) in own_ids: continue
            if surface == 'ig_reel' and media.get('media_product_type') != 'REELS' and media.get('media_type') != 'VIDEO': continue
            if surface == 'ig_carousel' and media.get('media_product_type') == 'REELS': continue
            text = norm(media.get('text' if surface == 'threads' else 'caption') or '')
            if text and (text == expected or any(len(x) >= 4 and x in text for x in terms)):
                raise Hold('최근 계정 게시물 주제/캡션 중복 의심: ' + str(media.get('id')))

    def _urls(self):
        return [self.host.url_for(self.out / name, f'{self.post_dir.name}/{name}') for name in SLIDES]

    def prepare(self, surface, saved):
        p, ig, th = self.post, self.ig, self.th
        client = th if surface == 'threads' else ig
        if saved:
            # No previous public attempt for this surface (guard guarantees that).
            if not self.dry_run:
                field = 'status' if surface == 'threads' else 'status_code'
                status = client._req('GET', saved, {'fields':field}).get(field)
                if status == 'PUBLISHED': raise Hold('컨테이너가 이미 게시됨: 수동 대조 필요')
                if status in ('ERROR','EXPIRED'): saved = None
            if saved:
                client.wait_ready(saved)
                return saved
        ai = p.get('ai_generated')
        alts = [s['alt'] for s in p['slides']]
        if surface == 'ig_carousel':
            kids = [ig.image_container(u, alt_text=a, carousel_item=True) for u,a in zip(self._urls(), alts)]
            for kid in kids: ig.wait_ready(kid, every_s=15, first_wait_s=10)
            cid = ig.carousel_container(kids, self.caption, ai)
            ig.wait_ready(cid, every_s=15, first_wait_s=10)
        elif surface == 'ig_reel':
            cid = ig.reel_container_resumable(self.out / 'reel.mp4', self.caption,
                 cover_url=p.get('reel', {}).get('cover_url'), ai_generated=ai, share_to_feed=False)
            ig.wait_ready(cid, timeout_s=900, every_s=30, first_wait_s=30)
        elif surface == 'ig_story_video':
            cid = ig.story_video_container(self.host.url_for(self.out / 'reel.mp4', f'{self.post_dir.name}/reel.mp4'))
            ig.wait_ready(cid, timeout_s=900, every_s=30, first_wait_s=30)
        elif surface == 'ig_story':
            cid = ig.story_container(self.host.url_for(self.out / 'story.jpg', f'{self.post_dir.name}/story.jpg'))
            ig.wait_ready(cid)
        elif surface == 'threads':
            kids = [th.image_container(u, carousel_item=True, alt_text=a) for u,a in zip(self._urls(), alts)]
            for kid in kids: th.wait_ready(kid)
            cid = th.carousel_container(kids, self.text, self.topic)
            th.wait_ready(cid)
        else: raise RuntimeError('unknown surface')
        return cid

    def send(self, surface, container):
        # No first-line-caption heuristic; no blind retries on unknown publication outcomes.
        if surface == 'threads':
            return self.th.publish(container)
        media_type = {'ig_carousel': 'CAROUSEL_ALBUM', 'ig_reel': 'VIDEO'}.get(surface)
        return self.ig.publish(container, self.caption if media_type else None, media_type)
