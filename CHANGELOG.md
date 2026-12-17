# Changelog

## [2.2.0] — 2026-12-16

See [Upgrading](docs/upgrading.md) before updating a shared installation. If you have an existing flat model directory from previous versions migrating it is optional and cosmetic; it can safely stay where it is if you prefer.

### Added

- [Weighthouse Hub](docs/hub.md) serves the stored library through a subset of Hugging Face and ModelScope routes, including HTTP Range requests. Enable it with `HUB_ENABLED=true`. Clients get the current stored copy. Weighthouse Hub doesn't yet enforce a requested revision or fetch a missing model.
- A [closed library](docs/sources.md#running-without-an-upstream-the-closed-library) can start with all upstream model sources disabled, supporting air-gapped deployments.
- [Access groups and repository grants](docs/accounts.md) add permissions to role defaults and let owners share individual uploads. The [permissions matrix](docs/rbac-matrix.md) is generated from the application and checked by tests.
- The optional [audit log](docs/enterprise.md#the-audit-log) records authorization decisions in a hash chain. Retention preserves a checkpoint. A verifier checks the retained chain. Optional JSON lines on stdout include the acting identity, client IP and request ID for external collection.
- [Ten agent skills](SKILLS.md) cover research, inventory, library and integrity reviews, update briefings, storage and cleanup proposals, downloads, selective updates and moves. MCP supports explicit source selection for new downloads and existing copies.
- [Network requirements](docs/network.md), [security review guidance](docs/security.md) and [upgrade instructions](docs/upgrading.md) are available separately.

### Changed

- Settings has separate panels for personal preferences, server status and administration. `users:admin` opens Accounts, Access groups, and the user directory. `keys:admin` opens Agent keys independently.
- Role and group permissions add up across the API, Weighthouse Hub, and MCP. Viewers can browse, search and manage saved lists. Agent keys use their own scopes. Check any automation that relied on an owner's administrator role.
- Upload visibility and file access are checked separately. Asking for upstream updates to an uploaded repository returns 409.
- Key history distinguishes tool failures from denials. Audit records identify the acting key on Weighthouse Hub and MCP requests. Synchronous MCP work runs off the event loop.
- The application no longer serves `/openapi.json`.

### Fixed

- A selective update that leaves tracked changes outstanding keeps the copy **Partially updated** and visible in **Needs attention**. The manifest records both the previous and target revisions, instead of claiming one (incorrect) SHA for what's really a mixed copy.
- Tracked updates follow the existing copy's location, including older directory layouts. S3 writes separate sources and retains support for reading legacy objects.
- Source profiles route metadata, credentials, and download workers through the selected provider. Notes, saved edits, model cards, and watch status distinguish copies with the same name.
- Compose forwards Weighthouse Hub, audit and Xet configuration. The frontend pins Vite 8.3.7.
- PostgreSQL tests expanded to cover permissions, agent attribution and audit integrity.

## [2.1.0] — 2026-12-11

### Added

- ModelScope as a first-class source alongside Hugging Face. Enable it with `ENABLE_MODELSCOPE=true` and `MODELSCOPE_API_TOKEN`; opt out of Hugging Face with `DISABLE_HUGGINGFACE=true`. Sources carry their own identity end to end — copies, notes, watches, saved entries, and update diffs are scoped per source — and the Explore page offers a source switcher whose controls adapt to the active source's capabilities. See docs/sources.md.
- The library list can be filtered by source.
- The model page links copies of the same repository stored from other sources, and the Explore download path notes when you've already downloaded the repository from another source.
- Storage now nests repositories under their source (`models/huggingface/...`, `models/modelscope/...`, `models/user-upload/...`). Flat layouts keep working; the indexer reads both layouts.
- A one-shot migration tool nests pre-existing flat model copies into the per-source layout (`python -m app.layout_migration`). Settings pane has a warning banner about the pre-2.1.0 layout for administrators that disappears once they've migrated. The migration tool supports a non-destructive `--dry-run` option.

### Changed

- Source selection flows through downloads, watches, saved models, and the local-model API. Ambiguous repository names resolve to the requested copy via `?source=` and report the candidates when they do not.
- Each source publishes capability flags in `/api/health`; the UI shows only the controls the selected source supports (i.e., for ModelScope: no trending sort, no parameter buckets).
- Explore page filter & view preference state automatically saved

## [2.0.1] — 2026-11-01

### Fixed

- Fixed moves between filesystems placing model files inside an extra directory. Files and the manifest now arrive at the expected library path, and the library record points to that copy.
- Preserve actionable HTTP download errors and Xet guidance. For an unexplained HTTP 500 on a known gated model, retain the original error and add access guidance as a possible cause.
- Restore SIGKILL reporting even when the worker printed output before it was killed, with a possible-cause explanation and a documentation reference.
- Keep failed download rows compact, with expandable details, selectable error text, and a Copy error action.
- Place restarted downloads at the back of the queue and their latest completed or failed attempt at the top of History. Keep running transfers ahead of waiting jobs.
- Enable State sorting in Explore and Library, and column sorting throughout Watched. Align Watched headers with their data.

## [2.0.0]

### Changed

* Weighthouse — the project has a new name
* Library database moved to a neutral filename with automatic migration from modelharbor.sqlite3
* Comment and documentation cleanup, dependency upgrades, and a security sweep

## [1.3.0] — 2026-10-29

### Added

- Pause and resume individual downloads or the whole queue, and move a queued download to the front.
- Restart failed downloads in place, filter download history to failed jobs, and clear selected history records without deleting model files.
- Added a Downloaded column to the Library and expanded sorting controls for Library and Explore.

### Changed

- Check access before starting a gated-model download and show model-terms links and Hub-token guidance when access is refused.
- Show queue and download state on the model page, and give model notes their own column.
- Make full-repository downloads and update actions available directly from model cards.
- Add All/None selection and a copyable repository name to the file-removal panel.
- Hide the model page's runtime action when no runtime destinations are configured.

## [1.2.0] — 2026-10-01

First public release as ModelHarbor, forked from [HuggingHack](https://github.com/tyedalwaves/HuggingHack).

### Added

- Download plans that pin the requested revision to a commit and record selected files, their upstream identifiers, and selected, cached, and transfer sizes.
- Watch repositories independently of saved models and downloaded copies. Review upstream changes and choose which files to update; upstream removals do not delete local files.
- Verify tracked copies against their manifests, reporting missing files, size differences, and files outside the recorded selection.
- Named filesystem storage locations, indexing across locations, and moves between locations.
- Private and shared model-note threads, pinned notes, and library searches that include notes visible to the current account.
- Scoped agent keys and an MCP endpoint for discovery, library inspection, download planning, updates, moves, and deletion, with per-key activity records.
- Model cards pinned to the revision of the local copy.

### Changed

- Reworked the interface around a dedicated model page, Library cards and rows, and saved display and column preferences.
- Added versioned manifests recording download intent and provenance, while retaining read compatibility with legacy HuggingHack manifests.
- Extended the library index to recover copy metadata from model files and manifests after the database is recreated. Accounts, notes, and other application state still require their own database backup.
- Use the HTTP download transport by default, with Xet available as an opt-in setting.
