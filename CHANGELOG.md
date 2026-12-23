# Changelog

All notable changes to `snowbridge` are documented here.

## Unreleased

### Fixed
- While the K3s pod serves File Browser, the backend watchdog now restarts a pod whose share folders differ from the host's, as happens when it started before an encrypted volume was unlocked and kept serving the empty directory underneath.

### Added
- `docs/cloud-publication-modes.md`: a proposal (not implemented) for read-only browsing, one-way copy and encrypted backup of cloud accounts.

### Changed
- CI: jobs are skipped when a change cannot affect them (rules in `ci.yml`).

- `recover_setup_share.sh` now stops before unmounting anything when `/etc/fstab` lists no bind mount for the recovered volume or has a malformed entry for it, and fails if a share folder is not bound to its source after the remount, instead of reporting success.

- `recover_setup_share.sh` takes the share folders on the recovered volume from `/etc/fstab` instead of hardcoding one, so a renamed or second folder is unmounted and bound again too.

- Document the share's `dev` folder as a drop-folder source of traction-control's repo mail (`docs/dev-share.md`), and add `scripts/fix_web_upload_permissions.sh`: File Browser creates folders `0750`, so web-uploaded folders could not be moved or removed by the share group.

- Add `loopback-proxy` auth to the folder icon prefetch helper, for hosts where the web hostname is behind a PIN gate that a timer cannot answer: it calls the loopback File Browser backend with the proxy identity header, and re-running activation keeps that config. The helper also ignores environment HTTP proxies, since every permitted URL is local.

- Fix `deploy.sh --mode k3s up` when the host container is running: it now stops the host service before applying the pod (the database has one owner at a time, so the pod crash-looped on the lock) and restores it if a later step fails. `deploy.sh --mode k3s down` now scales the pod to 0 before starting the host service (the pod's database lock kept the host container from starting), and `verify.sh` retries the first reachability check while the service address settles.

- Add the portfolio's deployment-modes contract for File Browser: `deploy/deploy.sh --mode dev|host|k3s`. The `k3s` mode runs the fork as a restricted pod (read-only root, no capabilities, Cilium deny-all egress) behind the loopback forwarder, so Caddy is unchanged. The pod mounts each real source folder of the share rather than the bind aliases (a local volume does not carry nested mounts), adopts the host folders' SELinux level instead of relabelling them, and `verify.sh` must pass before the host container is stopped. `deploy/host/install-host-unit.sh` installs a user unit for the rootful host container plus a one-line sudoers rule. `start_snowbridge.sh` and `check_filebrowser_backend.sh` leave the host container stopped while the pod serves. See `docs/deployment.md`.

- The File Browser fork now lives in its own private repository (branch `main`), rebased onto the final upstream release v2.63.23 (upstream is archived) with fixes for the advisories it left open. `activate_filebrowser_folder_icons.sh` expects `vendor/filebrowser-upstream` on `main`.

- Add `scripts/render_filebrowser_theme.py`, which renders clockwork's portfolio themes into File Browser's branding directory (`custom.css` maps File Browser's variables to the portfolio tokens; `theme.js` adds the theme rotator). The branding directory is set once in File Browser's database with `config set -d /database/filebrowser.db --branding.files /config/branding`. The fork serves `theme.js` and loads it before first paint; a stock image still gets the CSS.

- KeePassXC cold start: keep the authoritative vault in place until the merged copy replaces it (the backup is now a hard link or copy, so an interruption cannot leave it missing), refuse to overwrite an existing same-second backup, and compare real paths so a symlinked directory cannot pass the vault as its own candidate.

- Endpoint monitor: create the regenerated WireGuard QR code owner-only (it encodes the private key), rewrite profiles atomically keeping their mode, and report a malformed or out-of-range Endpoint port as a monitor error.

- Move the certificate loading (including the refusal of a CA private key in place of a certificate), owner lookup and stable profile identifiers that `export_caddy_root_profile.py` and `export_caddy_mtls_profile.py` each carried a copy of into `scripts/caddy_profile_common.py`, so a fix lands in one place. Behaviour is unchanged; both scripts still run directly (`sudo python3 scripts/export_caddy_*.py`).
- Describe the local-configuration store generically in the KeePass cold-start
  section instead of naming a private repository.

- Add the `Private :: Do Not Upload` classifier so PyPI rejects an upload of this
  distribution; the repository is not published as a package.

- Added opt-in folder icons to the File Browser fork
  (`snowbridge/ai-folder-icons`), picked by host-local crew-chief Ollama.
  Browser listings now read cached picks only; a protected prefetch API and
  daily Clockwork job generate up to 40 missing picks per run. Requests pass
  through the central ECU gate at batch priority. Suggestions and manual
  overrides use separate cache entries, so a scheduled run cannot replace a
  manual choice. `scripts/setup_crew_chief_relay.sh` keeps container access to
  the local model behind an owner-only unix socket. Added
  `scripts/activate_filebrowser_folder_icons.sh` to configure and deploy the
  feature, verify the first prefetch, and enable its Clockwork timer in one
  interactive job. It detects mTLS proxy auth, provisions a host client
  certificate, trusts the Wiring Harness CA for the proxy's HTTPS server
  certificate, accommodates its legacy CA's missing X.509 keyUsage extension
  without disabling chain or hostname checks, and avoids requiring a second
  File Browser password in that mode.
- Fixed the repo being impossible to `pip install`. `pyproject.toml` declared no
  package configuration, so setuptools fell back to flat-layout auto-discovery,
  found `artifacts/` and `config/` as candidate top-level packages, and aborted
  the build. Declaring an empty package list states the intent directly: this
  repo ships operational scripts, not an importable distribution.
- Added a KeePassXC-backed rclone config-password helper and a
  `doctor --password-source` selector, so the config encryption password can
  come from auto-pass instead of the macOS Login Keychain. The helper writes
  the password only to stdout, pins its interpreter because rclone runs it
  under a minimal `PATH`, and the doctor now distinguishes a failing password
  provider from a genuinely unencrypted config.
- Added named cloud provider support for Google Drive, OneDrive, and iCloud
  Drive, each bound to one exact rclone backend type, with a `providers`
  command, per-provider enrollment guidance, and provider reporting in
  `validate` and `doctor`. Onboarding remains inventory-only: the provider
  table records which enrollments can be scoped read-only and which cannot,
  and iCloud is documented as an always-read/write, account-password grant.
- Added an Air-native rootless Podman File Browser manager with owner-only local
  state, a digest-pinned official image, exact loopback publishing, proxy auth,
  a hardened container contract, and a no-sudo login LaunchAgent with persistent
  runtime/health supervision and fail-closed labeled-container shutdown. Its
  explicit bootstrap does not inspect or mutate SMB, the Public Folder, PF, or
  WireGuard.
- Added a fail-closed native macOS Air SMB planner with an ignored owner-only
  config, live guest/listener/WireGuard inventory, and owner-only PF plus
  share-point review artifacts. Live activation remains intentionally absent
  until PF and share-point rollback is atomic.
- Initialized `snowbridge` as a personal fileshare utility repo.
- Added the baseline governance and contributor files used across the
  portfolio.
- Documented a Samba-first access model for authenticated cross-device sharing.
- Added host setup notes and architecture docs for a home-desktop SMB share with
  iPhone compatibility.
- Added a bind-mounted share layout workflow, including config templates and a
  host setup script for ACLs, bind mounts, and `/etc/fstab` management.
- Added optional access templates for stable private addressing, Tailscale,
  WireGuard, and separate HTTPS web access patterns.
- Updated the WireGuard setup script to install missing runtime packages such as
  `wireguard-tools` and optional `qrencode` automatically.
- Updated the web stack installer to bootstrap a supported container runtime and
  Compose frontend automatically, and corrected the example Caddy port
  publishing syntax.
- Updated the web stack compose template to use fully qualified container image
  names so Podman does not resolve them through the wrong registry.
- Corrected the Caddy templates to proxy to the `filebrowser` service across the
  compose network instead of loopback inside the Caddy container.
- Updated the web stack compose template to add SELinux-friendly `:Z` bind mount
  relabeling for Podman on Fedora-class hosts.
- Updated the web stack templates so File Browser listens on unprivileged
  container port `8080` and Caddy proxies to that port.
- Added `--recreate` to the web stack setup script so changed container
  definitions can be rebuilt without manual `podman rm` cleanup.
- Added `--bootstrap-local-browser` to the web stack setup script so the host
  can trust Caddy's internal CA and resolve the configured local HTTPS hostname.
- Added a declarative File Browser access config and setup script for root,
  users, and runtime UID/GID sync.
- Updated the File Browser access script to auto-normalize fixable password
  lines in the local TOML config before parsing.
- Updated the WireGuard setup script to auto-generate missing server and iPhone
  key pairs when the paired placeholders are still present.
- Updated the WireGuard iPhone peer template and installer to treat the sample
  endpoint as incomplete config and to render QR output before attempting the
  `wg-quick` start path.
- Updated the WireGuard installer to auto-fill the iPhone peer endpoint from
  the current public IP when the sample endpoint is still present, while
  printing a warning that the value should be replaced with a stable endpoint.
- Updated the private File Browser HTTPS examples to serve both a private
  hostname and the default WireGuard tunnel IP, and clarified that VPN-phone
  access needs a host-reachable Caddy bind instead of loopback-only listeners.
- Added a profile-export script that converts Caddy's local root certificate
  into an iPhone-installable `.mobileconfig` and stages it into the SMB share.
- Updated the WireGuard installer to set up a dnsmasq-based split-DNS helper so
  `files.snowbridge.internal` resolves on WireGuard clients by default.
- Reverted the private HTTPS example from dual hostname-plus-IP serving back to
  hostname-only serving, because the browser path should use VPN DNS instead of
  raw-IP TLS.
- Added a private-access debug script that collects WireGuard, dnsmasq,
  firewalld, Samba, Caddy, and File Browser state into a single report under
  `reports/`.
- Updated the WireGuard installer to prevent `/etc/hosts` from leaking extra
  A records into the WireGuard DNS response and to map the WireGuard interface
  into a firewalld zone that permits private VPN traffic.
- Updated the File Browser share-root mount to use `rbind,rslave` so the web
  container can see bind-mounted folders underneath `/srv/snowbridge/share`,
  and aligned the one-shot access-management container with the same runtime
  behavior.
