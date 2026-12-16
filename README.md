# instagram-bridge

Self-hosted Instagram content bridge. Fetches post and user data via a simple REST API, powered by [instagrapi](https://github.com/subzeroid/instagrapi).

No scraping. No headless browsers. Just a lightweight FastAPI service that talks to Instagram's private API using session-based authentication.

## Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Health check |
| `GET` | `/post/{shortcode}` | Fetch post data (caption, author, media URLs, likes, comments) |
| `GET` | `/user/{username}` | Fetch user profile (bio, followers, media count, verified status) |
| `GET` | `/user/{username}/posts?amount=6` | Latest posts of an account, newest first (shortcode, caption, media URL, counts) |
| `GET` | `/user/{username}/stories` | Currently live stories of an account (needs a logged-in session) |
| `GET` | `/download/{shortcode}` | Download a post's media (every item of an album) to `media/<date>/` |
| `GET` | `/docs` | Interactive Swagger docs |

### Example: Fetch a post

```bash
curl -s http://localhost:8000/post/ABC123xyz
```

```json
{
  "shortcode": "ABC123xyz",
  "author": "natgeo",
  "author_full_name": "National Geographic",
  "caption": "A rare glimpse of...",
  "timestamp": "2026-04-10T14:30:00",
  "media_type": "1",
  "like_count": 42000,
  "comment_count": 312,
  "media_urls": ["https://..."]
}
```

### Example: Fetch a user

```bash
curl -s http://localhost:8000/user/natgeo
```

```json
{
  "username": "natgeo",
  "full_name": "National Geographic",
  "biography": "Experience the world...",
  "follower_count": 283000000,
  "following_count": 150,
  "media_count": 28000,
  "profile_pic_url": "https://...",
  "is_verified": true,
  "is_private": false
}
```

## Setup

### 1. Clone and configure

```bash
git clone https://github.com/asimzeeshan/instagram-bridge.git
cd instagram-bridge
cp .env.example .env
# Edit .env with your Instagram credentials
```

### 2. Run with Docker Compose

```bash
docker compose up -d
```

The service will be available at `http://localhost:8000`.

### With nginx-proxy (automatic SSL)

If you're running [nginx-proxy-automation](https://github.com/evertramos/nginx-proxy-automation) with Let's Encrypt, set `VIRTUAL_HOST`, `LETSENCRYPT_HOST`, and `LETSENCRYPT_EMAIL` in your `.env` file.

## How it works

- Uses `instagrapi` to authenticate with Instagram's private API
- Session is persisted to `data/session.json`. On startup the saved session is checked first
  and reused as-is; a password login happens only when there is no session or Instagram rejects it
- If a request hits an expired session, it logs in again once and retries the request
- A failed login never crashes the container (a restart loop of logins is what gets accounts
  locked); requests fail until the session is fixed
- Downloaded media goes to `media/<date>/` (volume-mounted, gitignored)
- Runs as a single FastAPI/Uvicorn process inside a slim Python 3.11 Docker container

## When Instagram refuses the password login

Instagram sometimes rejects instagrapi's password login from servers (for example
`HTTP 401` on `launcher/sync`, or "Instagram did not return the password encryption key"),
or asks for a challenge a headless container cannot answer. Create the session from a
browser instead:

1. Log in to instagram.com in a desktop browser with the account from `.env`.
2. DevTools > Application > Cookies > `https://www.instagram.com`, filter `sessionid`,
   click the row and copy the full value from the panel below the table.
3. From the repo folder, in a real terminal: `./scripts/login-with-sessionid.sh`, and paste the
   value at the prompt (it is not echoed).

The script makes one login request, keeps the previous session as
`data/session.json.prev-<timestamp>`, and restarts the container. Don't retry password
logins in a loop while you sort it out.

## Notes

- Instagram may rate-limit or challenge logins from new IPs. Using a dedicated account is recommended.
- The `data/` directory is gitignored and volume-mounted to persist sessions across container rebuilds.
- Two-factor authentication is not supported out of the box. Use an account without 2FA enabled.

## Author

[Asim Zeeshan](https://www.linkedin.com/in/asimzeeshan/)

## License

[MIT](LICENSE)
