# Cloud publication modes (proposal)

Status: **proposed, not implemented, awaiting owner review.** Today the only accepted account mode is `inventory`
([cloud storage onboarding](cloud-storage.md)); nothing here changes that. `bisync` and mounts stay off by default.

## Modes

One mode per account. An account moves up one step at a time, each step a reviewed registry change.

| Mode | What it does | Writes to the provider | Writes to the share |
|---|---|---|---|
| `inventory` (today) | checks alias and backend type offline | never | never |
| `browse` | read-only listing and fetch for mesh clients | never | never |
| `pull` | one-way copy, provider to share, keeping old versions | never | only inside its own target folder |
| `backup` | client-encrypted Restic repository at the provider | only inside its own repository folder | never |

The native provider app remains the alternative that needs none of this. Two-way sync is not offered.

## Permission scope

- `browse` and `pull` need a read-only grant: `drive.readonly` for Google Drive, the `Files.Read` set for OneDrive
  (see the provider table in the onboarding guide).
- `backup` needs write access, so it uses a separate rclone alias and consent from any read mode, limited to one
  folder where the provider allows it.
- iCloud Drive has no read-only scope. Proposed default: keep it at `inventory`, because a fault or a stolen config
  would then have no write path through Snowbridge.
- A grant broader than its mode needs is a doctor failure where the scope can be read offline, and a manual consent
  review where it cannot.

## Read-only mesh browsing

`browse` runs `rclone serve http --read-only` bound to loopback, one process per account, published only through the
shared mTLS ingress on the mesh. No mount, so a provider outage cannot hang Samba or File Browser. The process gets a
`root` no wider than the registry's, has no cache that outlives it, and logs counts and errors, never file names.

## One-way copy

- Use `rclone copy`, never `sync`: a deletion or emptying at the provider must not delete the local copy.
- Each run uses `--backup-dir` under a dated folder outside the target, so an overwritten file is kept.
- The target is a dedicated folder on an HDD that only the job writes; the job refuses flash storage, a missing or
  unmounted target, and a target that overlaps another account or a user folder.
- A run that would change more than a set share of files (proposed: 10 %) stops and alerts before copying.

## Deletion quarantine

Files that disappear at the provider are listed and, if the owner chooses to prune, moved (not removed) to a dated
quarantine folder beside the versions folder. Proposed retention for versions and quarantine: 90 days. Purging is a
separate command that prints what it will remove and needs confirmation.

## Version recovery

Recovery copies a chosen file from the dated version or quarantine folder into a new `restored` folder, never over the
current file. `backup` recovers with `restic restore` into an empty directory. Provider-side version history is a bonus,
not something the design relies on.

## Conflict ownership

Each path has one writer. In `browse` and `pull` the provider owns the content and local edits under the target are not
sent back; the target is read-only to the Samba and File Browser users. In `backup` the share owns the content. A file
changed on both sides therefore cannot arise.

## Offline nodes

Exactly one node runs a given account's job, named in the ignored registry; there is no automatic failover. A missed run
is simply run later: copy and backup are repeatable. A job that has not succeeded for seven days alerts. `browse` answers
with an error while the provider or the node is unreachable and never serves a stale listing as current.

## Restore tests

A mode is not enabled for real data until these pass with a synthetic account or folder, and they are repeated monthly:

1. Change, delete and rename files at the source; the previous content is recoverable from versions or quarantine.
2. Empty the source; the run stops at the change limit and the local copy is intact.
3. Interrupt a run; the next one completes without damaged or half-written files.
4. Restore into an empty directory and compare checksums (`rclone check`, or `restic check --read-data` plus restore).
5. Try to write through `browse` and with the read-only grant; both are refused.

## Decisions for the owner

- Which accounts get which mode, and whether iCloud Drive stays at `inventory`.
- The retention period, change limit and alert age proposed above.
- Which node runs the jobs.
