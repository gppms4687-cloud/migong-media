"""Offline reconciliation proposal only. Prints a revised JSON; does NOT write or publish.
Operator must verify the actual account AND container status before either decision.
"""
from __future__ import annotations
import argparse
import copy
import json
from datetime import datetime
from pathlib import Path
from .publish_guard import KST, Hold, read_state


def propose(state, bundle, surface, *, remote_id=None, not_published=False, evidence, now):
    if bool(remote_id) == bool(not_published) or not evidence.strip():
        raise Hold('한 가지 확인 결론과 근거가 필요')
    new = copy.deepcopy(state)
    entry = new.get(bundle)
    if not entry or not bundle.startswith('bundle:') or surface not in entry['_plan'] or entry.get(surface):
        raise Hold('미완료 신규 채널만 대조 가능')
    if surface not in entry.get('_attempts', {}) and surface not in entry.get('_holds', {}):
        raise Hold('확인 보류 채널만 대조 가능')
    if remote_id:
        if not str(remote_id).isdigit(): raise Hold('검증한 실제 Meta 게시물 ID 필요')
        if any(str(remote_id)==str(v) for e in new.values() for k,v in e.items() if k in ('ig_image','ig_carousel','ig_reel','ig_story','ig_story_video','threads')):
            raise Hold('기존 다른 게시 기록의 ID와 충돌')
        entry[surface]=str(remote_id)
        entry.setdefault('_history_date',now.astimezone(KST).date().isoformat())
    else:
        # Only if the operator proved no public effect. A new container will be used.
        entry.pop('_'+surface+'_container',None)
    entry.get('_attempts',{}).pop(surface,None)
    entry.get('_holds',{}).pop(surface,None)
    if not entry.get('_holds'): entry.pop('_blocked',None)
    entry.setdefault('_reconciliations',[]).append({'surface':surface,'remote_id':remote_id,'verified_not_published':not_published,'evidence':evidence,'at':now.isoformat()})
    return new


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('state',type=Path); p.add_argument('bundle'); p.add_argument('surface')
    x=p.add_mutually_exclusive_group(required=True); x.add_argument('--verified-remote-id'); x.add_argument('--verified-not-published',action='store_true')
    p.add_argument('--evidence',required=True)
    a=p.parse_args()
    print(json.dumps(propose(read_state(a.state),a.bundle,a.surface,remote_id=a.verified_remote_id,not_published=a.verified_not_published,evidence=a.evidence,now=datetime.now(KST)),ensure_ascii=False,indent=2))
