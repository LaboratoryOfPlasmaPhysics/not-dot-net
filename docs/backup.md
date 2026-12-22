# Backup and restore

The app keeps its data in three places. A backup needs all three.

1. **The database** (PostgreSQL): people, requests, settings, audit log, and
   each encrypted file's wrapped key.
2. **The `/data` volume**: `encrypted/` (the encrypted documents),
   `uploads/` (plain uploads), `page_files/` (files attached to pages) and
   `floorplans/` (floor plan images). Copy the whole volume, so that a folder
   added later is not forgotten. Only `.nicegui/` (browser sessions) is left out.
3. **`secrets.key`**: its `file_encryption_key` is the only way to open the
   encrypted documents. Lose it and every document is lost.

## Taking a backup

Take them in this order:

1. Dump the database:
   `kubectl -n not-dot-net exec deploy/not-dot-net -c postgres -- pg_dump -U <user> -Fc <db> > ndn-$(date +%F).dump`
2. Then copy `/data`:
   `kubectl -n not-dot-net exec deploy/not-dot-net -c not-dot-net -- tar czf - -C /data --exclude=./.nicegui . > ndn-data-$(date +%F).tgz`
3. Keep an offline copy of `secrets.key`, from the k8s Secret. It only changes
   if someone regenerates it, so one safe copy is enough.

Why this order: a file is written to disk before its row is committed.
A `/data` copy taken after the dump can only hold extra files. The nightly
orphan sweep removes those. Taken the other way round, the dump could hold
rows whose files are missing.

## Restoring

Restore the database and `/data` from the same backup. Put back the
**original** `secrets.key`.

If the key doesn't match the stored files, the app refuses to start and logs
"file_encryption_key … does not open the stored encrypted files". Don't
generate a new key to get past it. Every document would stay unreadable, and
new uploads would be encrypted under a second key.
