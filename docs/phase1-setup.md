# Phase 1 setup: see "👋 Reviewly saw N changed files" on a real PR

The code is done; these steps connect it to a real GitHub App. Allow about 20 minutes.

## How the pieces connect

```
You open a PR ──► GitHub ──(signed webhook)──► smee.io ──► your laptop :8000 /webhook
                                                               │
          1. check the HMAC signature (reject if wrong)        │
          2. reply 202 right away                              │
          3. in the background:                                ▼
             JWT (signed with .pem) ──► installation token ──► list PR files ──► post comment
```

- **Webhook**: GitHub sends an HTTP POST to your server when something happens.
- **Signature**: GitHub signs the body with your webhook secret. We recompute it, so a stranger can't fake events.
- **JWT → installation token**: the `.pem` key proves "I am the Reviewly app". GitHub swaps that for a 1-hour token scoped to the repo the app is installed on. Unlike a personal access token, it isn't tied to your own account and only gets the permissions you picked.

## 1. Install the project

```bash
python -m venv .venv && source .venv/bin/activate
```

```bash
pip install -e ".[dev]"
```

```bash
pytest
```

## 2. Get a public URL with smee.io

GitHub can't reach `localhost`, so smee relays webhooks to it.

1. Open https://smee.io and click **Start a new channel**. Copy the URL.
2. Install and run the client (needs Node.js):

```bash
npx smee-client --url https://smee.io/YOUR-CHANNEL --target http://localhost:8000/webhook
```

## 3. Create the GitHub App

GitHub → **Settings → Developer settings → GitHub Apps → New GitHub App**

| Field | Value |
|---|---|
| Name | `reviewly-<yourname>` (must be unique on GitHub) |
| Homepage URL | your repo URL |
| Webhook URL | your smee.io URL |
| Webhook secret | a random string, e.g. from `python -c "import secrets; print(secrets.token_hex(32))"` |
| Permissions | Pull requests: Read & write · Contents: Read & write · Checks: Read & write · Metadata: Read |
| Subscribe to events | Pull request |
| Where can it be installed | Only on this account |

After creating it:
1. Note the **App ID** at the top of the app page.
2. Scroll to **Private keys → Generate a private key**. A `.pem` file downloads. Move it to `secrets/reviewly.pem` in this repo (the `secrets/` folder and `*.pem` are git-ignored).

## 4. Configure `.env`

```bash
cp .env.example .env
```

Fill in `GITHUB_APP_ID`, `GITHUB_PRIVATE_KEY_PATH=./secrets/reviewly.pem` and `GITHUB_WEBHOOK_SECRET` (the same string you typed into the app).

## 5. Run the server

```bash
uvicorn reviewly.app:app --reload --port 8000
```

Check http://localhost:8000/health shows `{"status":"ok"}`.

## 6. Try it

1. Create a repo `reviewly-playground` with any file in it.
2. On the app page: **Install App → your account → Only select repositories → reviewly-playground**.
3. In the playground repo, make a branch, change a file and open a PR.
4. Within a few seconds the PR should get the comment **"👋 Reviewly saw 1 changed file."**

## If it doesn't work

| Symptom | Likely cause | Fix |
|---|---|---|
| Server log shows `401` | The webhook secret in `.env` doesn't match the one on the app | Paste the `.env` value into the app's Webhook secret, save, then **Redeliver** |
| Nothing in the server log | smee client isn't running, or the app's Webhook URL is wrong | Compare the two URLs. Check **App → Advanced → Recent Deliveries** |
| `401 Bad credentials` when getting the token | Wrong App ID or wrong `.pem` file | Copy the App ID again; generate a new private key |
| `403 Resource not accessible by integration` | The app lacks *Pull requests: Read & write* | Change the permission, then accept it under the installation settings |
| `404` when getting the token | The app isn't installed on that repo | **Install App** → pick the repo |
| `Address already in use` on port 8000 | An old server is still running | Close it, or use `--port 8001` and change the smee `--target` to match |

**Retry without a new PR:** App page → **Advanced → Recent Deliveries** → click a delivery → **Redeliver**.

**Stop everything:** press Ctrl+C in the smee and uvicorn terminals.
