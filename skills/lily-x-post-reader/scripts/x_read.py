#!/usr/bin/env python3
"""Read public X posts without an API key, account, or cookies.

Fallback chain for a single post:
  1. FxTwitter v2  (api.fxtwitter.com/2/status/<id>)
  2. FxTwitter v1  (api.fxtwitter.com/status/<id>)
  3. vxTwitter     (api.vxtwitter.com/Twitter/status/<id>)
  4. X syndication CDN (cdn.syndication.twimg.com/tweet-result)

All channels are unofficial or undocumented and may stop working
without notice. Only public posts are readable; nothing here logs in,
posts, likes, or follows. Output is JSON on stdout; the channel that
answered is named in the "channel" field and failed attempts are
listed under "attempts".

Usage:
  x_read.py read <x.com post URL or numeric id>
  x_read.py replies <x.com post URL or id> [--count 20]
  x_read.py profile <handle or profile URL>
"""
import argparse
import json
import math
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "Chrome/120 Safari/537.36")
MAX_BODY = 5_000_000
TIMEOUT = 15
HANDLE_RE = re.compile(r"[A-Za-z0-9_]{1,15}\Z")
ID_RE = re.compile(r"\d{1,25}\Z")
POST_URL_RE = re.compile(
    r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d{1,25})", re.I)
PROFILE_URL_RE = re.compile(
    r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})(?:[/?#]|$)", re.I)


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only over https to the original host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        orig = urllib.parse.urlparse(req.full_url)
        dest = urllib.parse.urlparse(newurl)
        if dest.scheme != "https" or dest.netloc != orig.netloc:
            raise urllib.error.HTTPError(
                newurl, code, "redirect blocked by policy", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SameHostRedirect())


def fetch_json(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json"})
    with _OPENER.open(req, timeout=TIMEOUT) as r:
        body = r.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise ValueError("response body too large")
        if r.status != 200:
            raise urllib.error.HTTPError(url, r.status, "http error", None, None)
    return json.loads(body.decode("utf-8", "replace"))


def parse_post_ref(value):
    m = POST_URL_RE.search(value.strip())
    if m:
        return m.group(1), m.group(2)
    if ID_RE.fullmatch(value.strip()):
        return None, value.strip()
    return None, None


def _num(v):
    return v if isinstance(v, (int, float)) else None


def _media_from_fx(status):
    media = status.get("media") or {}
    out = []
    for kind, key in (("photo", "photos"), ("video", "videos")):
        for item in media.get(key) or []:
            if isinstance(item, dict) and item.get("url"):
                out.append({"kind": kind, "url": item["url"]})
    return out


def normalize_fx(status):
    author = status.get("author") or {}
    handle = author.get("screen_name") or ""
    sid = str(status.get("id") or "")
    post = {
        "id": sid,
        "url": (f"https://x.com/{handle}/status/{sid}"
                if HANDLE_RE.fullmatch(handle) and ID_RE.fullmatch(sid)
                else status.get("url") or ""),
        "author": {"handle": handle, "name": author.get("name") or ""},
        "text": status.get("text") or "",
        "created_at": status.get("created_at") or "",
        "likes": _num(status.get("likes")),
        "reposts": _num(status.get("reposts", status.get("retweets"))),
        "replies": _num(status.get("replies")),
        "views": _num(status.get("views")),
        "media": _media_from_fx(status),
    }
    quote = status.get("quote")
    if isinstance(quote, dict) and quote.get("id"):
        post["quoted"] = normalize_fx(quote)
    return post


def normalize_vx(d):
    handle = d.get("user_screen_name") or ""
    sid = str(d.get("tweetID") or "")
    media = [{"kind": "media", "url": u} for u in (d.get("mediaURLs") or [])
             if isinstance(u, str)]
    post = {
        "id": sid,
        "url": d.get("tweetURL") or "",
        "author": {"handle": handle, "name": d.get("user_name") or ""},
        "text": d.get("text") or "",
        "created_at": d.get("date") or "",
        "likes": _num(d.get("likes")),
        "reposts": _num(d.get("retweets")),
        "replies": _num(d.get("replies")),
        "views": None,
        "media": media,
    }
    qrt = d.get("qrt")
    if isinstance(qrt, dict) and qrt.get("tweetID"):
        post["quoted"] = normalize_vx(qrt)
    return post


def _syndication_token(tid):
    # Same derivation the embed widget uses:
    # ((id / 1e15) * PI).toString(36) with zeros and the dot removed.
    value = (int(tid) / 1e15) * math.pi
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    whole = int(value)
    frac = value - whole
    out = digits[whole] if whole < 36 else ""
    for _ in range(20):
        frac *= 36
        d = int(frac)
        out += digits[d]
        frac -= d
        if frac == 0:
            break
    return out.replace("0", "") or "x"


def normalize_syndication(d):
    user = d.get("user") or {}
    handle = user.get("screen_name") or ""
    sid = str(d.get("id_str") or "")
    media = []
    for item in d.get("mediaDetails") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "video":
            variants = ((item.get("video_info") or {}).get("variants") or [])
            mp4 = [v for v in variants
                   if isinstance(v, dict) and v.get("content_type") == "video/mp4"]
            if mp4:
                best = max(mp4, key=lambda v: v.get("bitrate") or 0)
                media.append({"kind": "video", "url": best.get("url") or ""})
        elif item.get("media_url_https"):
            media.append({"kind": "photo", "url": item["media_url_https"]})
    post = {
        "id": sid,
        "url": (f"https://x.com/{handle}/status/{sid}"
                if HANDLE_RE.fullmatch(handle) and ID_RE.fullmatch(sid) else ""),
        "author": {"handle": handle, "name": user.get("name") or ""},
        "text": d.get("text") or "",
        "created_at": d.get("created_at") or "",
        "likes": _num(d.get("favorite_count")),
        "reposts": None,
        "replies": _num(d.get("conversation_count")),
        "views": None,
        "media": media,
    }
    quote = d.get("quoted_tweet")
    if isinstance(quote, dict) and quote.get("id_str"):
        post["quoted"] = normalize_syndication(quote)
    return post


def read_post(tid):
    """Try each channel in order. Returns (post, channel, attempts)."""
    attempts = []

    def attempt(name, fn):
        try:
            post = fn()
        except Exception as e:
            attempts.append(f"{name}: {type(e).__name__}: {str(e)[:120]}")
            return None
        if post and post.get("text") is not None and post.get("id"):
            return post
        attempts.append(f"{name}: empty result")
        return None

    post = attempt("fxtwitter-v2", lambda: normalize_fx(
        (fetch_json(f"https://api.fxtwitter.com/2/status/{tid}")
         .get("status") or {})))
    if post:
        return post, "fxtwitter-v2", attempts
    post = attempt("fxtwitter-v1", lambda: normalize_fx(
        (fetch_json(f"https://api.fxtwitter.com/status/{tid}")
         .get("tweet") or {})))
    if post:
        return post, "fxtwitter-v1", attempts
    post = attempt("vxtwitter", lambda: normalize_vx(
        fetch_json(f"https://api.vxtwitter.com/Twitter/status/{tid}")))
    if post:
        return post, "vxtwitter", attempts
    token = _syndication_token(tid)
    post = attempt("syndication", lambda: normalize_syndication(fetch_json(
        "https://cdn.syndication.twimg.com/tweet-result"
        f"?id={tid}&lang=ja&token={token}")))
    if post:
        return post, "syndication", attempts
    return None, None, attempts


def cmd_read(args):
    _handle, tid = parse_post_ref(args.ref)
    if not tid:
        print(json.dumps({"error": "could not parse a post id from input"},
                         ensure_ascii=False))
        return 2
    post, channel, attempts = read_post(tid)
    if post is None:
        print(json.dumps({"error": "all channels failed",
                          "attempts": attempts}, ensure_ascii=False, indent=2))
        return 3
    post["channel"] = channel
    if attempts:
        post["attempts"] = attempts
    print(json.dumps(post, ensure_ascii=False, indent=2))
    return 0


def cmd_replies(args):
    _handle, tid = parse_post_ref(args.ref)
    if not tid:
        print(json.dumps({"error": "could not parse a post id from input"},
                         ensure_ascii=False))
        return 2
    count = max(1, min(100, args.count))
    try:
        d = fetch_json("https://api.fxtwitter.com/2/conversation/"
                       f"{tid}?count={min(50, count)}")
    except Exception as e:
        print(json.dumps({"error": f"fxtwitter conversation failed: "
                                   f"{type(e).__name__}: {str(e)[:160]}"},
                         ensure_ascii=False, indent=2))
        return 3
    root = d.get("status") or {}
    thread = [normalize_fx(s) for s in (d.get("thread") or [])
              if isinstance(s, dict) and s.get("id")]
    replies = [normalize_fx(s) for s in (d.get("replies") or [])
               if isinstance(s, dict) and s.get("id")][:count]
    out = {"channel": "fxtwitter-conversation",
           "root": normalize_fx(root) if root.get("id") else None,
           "thread": thread, "replies": replies}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_profile(args):
    value = args.handle.strip()
    m = PROFILE_URL_RE.search(value)
    handle = m.group(1) if m else value.lstrip("@")
    if not HANDLE_RE.fullmatch(handle):
        print(json.dumps({"error": "invalid handle"}, ensure_ascii=False))
        return 2
    attempts = []
    for name, url in (("fxtwitter-v2-profile",
                       f"https://api.fxtwitter.com/2/profile/{handle}"),
                      ("vxtwitter-profile",
                       f"https://api.vxtwitter.com/{handle}")):
        try:
            d = fetch_json(url)
            user = d.get("user") or d
        except Exception as e:
            attempts.append(f"{name}: {type(e).__name__}: {str(e)[:120]}")
            continue
        if user.get("screen_name"):
            out = {
                "channel": name,
                "handle": user.get("screen_name"),
                "name": user.get("name") or "",
                "description": user.get("description") or "",
                "followers": _num(user.get("followers",
                                           user.get("followers_count"))),
                "following": _num(user.get("following",
                                           user.get("following_count"))),
                "posts": _num(user.get("statuses",
                                       user.get("statuses_count"))),
                "joined": user.get("joined") or user.get("created_at") or "",
                "url": f"https://x.com/{user.get('screen_name')}",
            }
            if attempts:
                out["attempts"] = attempts
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        attempts.append(f"{name}: empty result")
    print(json.dumps({"error": "profile unavailable on all channels",
                      "attempts": attempts}, ensure_ascii=False, indent=2))
    return 3


def main():
    ap = argparse.ArgumentParser(prog="x_read")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("read", help="read one post by URL or id")
    p.add_argument("ref")
    p.set_defaults(fn=cmd_read)
    p = sub.add_parser("replies", help="thread and replies via FxTwitter")
    p.add_argument("ref")
    p.add_argument("--count", type=int, default=20)
    p.set_defaults(fn=cmd_replies)
    p = sub.add_parser("profile", help="account profile via FxTwitter")
    p.add_argument("handle")
    p.set_defaults(fn=cmd_profile)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
