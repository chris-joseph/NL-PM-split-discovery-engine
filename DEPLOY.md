# Deploying

The repository holds the code only. The server needs two files built from the collected data:
`data/engine/engine.db` and `data/engine/dashboard.html`. Copy them to the server and mount the folder
read-only at `/app/data/engine`.

## Settings

| Variable | Value |
| :-- | :-- |
| `APP_HOSTS` | the site's host name, e.g. `discovery.example.com` |
| `APP_AUTH_USER`, `APP_AUTH_PASS` | required unless `APP_PUBLIC=1` |
| `GEMINI_API_KEY` or `OPENROUTER_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | for the Ask page |
| `ASK_PER_HOUR` | optional, default 60 |

Put it behind HTTPS: the password is sent with every request.

## Run

```bash
docker build -t discovery-engine .
docker run -d --name discovery --restart unless-stopped --env-file discovery.env \
  -v /path/to/data:/app/data/engine:ro -p 127.0.0.1:8080:8080 discovery-engine
```

## Updating

Run `python engine.py build`, copy the two files again and restart the container. If records were purged
(`python engine.py purge <source> --apply`), the copies on the server must be replaced too.
