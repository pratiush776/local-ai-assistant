# Harborlight

Harborlight is a small self-hosted home inventory tracker. You tell it what you own, where it lives in the house, and when the warranty runs out; it tells you what is about to expire and prints a list for your insurer when you need one.

It is a single Go binary with an embedded SQLite database. There is no account system and nothing leaves your machine: the web interface listens on localhost port 7420 unless you configure it otherwise.

## Why it exists

The author moved house twice in three years and lost track of which boxes held what. Spreadsheets worked until photos and receipts had to be attached. Harborlight keeps the item, its photo, its receipt and its warranty date in one record.

## Features

- Items with a room, a container (for example "hall cupboard, top shelf"), a purchase date, a price and a warranty end date
- Photo and receipt attachments, stored as files next to the database
- A "leaving soon" view that lists warranties ending in the next 60 days
- CSV and PDF export of the whole inventory, grouped by room, for insurance claims
- Full-text search across names, notes and receipt text
- A read-only share link for a single room, which expires after 7 days

## Install

Download the binary for your platform from the releases page, or build it yourself:

    go install github.com/tidewater-labs/harborlight/cmd/harborlight@latest
    harborlight init ~/harborlight-data
    harborlight serve

The current release is v0.9.2. It needs Go 1.22 or newer to build.

## Configuration

Harborlight reads `harborlight.toml` from the data directory. The settings most people change are:

    port = 7420
    warranty_window_days = 60
    currency = "EUR"

## Backups

`harborlight backup <folder>` writes one dated archive containing the database and every attachment. Restoring is `harborlight restore <archive>`. The project recommends a weekly backup to a second disk.

## Status and roadmap

Harborlight is maintained by two people in their spare time. Planned for v1.0: barcode scanning from the phone camera, and a mobile-friendly layout. Not planned: multi-user accounts and cloud sync.

## License

MIT.
