"""Official Meta GET-only diagnostics; never publish or mutate state."""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from insta_auto.config import Settings, ROOT

ACCOUNT = "migongmom_on_the_road"


def read(base, token, path, params):
    req = urllib.request.Request(f"{base}/{path}?{urllib.parse.urlencode(params)}",
                                 headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            code = json.load(exc).get("error", {}).get("code")
        except Exception:
            code = None
        raise RuntimeError(f"HTTP {exc.code}; Meta code {code if type(code) is int else 'unknown'}") from None
    except Exception:
        raise RuntimeError("read unavailable") from None
    if not isinstance(data, dict) or "error" in data:
        raise RuntimeError("invalid Meta response")
    return data


def get_account(base, token, uid, platform, login="instagram"):
    if not token or not uid:
        raise RuntimeError("required secret missing")
    ig = platform == "Instagram"
    me = read(base, token, "me" if not ig or login == "instagram" else uid,
              {"fields": "user_id,username" if ig and login == "instagram" else "id,username"})
    if str(me.get("user_id") or me.get("id")) != str(uid) or me.get("username") != ACCOUNT:
        raise RuntimeError("account identity mismatch")
    print(f"{platform}: account matched @{ACCOUNT}")
    quota = read(base, token, f"{uid}/" + ("content_publishing_limit" if ig else "threads_publishing_limit"),
                 {"fields": "quota_usage,config"})["data"][0]
    used, limit = quota.get("quota_usage"), quota.get("config", {}).get("quota_total")
    if type(used) is not int or type(limit) is not int or not 0 <= used <= limit:
        raise RuntimeError("publication quota unverified")
    print(f"{platform}: publishing quota {used}/{limit}; account/read connection verified")
    return read(base, token, f"{uid}/" + ("media" if ig else "threads"),
                {"fields": "id,permalink,timestamp,media_type" + (",media_product_type" if ig else ""), "limit": 25})


def verify_receipts(row, platform, recent, growth_format=None, own_format=None):
    keys = ("ig_carousel", "ig_reel") if platform == "Instagram" else ("threads",)
    if platform == "Instagram" and growth_format in {"reel", "carousel"}:
        keys = ("ig_reel",) if growth_format == "reel" else ("ig_carousel",)
    if platform == "Instagram" and own_format in {"reel", "carousel"}:
        # Schema 2 bundles have one Instagram format only (own footage).
        keys = ("ig_reel",) if own_format == "reel" else ("ig_carousel",)
    records = {str(x.get("id")): x for x in recent.get("data", []) if isinstance(x, dict)}
    ok = True
    for key in keys:
        value = row.get(key)
        item = records.get(str(value)) if value else None
        if not item or not item.get("permalink") or not item.get("timestamp"):
            print(f"{key}: UNVERIFIED (missing receipt or not in recent 25)")
            ok = False
            continue
        if platform == "Instagram":
            expected = ("CAROUSEL_ALBUM", "FEED") if key == "ig_carousel" else ("VIDEO", "REELS")
            if (item.get("media_type"), item.get("media_product_type")) != expected:
                print(f"{key}: UNVERIFIED (media type mismatch)")
                ok = False
                continue
        u = urllib.parse.urlsplit(item["permalink"])
        allowed = {"instagram.com", "www.instagram.com"} if platform == "Instagram" else {"threads.com", "www.threads.com", "threads.net", "www.threads.net"}
        if u.scheme != "https" or u.hostname not in allowed:
            print(f"{key}: UNVERIFIED (invalid permalink)")
            ok = False
            continue
        print(f"{key}: API_VERIFIED id={value} timestamp={item['timestamp']} permalink={item['permalink']}")
    return ok


def main():
    s = Settings()
    state = json.loads((ROOT / "state/published.json").read_text())
    target = os.getenv("VERIFY_CONTENT_ID", "").strip()
    if not target:
        target = next((name for name in reversed(state) if any(state[name].get(k) for k in ("ig_carousel", "ig_reel", "threads"))), "")
    row = state.get(target, {})
    growth_format = None
    own_format = None
    manifest = ROOT / "content" / target / "handoff.json"
    if manifest.is_file():
        marker = json.loads(manifest.read_text())
        growth_format = marker.get("growth_format")
        if marker.get("schema") == 2:
            own_format = marker.get("format")
    print(f"Ledger target: {target or 'none'}; LIVE_PUBLISH={'yes' if s.live_publish else 'not yes'}")
    failed = 0
    for platform, base, token, uid in (
        ("Instagram", s.ig_base, s.ig_token, s.ig_user_id),
        ("Threads", s.threads_base, s.threads_token, s.threads_user_id),
    ):
        try:
            failed += not verify_receipts(row, platform, get_account(base, token, uid, platform, s.ig_login_type),
                                          growth_format, own_format)
        except Exception as exc:
            print(f"{platform}: UNVERIFIED ({exc if isinstance(exc, RuntimeError) else type(exc).__name__})")
            failed += 1
    print("GET-only check finished. API_VERIFIED = account media and permalink match; logged-out public view not checked.")
    return int(bool(failed) or not s.live_publish)


if __name__ == "__main__":
    sys.exit(main())
