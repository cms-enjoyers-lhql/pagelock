# Example PDFs

These original, neutral examples are included with Presenter:

- `demo-slides.pdf`: three landscape slides for trying Laser, Present and page locks.
- `sample-document.pdf`: two portrait pages for reading, zooming and following internal page links.

Both files use standard PDF fonts and contain no scripts, attachments, external
links or private data. They work with PDF scripting disabled. Their author,
creator, producer and title are `Presenter`; metadata dates are fixed.

Rebuild from the repository root with the optional development dependency:

```sh
python -m pip install reportlab==4.4.9
python tools/create_examples.py
```

The builder uses ReportLab's invariant output mode. The same source and
ReportLab version reproduce the same PDF bytes. `--output DIRECTORY` writes
the examples elsewhere. No screenshots, logs or rendering intermediates belong
in this directory.
