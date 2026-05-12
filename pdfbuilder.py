"""PdfBuilder — drag-and-drop images and PDFs to build an A4 PDF.

PDF pages are embedded vector-preserving (text stays selectable, images stay
at their native resolution). Loose images are placed at their metadata DPI,
or fitted to the page if no DPI metadata is present.

Run:        python pdfbuilder.py
Package:    pyinstaller --noconfirm --onefile --windowed --name PdfBuilder pdfbuilder.py
"""
from __future__ import annotations

import io
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import fitz  # PyMuPDF
from PIL import Image
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QAction, QIcon, QImage, QKeySequence, QPixmap, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFileDialog,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QStatusBar,
    QToolBar,
    QWidget,
)


# A4 in PDF points (72 dpi).
A4_W_PT = 595.276  # 210 mm
A4_H_PT = 841.890  # 297 mm

THUMB_SIZE = 160
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
PDF_EXTS = {".pdf"}


@dataclass
class PageItem:
    source_path: Path
    kind: str  # 'pdf' | 'image'
    pdf_page_index: int = 0
    rotation: int = 0  # 0/90/180/270, applied on top of source
    detected_dpi: Optional[float] = None  # set for images at add time

    def label(self) -> str:
        if self.kind == "pdf":
            return f"{self.source_path.name}  ·  p.{self.pdf_page_index + 1}  ·  vector"
        if self.detected_dpi:
            return f"{self.source_path.name}  ·  {int(round(self.detected_dpi))} dpi"
        return f"{self.source_path.name}  ·  no DPI (fit)"


# ---------- rendering ----------

def render_thumbnail(item: PageItem, size: int = THUMB_SIZE) -> QPixmap:
    if item.kind == "pdf":
        with fitz.open(item.source_path) as doc:
            page = doc[item.pdf_page_index]
            r = page.rect
            zoom = size / max(r.width, r.height)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            qimg = QImage(
                pix.samples, pix.width, pix.height, pix.stride,
                QImage.Format.Format_RGB888,
            ).copy()
        pm = QPixmap.fromImage(qimg)
    else:
        with Image.open(item.source_path) as im:
            im.thumbnail((size, size), Image.Resampling.LANCZOS)
            if im.mode == "RGBA":
                bg = Image.new("RGB", im.size, "white")
                bg.paste(im, mask=im.split()[3])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
            data = im.tobytes("raw", "RGB")
            qimg = QImage(
                data, im.width, im.height, im.width * 3,
                QImage.Format.Format_RGB888,
            ).copy()
        pm = QPixmap.fromImage(qimg)
    if item.rotation:
        pm = pm.transformed(
            QTransform().rotate(item.rotation),
            Qt.TransformationMode.SmoothTransformation,
        )
    return pm


# ---------- export ----------

def _detect_image_dpi(im: Image.Image) -> Optional[float]:
    dpi = im.info.get("dpi")
    v = dpi[0] if isinstance(dpi, tuple) else dpi
    try:
        v = float(v) if v else None
    except (TypeError, ValueError):
        v = None
    if v and v < 30:
        v = None
    return v


def _place_pdf_page(out_page, item: PageItem) -> None:
    src = fitz.open(item.source_path)
    try:
        r = src[item.pdf_page_index].rect
        if item.rotation in (90, 270):
            src_w, src_h = r.height, r.width
        else:
            src_w, src_h = r.width, r.height
        scale = min(A4_W_PT / src_w, A4_H_PT / src_h)
        dw, dh = src_w * scale, src_h * scale
        x0 = (A4_W_PT - dw) / 2
        y0 = (A4_H_PT - dh) / 2
        target = fitz.Rect(x0, y0, x0 + dw, y0 + dh)
        # show_pdf_page preserves vector content: text stays selectable,
        # embedded images keep their native resolution.
        out_page.show_pdf_page(target, src, item.pdf_page_index, rotate=item.rotation)
    finally:
        src.close()


def _place_image(out_page, item: PageItem, dpi_mode: str, fixed_dpi: int) -> None:
    with Image.open(item.source_path) as im:
        im.load()
        if item.rotation:
            im = im.rotate(-item.rotation, expand=True)

        if dpi_mode == "Fixed":
            dpi = float(fixed_dpi)
            w_pt = im.width / dpi * 72.0
            h_pt = im.height / dpi * 72.0
            # If too big for A4, still clamp.
            scale = min(A4_W_PT / w_pt, A4_H_PT / h_pt, 1.0)
        elif dpi_mode == "Fit to page":
            w_pt, h_pt = float(im.width), float(im.height)
            scale = min(A4_W_PT / w_pt, A4_H_PT / h_pt)
        else:  # Auto
            dpi = item.detected_dpi or _detect_image_dpi(im)
            if dpi:
                w_pt = im.width / dpi * 72.0
                h_pt = im.height / dpi * 72.0
                scale = min(A4_W_PT / w_pt, A4_H_PT / h_pt, 1.0)
            else:
                # No usable metadata: fit to page.
                w_pt, h_pt = float(im.width), float(im.height)
                scale = min(A4_W_PT / w_pt, A4_H_PT / h_pt)

        w_pt *= scale
        h_pt *= scale
        x0 = (A4_W_PT - w_pt) / 2
        y0 = (A4_H_PT - h_pt) / 2
        target = fitz.Rect(x0, y0, x0 + w_pt, y0 + h_pt)

        ext = item.source_path.suffix.lower()
        buf = io.BytesIO()
        if ext in {".png", ".gif", ".tif", ".tiff", ".webp", ".bmp"}:
            if im.mode == "RGBA":
                im.save(buf, format="PNG", optimize=True)
            else:
                im.convert("RGB").save(buf, format="PNG", optimize=True)
        else:
            im.convert("RGB").save(buf, format="JPEG", quality=92, optimize=True)
        out_page.insert_image(target, stream=buf.getvalue())


def export_pdf(
    items: list[PageItem],
    out_path: Path,
    dpi_mode: str,
    fixed_dpi: int,
    progress: Optional[Callable[[int, int], None]] = None,
) -> None:
    out = fitz.open()
    try:
        for i, item in enumerate(items):
            if progress:
                progress(i, len(items))
            page = out.new_page(width=A4_W_PT, height=A4_H_PT)
            if item.kind == "pdf":
                _place_pdf_page(page, item)
            else:
                _place_image(page, item, dpi_mode, fixed_dpi)
        out.save(str(out_path), deflate=True, garbage=3)
    finally:
        out.close()
    if progress:
        progress(len(items), len(items))


# ---------- widgets ----------

class PageList(QListWidget):
    files_dropped = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.setIconSize(QSize(THUMB_SIZE, THUMB_SIZE))
        # ListMode + LeftToRight flow + wrapping = a wrapping grid where Qt
        # draws a proper drop-indicator line between items (IconMode/Snap hides
        # the indicator and shuffles items unpredictably).
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setSpacing(12)
        self.setUniformItemSizes(True)
        self.setWordWrap(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setStyleSheet(
            """
            QListWidget { background: #fafafa; border: 2px dashed #c0c0c0;
                          border-radius: 8px; padding: 8px; }
            QListWidget::item { padding: 6px; color: #222; border: 1px solid transparent; }
            QListWidget::item:selected { background: #d5eaff; color: #000;
                                         border-radius: 4px; }
            """
        )

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        md = e.mimeData()
        if md.hasUrls():
            paths = [Path(u.toLocalFile()) for u in md.urls() if u.toLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            e.acceptProposedAction()
        else:
            super().dropEvent(e)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PdfBuilder")
        self.resize(1100, 760)

        self.list = PageList()
        self.list.files_dropped.connect(self.add_paths)
        self.setCentralWidget(self.list)

        tb = QToolBar()
        tb.setMovable(False)
        self.addToolBar(tb)

        def add_action(text: str, shortcut, fn) -> QAction:
            a = QAction(text, self)
            if shortcut is not None:
                a.setShortcut(shortcut)
            a.triggered.connect(fn)
            tb.addAction(a)
            return a

        add_action("Add files…", QKeySequence.StandardKey.Open, self.on_add_clicked)
        add_action("Move ←", "Ctrl+Shift+Left", lambda: self.move_selected(-1))
        add_action("Move →", "Ctrl+Shift+Right", lambda: self.move_selected(+1))
        add_action("Rotate ←", "Ctrl+L", lambda: self.rotate_selected(-90))
        add_action("Rotate →", "Ctrl+R", lambda: self.rotate_selected(90))
        add_action("Remove", QKeySequence.StandardKey.Delete, self.remove_selected)
        add_action("Clear", None, self.clear_all)
        tb.addSeparator()

        tb.addWidget(QLabel("  Image DPI:  "))
        self.dpi_mode = QComboBox()
        self.dpi_mode.addItems(["Auto", "Fit to page", "Fixed"])
        self.dpi_mode.currentTextChanged.connect(self._sync_dpi_state)
        tb.addWidget(self.dpi_mode)
        self.dpi_value = QComboBox()
        self.dpi_value.addItems(["150 dpi", "300 dpi", "600 dpi"])
        self.dpi_value.setCurrentText("150 dpi")
        tb.addWidget(self.dpi_value)
        tb.addSeparator()

        from PySide6.QtWidgets import QSizePolicy
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)

        add_action("Export PDF…", "Ctrl+E", self.export_clicked)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self._sync_dpi_state()
        self._refresh_status()
        self.setAcceptDrops(True)

        # Renumber after any reorder (drag-drop fires rowsMoved on the model).
        self.list.model().rowsMoved.connect(lambda *_: self._renumber())
        self.list.model().rowsInserted.connect(lambda *_: self._renumber())
        self.list.model().rowsRemoved.connect(lambda *_: self._renumber())

    # --- accept drops on the window too, in case user drops outside the list ---
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.toLocalFile()]
            if paths:
                self.add_paths(paths)
            e.acceptProposedAction()

    # --- DPI state ---
    def _sync_dpi_state(self) -> None:
        self.dpi_value.setEnabled(self.dpi_mode.currentText() == "Fixed")

    # --- adding ---
    def on_add_clicked(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Add images or PDFs",
            "",
            "Images and PDFs (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp *.pdf);;All files (*)",
        )
        if paths:
            self.add_paths([Path(p) for p in paths])

    def add_paths(self, paths: list[Path]) -> None:
        files: list[Path] = []
        for p in paths:
            if p.is_dir():
                for f in sorted(p.iterdir()):
                    if f.is_file() and f.suffix.lower() in IMAGE_EXTS | PDF_EXTS:
                        files.append(f)
            elif p.is_file() and p.suffix.lower() in IMAGE_EXTS | PDF_EXTS:
                files.append(p)
        if not files:
            return

        # Estimate number of items (PDF pages + images).
        estimated = 0
        page_counts: dict[Path, int] = {}
        for f in files:
            if f.suffix.lower() in PDF_EXTS:
                try:
                    with fitz.open(f) as doc:
                        page_counts[f] = doc.page_count
                        estimated += doc.page_count
                except Exception:
                    page_counts[f] = 0
            else:
                estimated += 1

        progress = QProgressDialog("Loading…", "Cancel", 0, max(estimated, 1), self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(300)

        seen = 0
        for f in files:
            ext = f.suffix.lower()
            try:
                if ext in PDF_EXTS:
                    n = page_counts.get(f, 0)
                    for i in range(n):
                        if progress.wasCanceled():
                            break
                        self._add_item(PageItem(source_path=f, kind="pdf", pdf_page_index=i))
                        seen += 1
                        progress.setValue(seen)
                        QApplication.processEvents()
                else:
                    if progress.wasCanceled():
                        break
                    detected = None
                    try:
                        with Image.open(f) as im:
                            detected = _detect_image_dpi(im)
                    except Exception:
                        pass
                    self._add_item(PageItem(source_path=f, kind="image",
                                            detected_dpi=detected))
                    seen += 1
                    progress.setValue(seen)
                    QApplication.processEvents()
            except Exception as exc:
                QMessageBox.warning(self, "Failed to load", f"{f.name}\n{exc}")
        progress.setValue(estimated)
        self._refresh_status()

    def _add_item(self, item: PageItem) -> None:
        thumb = render_thumbnail(item)
        wi = QListWidgetItem(QIcon(thumb), item.label())
        wi.setData(Qt.ItemDataRole.UserRole, item)
        wi.setSizeHint(QSize(THUMB_SIZE + 24, THUMB_SIZE + 52))
        wi.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        wi.setToolTip(str(item.source_path))
        self.list.addItem(wi)

    def _renumber(self) -> None:
        """Prefix every tile with its 1-based position so the order is visible."""
        for i in range(self.list.count()):
            wi = self.list.item(i)
            it: PageItem = wi.data(Qt.ItemDataRole.UserRole)
            wi.setText(f"{i + 1}.  {it.label()}")
        self._refresh_status()

    # --- editing ---
    def rotate_selected(self, delta: int) -> None:
        for wi in self.list.selectedItems():
            it: PageItem = wi.data(Qt.ItemDataRole.UserRole)
            it.rotation = (it.rotation + delta) % 360
            wi.setIcon(QIcon(render_thumbnail(it)))
            wi.setData(Qt.ItemDataRole.UserRole, it)

    def move_selected(self, direction: int) -> None:
        """Move selected tiles left (-1) or right (+1) by one position."""
        rows = sorted(self.list.row(wi) for wi in self.list.selectedItems())
        if not rows:
            return
        n = self.list.count()
        if direction < 0:
            if rows[0] == 0:
                return
            order = rows  # move from front to back, so earlier first
        else:
            if rows[-1] == n - 1:
                return
            order = list(reversed(rows))  # move from back to front
        new_rows = []
        for r in order:
            wi = self.list.takeItem(r)
            new_r = r + direction
            self.list.insertItem(new_r, wi)
            new_rows.append(new_r)
        self.list.clearSelection()
        for r in new_rows:
            self.list.item(r).setSelected(True)
        self.list.scrollToItem(self.list.item(new_rows[0]))

    def remove_selected(self) -> None:
        for wi in self.list.selectedItems():
            self.list.takeItem(self.list.row(wi))
        self._refresh_status()

    def clear_all(self) -> None:
        if self.list.count() == 0:
            return
        if QMessageBox.question(self, "Clear", "Remove all pages?") != QMessageBox.StandardButton.Yes:
            return
        self.list.clear()
        self._refresh_status()

    # --- status ---
    def _refresh_status(self) -> None:
        n = self.list.count()
        if n == 0:
            self.status.showMessage("Drop images or PDFs anywhere on the window.")
        else:
            self.status.showMessage(f"{n} page{'s' if n != 1 else ''}")

    # --- export ---
    def _ordered_items(self) -> list[PageItem]:
        return [
            self.list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.list.count())
        ]

    def export_clicked(self) -> None:
        items = self._ordered_items()
        if not items:
            QMessageBox.information(self, "Nothing to export", "Add some files first.")
            return
        path_str, _ = QFileDialog.getSaveFileName(self, "Export PDF", "output.pdf", "PDF (*.pdf)")
        if not path_str:
            return
        out = Path(path_str)
        if out.suffix.lower() != ".pdf":
            out = out.with_suffix(".pdf")

        dpi_mode = self.dpi_mode.currentText()
        fixed_dpi = int(self.dpi_value.currentText().split()[0])

        progress = QProgressDialog("Exporting…", "Cancel", 0, len(items), self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(200)
        canceled = {"v": False}

        def cb(i: int, n: int) -> None:
            if progress.wasCanceled():
                canceled["v"] = True
                raise RuntimeError("Canceled")
            progress.setValue(i)
            QApplication.processEvents()

        try:
            export_pdf(items, out, dpi_mode, fixed_dpi, progress=cb)
        except RuntimeError:
            if canceled["v"]:
                self.status.showMessage("Export canceled.")
                return
            QMessageBox.critical(self, "Export failed", traceback.format_exc())
            return
        except Exception:
            QMessageBox.critical(self, "Export failed", traceback.format_exc())
            return
        progress.setValue(len(items))
        self.status.showMessage(f"Exported → {out}")
        QMessageBox.information(self, "Done", f"Wrote {out}")


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("PdfBuilder")
    app.setOrganizationName("PdfBuilder")
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
