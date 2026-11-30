# Brackenhill CLI reference

This page documents every command of the `bracken` command-line tool, version 4.2. Brackenhill deploys small web services to a single server you own; the CLI runs on your own machine and talks to the Brackenhill agent on the server over SSH.

## Conventions

Commands take the form `bracken <command> [arguments] [options]`. Options may come before or after the arguments. Every command accepts `--app <name>` to choose the application; when it is left out, the name is read from `bracken.toml` in the current folder. Every command exits with status 0 on success, 1 on a failed operation and 2 on a usage error.

Global options:

- `--app <name>`: the application to act on
- `--server <host>`: the server, when you have more than one configured
- `--quiet`: print errors only
- `--json`: print machine-readable output where the command supports it
- `--no-color`: plain output
- `--timeout <seconds>`: give up waiting for the server after this long; the default is 120

## Setting up

### bracken init

Creates `bracken.toml` in the current folder. It asks for the application name, the port the service listens on, and the health-check path. Nothing is sent to the server. Run it once per project.

Options: `--name <name>`, `--port <number>`, `--health <path>` to answer the questions in advance; `--force` to overwrite an existing file.

### bracken server add <host>

Registers a server and installs the agent on it. You need SSH access as a user who may run `sudo`. The agent listens only on the loopback address; all traffic goes through your SSH connection. Installation takes about a minute and is safe to repeat.

Options: `--user <name>` (default: your local user name), `--port <number>` (default 22), `--label <text>` to give the server a short name you can pass to `--server`.

### bracken server list

Lists the configured servers with their label, host, agent version and the number of applications on each. With `--json` the output is an array of objects.

### bracken server remove <label>

Forgets a server on your machine. It does not uninstall the agent or stop anything; applications keep running. To uninstall the agent, run `bracken server uninstall <label>` first.

## Deploying

### bracken deploy

Builds the application from the current folder, uploads the result and switches traffic to it. A deploy has four stages, each reported as it runs: build, upload, start, switch.

1. Build: runs the build command from `bracken.toml` locally. If the command exits with an error, the deploy stops and nothing is uploaded.
2. Upload: sends only the files that changed since the last deploy.
3. Start: starts the new version next to the old one on a spare port and waits for the health check to pass. The default wait is 45 seconds; change it with `--health-timeout`.
4. Switch: points the proxy at the new version, then stops the old one after a drain period of 10 seconds.

If the health check never passes, the new version is stopped and the old one keeps serving. A failed deploy changes nothing that users can see.

Options:

- `--message <text>`: a note stored with the release
- `--health-timeout <seconds>`: how long to wait for the health check
- `--no-build`: skip the build stage and upload the folder as it is
- `--dry-run`: show what would be uploaded and stop
- `--keep <number>`: how many old releases to keep on the server; the default is 5

### bracken releases

Lists the releases on the server, newest first, with their number, time, message and who deployed them. The release now serving traffic is marked with an asterisk.

### bracken rollback [release]

Switches traffic back to an earlier release. With no argument it goes back one release. The release must still be on the server (see `--keep`). A rollback is itself recorded as a new entry in the release list, so you can roll forward again.

Options: `--message <text>`.

### bracken restart

Restarts the release now serving traffic, without building or uploading. Use it after changing a setting that is only read at start-up.

## Settings and secrets

### bracken config set <KEY=value> [...]

Sets one or more environment variables for the application. The new values take effect at the next deploy or restart, never while a release is running. Values are stored on the server in a file readable only by the application's user.

### bracken config get [KEY]

Prints one value, or all of them when no key is given. Secret values are shown as eight asterisks unless you pass `--reveal`.

### bracken config unset <KEY> [...]

Removes variables.

### bracken secret set <KEY>

Like `config set`, but reads the value from a prompt so it does not end up in your shell history, and marks the value as secret.

## Looking at a running application

### bracken status

Shows whether the application is running, the release number, how long it has been up, memory in use, and the result of the last health check. With `--watch` the display refreshes every 2 seconds.

### bracken logs

Prints the application's output. By default it shows the last 200 lines and exits.

Options:

- `--follow`: keep printing as new lines arrive
- `--lines <number>`: how many lines to show first
- `--since <duration>`: only lines newer than this, for example `15m` or `2h`
- `--grep <text>`: only lines containing the text
- `--release <number>`: logs of an earlier release, while it is still on the server

The server keeps 14 days of logs per application, or 500 MB, whichever is reached first.

### bracken exec <command>

Runs a one-off command in the environment of the current release, for example a database migration. The command runs on the server with the application's settings loaded. Output is streamed back; the exit status is passed through.

Options: `--release <number>` to run in an earlier release.

## Domains and certificates

### bracken domain add <name>

Routes a domain to the application and requests a certificate for it. The domain's DNS record must already point at the server; the command checks this first and stops with an explanation if it does not. Certificates are renewed automatically 30 days before they expire.

### bracken domain list

Lists the domains of the application with the expiry date of each certificate.

### bracken domain remove <name>

Stops routing the domain. The certificate is kept for 7 days in case the removal was a mistake.

## Backups

### bracken backup create

Runs the backup command from `bracken.toml` on the server and stores the result under a dated name. If no backup command is configured, the command explains how to add one and exits with status 2.

### bracken backup list

Lists stored backups with their size and age. The server keeps the 7 most recent by default; set `backup_keep` in `bracken.toml` to change that.

### bracken backup fetch <name>

Downloads a backup to the current folder.

### bracken backup restore <name>

Stops the application, runs the restore command with the chosen backup, and starts the application again. It asks for confirmation by making you type the application's name, unless `--yes` is given.

## Scheduled jobs

### bracken cron add "<schedule>" <command>

Adds a job that runs on the server in the application's environment. The schedule uses the five-field cron syntax, in the server's time zone. Output goes to the application's logs with the prefix `[cron]`.

### bracken cron list

Lists the jobs with their schedule, command, last run time and last exit status.

### bracken cron remove <id>

Removes a job by the id shown in the list.

## Removing things

### bracken destroy

Stops the application and deletes its releases, settings and logs from the server. Backups are kept unless `--with-backups` is given. The command asks you to type the application's name to confirm.

### bracken server uninstall <label>

Removes the agent from a server. It refuses while any application is still deployed there.

## The configuration file

`bracken.toml` lives in the project folder and is safe to commit. A complete example:

    name = "notes"
    port = 8000
    health = "/healthz"
    build = "make build"
    start = "./bin/notes --port $PORT"
    backup = "sqlite3 data/notes.db \".backup '$BACKUP_FILE'\""
    restore = "cp '$BACKUP_FILE' data/notes.db"
    backup_keep = 7

`$PORT` is set by the agent and differs between the old and the new release during a deploy, which is why the start command must use it rather than a fixed number.

## Troubleshooting

- "health check did not pass": the service did not answer on `$PORT` at the health path within the wait time. Run `bracken logs --release <number>` to read the failed release's output.
- "agent version mismatch": the CLI is newer than the agent. Run `bracken server add <host>` again to upgrade the agent in place.
- "no space left on device": lower `--keep`, or run `bracken releases --prune` to delete all but the current release.
- A deploy hangs at the upload stage: the SSH connection dropped. Deploys can be repeated safely; run the command again.

## Exit statuses

0 success; 1 the operation failed and nothing was changed, or it was rolled back; 2 usage error or missing configuration; 3 the server could not be reached.
