"""명령어 모음.

python -m insta_auto build   content/<폴더>     # 렌더링 + 캡션 생성
python -m insta_auto check   content/<폴더>     # 규칙 검사
python -m insta_auto publish content/<폴더> [--live]   # 로컬은 dry-run, 실게시는 GitHub Actions 전용
python -m insta_auto due [--live]               # 로컬은 dry-run, 실게시는 GitHub Actions 전용
python -m insta_auto delete-media <ID> [--live]   # 삭제도 GitHub Actions 전용
python -m insta_auto limits                     # 24시간 게시 한도 사용량 조회
python -m insta_auto refresh-tokens             # 장기 토큰 갱신 (출력만, 저장은 직접)
python -m insta_auto reply "댓글 내용"           # 답글 초안 (게시 안 함)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

from . import config as C
from .publish_guard import CheckpointError, Hold, pending_report
from . import pipeline as P
from .api import InstagramClient, InstagramLogin, ThreadsClient
from .comments import draft_reply
from .extras import summarize_deal_dms
from .pipeline import build, check, due_posts, publish_post


def _live(args, s: C.Settings) -> bool:
    """실게시를 GitHub Actions로만 제한하고 --live + LIVE_PUBLISH=yes를 함께 확인한다."""
    import os

    if args.live and os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("실제 게시는 GitHub Actions에서만 허용됩니다. 저장소의 publish 워크플로를 실행하세요.")
    if args.live and os.environ.get("GITHUB_REF") != "refs/heads/main":
        sys.exit("실게시는 main 브랜치에서만 허용됩니다.")
    if args.live and not s.live_publish:
        sys.exit("--live 를 쓰려면 GitHub 저장소 변수 LIVE_PUBLISH=yes 도 필요합니다. (실수 방지)")
    return bool(args.live and s.live_publish)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="insta_auto")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "check"):
        sub.add_parser(name).add_argument("post_dir", type=Path)
    p = sub.add_parser("publish")
    p.add_argument("post_dir", type=Path)
    p.add_argument("--live", action="store_true")
    d = sub.add_parser("due")
    d.add_argument("--live", action="store_true")
    d.add_argument("--content", type=Path, default=C.ROOT / "content")
    dm = sub.add_parser("delete-media")
    dm.add_argument("media_id")
    dm.add_argument("--live", action="store_true")
    sub.add_parser("limits")
    sub.add_parser("whoami")
    sub.add_parser("recent")
    sub.add_parser("threads-auth-url")
    ta = sub.add_parser("threads-auth-exchange")
    ta.add_argument("code")
    sub.add_parser("refresh-tokens")
    sub.add_parser("auth-url")
    sub.add_parser("auth-exchange").add_argument("code")
    sub.add_parser("dm-deals")
    r = sub.add_parser("reply")
    r.add_argument("comment")
    args = ap.parse_args(argv)
    s = C.Settings()

    if args.cmd == "build":
        print(build(args.post_dir))
    elif args.cmd == "check":
        probs = check(args.post_dir)
        print("✅ 규칙 검사 통과. out/ 폴더를 열어 육안 검수 후 post.json의 approved를 true로 바꾸세요." if not probs
              else "❌ 수정 필요:\n- " + "\n- ".join(probs))
        return 1 if probs else 0
    elif args.cmd == "publish":
        if probs := check(args.post_dir):
            sys.exit("규칙 검사 실패로 게시 중단:\n- " + "\n- ".join(probs))
        live = _live(args, s)
        try:
            res = publish_post(args.post_dir, s, dry_run=not live)
        except Hold as e:
            sys.exit(str(e))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["complete"] else 1
    elif args.cmd == "due":
        live = _live(args, s)
        now = datetime.now(C.KST)
        posts = due_posts(args.content, now)
        print(f"{now:%Y-%m-%d %H:%M} KST, 게시 대상 {len(posts)}건 ({'실게시' if live else 'dry-run'})")
        failed = 0
        for pd in posts:
            if probs := check(pd):
                print(f"건너뜀 {pd.name}: {probs}")
                failed += 1
                continue
            try:
                res = publish_post(pd, s, dry_run=not live, now=now)
                print(pd.name, res)
                if not res["complete"]:
                    failed += 1
            except CheckpointError:
                raise  # no further publish after a failed durable checkpoint
            except Exception as e:  # 한 건 실패해도 나머지는 진행
                logging.exception("게시 실패 %s: %s", pd.name, e)
                failed += 1
        outstanding = pending_report(P.STATE)
        if outstanding:
            print("미완료/확인보류 게시 기록:", json.dumps(outstanding, ensure_ascii=False, indent=2))
        return 1 if failed or (live and outstanding) else 0
    elif args.cmd == "delete-media":
        live = _live(args, s)
        ig = InstagramClient(s.ig_base, s.ig_token, s.ig_user_id, dry_run=not live)
        deleted_id = ig.delete_media(args.media_id)
        print(json.dumps({"deleted_id": deleted_id, "dry_run": not live}, ensure_ascii=False))
    elif args.cmd == "limits":
        ig = InstagramClient(s.ig_base, s.ig_token, s.ig_user_id, dry_run=False)
        th = ThreadsClient(s.threads_base, s.threads_token, s.threads_user_id, dry_run=False)
        print("Instagram:", ig.publishing_usage())
        if s.threads_token:
            print("Threads:", th.publishing_usage())
        else:
            print("Threads: 토큰 없음 (아직 연결 안 함)")
    elif args.cmd == "whoami":
        # 읽기 전용 연결 확인: 아무것도 게시하지 않는다
        ig = InstagramClient(s.ig_base, s.ig_token, s.ig_user_id, dry_run=False)
        tok = s.ig_token or ""
        print(f"토큰 확인: 길이 {len(tok)}자, 앞 3글자 '{tok[:3]}' → {s.ig_login_type} 방식으로 연결 시도")
        fields = "user_id,username,account_type" if s.ig_login_type == "instagram" else "id,username"
        me = ig._req("GET", "me" if s.ig_login_type == "instagram" else s.ig_user_id, {"fields": fields})
        print(f"✅ 연결 성공: @{me.get('username')} (ID {me.get('user_id') or me.get('id')}, 유형 {me.get('account_type', '-')})")
        if s.ig_user_id and str(me.get("user_id") or me.get("id")) != str(s.ig_user_id):
            print("⚠️ .env 의 IG_USER_ID 가 응답 ID와 다릅니다. 위 ID로 바꿔 주세요.")
        if s.threads_token:
            print(f"스레드 토큰 확인: 길이 {len(s.threads_token)}자, 앞 2글자 '{s.threads_token[:2]}' (정상: TH로 시작)")
            th = ThreadsClient(s.threads_base, s.threads_token, s.threads_user_id, dry_run=False)
            try:
                tme = th._req("GET", "me", {"fields": "id,username"})
                print(f"✅ 스레드 연결 성공: @{tme.get('username')} (ID {tme.get('id')})")
            except Exception as e:  # 스레드 실패가 인스타 확인 결과를 가리지 않게
                print(f"⚠️ 스레드 연결 실패(인스타는 위 결과대로): {e}")
        else:
            print("스레드: 토큰 없음 (아직 연결 안 함)")
    elif args.cmd in ("threads-auth-url", "threads-auth-exchange"):
        import os

        from .api import ThreadsLogin

        need = [k for k in ("THREADS_APP_ID", "THREADS_APP_SECRET", "THREADS_REDIRECT_URI") if not os.environ.get(k)]
        if need:
            sys.exit(f".env 에 {', '.join(need)} 를 먼저 넣어 주세요 (Meta 앱 → 사용 사례 → Threads API → 설정)")
        login = ThreadsLogin(os.environ["THREADS_APP_ID"], os.environ["THREADS_APP_SECRET"], os.environ["THREADS_REDIRECT_URI"])
        if args.cmd == "threads-auth-url":
            print("이 주소를 브라우저에서 열고 '허용'을 누른 뒤, 이동한 주소의 code= 뒤 값을 복사하세요:\n" + login.authorize_url())
        else:
            res = login.exchange(args.code)
            target = C.ROOT / ".tokens.refreshed"
            target.write_text(f"THREADS_ACCESS_TOKEN={res['access_token']}\nTHREADS_USER_ID={res['user_id']}\n", encoding="utf-8")
            target.chmod(0o600)
            print(f"스레드 장기 토큰 발급 완료 (약 {int(res.get('expires_in') or 0) // 86400}일). {target.name} 의 두 줄을 .env 와 GitHub Secrets 에 옮기고 파일은 지우세요.")
    elif args.cmd == "recent":
        # 읽기 전용: 최근 게시물 10개 (중복 게시 방지 확인용)
        ig = InstagramClient(s.ig_base, s.ig_token, s.ig_user_id, dry_run=False)
        res = ig._req("GET", f"{s.ig_user_id}/media", {"fields": "id,media_type,media_product_type,timestamp,caption", "limit": 10})
        for m in res.get("data", []):
            cap = (m.get("caption") or "").splitlines()[0][:40] if m.get("caption") else ""
            print(f"- {m.get('timestamp')} {m.get('media_product_type') or ''}/{m.get('media_type')} id={m.get('id')} | {cap}")
    elif args.cmd == "refresh-tokens":
        # 새 토큰은 화면에 찍지 않고 .tokens.refreshed 파일(저장소 제외, 본인만 읽기)에만 저장한다.
        target = C.ROOT / ".tokens.refreshed"
        lines = []
        for name, key, cli in (
            ("IG", "IG_ACCESS_TOKEN", InstagramClient(s.ig_base, s.ig_token, s.ig_user_id, dry_run=False)),
            ("Threads", "THREADS_ACCESS_TOKEN",
             ThreadsClient(s.threads_base, s.threads_token, s.threads_user_id, dry_run=False))):
            res = cli.refresh_token()
            lines.append(f"{key}={res['access_token']}")
            print(f"{name}: 갱신 완료, 만료까지 {int(res.get('expires_in', 0)) // 86400}일")
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        target.chmod(0o600)
        print(f"새 토큰을 {target.name} 에 저장했습니다. .env 와 GitHub Secrets 값을 바꾼 뒤 이 파일은 지우세요.")
    elif args.cmd in ("auth-url", "auth-exchange"):
        import os

        need = [k for k in ("IG_APP_ID", "IG_APP_SECRET", "IG_REDIRECT_URI") if not os.environ.get(k)]
        if need:
            sys.exit(f".env 에 {', '.join(need)} 를 먼저 넣어 주세요 (README 4-1)")
        login = InstagramLogin(os.environ["IG_APP_ID"], os.environ["IG_APP_SECRET"], os.environ["IG_REDIRECT_URI"])
        if args.cmd == "auth-url":
            print("이 주소를 브라우저에서 열고 '허용'을 누른 뒤, 이동한 주소의 code= 뒤 값을 복사하세요:\n" + login.authorize_url())
        else:
            res = login.exchange(args.code)
            target = C.ROOT / ".tokens.refreshed"
            target.write_text(f"IG_ACCESS_TOKEN={res['access_token']}\nIG_USER_ID={res['user_id']}\n", encoding="utf-8")
            target.chmod(0o600)
            print(f"장기 토큰 발급 완료 (약 {int(res.get('expires_in') or 0) // 86400}일). {target.name} 의 두 줄을 .env 에 옮기고 파일은 지우세요.")
    elif args.cmd == "dm-deals":
        ig = InstagramClient(s.ig_base, s.ig_token, s.ig_user_id, dry_run=False)
        deals = summarize_deal_dms(ig.conversations(), s.ig_user_id)
        if not deals:
            print("협찬·공구 관련 새 DM 없음")
        for d_ in deals:
            print(f"- [{d_['at']}] {d_['from']}: {d_['text']}")
        print("※ 자동 답장은 하지 않습니다. 조건 검토 후 직접 회신하세요.")
    elif args.cmd == "reply":
        print(draft_reply(args.comment))
    return 0


if __name__ == "__main__":
    sys.exit(main())
