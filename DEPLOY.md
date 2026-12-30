# Deploying

The Docker image holds everything the site serves. `python engine.py build` writes a publishable copy of the
data to `site_data/`, which is committed and copied into the image. No storage mount is needed; a mount on
`/app/data/engine` would hide the data in the image.

## Settings

| Variable | Value |
| :-- | :-- |
| `APP_HOSTS` | the site's host name, e.g. `discovery.example.com` |
| `APP_AUTH_USER`, `APP_AUTH_PASS` | required unless `APP_PUBLIC=1` |
| `GEMINI_API_KEY` or `OPENROUTER_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | for the Ask page |
| `ASK_PER_HOUR` | optional, default 60 |

Put it behind HTTPS. The app listens on port 8080.

## Run

```bash
docker build -t discovery-engine .
docker run -d --name discovery --restart unless-stopped --env-file discovery.env \
  -p 127.0.0.1:8080:8080 discovery-engine
```

In Coolify: build pack Dockerfile, Ports Exposes `8080`, and the settings above as environment variables.

## Updating

Run `python engine.py build`, commit `site_data/` and redeploy.

## Removing data

`python engine.py purge <source> --apply`, then `python engine.py build`. That changes the files, but git
history still holds the old `site_data/`. Replace the published history with a single new commit, force-push
it, redeploy and clear any CDN cache. The host may keep old commits reachable for a while, and copies that
others made remain.
