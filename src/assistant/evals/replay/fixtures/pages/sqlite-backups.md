# Three ways to back up a SQLite database, and the one I use

Posted on the Fernhollow blog

I run a handful of small services that each keep their state in a single SQLite file. People assume that makes backups trivial: copy the file. It nearly is, but a plain copy taken while the application is writing can capture a half-written page. Here are the three approaches I have tried.

## 1. Copy the file while the service is stopped

Safe and simple, and it means a few seconds of downtime every night. I used this for two years. The downtime was never the problem; forgetting to restart the service after a failed copy was.

## 2. The online backup command

    sqlite3 app.db ".backup backup.db"

This uses SQLite's backup interface and is safe while the application is running. On a busy database it can restart many times, because every write to the source restarts the copy of the pages already done.

## 3. VACUUM INTO

    sqlite3 app.db "VACUUM INTO 'backup-2024-05-01.db'"

This writes a compacted, consistent copy in one transaction. It reads the whole database, so it is not free, but it never restarts and the result is usually smaller than the original.

## What I actually run

A nightly `VACUUM INTO` to a dated file, at 03:15. I keep 14 daily copies and delete older ones, and every Sunday the newest copy is uploaded off the machine. Once a month a script restores the latest copy into a scratch folder and runs `PRAGMA integrity_check`, because a backup that has never been restored is a hope, not a backup.

For databases larger than about 5 GB I would look at continuous replication instead; none of mine are close.

## Mistakes I made along the way

- Backing up the database file but not the `-wal` file next to it, in write-ahead mode. The copy opened fine and was missing the last hour.
- Keeping the backups on the same disk as the database.
- Never testing a restore until the day I needed one.
