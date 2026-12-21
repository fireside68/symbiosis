# Deploying the public demo to Fly.io

One small always-on machine runs everything: the ASGI web server, Celery
tasks inline, an in-memory channel layer, and the alert simulator. SQLite
lives on a 1 GB volume. No Redis, no Postgres, no worker. It fits inside
Fly's monthly free usage allowance.

## One-time setup (about 15 minutes)

1. Install the Fly CLI and log in:

   ```bash
   brew install flyctl        # or: curl -L https://fly.io/install.sh | sh
   fly auth login
   ```

2. From the repo root, register the app using the checked-in `fly.toml`.
   App names are global on Fly, so pick your own if `symbiosis-demo` is taken:

   ```bash
   fly launch --no-deploy --copy-config --name symbiosis-demo
   ```

   Say **no** if it offers to add Postgres or Redis. If you chose a
   different name, `fly.toml`'s `app =` line now has it.

3. Create the volume the database lives on (same region as `fly.toml`):

   ```bash
   fly volumes create symbiosis_data --size 1 --region den
   ```

4. Set the secrets. Swap in your app name, and add your custom domain
   to both host lists if you have one:

   ```bash
   fly secrets set \
     SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')" \
     INGEST_API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')" \
     ALLOWED_HOSTS="symbiosis-demo.fly.dev" \
     CSRF_TRUSTED_ORIGINS="https://symbiosis-demo.fly.dev"
   ```

5. Deploy. `--ha=false` keeps it to one machine, which SQLite needs:

   ```bash
   fly deploy --ha=false
   ```

6. Open `https://symbiosis-demo.fly.dev/dashboard/` and log in as
   `analyst` / `analystpw1`. A new alert should appear every minute or two.

## Optional: a custom domain

```bash
fly certs add symbiosis.unaffiliatedstudios.com
```

Fly prints the DNS record to add at your DNS provider. Once it validates,
add the domain to `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` (comma-separated)
with `fly secrets set`, which redeploys automatically.

## Running it

| Want to | Command |
| --- | --- |
| Watch logs | `fly logs` |
| Reset the demo now | `fly ssh console -C "python manage.py reset_demo"` |
| Change the nightly reset hour (UTC, default 9 = 2 AM Mountain) | edit `simulate_alerts` args in `deploy/start.sh` |
| Turn the simulator off | `fly secrets set SIMULATE_ALERTS=0` |
| Send an alert by hand | `curl -X POST https://symbiosis-demo.fly.dev/ingest/ -H "X-Api-Key: <INGEST_API_KEY>" -H 'content-type: application/json' -d '{...}'` |

The admin password from `seed_demo` (`admin` / `adminpw123`) is public in
this repo, so change it after the first deploy:

```bash
fly ssh console -C "python manage.py changepassword admin"
```
