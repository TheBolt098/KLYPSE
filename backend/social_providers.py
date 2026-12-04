"""Server-side platform adapters. Tokens and upload session URLs stay off the client."""
import os
import re
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx


class ProviderError(Exception):
    pass


class Rejected(ProviderError):
    """The provider explicitly declined this request."""


class ProcessingFailed(Rejected):
    """The provider confirmed that an accepted upload failed processing."""


NAMES = {"youtube": "YouTube", "instagram": "Instagram", "tiktok": "TikTok"}
PREFIX = {"youtube": ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"),
          "instagram": ("META_APP_ID", "META_APP_SECRET"),
          "tiktok": ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET")}
SCOPES = {"youtube": "https://www.googleapis.com/auth/youtube.upload",
          "instagram": "pages_show_list,pages_read_engagement,instagram_basic,instagram_content_publish",
          "tiktok": "video.publish,user.info.basic"}
TOKEN = {"youtube": "https://oauth2.googleapis.com/token", "tiktok": "https://open.tiktokapis.com/v2/oauth/token/"}
TIKTOK = "https://open.tiktokapis.com/v2"


def graph():
    version = os.getenv("META_GRAPH_VERSION", "v24.0")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+", version):
        raise ProviderError("Configure a supported Meta Graph API version.")
    return f"https://graph.facebook.com/{version}"


def origin():
    value = os.getenv("KLYPSE_PUBLIC_API_URL", "").rstrip("/")
    parts = urlsplit(value)
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ProviderError("Set KLYPSE_PUBLIC_API_URL to the external API origin.")
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}):
        raise ProviderError("OAuth requires an HTTPS API origin.")
    return value


def credentials(platform):
    cid, secret = [os.getenv(k) for k in PREFIX[platform]]
    if not cid or not secret:
        raise ProviderError(f"Configure {NAMES[platform]} developer credentials.")
    return cid, secret


def redirect(platform):
    return f"{origin()}/api/v1/integrations/{platform}/callback"


def authorization_url(platform, state):
    cid, _ = credentials(platform)
    params = {"state": state, "scope": SCOPES[platform], "redirect_uri": redirect(platform), "response_type": "code"}
    if platform == "youtube":
        base = "https://accounts.google.com/o/oauth2/v2/auth"
        params.update(client_id=cid, access_type="offline", prompt="consent")
    elif platform == "instagram":
        base = "https://www.facebook.com/" + graph().rsplit("/", 1)[1] + "/dialog/oauth"
        params.update(client_id=cid)
    else:
        base = "https://www.tiktok.com/v2/auth/authorize/"
        params.update(client_key=cid)
    return base + "?" + urlencode(params)


def call(method, url, **kwargs):
    try:
        r = httpx.request(method, url, timeout=httpx.Timeout(90, connect=10), **kwargs)
        if not r.is_success:
            failure = Rejected if 400 <= r.status_code < 500 else ProviderError
            raise failure(f"Platform request returned HTTP {r.status_code}. Check authorization, quotas and media eligibility.")
        return r
    except httpx.RequestError:
        raise ProviderError("Platform connection interrupted. Check delivery status before retrying.") from None


def payload(response):
    try:
        data = response.json()
    except ValueError:
        raise ProviderError("Platform returned an unreadable response.") from None
    if not isinstance(data, dict):
        raise ProviderError("Platform returned an unexpected response.")
    error = data.get("error")
    if error and (not isinstance(error, dict) or error.get("code") != "ok"):
        raise Rejected("Platform rejected the request. Check permissions and publishing restrictions.")
    return data


def bearer(token):
    return {"Authorization": "Bearer " + token}


def exchange(platform, code=None, previous=None):
    cid, secret = credentials(platform)
    if platform == "instagram":
        url = graph() + "/oauth/access_token"
        if code:
            short = payload(call("GET", url, params={"client_id": cid, "client_secret": secret, "redirect_uri": redirect(platform), "code": code}))
        else:
            short = previous
        data = payload(call("GET", url, params={"grant_type": "fb_exchange_token", "client_id": cid, "client_secret": secret, "fb_exchange_token": short["access_token"]}))
        pages = payload(call("GET", graph()+"/me/accounts", headers=bearer(data["access_token"]),
                             params={"fields": "name,access_token,instagram_business_account", "limit": 100}))
        eligible = [p for p in pages["data"] if p.get("instagram_business_account") and p.get("access_token")]
        if previous:
            eligible = [p for p in eligible if p["instagram_business_account"]["id"] == previous.get("account_id")]
        if len(eligible) != 1:
            raise ProviderError("Authorize one Facebook Page linked to an Instagram professional account.")
        page = eligible[0]
        data.update(account_id=page["instagram_business_account"]["id"], page_token=page["access_token"], account_name=page["name"])
    else:
        fields = {"client_secret": secret, "client_key" if platform == "tiktok" else "client_id": cid}
        if code:
            fields.update(grant_type="authorization_code", code=code, redirect_uri=redirect(platform))
        else:
            if not previous.get("refresh_token"):
                raise ProviderError("Reconnect the expired account.")
            fields.update(grant_type="refresh_token", refresh_token=previous["refresh_token"])
        data = payload(call("POST", TOKEN[platform], data=fields))
        if previous:
            data.setdefault("refresh_token", previous.get("refresh_token"))
    if not data.get("access_token"):
        raise ProviderError("Platform did not issue an access token.")
    data["expires_at"] = time.time() + float(data.get("expires_in") or 3600)
    return data


def tiktok_api(path, token, body):
    return payload(call("POST", TIKTOK + path, headers=bearer(token), json=body))["data"]


def creator_info(tokens):
    return tiktok_api("/post/publish/creator_info/query/", tokens["access_token"], {})


def trusted_upload_url(url, domains):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or not any(parts.hostname == d or parts.hostname.endswith("." + d) for d in domains):
        raise ProviderError("Platform returned an unexpected upload host.")
    return url


def submit(platform, tokens, post, file: Path, signed_url=None):
    """Return (remote ID, next stage). 'done' means confirmed by provider."""
    token = tokens["access_token"]
    size = file.stat().st_size
    if platform == "youtube":
        response = call("POST", "https://www.googleapis.com/upload/youtube/v3/videos",
                        params={"uploadType": "resumable", "part": "snippet,status"},
                        headers={**bearer(token), "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
                        json={"snippet": {"title": post["title"], "description": post["description"]},
                              "status": {"privacyStatus": post["audience"]}})
        dest = trusted_upload_url(response.headers.get("location", ""), ["googleapis.com"])
        with file.open("rb") as stream:
            video = payload(call("PUT", dest, content=stream, headers={"Content-Type": "video/mp4", "Content-Length": str(size)}))
        return video["id"], "done"
    caption = (post["title"] + "\n" + post["description"]).strip()
    if platform == "instagram":
        result = payload(call("POST", f"{graph()}/{tokens['account_id']}/media", headers=bearer(tokens["page_token"]),
                              data={"media_type": "REELS", "video_url": signed_url, "caption": caption}))
        return result["id"], "poll"
    info = creator_info(tokens)
    if post["audience"] not in info.get("privacy_level_options", []):
        raise Rejected("Select an audience currently supported by this TikTok creator.")
    if not size or size > 4 * 1024**3:
        raise ProviderError("TikTok upload must be within the platform file size limit.")
    chunk = min(size, 20 * 1024**2)
    count = size // chunk  # TikTok appends any remainder to the final chunk.
    result = tiktok_api("/post/publish/video/init/", token, {
        "post_info": {"title": caption, "privacy_level": post["audience"], "disable_comment": True,
                      "disable_duet": True, "disable_stitch": True},
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}})
    dest = trusted_upload_url(result["upload_url"], ["tiktokapis.com"])
    with file.open("rb") as stream:
        for index in range(count):
            start = index * chunk
            data = stream.read(size - start if index == count - 1 else chunk)
            call("PUT", dest, headers={"Content-Type": "video/mp4", "Content-Range": f"bytes {start}-{start + len(data)-1}/{size}"}, content=data)
    return result["publish_id"], "poll"


def poll(platform, tokens, remote):
    if platform == "instagram":
        headers = bearer(tokens["page_token"])
        data = payload(call("GET", graph() + "/" + remote, params={"fields": "status_code"}, headers=headers))
        status = data["status_code"]
        if status == "PUBLISHED":
            return remote, "done"
        if status == "FINISHED":
            post = payload(call("POST", f"{graph()}/{tokens['account_id']}/media_publish",
                                data={"creation_id": remote}, headers=headers))
            return post["id"], "done"
        if status in {"ERROR", "EXPIRED"}:
            raise ProcessingFailed("Instagram could not process the reel.")
    elif platform == "tiktok":
        data = tiktok_api("/post/publish/status/fetch/", tokens["access_token"], {"publish_id": remote})
        if data["status"] == "PUBLISH_COMPLETE":
            return remote, "done"
        if data["status"] == "FAILED":
            raise ProcessingFailed("TikTok could not publish the video.")
    return remote, "poll"
