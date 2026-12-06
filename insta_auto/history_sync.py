"""Append confirmed publications to the private topic history, preserving old bytes.
No network or git writes from this module; workflow handles private repository push.
"""
from __future__ import annotations
import argparse
import csv
import io
from pathlib import Path
from .publish_guard import read_state, read_history, norm


def append_confirmed(state_path, history_path):
    state, rows = read_state(state_path), read_history(history_path)
    known = {norm(r['제목']) for r in rows}
    additions = []
    for key, e in sorted(state.items()):
        if not key.startswith('bundle:') or not e.get('_history_date'): continue
        if not any(e.get(k) for k in e['_plan']): continue
        date, bundle = e['_history_date'], e['_bundle_title']
        for category, title in [('혼합 캐러셀',bundle)] + [(t['topic_category'], bundle+' > '+t['topic_title']) for t in e['_topics']]:
            if norm(title) not in known:
                known.add(norm(title)); additions.append([date,category,title])
    if not additions: return 0
    old = history_path.read_bytes()
    buf = io.StringIO(newline='')
    csv.writer(buf, lineterminator='\r\n' if b'\r\n' in old else '\n').writerows(additions)
    with history_path.open('ab') as f:
        if not old.endswith((b'\n', b'\r')): f.write(b'\n')
        f.write(buf.getvalue().encode('utf-8'))
    return len(additions)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('state', type=Path); p.add_argument('history', type=Path)
    a = p.parse_args()
    print('history rows appended:', append_confirmed(a.state, a.history))
