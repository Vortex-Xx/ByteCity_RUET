# Deploying Night Watch

Non-negotiables (BLUEPRINT A9, A10, 14):
- **Exactly one instance, one worker.** All night state is in process memory. Two instances or workers split nights and break every check.
- **Never sleeps** for the 48 h window (10 Dec 22:00 → 12 Dec 22:00 BST). A sleep or restart wipes every night in progress, and waking up takes about a minute, which fails the 8 s limit.
- **Pick the host by 18:45 and deploy now.** The base URL is locked at submission, so it can't be changed after 22:00.
- The secret `GROQ_API_KEY` goes in the host's dashboard and is never committed. Leave `COMPILER_MODEL`/`COMPILER_MODELS` unset: the compiler rotates across Groq models when one is rate-limited, and pinning one model turns that off.

The image is `Dockerfile` (python:3.12-slim, `uvicorn --workers 1`, honours `$PORT`). It was built and tested locally on 10 Dec: `/health` ok, Night 0 runtime fields ok, 3×30 burst correct.

## Chosen: Render free plan + keep-alive (team decision, 10 Dec)
Render's free plan spins down after **15 minutes with no inbound traffic**. Two independent pingers keep it awake:
1. **External monitor (primary):** UptimeRobot or cron-job.org, `GET https://<app>.onrender.com/health` every 5 min. This is the only one that can also *wake* the service if it ever sleeps.
2. **Self-ping (backup):** set `KEEPALIVE_URL=https://<app>.onrender.com/health` in Render's Environment. The server calls its own **public** URL every `KEEPALIVE_INTERVAL_S` (240 s), so the request comes in through Render's load balancer and counts as inbound traffic. Code: `app/keepalive.py`. It is off when the variable is empty.

Steps: render.com → New → Web Service → repo `Vortex-Xx/ByteCity_RUET`, branch `main`, runtime **Docker**, instance type **Free**, health check path `/health`. Add `GROQ_API_KEY`. After the first deploy, copy the `.onrender.com` URL into `KEEPALIVE_URL`, which redeploys. Then add the external monitor.
Free builds are slow: deploy early, not at 21:30. Free instances have about 0.1 CPU, which is enough (under 2 ms of CPU per request).

## Option A — Railway (`railway.json`)
1. railway.com → New Project → Deploy from GitHub repo → `Vortex-Xx/ByteCity_RUET`, branch `main`.
2. Variables: `GROQ_API_KEY`, `LOG_LEVEL=INFO`.
3. Settings → Networking → Generate Domain. Check that Serverless/App Sleeping is **off** and Replicas is **1**.

## Option B — Render via Blueprint (`render.yaml`)
render.com → New → Blueprint → this repo. It creates the same Free service as above. Fill in the `sync: false` variables in the dashboard.

## Option C — Fly.io (`fly.toml`)
```
fly launch --no-deploy --copy-config     # pick a unique app name
fly secrets set GROQ_API_KEY=...
fly deploy --ha=false                    # REQUIRED: one machine only
fly scale count 1
```

## After every deploy (run from the repo root)
```
curl https://BASE/health
.venv/Scripts/python tools/replay.py fixtures/Night_Watch_Night_0.json --url https://BASE
.venv/Scripts/python tools/burst.py --url https://BASE --sessions 3 --rush 30
```
Night 0 is 7/7 only after Dev 2's `rules/` is merged. Before that, seq 6 is expected to differ.

## Uptime monitor
Add a free external HTTP monitor (for example UptimeRobot) on `https://BASE/health` every 5 minutes, with alerts to both devs' phones. This catches crashes and restarts during the 48 h window.

## Freeze
Tag `v1.0` at 21:45. No commits or redeploys after 22:00 (contest rule). If the host auto-deploys from `main`, **turn auto-deploy off** after the final deploy so a stray push can't restart the service and wipe nights in memory.
