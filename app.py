import os
import json
import asyncio
import logging
import functools
import urllib.request
from datetime import datetime
from pathlib import Path
from fastapi import FastAPI, HTTPException
from instagrapi import Client
from instagrapi.exceptions import LoginRequired, MediaNotFound

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("instagram-bridge")

app = FastAPI(title="instagram-bridge", docs_url="/docs")

SESSION_FILE = "/data/session.json"
MEDIA_DIR = os.environ.get("MEDIA_DIR", "/media")
cl = Client()


def get_credentials():
    username = os.environ.get("IG_USERNAME")
    password = os.environ.get("IG_PASSWORD")
    if not username or not password:
        raise RuntimeError("IG_USERNAME and IG_PASSWORD must be set")
    return username, password


def login():
    """Use the saved session first; password login only as a fallback.

    Instagram sometimes refuses instagrapi's password login from a server
    (for example HTTP 401 on launcher/sync, "did not return the password
    encryption key"). A session created from a browser sessionid
    (scripts/login-with-sessionid.sh) keeps working in that case, so it is
    validated as-is and never logged in over again."""
    session_path = Path(SESSION_FILE)
    if session_path.exists():
        cl.load_settings(session_path)
        try:
            cl.get_timeline_feed()
            logger.info("Logged in using saved session (user_id=%s)", cl.user_id)
            return
        except LoginRequired:
            logger.warning("Saved session rejected; trying password login")
    username, password = get_credentials()
    cl.login(username, password)
    cl.dump_settings(session_path)
    logger.info("Fresh login successful, session saved")


def relogin_on_expire(fn):
    """Retry a request once after re-logging in when the session has expired."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except LoginRequired:
            logger.warning("Session expired mid-request, re-logging in and retrying")
            login()
            return await fn(*args, **kwargs)
    return wrapper


def get_download_dir():
    dl_dir = Path(MEDIA_DIR) / datetime.now().strftime("%Y-%m-%d")
    dl_dir.mkdir(parents=True, exist_ok=True)
    return dl_dir


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def _best_media_url(media):
    """Pick a single displayable URL: video for reels/videos, else the still image.
    For albums, fall back to the first resource."""
    if media.video_url:
        return str(media.video_url)
    if getattr(media, "resources", None):
        r = media.resources[0]
        return str(r.video_url or r.thumbnail_url)
    if media.thumbnail_url:
        return str(media.thumbnail_url)
    return None


@app.on_event("startup")
async def startup():
    # Set only by the CI smoke test, which has no Instagram credentials and must not log in from a CI host.
    if os.environ.get("IG_SKIP_STARTUP_LOGIN") == "1":
        logger.info("IG_SKIP_STARTUP_LOGIN=1: skipping the startup login")
        return
    # Never crash on a failed login: a restart loop of login attempts is what
    # gets an account locked. Stay up; requests fail until the session is fixed.
    try:
        login()
    except Exception as e:
        logger.error("Instagram login failed, staying up without a session: %s", e)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/post/{shortcode}")
@relogin_on_expire
async def get_post(shortcode: str):
    try:
        media_pk = cl.media_pk_from_code(shortcode)
        media = cl.media_info(media_pk)
        result = {
            "shortcode": shortcode,
            "author": media.user.username,
            "author_full_name": media.user.full_name,
            "caption": media.caption_text,
            "timestamp": media.taken_at.isoformat() if media.taken_at else None,
            "media_type": str(media.media_type),
            "like_count": media.like_count,
            "comment_count": media.comment_count,
            "media_urls": [],
        }
        if media.resources:
            for r in media.resources:
                result["media_urls"].append(str(r.video_url or r.thumbnail_url))
        elif media.video_url:
            result["media_urls"].append(str(media.video_url))
        elif media.thumbnail_url:
            result["media_urls"].append(str(media.thumbnail_url))
        return result
    except (MediaNotFound, LoginRequired, HTTPException) as e:
        if isinstance(e, MediaNotFound):
            raise HTTPException(status_code=404, detail="Post not found")
        raise
    except Exception as e:
        logger.exception("Error fetching post")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/download/{shortcode}")
@relogin_on_expire
async def download_post(shortcode: str):
    """Download a post's media (every item of an album) into MEDIA_DIR/<date>/."""
    try:
        media_pk = cl.media_pk_from_code(shortcode)
        media = cl.media_info(media_pk)
        is_video = media.media_type == 2

        items = []
        if media.resources:
            for r in media.resources:
                if r.video_url:
                    items.append((str(r.video_url), "mp4"))
                elif r.thumbnail_url:
                    items.append((str(r.thumbnail_url), "jpg"))
        elif is_video and media.video_url:
            items.append((str(media.video_url), "mp4"))
        elif media.thumbnail_url:
            items.append((str(media.thumbnail_url), "jpg"))

        if not items:
            raise HTTPException(status_code=404, detail="No media found for this post")

        dl_dir = get_download_dir()
        saved = []
        for i, (url, ext) in enumerate(items):
            filename = f"ig_{shortcode}_{i}.{ext}" if len(items) > 1 else f"ig_{shortcode}.{ext}"
            filepath = dl_dir / filename
            data = await asyncio.to_thread(_fetch, url)
            filepath.write_bytes(data)
            saved.append({"filename": filename, "path": str(filepath), "size_bytes": len(data)})
            logger.info("Downloaded %s (%d bytes)", filename, len(data))

        return {
            "shortcode": shortcode,
            "author": media.user.username,
            "caption": media.caption_text[:200] if media.caption_text else None,
            "files": saved,
        }
    except (MediaNotFound, LoginRequired, HTTPException) as e:
        if isinstance(e, MediaNotFound):
            raise HTTPException(status_code=404, detail="Post not found")
        raise
    except Exception as e:
        logger.exception("Error downloading post")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/user/{username}")
@relogin_on_expire
async def get_user(username: str):
    try:
        user = cl.user_info_by_username(username)
        return {
            "username": user.username,
            "full_name": user.full_name,
            "biography": user.biography,
            "follower_count": user.follower_count,
            "following_count": user.following_count,
            "media_count": user.media_count,
            "profile_pic_url": str(user.profile_pic_url_hd or user.profile_pic_url),
            "is_verified": user.is_verified,
            "is_private": user.is_private,
        }
    except LoginRequired:
        raise
    except Exception as e:
        logger.exception("Error fetching user")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/user/{username}/posts")
@relogin_on_expire
async def get_user_posts(username: str, amount: int = 6):
    """Latest posts of an account, newest first."""
    try:
        user_id = cl.user_id_from_username(username)
        medias = cl.user_medias(user_id, amount)
        posts = []
        for m in medias:
            posts.append({
                "shortcode": m.code,
                "pk": str(m.pk),
                "caption": m.caption_text,
                "timestamp": m.taken_at.isoformat() if m.taken_at else None,
                "media_type": int(m.media_type),
                "is_video": bool(m.video_url),
                "media_url": _best_media_url(m),
                "like_count": m.like_count,
                "comment_count": m.comment_count,
                "permalink": f"https://www.instagram.com/p/{m.code}/",
            })
        return {"username": username, "count": len(posts), "posts": posts}
    except LoginRequired:
        raise
    except Exception as e:
        logger.exception("Error fetching user posts")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/user/{username}/stories")
@relogin_on_expire
async def get_user_stories(username: str):
    """Currently live stories of an account (empty list if none). Needs a logged-in session."""
    try:
        user_id = cl.user_id_from_username(username)
        # user_stories() defaults to a deprecated GraphQL query (HTTP 400). The
        # private mobile-API path works with a logged-in session; fall back only
        # if it raises.
        try:
            stories = cl.user_stories_v1(user_id)
        except LoginRequired:
            raise
        except Exception:
            stories = cl.user_stories(user_id)
        out = []
        for s in stories:
            out.append({
                "pk": str(s.pk),
                "timestamp": s.taken_at.isoformat() if s.taken_at else None,
                "media_type": int(s.media_type),
                "is_video": bool(s.video_url),
                "media_url": str(s.video_url or s.thumbnail_url),
                "permalink": f"https://www.instagram.com/stories/{username}/{s.pk}/",
            })
        return {"username": username, "count": len(out), "stories": out}
    except LoginRequired:
        raise
    except Exception as e:
        logger.exception("Error fetching user stories")
        raise HTTPException(status_code=500, detail=str(e))
