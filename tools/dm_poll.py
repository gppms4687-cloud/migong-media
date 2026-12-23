"""Instagram 댓글 키워드 -> 비공개 답장(DM) 폴링 자동화.

안전 기본값:
- DM_AUTOMATION_ENABLED=yes 가 아니면 API를 호출하지 않고 종료한다.
  (수동 --dry-run 실행만 예외로, 읽기 전용 조회 후 보낼 내용만 출력한다.)
- DM_DRY_RUN 기본값은 켜짐이다. 실제 발송은 DM_DRY_RUN=no 일 때만 한다.
- 규칙 파일의 enabled=false 인 규칙은 건너뛴다.
- 댓글 1개에 비공개 답장 1통만 보낸다. 보낸/불확실한 댓글 ID는 상태 파일에
  기록해 다시 보내지 않는다. POST 결과가 불확실하면 즉시 중단한다.

공식 API:
- 최근 게시물: GET /{IG_USER_ID}/media
- 댓글:       GET /{media_id}/comments
- 비공개 답장: POST /{IG_USER_ID}/messages  {"recipient": {"comment_id": ...},
                                              "message": {"text": ...}}
  댓글 후 7일 안에만 보낼 수 있고, 댓글당 1통만 허용된다.
- 공개 답글(선택): POST /{comment_id}/replies

토큰은 환경변수에서만 읽고 로그에 남기지 않는다.
필요 권한: instagram_business_basic, instagram_business_manage_comments,
instagram_business_manage_messages (인스타그램 로그인 방식 기준).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 실행은 공개 저장소(migong-media)에서 하지만 규칙·정리본 링크·발송 상태는
# 비공개 저장소(migong-content-topics)에 둔다. 워크플로가 그 저장소를
# 워크스페이스 루트의 private-topics/ 로 체크아웃하므로 기본 경로는 그쪽을
# 가리킨다. 워크플로는 --rules/--state로 경로를 명시한다.
DEFAULT_RULES = ROOT.parent / "private-topics" / "dm-automation" / "dm-keywords.json"
DEFAULT_STATE = ROOT.parent / "private-topics" / "dm-automation" / "dm-state.json"
RATE_LIMIT_CODES = {4, 17, 32, 613}
PLACEHOLDER_RE = re.compile(r"\{[^}]+\}")


class ApiError(RuntimeError):
    def __init__(self, message: str, code: int | None = None, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status


class UncertainSend(RuntimeError):
    """POST가 서버에 닿았는지 알 수 없음 -> 재시도 금지, 중단."""


def env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def truthy(v: str | None, default: bool) -> bool:
    if v is None:
        return default
    return v.strip().lower() in {"yes", "true", "1", "on"}


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").strip().lower())


def keyword_matches(comment_text: str, keyword: str) -> bool:
    """앞뒤 공백·대소문자 무시. '무료요'처럼 붙여 쓴 댓글도 잡는다."""
    kw = normalize(keyword)
    return bool(kw) and kw in normalize(comment_text)


def parse_time(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class GraphClient:
    def __init__(self, ig_user_id: str, token: str, login_type: str = "instagram",
                 version: str = "v26.0", opener=None):
        # 게시 프로그램(insta_auto/config.py)과 같은 규칙: 키 앞글자가 설정보다 우선한다.
        if token.startswith("EAA"):
            login_type = "facebook"
        elif token.startswith("IG"):
            login_type = "instagram"
        host = "graph.instagram.com" if login_type == "instagram" else "graph.facebook.com"
        self.base = f"https://{host}/{version}"
        self.ig_user_id = ig_user_id
        self.token = token
        self.opener = opener or urllib.request.urlopen

    def _request(self, method: str, url: str, payload: dict | None = None) -> dict:
        data = None
        headers = {"Authorization": f"Bearer {self.token}"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener(req, timeout=30) as resp:
                body = resp.read().decode("utf-8", "replace")
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace") if e.fp else ""
            code = None
            try:
                code = json.loads(body).get("error", {}).get("code")
            except (ValueError, AttributeError):
                pass
            if method == "POST" and e.code >= 500:
                raise UncertainSend(f"POST {url} HTTP {e.code}") from e
            raise ApiError(f"{method} {url} 실패 HTTP {e.code} code={code}",
                           code=code if isinstance(code, int) else None,
                           status=e.code) from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if method == "POST":
                raise UncertainSend(f"POST {url} 결과 불확실: {type(e).__name__}") from e
            raise ApiError(f"{method} {url} 실패: {type(e).__name__}") from e

    def get(self, path: str, params: dict | None = None) -> dict:
        qs = urllib.parse.urlencode(params or {})
        return self._request("GET", f"{self.base}/{path.lstrip('/')}" + (f"?{qs}" if qs else ""))

    def get_url(self, url: str) -> dict:
        # 페이징 next URL은 Meta 그래프 호스트만 허용한다.
        host = urllib.parse.urlparse(url).netloc
        if host not in {"graph.instagram.com", "graph.facebook.com"}:
            raise ApiError(f"허용되지 않은 페이징 호스트: {host}")
        return self._request("GET", url)

    def recent_media(self, limit: int) -> list[dict]:
        data = self.get(f"{self.ig_user_id}/media", {
            "fields": "id,caption,timestamp,permalink,comments_count",
            "limit": str(limit),
        })
        return data.get("data", [])

    def comments(self, media_id: str, max_pages: int = 5) -> list[dict]:
        data = self.get(f"{media_id}/comments", {
            "fields": "id,text,timestamp,username,from{id,username}",
            "limit": "50",
        })
        out = list(data.get("data", []))
        for _ in range(max_pages - 1):
            nxt = (data.get("paging") or {}).get("next")
            if not nxt:
                break
            data = self.get_url(nxt)
            out.extend(data.get("data", []))
        return out

    def send_private_reply(self, comment_id: str, text: str) -> dict:
        return self._request("POST", f"{self.base}/{self.ig_user_id}/messages", {
            "recipient": {"comment_id": comment_id},
            "message": {"text": text},
        })

    def send_public_reply(self, comment_id: str, text: str) -> dict:
        qs = urllib.parse.urlencode({"message": text})
        return self._request("POST", f"{self.base}/{comment_id}/replies?{qs}")


def load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def rule_applies(rule: dict, media: dict) -> bool:
    media_ids = [str(m) for m in rule.get("media_ids") or [] if str(m).strip()]
    if media_ids:
        return str(media.get("id")) in media_ids
    needle = (rule.get("caption_contains") or "").strip()
    if needle:
        return needle in (media.get("caption") or "")
    return False  # 대상 게시물을 특정하지 않은 규칙은 실행하지 않는다.


def validate_rule(rule: dict) -> str | None:
    if not (rule.get("keyword") or "").strip():
        return "keyword 없음"
    text = (rule.get("dm_text") or "").strip()
    if not text:
        return "dm_text 없음"
    if PLACEHOLDER_RE.search(text):
        return "dm_text에 치환되지 않은 자리표시자가 남아 있음"
    if len(text.encode("utf-8")) > 1000:
        return "dm_text가 1000바이트를 넘음"
    if not (rule.get("media_ids") or rule.get("caption_contains")):
        return "media_ids 또는 caption_contains로 대상 게시물을 특정해야 함"
    return None


def run(client, rules: list[dict], state: dict, *, dry_run: bool, now: datetime,
        own_username: str, own_id: str, max_send: int, recent_limit: int,
        public_reply_enabled: bool, fixture_media: list[dict] | None = None) -> dict:
    sent = state.setdefault("sent_comment_ids", {})
    uncertain = state.setdefault("uncertain_comment_ids", {})
    stats = {"checked_media": 0, "checked_comments": 0, "matched": 0,
             "would_send": 0, "sent": 0, "skipped": 0, "stopped": None}
    active = []
    for rule in rules:
        if not rule.get("enabled"):
            continue
        problem = validate_rule(rule)
        if problem:
            print(f"[건너뜀] 규칙 topic={rule.get('topic_no')} keyword={rule.get('keyword')}: {problem}")
            stats["skipped"] += 1
            continue
        active.append(rule)
    if not active:
        print("활성화된 규칙이 없습니다.")
        return stats

    media_list = fixture_media if fixture_media is not None else client.recent_media(recent_limit)
    deadline = now - timedelta(days=7)
    for media in media_list:
        applicable = [r for r in active if rule_applies(r, media)]
        if not applicable:
            continue
        stats["checked_media"] += 1
        comments = media.get("comments") if fixture_media is not None else client.comments(str(media["id"]))
        for comment in comments or []:
            stats["checked_comments"] += 1
            cid = str(comment.get("id") or "")
            if not cid or cid in sent or cid in uncertain:
                stats["skipped"] += 1
                continue
            username = (comment.get("username")
                        or (comment.get("from") or {}).get("username") or "")
            from_id = str((comment.get("from") or {}).get("id") or "")
            if username.lower() == own_username.lower() or (own_id and from_id == own_id):
                stats["skipped"] += 1
                continue
            created = parse_time(comment.get("timestamp") or "")
            if created is None or created < deadline or created > now + timedelta(hours=1):
                stats["skipped"] += 1
                continue
            rule = next((r for r in applicable
                         if keyword_matches(comment.get("text") or "", r["keyword"])), None)
            if rule is None:
                continue
            stats["matched"] += 1
            if stats["sent"] + stats["would_send"] >= max_send:
                stats["stopped"] = f"실행당 상한 {max_send}건 도달"
                return stats
            if dry_run:
                stats["would_send"] += 1
                print(f"[DRY-RUN] 보낼 예정 comment={cid} keyword={rule['keyword']} "
                      f"topic={rule.get('topic_no')}")
                continue
            try:
                client.send_private_reply(cid, rule["dm_text"].strip())
            except UncertainSend as e:
                uncertain[cid] = {"at": now.isoformat(), "topic_no": rule.get("topic_no"),
                                  "media_id": str(media.get("id")), "reason": str(e)}
                stats["stopped"] = "발송 결과 불확실 -> 중단 (자동 재시도 안 함)"
                print(f"[중단] {stats['stopped']}: comment={cid}")
                return stats
            except ApiError as e:
                if e.code in RATE_LIMIT_CODES or e.status == 429:
                    stats["stopped"] = "API 호출 한도 -> 중단"
                    print(f"[중단] {stats['stopped']}")
                    return stats
                # 권한·만료 등 확정 오류: 이 댓글은 다시 시도하지 않게 기록하고 중단한다.
                uncertain[cid] = {"at": now.isoformat(), "topic_no": rule.get("topic_no"),
                                  "media_id": str(media.get("id")),
                                  "reason": f"api_error code={e.code} status={e.status}"}
                stats["stopped"] = "API 오류 -> 중단 (원인 확인 전 재실행 금지)"
                print(f"[중단] {stats['stopped']}: comment={cid} code={e.code}")
                return stats
            sent[cid] = {"sent_at": now.isoformat(), "topic_no": rule.get("topic_no"),
                         "media_id": str(media.get("id"))}
            stats["sent"] += 1
            print(f"[발송] comment={cid} keyword={rule['keyword']} topic={rule.get('topic_no')}")
            public_text = (rule.get("public_reply_text") or "").strip()
            if public_reply_enabled and public_text:
                try:
                    client.send_public_reply(cid, public_text)
                except (ApiError, UncertainSend) as e:
                    # DM은 이미 갔으므로 재발송하지 않는다. 공개 답글만 실패로 남긴다.
                    print(f"[경고] 공개 답글 실패 comment={cid}: {e}")
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="댓글 키워드 DM 폴링")
    ap.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    ap.add_argument("--state", type=Path, default=DEFAULT_STATE)
    ap.add_argument("--fixture", type=Path, help="테스트용 가짜 게시물/댓글 JSON (API 호출 없음)")
    ap.add_argument("--dry-run", action="store_true", help="읽기 전용 조회 후 보낼 내용만 출력")
    ap.add_argument("--live", action="store_true", help="실제 발송 (DM_DRY_RUN=no 와 함께 필요)")
    ap.add_argument("--now", help="테스트용 현재 시각 ISO8601")
    args = ap.parse_args(argv)

    enabled = truthy(env("DM_AUTOMATION_ENABLED"), default=False)
    dry_run = not args.live or truthy(env("DM_DRY_RUN"), default=True)
    if args.dry_run:
        dry_run = True
    if not enabled and not args.dry_run and not args.fixture:
        print("DM_AUTOMATION_ENABLED=yes 가 아니어서 종료합니다. (기본 꺼짐)")
        return 0
    if not dry_run and not enabled:
        print("실제 발송에는 DM_AUTOMATION_ENABLED=yes 가 필요합니다.", file=sys.stderr)
        return 2

    rules_doc = load_json(args.rules, {"rules": []})
    rules = rules_doc.get("rules", [])
    state = load_json(args.state, {"sent_comment_ids": {}, "uncertain_comment_ids": {}})
    now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        print("--now 형식이 잘못됐습니다.", file=sys.stderr)
        return 2
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    fixture_media = None
    client = None
    if args.fixture:
        fixture_media = load_json(args.fixture, {}).get("media", [])
        dry_run = True  # 픽스처로는 절대 실제 발송하지 않는다.

        class _NoClient:
            def send_private_reply(self, *a): raise AssertionError("fixture에서 발송 금지")
            def send_public_reply(self, *a): raise AssertionError("fixture에서 발송 금지")
        client = _NoClient()
    else:
        ig_user_id = env("IG_USER_ID")
        token = env("IG_ACCESS_TOKEN")
        if not ig_user_id or not token:
            print("IG_USER_ID / IG_ACCESS_TOKEN 환경변수가 없습니다.", file=sys.stderr)
            return 2
        client = GraphClient(
            ig_user_id, token,
            login_type=env("IG_LOGIN_TYPE", "instagram"),
            version=env("GRAPH_API_VERSION", "v26.0"),
        )

    before = json.dumps(state, sort_keys=True, ensure_ascii=False)
    stats = run(
        client, rules, state, dry_run=dry_run, now=now,
        own_username=env("IG_USERNAME", "migongmom_on_the_road"),
        own_id=env("IG_USER_ID", ""),
        max_send=int(env("DM_MAX_SEND_PER_RUN", "20")),
        recent_limit=int(env("DM_RECENT_MEDIA", "25")),
        public_reply_enabled=truthy(env("DM_PUBLIC_REPLY_ENABLED"), default=False),
        fixture_media=fixture_media,
    )
    if json.dumps(state, sort_keys=True, ensure_ascii=False) != before:
        save_json(args.state, state)
        print(f"상태 파일 갱신: {args.state}")
    print("결과:", json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
