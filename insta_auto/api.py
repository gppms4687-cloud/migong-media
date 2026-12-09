"""인스타그램 Graph API / Threads API 클라이언트.

공식 게시 흐름(두 API 공통): ① 미디어 컨테이너 생성 → ② 처리 완료 확인 → ③ publish.
dry_run=True(기본)면 어떤 요청도 보내지 않고 보낼 내용만 기록한다. 토큰은 로그에 남기지 않는다.

이 모듈에는 '남의 게시물에 좋아요/댓글/팔로우' 같은 기능이 없다. (인스타 이용약관상 자동화 금지 영역)
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from . import threads_policy

log = logging.getLogger("insta_auto")


class ApiError(RuntimeError):
    pass


# Only final publication receipts are eligible. Container IDs and Threads IDs
# may be present in the same record.
_PUBLISHED_TYPES = {
    "ig_image": ("IMAGE", "FEED"),
    "ig_carousel": ("CAROUSEL_ALBUM", "FEED"),
    "ig_reel": ("VIDEO", "REELS"),
    "ig_story": ("IMAGE", "STORY"),
    "ig_story_video": ("VIDEO", "STORY"),
}


def _permalink(value: str) -> str:
    # Compare the post itself. Mobile share links may add tracking parameters.
    match = re.fullmatch(
        r"https://(?:www\.)?instagram\.com/((?:p|reel|reels|tv)/[\w-]+|stories/[\w.]+/[0-9]+)/?(?:[?#][^\s]*)?",
        value or "", re.ASCII)
    if not match:
        raise ApiError("대상의 Instagram 원문 링크를 확인할 수 없습니다.")
    return f"https://www.instagram.com/{match[1]}/"


class _Client:
    def __init__(self, base: str, token: str | None, dry_run: bool = True, session=None):
        self.base = base.rstrip("/")
        self.token = token
        self.dry_run = dry_run
        self.http = session or requests.Session()
        self.calls: list[dict] = []  # dry-run 기록 (테스트·검수용)
        self._fake = 0

    def _req(self, method: str, path: str, params: dict | None = None, **kw) -> dict:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        self.calls.append({"method": method, "path": path, "params": dict(params)})
        if self.dry_run:
            self._fake += 1
            log.info("[DRY-RUN] %s %s %s", method, path, {k: v for k, v in params.items() if k != "access_token"})
            if path.endswith("content_publishing_limit") or path.endswith("threads_publishing_limit"):
                return {"data": [{"quota_usage": 0}]}
            if method == "GET":
                return {"status_code": "FINISHED", "status": "FINISHED", "id": path.split("/")[-1]}
            return {"id": f"dryrun_{self._fake}", "uri": "dryrun://upload"}
        if not self.token:
            raise ApiError("액세스 토큰이 없습니다 (.env 또는 GitHub Secrets 확인)")
        header_auth = "Authorization" in kw.get("headers", {})
        if not header_auth:
            params["access_token"] = self.token
        url = path if path.startswith("http") else f"{self.base}/{path.lstrip('/')}"
        # 조회(GET)는 일시적인 서버 오류 때 재시도해도 안전하지만,
        # 게시/컨테이너 생성(POST)은 서버에서 처리된 뒤 오류 응답만 돌아올 수 있다.
        # POST를 자동 재전송하면 동일 게시물이 두 번 올라갈 수 있으므로 절대 재시도하지 않는다.
        attempts = 3 if method.upper() == "GET" else 1
        for attempt in range(attempts):
            r = self.http.request(method, url, params=params, timeout=60, **kw)
            if r.status_code < 500:
                break
            if attempt + 1 < attempts:
                time.sleep(5 * (attempt + 1))
        if header_auth and not 200 <= r.status_code < 300:
            try:
                err = r.json().get("error", {})
                code = int(err["code"])
            except (AttributeError, KeyError, TypeError, ValueError):
                code = None
            raise ApiError(f"{method} {path} 실패 (HTTP {r.status_code}, Meta code {code})")
        data = r.json() if r.content else {}
        if header_auth and (not isinstance(data, dict) or "error" in data):
            raise ApiError(f"{method} {path} 응답을 확인할 수 없습니다.")
        if r.status_code >= 400 or "error" in data:
            err = data.get("error", {})
            code, subcode = err.get("code"), err.get("error_subcode")
            log.error("Meta %s HTTP %d, code %s, subcode %s", method, r.status_code,
                      code if type(code) is int else "unknown", subcode if type(subcode) is int else "unknown")
            hint = ""
            if err.get("code") in (4, 17, 32, 613) or "request limit" in str(err.get("message", "")):
                hint = (" → API 호출 한도 초과입니다. 한도는 최근 1시간 기준으로 계산되므로 1시간쯤 뒤 같은 명령을 "
                        "다시 실행하세요. 이미 만든 컨테이너는 state/published.json 에 저장돼 게시만 재시도합니다.")
            raise ApiError(f"{method} {path} 실패 ({r.status_code}, code {err.get('code')}): "
                           f"{err.get('message', data)}{hint}")
        return data


class InstagramClient(_Client):
    """인스타그램 Graph API (전문가/비즈니스·크리에이터 계정 전용)."""

    def __init__(self, base: str, token: str | None, ig_user_id: str | None, dry_run: bool = True, session=None):
        super().__init__(base, token, dry_run, session)
        self.uid = ig_user_id or "IG_USER_ID"

    # 이미지 컨테이너 (JPEG, 공개 URL 필요)
    def image_container(self, image_url: str, alt_text: str | None = None, carousel_item=False,
                        caption: str | None = None, ai_generated: bool | None = None) -> str:
        p = {"image_url": image_url, "alt_text": alt_text}
        if carousel_item:
            p["is_carousel_item"] = "true"
        else:
            p["caption"] = caption
            if ai_generated is not None:  # 캐러셀 자식에는 is_ai_generated 사용 불가 (공식 문서)
                p["is_ai_generated"] = str(ai_generated).lower()
        return self._post_media_ai(p)["id"]

    def _post_media_ai(self, p: dict) -> dict:
        """is_ai_generated 를 이 로그인 방식이 거부하면 빼고 다시 시도하고 경고한다."""
        try:
            return self._req("POST", f"{self.uid}/media", p)
        except ApiError as e:
            if "is_ai_generated" in p and "is_ai_generated" in str(e):
                log.warning("⚠️ API가 AI 라벨(is_ai_generated)을 거부했습니다. 라벨 없이 올리니 앱에서 직접 켜 주세요. (%s)", e)
                p = {k: v for k, v in p.items() if k != "is_ai_generated"}
                return self._req("POST", f"{self.uid}/media", p)
            raise

    def carousel_container(self, children: list[str], caption: str, ai_generated: bool | None = None) -> str:
        if not 2 <= len(children) <= 20:
            raise ApiError("인스타 캐러셀은 2~20장")
        p = {"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption}
        if ai_generated is not None:
            p["is_ai_generated"] = str(ai_generated).lower()
        return self._post_media_ai(p)["id"]

    def reel_container_from_url(self, video_url: str, caption: str, cover_url: str | None = None,
                                share_to_feed: bool = True, ai_generated: bool | None = None) -> str:
        params = {"media_type": "REELS", "video_url": video_url, "caption": caption, "cover_url": cover_url,
                  "share_to_feed": str(share_to_feed).lower()}
        if ai_generated is not None:
            params["is_ai_generated"] = str(ai_generated).lower()
        return self._post_media_ai(params)["id"]

    def reel_container_resumable(self, video: Path, caption: str, cover_url: str | None = None,
                                 share_to_feed: bool = True, ai_generated: bool | None = None,
                                 thumb_offset_ms: int | None = None) -> str:
        """릴스: 재개 가능 업로드(rupload.facebook.com)로 파일을 직접 올린다 → 영상은 공개 URL 호스팅 불필요."""
        p = {"media_type": "REELS", "upload_type": "resumable", "caption": caption,
             "share_to_feed": str(share_to_feed).lower(), "cover_url": cover_url,
             "thumb_offset": thumb_offset_ms}
        if ai_generated is not None:
            p["is_ai_generated"] = str(ai_generated).lower()
        res = self._post_media_ai(p)
        cid, uri = res["id"], res.get("uri")
        size = Path(video).stat().st_size
        if self.dry_run:
            self.calls.append({"method": "POST", "path": "rupload", "params": {"file_size": size}})
            return cid
        with open(video, "rb") as fh:
            r = self.http.post(uri, data=fh, timeout=600, headers={
                "Authorization": f"OAuth {self.token}", "offset": "0", "file_size": str(size)})
        if r.status_code >= 400:
            raise ApiError(f"릴스 업로드 실패 ({r.status_code}): {r.text[:300]}")
        return cid

    def wait_ready(self, container_id: str, timeout_s: int = 600, every_s: int = 15,
                   first_wait_s: int = 0) -> None:
        """status_code가 FINISHED가 될 때까지 대기 (ERROR/EXPIRED면 중단). 컨테이너는 24시간 뒤 만료.
        공식 문서는 상태 확인을 1분에 1번 정도, 최대 5분 권장 → 호출 한도를 아끼려고 간격을 넉넉히 둔다."""
        if first_wait_s and not self.dry_run:
            time.sleep(first_wait_s)
        t0 = time.time()
        while True:
            st = self._req("GET", container_id, {"fields": "status_code,status"})
            code = st.get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED", "PUBLISHED"):
                log.error("Instagram container status: %s", code)
                raise ApiError(f"컨테이너 처리 실패: {st}")
            if time.time() - t0 > timeout_s:
                raise ApiError(f"컨테이너 처리 대기 시간 초과: {st}")
            time.sleep(every_s)

    def publish(self, creation_id: str, caption: str | None = None, media_type: str | None = None) -> str:
        try:
            return self._req("POST", f"{self.uid}/media_publish", {"creation_id": creation_id})["id"]
        except ApiError as e:
            # 실제 관찰(2026-12-04 두 번): 신규 앱은 media_publish가 403 code 4(호출 한도)를 돌려줘도
            # 게시는 이미 된 경우가 있다 → 중복 게시를 막기 위해 최근 게시물에서 같은 캡션을 찾아 본다.
            if "code 4" not in str(e) or not caption:
                raise
            time.sleep(30)
            recent = self._req("GET", f"{self.uid}/media", {"fields": "id,caption,timestamp,media_type,media_product_type", "limit": 5})
            # 첫 줄만 비교하면 같은 훅을 재사용한 다른 게시물을 오인할 수 있으므로
            # 전체 캡션이 정확히 같은 최근 게시물만 복구 대상으로 인정한다.
            expected = "\n".join(line.rstrip() for line in caption.strip().splitlines())
            for m in recent.get("data", []):
                if media_type and m.get("media_type") != media_type:
                    continue
                if media_type == "VIDEO" and m.get("media_product_type") != "REELS":
                    continue
                actual = "\n".join(line.rstrip() for line in (m.get("caption") or "").strip().splitlines())
                if actual == expected:
                    ts = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
                    if datetime.now(timezone.utc) - ts < timedelta(minutes=15):
                        log.warning("⚠️ 게시 응답은 한도 오류였지만 실제로 게시됨을 확인했습니다 (id %s)", m["id"])
                        return m["id"]
            raise

    def publishing_usage(self) -> dict:
        return self._req("GET", f"{self.uid}/content_publishing_limit", {"fields": "quota_usage,config"})

    def inspect_delete_target(self, media_id: str, ledger: dict, *, target: str | None = None) -> dict:
        """Resolve one published receipt, then verify it against the account (GET only)."""
        if not re.fullmatch(r"https://graph\.facebook\.com/v[0-9]+\.[0-9]+", self.base):
            raise ApiError("게시물 삭제는 Facebook 로그인 방식의 공식 API에서만 지원됩니다.")
        if not isinstance(media_id, str) or not re.fullmatch(r"[0-9]+", media_id):
            raise ApiError("삭제할 Instagram 미디어 ID는 숫자여야 합니다.")
        matches = [(folder, key) for folder, row in ledger.items()
                   for key in _PUBLISHED_TYPES if row.get(key) == media_id]
        if len(matches) != 1:
            raise ApiError("게시 원장에서 이 ID에 해당하는 게시물을 하나로 확인할 수 없습니다.")
        folder, key = matches[0]
        source = f"{folder}/{key}"
        if target is not None and target != source:
            raise ApiError("선택한 콘텐츠 폴더 또는 게시 유형이 원장과 다릅니다.")
        result = {"target": source, "media_id": media_id}
        if self.dry_run:
            return {**result, "verification": "ledger_only"}
        if not re.fullmatch(r"[0-9]+", self.uid):
            raise ApiError("소유자를 확인할 Instagram 계정 ID가 필요합니다.")
        media = self._req("GET", media_id, {"fields": "id,owner,media_type,media_product_type,permalink"},
                          headers={"Authorization": f"Bearer {self.token}"}, allow_redirects=False)
        owner = media.get("owner")
        if (media.get("id") != media_id or not isinstance(owner, dict)
                or str(owner.get("id")) != self.uid):
            raise ApiError("Meta 조회 결과에서 게시물 ID와 소유 계정을 확인할 수 없습니다.")
        if (media.get("media_type"), media.get("media_product_type")) != _PUBLISHED_TYPES[key]:
            raise ApiError("Meta 게시물 유형이 원장과 다릅니다.")
        return {**result, "permalink": _permalink(media.get("permalink")), "verification": "verified"}

    def delete_media(self, media_id: str, ledger: dict, *, target: str, permalink: str) -> str:
        """Recheck the target and its independently supplied link immediately before DELETE."""
        if not target:
            raise ApiError("삭제할 콘텐츠 폴더와 게시 유형을 지정하세요.")
        expected_link = _permalink(permalink)
        verified = self.inspect_delete_target(media_id, ledger, target=target)
        if self.dry_run:
            return media_id
        if verified["permalink"] != expected_link:
            raise ApiError("입력한 원문 링크가 Meta의 게시물과 다릅니다.")
        res = self._req("DELETE", media_id, headers={"Authorization": f"Bearer {self.token}"},
                        allow_redirects=False)
        if res.get("success") is not True or res.get("deleted_id") != media_id:
            raise ApiError("삭제 결과가 불확실합니다. 재시도 전에 해당 게시물을 조회하세요.")
        return media_id

    def refresh_token(self) -> dict:
        """장기 토큰(60일) 갱신. 인스타그램 로그인 방식 전용."""
        return self._req("GET", "https://graph.instagram.com/refresh_access_token",
                         {"grant_type": "ig_refresh_token"})


class ThreadsClient(_Client):
    def _req(self, method, path, params=None, **kw):
        if method.upper() == "POST" and (threads_policy.PAUSED or not getattr(self, "approved_companion", False)):
            raise ApiError("계정 운영 지시로 스레드 게시가 일시 중지되었습니다.")
        return super()._req(method, path, params, **kw)

    def __init__(self, base: str, token: str | None, threads_user_id: str | None, dry_run: bool = True, session=None):
        super().__init__(base, token, dry_run, session)
        self.uid = threads_user_id or "THREADS_USER_ID"

    def image_container(self, image_url: str, carousel_item=False, text: str | None = None,
                        topic_tag: str | None = None, alt_text: str | None = None) -> str:
        p = {"media_type": "IMAGE", "image_url": image_url, "alt_text": alt_text}
        if carousel_item:
            p["is_carousel_item"] = "true"
        else:
            p.update(text=text, topic_tag=topic_tag)
        return self._req("POST", f"{self.uid}/threads", p)["id"]

    def carousel_container(self, children: list[str], text: str, topic_tag: str | None = None) -> str:
        if not 2 <= len(children) <= 20:
            raise ApiError("스레드 캐러셀은 2~20장")
        return self._req("POST", f"{self.uid}/threads", {
            "media_type": "CAROUSEL", "children": ",".join(children), "text": text, "topic_tag": topic_tag})["id"]

    def wait_ready(self, container_id: str, timeout_s: int = 300) -> None:
        # 공식 문서: 게시 전 평균 30초 대기 권장
        if not self.dry_run:
            time.sleep(30)
        t0 = time.time()
        while True:
            st = self._req("GET", container_id, {"fields": "status,error_message"})
            if st.get("status") in ("FINISHED", None):
                return
            if st.get("status") in ("ERROR", "EXPIRED"):
                raise ApiError(f"스레드 컨테이너 실패: {st}")
            if time.time() - t0 > timeout_s:
                raise ApiError(f"스레드 컨테이너 대기 시간 초과: {st}")
            time.sleep(10)

    def publish(self, creation_id: str) -> str:
        return self._req("POST", f"{self.uid}/threads_publish", {"creation_id": creation_id})["id"]

    def reply_container(self, parent: str, text: str) -> str:
        return self._req("POST", f"{self.uid}/threads", {"media_type": "TEXT",
                          "text": text, "reply_to_id": parent})["id"]

    def publishing_usage(self) -> dict:
        return self._req("GET", f"{self.uid}/threads_publishing_limit", {"fields": "quota_usage,config"})

    def refresh_token(self) -> dict:
        return self._req("GET", "https://graph.threads.net/refresh_access_token",
                         {"grant_type": "th_refresh_token"})


# ── 추가 기능 (2026-12-03) ─────────────────────────────────
def _story_container(self: InstagramClient, image_url: str) -> str:
    """스토리(9:16) 이미지 컨테이너. 공식 게시 가이드의 'Story posts' 항목: media_type=STORIES."""
    return self._req("POST", f"{self.uid}/media", {"media_type": "STORIES", "image_url": image_url})["id"]


def _conversations(self: InstagramClient, limit: int = 20) -> list[dict]:
    """내 계정 DM 대화 목록 + 최근 메시지 (읽기 전용, 권한 instagram_business_manage_messages).
    엔드포인트 형식은 실제 계정 연결 후 1회 검증이 필요하다 (README 5장)."""
    res = self._req("GET", f"{self.uid}/conversations", {
        "platform": "instagram", "limit": limit,
        "fields": "id,updated_time,participants,messages.limit(5){from,message,created_time}"})
    return res.get("data", [])


def _story_video_container(self: InstagramClient, video_url: str) -> str:
    """스토리 영상(9:16, 60초 이하 권장). media_type=STORIES + video_url (공개 URL)."""
    return self._req("POST", f"{self.uid}/media", {"media_type": "STORIES", "video_url": video_url})["id"]


InstagramClient.story_container = _story_container
InstagramClient.story_video_container = _story_video_container
InstagramClient.conversations = _conversations


class ThreadsLogin:
    """스레드 토큰 발급 도우미 (Threads API 공식 문서: Get Access Tokens and Permissions).
    ① threads.net/oauth/authorize 에서 허용 → 리디렉트 주소의 ?code=... 복사 (1시간·1회용)
    ② code → 단기 토큰 (POST graph.threads.net/oauth/access_token)
    ③ 단기 → 장기 60일 (GET graph.threads.net/access_token, grant_type=th_exchange_token)
    """

    SCOPES = "threads_basic,threads_content_publish"

    def __init__(self, app_id: str, app_secret: str, redirect_uri: str, session=None):
        self.app_id, self.secret, self.redirect = app_id, app_secret, redirect_uri
        self.http = session or requests.Session()

    def authorize_url(self) -> str:
        from urllib.parse import urlencode

        return "https://threads.net/oauth/authorize?" + urlencode({
            "client_id": self.app_id, "redirect_uri": self.redirect,
            "response_type": "code", "scope": self.SCOPES})

    def exchange(self, code: str) -> dict:
        code = code.split("#")[0].strip()
        r = self.http.post("https://graph.threads.net/oauth/access_token", data={
            "client_id": self.app_id, "client_secret": self.secret, "grant_type": "authorization_code",
            "redirect_uri": self.redirect, "code": code}, timeout=60)
        short = r.json()
        if r.status_code >= 400 or "access_token" not in short:
            raise ApiError(f"code 교환 실패: {short.get('error_message') or short}")
        r2 = self.http.get("https://graph.threads.net/access_token", params={
            "grant_type": "th_exchange_token", "client_secret": self.secret,
            "access_token": short["access_token"]}, timeout=60)
        long = r2.json()
        if r2.status_code >= 400 or "access_token" not in long:
            raise ApiError(f"장기 토큰 교환 실패: {long.get('error', long)}")
        return {"access_token": long["access_token"], "expires_in": long.get("expires_in"),
                "user_id": short.get("user_id")}


class InstagramLogin:
    """인스타그램 로그인 방식 토큰 발급 도우미 (공식 Business Login 문서의 3단계).
    ① 승인 URL을 브라우저로 열어 허용 → 리디렉트 주소의 ?code=... 복사 (1시간 유효, 1회용)
    ② code → 단기 토큰 (POST api.instagram.com/oauth/access_token)
    ③ 단기 → 장기 토큰 60일 (GET graph.instagram.com/access_token, grant_type=ig_exchange_token)
    """

    SCOPES = "instagram_business_basic,instagram_business_content_publish,instagram_business_manage_messages"

    def __init__(self, app_id: str, app_secret: str, redirect_uri: str, session=None):
        self.app_id, self.secret, self.redirect = app_id, app_secret, redirect_uri
        self.http = session or requests.Session()

    def authorize_url(self) -> str:
        from urllib.parse import urlencode

        return "https://www.instagram.com/oauth/authorize?" + urlencode({
            "client_id": self.app_id, "redirect_uri": self.redirect,
            "response_type": "code", "scope": self.SCOPES})

    def exchange(self, code: str) -> dict:
        code = code.split("#")[0].strip()
        r = self.http.post("https://api.instagram.com/oauth/access_token", data={
            "client_id": self.app_id, "client_secret": self.secret, "grant_type": "authorization_code",
            "redirect_uri": self.redirect, "code": code}, timeout=60)
        short = r.json()
        if r.status_code >= 400 or "access_token" not in short:
            raise ApiError(f"code 교환 실패: {short.get('error_message') or short}")
        r2 = self.http.get("https://graph.instagram.com/access_token", params={
            "grant_type": "ig_exchange_token", "client_secret": self.secret,
            "access_token": short["access_token"]}, timeout=60)
        long = r2.json()
        if r2.status_code >= 400 or "access_token" not in long:
            raise ApiError(f"장기 토큰 교환 실패: {long.get('error', long)}")
        return {"access_token": long["access_token"], "expires_in": long.get("expires_in"),
                "user_id": short.get("user_id")}
