# Dev Share

The `dev` folder in the SMB share root is a temporary drop point for new
development material.

```text
<share>/dev/
  <new delivery>            the root is the inbox: anything here is unprocessed
  sorted/<repo>/            delivered to that repository's inbox
  sorted/<new-name>/        a separate new project, held by the control plane
  sorted/unsorted/          nobody could place it
  sorted/duplicates/        same name and content as an earlier delivery
```

Processing belongs to the portfolio control plane: `dev` is configured as a
drop-folder source of traction-control's repo mail, which routes each delivery to
the owning repository's inbox, has that repository's inbox agent draft backlog
items for review, and archives then removes `sorted/` content after the retention
period. A file stays in `sorted/` while the backlog item it led to is open. See `./util-repos/traction-control/docs/repo-mail.md`. Backlogs live in
each repository, not in this folder.

## Setup

Create the folder once, writable by the share group (mode `2770`), put the
desktop user in that group, and add it to traction-control's
`config/repo-mail.local.toml`:

```toml
[[sources]]
name = "dev-share"
path = "/srv/snowbridge/share/dev"
```

## Web-uploaded folders

Samba creates folders `02770`, but File Browser creates them `0750`. Such a
folder is still delivered, but the desktop user cannot move it into `sorted/`
or remove it at expiry. In the K3s deployment mode, fix this once (it restarts
the web service, backs up its database and verifies with a test upload):

```bash
/usr/bin/sudo /usr/bin/bash <repo>/util-repos/snowbridge/scripts/fix_web_upload_permissions.sh --dry-run
/usr/bin/sudo /usr/bin/bash <repo>/util-repos/snowbridge/scripts/fix_web_upload_permissions.sh
```

The directory mode applies to web uploads in every share folder, matching what
Samba already does.
