# Finn Chen — personal website (full-stack)

A personal portfolio site with a real backend. The frontend works on its own as a
static page; the backend adds the dynamic layer — a working **contact form**, a
**page-view counter**, and **project likes** — and every dynamic feature degrades
gracefully if the API isn't reachable.

```
frontend/         static site (index.html) + the deep-dive wiki (project-wiki.html)
backend/
  app.py          FastAPI app: /api/* endpoints, and serves the frontend
  db.py           SQLite persistence (messages, likes, view counter)
  projects.json   the 15 projects (source of truth for likes/stats)
  tests/          pytest API tests
Dockerfile        one-container build (backend serves the frontend)
docker-compose.yml
```

## Run it locally

**With Docker (simplest):**

```bash
docker compose up --build          # -> http://localhost:8000
```

**Without Docker:**

```bash
cd backend
pip install -r requirements.txt
ADMIN_TOKEN=dev-secret uvicorn app:app --reload --port 8000
# open http://localhost:8000
```

**Run the tests:**

```bash
cd backend
pip install -r requirements-dev.txt
pytest -q                          # 9 passing
```

## API

| Method | Path | Purpose |
|---|---|---|
| GET  | `/api/health` | liveness |
| GET  | `/api/projects` | 15 projects with live like counts |
| POST | `/api/projects/{id}/like` | +1 like (rate-limited) |
| POST | `/api/view` | increment the page-view counter |
| GET  | `/api/stats` | views, message count, top-liked |
| POST | `/api/contact` | contact form: validated, honeypot + rate-limited, stored |
| GET  | `/api/messages` | admin — needs header `x-admin-token: $ADMIN_TOKEN` |

Contact messages are stored in SQLite by default. Set the `SMTP_*` and `CONTACT_TO`
env vars (see `.env.example`) to also have them emailed to you.

## Deploy as a public website

The backend serves the frontend, so you deploy one service.

- **Render:** free web services use ephemeral storage and cannot attach a persistent
  disk. Use a paid service with a disk mounted at `/app/data`, or use managed Postgres.
- **Railway / Fly.io:** check the provider's current storage and pricing terms, set
  `ADMIN_TOKEN`, and mount any supported data volume at `/app/data`.
- **Any VPS:** `docker compose up -d` behind nginx or Caddy for TLS.

### Split hosting (static frontend + separate API)

If you host the static site somewhere without a backend (e.g. GitHub Pages) and run
the API elsewhere, add one line before the app script in `frontend/index.html`:

```html
<script>window.API_BASE = "https://your-api-host.example.com";</script>
```

and set `ALLOWED_ORIGINS` on the backend to your site's origin. With no `API_BASE`
and no backend, the page still works: likes and views hide themselves and the
contact form falls back to opening the visitor's email client.

## Before going live

- Set a strong `ADMIN_TOKEN`.
- Add a `resume.pdf` to `frontend/` and link it if you want a downloadable CV.
- Confirm the LinkedIn URL in `index.html` (`/in/finn-chen-805120346`).
- (Optional) move the DB to managed Postgres instead of SQLite if you expect real traffic.
