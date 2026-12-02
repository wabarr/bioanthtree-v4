# bioanthtree.org (physanth-phylogeny v4)

Academic phylogeny of Biological Anthropology PhDs. Django 5.2 LTS on Python 3.13.

## Local setup

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env          # then set DJANGO_SECRET_KEY etc.
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver
```

Run the tests with `.venv/bin/python manage.py test academicPhylogeny`.

## Configuration

All secrets and per-machine settings come from environment variables (or
`.env`); see `.env.example`. The old `academicPhylogeny/secrets.py` is no
longer used. It clashed with Python 3's standard-library `secrets` module.

## Upgrading the production database from v3

The existing migrations are kept, so the v3 SQLite database upgrades in place:

1. Back up `physAnthDB.sqlite3`.
2. Point `DJANGO_DB_PATH` at it and run `manage.py migrate`. Only `0023` and
   `0024` should apply:
   - `0023_usercontact` adds `userContact` to the migration history. Its
     table was created outside migrations in v3. It creates the table only
     if it is missing.
   - `0024` drops the deprecated `person`, `connection` and
     `suggestedPhDTextUpdate` tables and modernises some field definitions.
3. Run `manage.py collectstatic`.

## Notes

- Logout is now a POST form (Django 5 requirement). See `templates/login-strip.html`.
- The `post2social` command and the `tweepy` dependency have been removed. The
  `socialMediaPosts` table is kept for history.
