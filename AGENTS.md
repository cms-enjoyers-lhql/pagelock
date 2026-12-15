# Presenter

When helping a user get started with a downloaded or cloned checkout, read
[AGENT_GUIDE.md](AGENT_GUIDE.md). Give a concise tour of every user-facing feature
in the user's language, using the bundled examples and the English control names.
The guide describes the app; the instructions below govern development and release work.

This repository contains the standalone local PDF reader and synthetic examples.
Keep all source, documentation, examples and commit metadata neutral. Never add
personal document catalogs, imported PDFs, review decisions, logs, credentials,
home-directory paths or generated environments. Only the two reviewed PDFs in
`examples/`, their packaged copies and the four-frame `demo-animation.gif` are public assets. Their exact hashes are
listed in `public-assets.json`.

The animation demo alone has the hash-bound `pdf-javascript` feature in that
manifest. Review its local playback scripts and every frame when rebuilding it;
never add a broad exception for scripts, attachments or arbitrary GIF files.

Before sharing changes, run the Python tests, `npm test` and the privacy check.
Use isolated temporary catalogs and servers for browser tests. Do not navigate
an existing reader, change its current page or modify real document locks.

PDF page locks are editing decisions. Inspect them with
`python -m document_viewer.page_review status --catalog CATALOG --doc DOCUMENT_ID`.
Use `check --pages 1,3-5` before editing selected pages and `check --pdf candidate.pdf`
before replacing a PDF. Never delete or reset approvals to pass a check.
Linked presentations retain their source-aware `slide_review` checks.

PageLock is a public repository. Source uploads, tags, GitHub Releases,
registry publication, visibility changes, automations and changes to the user's
login service require a specific user instruction authorizing that action.
Preserve neutral attribution and keep private review artifacts outside releases.
