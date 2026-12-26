# bioanthtree.org (bioanthtree-v4)

Academic phylogeny of Biological Anthropology PhDs. Django 5.2 LTS on Python 3.13.

## Folder layout

The virtual environment lives in `django-env/`, next to the project folder
rather than inside it. Commands in this README are run from inside
`bioanthtree-v4/`, so they refer to it as `../django-env`.

```
<parent folder>/
├── bioanthtree-v4/   # this repository
└── django-env/       # Python virtual environment
```

## Local setup

```bash
python3.13 -m venv ../django-env
../django-env/bin/pip install -r requirements.txt
cp .env.example .env          # then set DJANGO_SECRET_KEY etc.
../django-env/bin/python manage.py migrate
../django-env/bin/python manage.py runserver
```

Run the tests with `../django-env/bin/python manage.py test academicPhylogeny`.

## Configuration

All secrets and per-machine settings come from environment variables (or
`.env`); see `.env.example`. The old `academicPhylogeny/secrets.py` is no
longer used. It clashed with Python 3's standard-library `secrets` module.

| Variable | Production value |
|---|---|
| `DJANGO_SECRET_KEY` | A long random string. A new key logs everyone out once. |
| `DJANGO_DEBUG` | `False` |
| `DJANGO_ALLOWED_HOSTS` | `www.bioanthtree.org,bioanthtree.org` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://www.bioanthtree.org,https://bioanthtree.org` (scheme required) |
| `DJANGO_DB_PATH` | Absolute path to `physAnthDB.sqlite3` |
| `DJANGO_EMAIL_BACKEND` | Leave unset (SMTP). Locally, use the console backend. |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` | SMTP account details |
| `DEFAULT_FROM_EMAIL`, `SERVER_EMAIL` | `do-not-reply@bioanthtree.org` |
| `MAILCHIMP_API_KEY`, `MAILCHIMP_URL` | From the Mailchimp account |
| `RECAPTCHA_SECRET` | Secret half of the reCAPTCHA key pair (the site key is in `usercontact_form.html`) |
| `BLUESKY_HANDLE`, `BLUESKY_APP_PASSWORD` | Optional, for `post_to_bluesky`. Use an app password from Bluesky's settings, not the account password. |
| `DJANGO_SECURE_SSL_REDIRECT` | Optional, default `True`. Redirects http to https. |
| `DJANGO_SECURE_HSTS_SECONDS` | Optional, default `0`. Turn on once https is confirmed working. |

When `DJANGO_DEBUG` is off, the site redirects to https, uses secure cookies,
and trusts the `X-Forwarded-Proto` header from the proxy to know a request
came in over https.

Generate a secret key with:

```bash
../django-env/bin/python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
```

## Static files

The site's own CSS, JS and images live in `assets/` and are committed.
`manage.py collectstatic` copies them, plus the admin and ajax-select files,
into `static/` (gitignored), which the web server serves at `/static/`.
User-uploaded profile photos go in `media/` (gitignored), served at `/media/`.

## Deploying

These steps assume a Linux server with nginx in front of a WSGI server, as v3
used. `/srv` (the folder holding `bioanthtree-v4/` and `django-env/`) and the
`www-data` user are examples;
substitute the real ones. Keep v3's folder, its server config and a database
backup untouched until v4 has run cleanly for a while, so you can switch back.

### 1. Test the database upgrade on a copy first

Do this locally before touching the server:

1. Copy the production `physAnthDB.sqlite3` down from the server.
2. In your local `.env`, point `DJANGO_DB_PATH` at the copy.
3. Note the row counts, run `migrate`, and compare:

   ```bash
   ../django-env/bin/python manage.py shell -c "from academicPhylogeny.models import PhD, school, UserProfile; print(PhD.objects.count(), school.objects.count(), UserProfile.objects.count())"
   ../django-env/bin/python manage.py migrate --fake-initial
   ```

   `--fake-initial` is required for this first upgrade (see below). The counts
   should not change.
4. Click through `/people/`, `/trends/`, `/tree/` and a few detail pages with the real data.

### 2. Get the code and install it on the server

```bash
cd /srv
git clone https://github.com/wabarr/bioanthtree-v4
python3.13 -m venv django-env      # Python 3.12 or newer
cd bioanthtree-v4
../django-env/bin/pip install -r requirements.txt
../django-env/bin/pip install gunicorn    # or uwsgi, whichever the server uses
```

### 3. Configure

```bash
cp .env.example .env
chmod 600 .env
```

Fill in `.env` using the table above. Then bring across the data that is not in git:

- **Database:** stop the v3 site (or put it in maintenance), back up
  `physAnthDB.sqlite3`, then copy it to the path in `DJANGO_DB_PATH`.
- **Uploads:** copy v3's `media/` folder (profile photos and their
  `.THUMBNAIL` files) into `/srv/bioanthtree-v4/media/`.

Make sure the user the app runs as can write to the database file, the folder
that contains it (SQLite needs this), and `media/`.

### 4. Migrate, collect static files, check

```bash
../django-env/bin/python manage.py migrate --fake-initial   # first upgrade only
../django-env/bin/python manage.py collectstatic --noinput
../django-env/bin/python manage.py check --deploy
```

`check --deploy` should report only `security.W004` (HSTS), until you set
`DJANGO_SECURE_HSTS_SECONDS`.

### 5. WSGI server

The WSGI module is now `bioanthtree.wsgi:application`. v3 used
`physanth_phylogeny_v2.wsgi`, so update the existing service config. An
example systemd unit for gunicorn:

```ini
# /etc/systemd/system/bioanthtree.service
[Unit]
Description=bioanthtree.org (Django)
After=network.target

[Service]
User=www-data
WorkingDirectory=/srv/bioanthtree-v4
ExecStart=/srv/django-env/bin/gunicorn bioanthtree.wsgi:application --workers 3 --bind unix:/run/bioanthtree.sock
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

`.env` is read by the app itself, so it does not need to be listed in the unit.

### 6. nginx

Point `/static/` and `/media/` at the v4 folders, and pass the
`X-Forwarded-Proto` header. Without that header the https redirect loops
forever.

```nginx
location /static/ { alias /srv/bioanthtree-v4/static/; }
location /media/  { alias /srv/bioanthtree-v4/media/; }

location / {
    proxy_pass http://unix:/run/bioanthtree.sock;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Then reload: `sudo systemctl daemon-reload && sudo systemctl restart bioanthtree && sudo nginx -t && sudo systemctl reload nginx`.

### 7. Cron jobs

Point the existing jobs at `django-env` and the `bioanthtree-v4` folder, and remove
any `post2social` job (that command no longer exists). For example:

```cron
0 7 * * *  cd /srv/bioanthtree-v4 && ../django-env/bin/python manage.py email_admin_daily
0 8 * * 1  cd /srv/bioanthtree-v4 && ../django-env/bin/python manage.py email_blank_user_profiles
0 15 * * 1,3,5  cd /srv/bioanthtree-v4 && ../django-env/bin/python manage.py post_to_bluesky
```

Keep whatever schedule v3 used.

`post_to_bluesky` is new. Each run features one person whose profile claim is
approved, who hasn't opted out on their profile page, and who hasn't been
featured on Bluesky before. Preview the next posts, without sending anything:

```bash
../django-env/bin/python manage.py post_to_bluesky --dry-run 5
```

### 8. Check right after launch

These depend on real keys and could not be tested locally:

- **Mailchimp:** approve a user profile in the admin, and run
  `email_blank_user_profiles` once. Both call old Mailchimp "automation" queue
  URLs that may no longer exist. Failures are emailed to `bioanthtree@gmail.com`
  or printed as `ERROR:` lines.
- **reCAPTCHA:** send a message through `/contact/`.
- **Email:** request a password reset and check it arrives.
- **Pages:** log in and out, search, open a detail page, and add a school from
  the "Add missing school" popup (this checks CSRF over https).

### Reading the logs

Errors, with full tracebacks, go to the systemd journal whether or not
`DJANGO_DEBUG` is on, so there is no need to turn debug on in production:

```bash
sudo journalctl -u bioanthtree -f
sudo journalctl -u bioanthtree --since today | grep -A 30 Traceback
```

### Updating later

```bash
cd /srv/bioanthtree-v4
git pull
../django-env/bin/pip install -r requirements.txt
../django-env/bin/python manage.py migrate
../django-env/bin/python manage.py collectstatic --noinput
sudo systemctl restart bioanthtree
```

## Upgrading the production database from v3

The existing migrations are kept, so the v3 SQLite database upgrades in place.
Run the first upgrade with `migrate --fake-initial`. This was tested on a copy
of the production database in December 2026: no PhD, school, user or profile
data changed.

- `0023_usercontact` adds `userContact` to the migration history. Its table
  was created outside migrations in v3, so it creates the table only if it is
  missing.
- `0024` drops the deprecated `person`, `connection` and
  `suggestedPhDTextUpdate` tables (the v1 data that v3 already copied into
  `PhD`) and modernises some field definitions. The drop is done with plain
  SQL because the 2017 tables declare their unique constraints in a form
  Django 5.2 doesn't detect. It can't be reversed; restore from a backup.
- The production database's migration history has no entries for Django's
  `admin` and `sessions` apps, though their tables exist. Without
  `--fake-initial`, `migrate` tries to create `django_admin_log` and
  `django_session` again and fails. With it, Django marks those two initial
  migrations as applied (it shows `FAKED`) and runs the rest normally.
- Django's own `admin` and `auth` apps also apply a few small updates, and
  `auth_permission` gains rows for models that never had permissions.

## Notes

- Logout is now a POST form (Django 5 requirement). See `templates/login-strip.html`.
- The `post2social` command and the `tweepy` dependency have been removed. The
  `socialMediaPosts` table keeps their history and now records Bluesky posts.
