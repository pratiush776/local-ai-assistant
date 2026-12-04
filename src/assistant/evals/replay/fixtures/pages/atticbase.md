# Atticbase

Atticbase is an open-source household inventory server. It is aimed at families who want one shared list of what they own, with photos, and who are comfortable running a small server at home.

## What you get

- A web interface and a companion phone app that scans barcodes
- Shared access for several household members, each with their own login
- Locations nested as deeply as you like: house, floor, room, cupboard, box
- Loan tracking: who borrowed the drill, and since when
- Reminders for warranties and for things that need servicing

## Running it

Atticbase ships as a Docker image and needs a PostgreSQL database:

    docker compose up -d

The default address is port 8085. The first account created becomes the administrator.

## Requirements

Docker, about 400 MB of memory, and PostgreSQL 14 or newer. It does not run without a database server; if you want a single file you can back up by copying, this is not that kind of tool.

## Project status

Version 3.1 is current. The project has about forty contributors and a release roughly every two months.

## License

AGPL-3.0.
