# PdfBuilder

Drag-and-drop Windows app that combines images and PDFs into a single A4 PDF.

- Drop images (PNG/JPG/BMP/GIF/TIFF/WEBP) and PDFs anywhere on the window.
- Multi-page PDFs are expanded to one tile per page so you can interleave/reorder freely.
- Reorder pages by dragging tiles; rotate, remove, or clear with toolbar buttons.
- Output is always A4. Image placement uses metadata DPI by default; falls back to fit-to-page if no DPI is present. You can force "Fit to page" or a fixed DPI from the toolbar.
- PDF input is embedded vector-preserving — selectable text stays selectable, embedded images keep their native resolution. Nothing gets rasterized.

## Run from source

```cmd
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python pdfbuilder.py
```

## Build the `.exe`

```cmd
build.bat
```

The single-file executable lands at `dist\PdfBuilder.exe`. Copy it anywhere; no install needed.

## Shortcuts

| Action | Shortcut |
| --- | --- |
| Add files | Ctrl+O |
| Rotate left / right | Ctrl+L / Ctrl+R |
| Remove selected | Delete |
| Export PDF | Ctrl+E |
