# Example documents

These original, neutral examples are included with Presenter:

- `demo-slides.pdf`: four landscape slides for trying Laser, Present, page locks and native PDF animation.
- `sample-document.pdf`: two portrait pages for reading, zooming and following internal page links.
- `demo-animation.gif`: an original four-frame GIF showing the same four ball positions as the last slide.

The fourth slide has real PDF Play / Pause, Back, Next, First and Last buttons.
It uses four vector appearance frames and small local PDF scripts, not a GIF
attachment or an external video. The bundled demo opens with scripting enabled;
the other slides remain readable without it. The standalone GIF is a separate
source example, not a promise that arbitrary GIF files play inside a PDF.

For a laser rectangle, select **Laser** once. Double-click **on the page**, keep
the second press held, and drag. Do not double-click the toolbar button.

The upper-right page lock marks an approved page. Agents must not edit a closed
page; click again to unlock before making changes. Decisions persist separately
from the PDF, and the controls are hidden in Present mode.

The PDFs use standard PDF fonts. No examples contain attachments, external links,
private data or references to local files. The reading document contains no
scripts. PDF author, creator, producer and title are `Presenter`; dates are fixed.

Rebuild from the repository root with the optional development dependency:

```sh
python -m pip install '.[dev]'
python tools/create_examples.py
```

No TeX installation is needed to build or use the examples. The builder uses
ReportLab's invariant output mode, pypdf and Pillow. The same source and dependency
versions reproduce the same bytes. `--output DIRECTORY` writes the examples
elsewhere. No screenshots, logs or rendering intermediates belong here.
