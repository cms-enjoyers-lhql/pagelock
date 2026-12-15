# PageLock

PageLock is the product and repository name. The Python package and
launcher remain named Presenter.
The toolbar and browser tab display **PageLock 1.0.0**.

A local PDF viewer for scientists working on research papers. Smart Back returns
to the source page after a link or page-number jump, then swaps back to its
destination. Use the temporary laser in freehand or rectangle mode, full-screen
slides and persistent page locks. Open PDFs with the file picker, drag and drop, or follow an existing
file as it changes. The interface is in English. Documents stay on your computer.

Using an AI assistant to get started? Ask it to read
[AGENT_GUIDE.md](AGENT_GUIDE.md) for a concise tour of every feature and the examples.

Current version: **1.0.0**. See [CHANGELOG.md](CHANGELOG.md) for release details.

## Start

Install Python 3.10 or newer, then run this from the repository folder:

```sh
python3 start.py
```

On macOS you can also double-click **start.command**. The first launch creates a
local virtual environment, installs the Python dependencies and downloads the
integrity-checked PDF.js runtime. Later launches reuse those files and work
offline. The terminal prints the local address; open
[http://127.0.0.1:8767/](http://127.0.0.1:8767/) in your browser.

The first document list contains two original, synthetic examples:

- [Demo slides](examples/demo-slides.pdf): eight slides explaining PDF opening, the laser,
  presentation mode, Smart Back, Bind, page locks and a playable animation.
- [Sample document](examples/sample-document.pdf): try reading, zoom and navigation.
- [Four-frame GIF](examples/demo-animation.gif): the simple motion used by the
  animation example. The PDF contains its own playable frames, not a GIF attachment.

Existing document lists, including an empty list, are never replaced. Choose
**Open PDF**, press Ctrl/Cmd+O, or drop your own PDFs into the window. Only PDF
files are accepted, up to 128 MiB each. Imported files are copied byte for byte
into private local storage; their originals are unchanged. **By path...** watches
an original PDF for live updates. **Remove** removes a list entry and offers
**Undo**; files and review decisions remain on disk.

To choose another port:

```sh
python3 start.py --port 8890
```

The launcher serves in the foreground. Stop it with Ctrl+C. It does not open a
browser or install a login service automatically. If the Python minor version
changes, recreate the virtual environment before starting again.

## Read and present

**Laser** draws temporary strokes and dots. Select the tool once, then double-click
on the page, hold the second press and drag to draw a rectangle. Release to finish.
The double-click gesture happens on the page, not on the toolbar button.
The trail starts at **1 second** each session. Hold **Laser** to reveal **Trail**
and adjust it from 0.1 to 3 seconds for that session. Each new stroke resets the timer
for the whole sketch. Drawings disappear and are never saved in the PDF.

**Present** fits one complete slide to the screen and hides the reader controls.
The pointer becomes a laser while links, forms and native PDF animation buttons
remain clickable. Three vertical wheel events turn a slide; arrow keys and
Page Up/Page Down also work. Escape returns to reading mode. Each document remembers its page and zoom.

**Smart Back** (the two opposing arrows) remembers the two pages of the latest
internal link or jump through the page-number field. Follow a link from page 20
to 100, browse onward to 104, then use Smart Back to return to 20. Press it again
to revisit 100. Ordinary scrolling and previous/next navigation keep the pair;
a new link or entered page number replaces it. Each document keeps its own pair
between sessions. The button stays disabled until a valid pair exists.

Slide 8 of the demo contains a four-frame animation. Use its Play/Pause and
previous/next-frame buttons. It also plays in Present mode. A fresh installation
enables PDF scripting for this bundled demonstration only; the sample document
and newly imported PDFs keep scripting off. Existing settings are preserved:
if an older catalog has scripting disabled for the demo, use **By path...** to
open that demo with **PDF animations and interactive forms** enabled.

Large compatible PDF animations use a bounded image cache. Unsupported frame
layouts fall back to PDF.js. Enable PDF scripting only for a trusted PDF that
needs it. The two-page sample document contains no scripts.

## Page locks

Each page has a translucent lock in its upper-right corner. Close it when a page
is approved: editing agents must leave that page unchanged. Click again to unlock
it before further edits. The decision is shared between reader windows and survives restarts
and reopening the same local file. Locks protect the entire ordinary PDF page,
including resources and annotations. They are cooperative editing rules, not
operating-system write permissions.

Agents should inspect locks before editing, reject changes to locked pages,
and compare a complete candidate before replacing a PDF:

```sh
.venv/bin/python -m document_viewer.page_review status --catalog /path/to/documents.json --doc DOCUMENT_ID
.venv/bin/python -m document_viewer.page_review check --catalog /path/to/documents.json --doc DOCUMENT_ID --pages 1,3-5
.venv/bin/python -m document_viewer.page_review check --catalog /path/to/documents.json --doc DOCUMENT_ID --pdf /path/to/candidate.pdf
```

Checks return a nonzero exit code for protected edits or integrity conflicts.
Ordinary locks identify physical page numbers, so page insertion or movement
can produce a conflict. Different local paths are separate documents. Never
remove or reset approvals to pass a check. Linked TeX presentations retain their
source-aware approval records, stable slide IDs, title/pagination exceptions
and `slide_review.py` publication workflow.

## Document shortcuts

Select a document and click **Bind**, just to the right of **Download**. Press a
single letter, number or symbol to assign it to that document. For example,
bind one document to `1` and another to `2`, then press those keys while reading
to switch between them. Each document keeps its saved page and zoom. Bindings
are stored locally in this browser and survive reloads.

Click **Bind** again to change a shortcut. While choosing a key, **Escape**
cancels and **Backspace/Delete** removes the document's binding. Assigning an
already used key moves it to the current document. Shortcuts do not run while
typing in fields or using dialogs, and do not replace Ctrl/Cmd/Alt combinations.
Using a document shortcut in Present mode returns to reading mode before opening
the other document. No shortcuts affect other applications.

## Install the Python package

The launcher is optional. For a conventional installation:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/presenter serve
```

On Windows, the environment's commands are under `.venv/Scripts/`.
`presenter serve` initializes a new private catalog and installs PDF.js if needed.
Global options such as `--config PATH`, `--root PATH` and `--pdfjs-dir PATH` go
before the command. An existing PDF.js installation can be supplied for offline
setup. The pinned runtime is Mozilla PDF.js 5.6.205, verified using SHA512.

## Login startup on macOS

Install the package in an environment that will remain in place, then opt in:

```sh
.venv/bin/presenter autostart install
.venv/bin/presenter autostart status
.venv/bin/presenter autostart stop
.venv/bin/presenter autostart uninstall
```

The independent `local.document-reader` LaunchAgent starts at login and restarts
after failure. It retains documents and preferences on uninstall. Default macOS
storage uses `~/Library/Application Support/DocumentReader/`,
`~/Library/Caches/DocumentReader/` and `~/Library/Logs/DocumentReader/`. Linux uses
XDG config/cache directories and Windows uses LocalAppData. The `document-reader`
command remains a compatibility alias. No settings belong in the installed code.

## Develop and verify

```sh
.venv/bin/python -m pip install '.[dev]'
.venv/bin/python -m unittest discover -s tools/document_viewer/tests
npm test
python3 privacy_check.py .
```

The JavaScript unit tests need Node.js; they have no npm dependencies. Browser
checks use an isolated server and synthetic PDFs:

```sh
npm install
npx playwright install chromium
.venv/bin/python tools/document_viewer/bootstrap.py
PAGE_LOCK_TEST_PYTHON=.venv/bin/python PDF_IMPORT_TEST_PYTHON=.venv/bin/python npm run test:browser
```

Browser checks do not attach to an existing reader. Development PDF.js fixtures
are ignored by Git. Rebuild the examples with
`.venv/bin/python tools/create_examples.py`; only the reviewed PDFs listed in
`public-assets.json` are allowed in releases. After deliberately changing an
example, review its rendering and update both the packaged copy and its hash.
The animation demo is the only approved PDF with the explicit `pdf-javascript`
feature. Its short, local playback scripts are reviewed with the four frame
appearances; other active PDF content remains rejected by the privacy audit.

## Privacy and release boundary

This repository starts with fresh history and neutral commit attribution. It
contains application source, synthetic examples and tests. User catalogs,
imported PDFs, review decisions, logs, credentials, caches and environments are
excluded. The private document library is not copied into a new installation.

Run `python3 privacy_check.py .` before sharing. Add repeated `--forbid TEXT`
arguments to reject additional identifiers. Source ZIPs and wheels are checked
recursively; approved demo PDFs are hash-bound and scanned for private content.
`--strict` is for clean release payloads and also rejects generated/Git state.
For a working repository, omit it. The tool reports categories and filenames
without echoing matching values. Review commit metadata as well as file contents.

PageLock is hosted in a public GitHub repository. Source uploads and GitHub
Releases follow explicit owner instructions. Publishing to package registries,
changing repository visibility and choosing the project license require separate
owner instructions.
PDF.js is an Apache-2.0 dependency installed by the verified setup command;
its license remains with that cached distribution. Python dependencies retain
their own upstream licenses.
