"""Small audio annotator: listen, mark onset/offset, type any label, append it to a CSV.

    python annotator.py [FOLDER] [--csv FILE] [--labels FILE]

FOLDER: the sounds to go through (if left out, a window asks for it).
CSV:    where Save appends rows (default: FOLDER/annotations.csv). Columns: onset, offset, label, filename
        (seconds, 3 decimals; filename = the sound's file name). Opening a folder resumes at the first
        file that has nothing saved yet.
LABELS: text file with the labels to suggest, one per line (default: labels.txt next to this script).

Everything is a button (no keyboard shortcuts). You can also click the waveform/spectrogram to move the
playhead, or drag across it to select onset..offset.
"No events in this sound" saves one row 0, 0, none, <file>, so a file with nothing in it still counts as done.
"""
from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly, spectrogram

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

try:
    import sounddevice as sd
except ImportError:  # the window still opens; playing explains what to install
    sd = None

AUDIO_EXT = {".wav", ".flac", ".ogg", ".mp3", ".aif", ".aiff"}
FIELDS = ["onset", "offset", "label", "filename"]
LABELS_FILE = Path(__file__).resolve().parent / "labels.txt"
SEL, SAVED, HEAD = "#2f7fd0", "#f0a030", "#e01b1b"


def read_labels(path: Path) -> list[str]:
    """Suggested labels, one per line. Blank lines and lines starting with # are skipped."""
    lines = (ln.strip() for ln in path.read_text(encoding="utf-8-sig").splitlines())
    return list(dict.fromkeys(ln for ln in lines if ln and not ln.startswith("#")))


class Player:
    """Plays a float32 (samples, channels) array from a position. time() = what is being heard now (s)."""

    def __init__(self) -> None:
        self.data = np.zeros((1, 1), np.float32)
        self.sr = 48000
        self.pos = 0            # next sample handed to the sound card
        self.stream = None
        self.end: int | None = None   # stop here (sample) instead of at the end of the file
        self._mark = None       # (pos, DAC time) of the last buffer, for a smooth playhead

    def load(self, x: np.ndarray, sr: int) -> None:
        self.stop()
        if sd is not None:
            try:
                sd.check_output_settings(samplerate=sr, channels=x.shape[1])
            except Exception:  # noqa: BLE001 - device can't take this rate/channel count: convert
                x = x[:, :2] if x.shape[1] > 2 else x
                g = np.gcd(int(sr), 48000)
                x = resample_poly(x, 48000 // g, int(sr) // g, axis=0)
                sr = 48000
        self.data, self.sr, self.pos = np.ascontiguousarray(x, np.float32), int(sr), 0

    @property
    def duration(self) -> float:
        return len(self.data) / self.sr

    @property
    def playing(self) -> bool:
        return self.stream is not None and self.stream.active

    def time(self) -> float:
        if self.playing and self._mark is not None:
            p, dac = self._mark
            if dac > 0:
                t = p / self.sr + (self.stream.time - dac)
            else:
                t = self.pos / self.sr - self.stream.latency
            return float(min(max(t, 0.0), self.duration))
        return self.pos / self.sr

    def _callback(self, out, frames, t, status) -> None:  # runs on the audio thread
        self._mark = (self.pos, t.outputBufferDacTime)
        stop = len(self.data) if self.end is None else min(self.end, len(self.data))
        chunk = self.data[self.pos:min(self.pos + frames, stop)]
        n = len(chunk)
        out[:n] = chunk
        out[n:] = 0
        self.pos += n
        if n < frames:
            raise sd.CallbackStop

    def play(self, end_s: float | None = None) -> None:
        self.end = None if end_s is None else int(end_s * self.sr)
        if sd is None:
            raise RuntimeError("Playback needs the sounddevice package:\n  python -m pip install sounddevice")
        if self.pos >= (len(self.data) if self.end is None else self.end) - 1:
            self.pos = 0
        self.close()
        self._mark = None
        self.stream = sd.OutputStream(samplerate=self.sr, channels=self.data.shape[1], dtype="float32",
                                      callback=self._callback)
        self.stream.start()

    def pause(self) -> None:
        if self.stream is not None:
            t = self.time() if self.playing else None
            self.close()
            if t is not None:
                self.pos = int(t * self.sr)

    def seek(self, t: float) -> None:
        was = self.playing
        self.close()
        self.pos = int(np.clip(t, 0, self.duration) * self.sr)
        if was:
            self.play()

    def close(self) -> None:
        if self.stream is not None:
            self.stream.abort()
            self.stream.close()
            self.stream = None

    def stop(self) -> None:
        self.close()
        self.pos = 0


class Annotator(tk.Tk):
    def __init__(self, folder: Path | None, csv_path: Path | None, labels: list[str] | None = None) -> None:
        super().__init__()
        self.suggested = list(labels or [])
        self.title("Audio annotator")
        self.geometry("1180x800")
        try:
            self.state("zoomed")  # maximised on Windows: room for the plot and the big buttons
        except tk.TclError:
            pass
        self.player = Player()
        self.files: list[Path] = []
        self.folder: Path | None = None
        self.csv_path: Path | None = None
        self.rows: list[dict] = []
        self.idx = 0
        self.onset: float | None = None
        self.offset: float | None = None
        self.bg = None
        self.heads: list = []
        self.sel_artists: list = []
        self.ann_artists: list = []
        self._press: float | None = None
        self._last_t = -1.0
        self._was_playing = False
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        if folder is not None:
            self.open_folder(folder, csv_path)
        self._after = self.after(30, self._tick)

    # ---------------------------------------------------------------- layout
    def _build(self) -> None:
        pad = dict(padx=6, pady=3)
        style = ttk.Style(self)
        style.configure("TButton", padding=(10, 6), font=("Segoe UI", 10))
        style.configure("Big.TButton", padding=(14, 8), font=("Segoe UI", 11, "bold"))
        from tkinter import font as tkfont
        style.configure("Treeview", rowheight=tkfont.nametofont("TkDefaultFont").metrics("linespace") + 8)
        top = ttk.Frame(self)
        top.pack(side="top", fill="x", **pad)
        ttk.Button(top, text="Open folder...", command=self.ask_folder).pack(side="left")
        ttk.Button(top, text="CSV file...", command=self.ask_csv).pack(side="left", padx=4)
        self.path_var = tk.StringVar(value="No folder open")
        ttk.Label(top, textvariable=self.path_var, foreground="#555").pack(side="left", padx=8)

        nav = ttk.Frame(self)
        nav.pack(side="top", fill="x", **pad)
        ttk.Button(nav, text="◀  Previous sound", style="Big.TButton", command=lambda: self.step(-1)).pack(side="left")
        ttk.Button(nav, text="Next sound  ▶", style="Big.TButton", command=lambda: self.step(1)).pack(side="left", padx=4)
        self.file_var = tk.StringVar()
        ttk.Label(nav, textvariable=self.file_var, font=("Segoe UI", 11, "bold")).pack(side="left", padx=10)
        self.autoplay = tk.BooleanVar(value=False)
        ttk.Checkbutton(nav, text="Autoplay on next/previous", variable=self.autoplay).pack(side="right")

        # bottom part first, so the plot gives up space before the controls do
        self.status = tk.StringVar(value="Play, then press Onset and Offset where the sound starts and ends (or drag "
                                         "on the plot) · type a label · Save")
        ttk.Label(self, textvariable=self.status, foreground="#444", anchor="w").pack(side="bottom", fill="x", **pad)

        saved = ttk.LabelFrame(self, text="Saved for this sound (select a row to jump there)")
        saved.pack(side="bottom", fill="x", **pad)
        self.tree = ttk.Treeview(saved, columns=FIELDS[:3], show="headings", height=3, selectmode="extended")
        for c, w in zip(FIELDS[:3], (90, 90, 300)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(side="left", fill="x", expand=True, padx=4, pady=4)
        self.tree.bind("<<TreeviewSelect>>", self._tree_select)
        ttk.Button(saved, text="Delete selected", command=self.delete_selected).pack(side="left", padx=6)

        an = ttk.LabelFrame(self, text="Annotation")
        an.pack(side="bottom", fill="x", **pad)
        ttk.Button(an, text="Onset", style="Big.TButton", command=self.mark_onset).grid(row=0, column=0, **pad)
        self.on_var = tk.StringVar()
        self.on_entry = ttk.Entry(an, textvariable=self.on_var, width=9)
        self.on_entry.grid(row=0, column=1, **pad)
        ttk.Button(an, text="Offset", style="Big.TButton", command=self.mark_offset).grid(row=0, column=2, **pad)
        self.off_var = tk.StringVar()
        self.off_entry = ttk.Entry(an, textvariable=self.off_var, width=9)
        self.off_entry.grid(row=0, column=3, **pad)
        for e in (self.on_entry, self.off_entry):
            e.bind("<FocusOut>", lambda _e: self._typed_times())
        ttk.Label(an, text="Label:").grid(row=0, column=4, padx=(14, 2))
        self.label_box = ttk.Combobox(an, values=self.suggested, width=24)
        self.label_box.grid(row=0, column=5, **pad)
        row2 = ttk.Frame(an)
        row2.grid(row=1, column=0, columnspan=6, sticky="w")
        ttk.Button(row2, text="Save", style="Big.TButton", width=10, command=self.save).pack(side="left", **pad)
        ttk.Button(row2, text="No events in this sound", command=self.save_none).pack(side="left", **pad)
        ttk.Button(row2, text="Clear selection", command=self.clear_selection).pack(side="left", **pad)

        tr = ttk.Frame(self)
        tr.pack(side="bottom", fill="x", **pad)
        self.play_btn = ttk.Button(tr, text="▶  Play", width=11, style="Big.TButton", command=self.toggle_play)
        self.play_btn.pack(side="left")
        ttk.Button(tr, text="■  Stop", command=self.stop).pack(side="left", padx=4)
        ttk.Button(tr, text="⏮  Start", command=lambda: self.player.seek(0)).pack(side="left", padx=4)
        ttk.Button(tr, text="−1 s", width=6, command=lambda: self.nudge(-1.0)).pack(side="left", padx=2)
        ttk.Button(tr, text="+1 s", width=6, command=lambda: self.nudge(1.0)).pack(side="left", padx=2)
        ttk.Button(tr, text="▶  Play selection", command=self.play_selection).pack(side="left", padx=(12, 4))
        self.time_var = tk.StringVar(value="0.000 / 0.000 s")
        ttk.Label(tr, textvariable=self.time_var, font=("Consolas", 12)).pack(side="left", padx=12)

        self.fig = Figure(figsize=(11, 4.6), dpi=100)
        gs = self.fig.add_gridspec(2, 1, height_ratios=[1, 2], hspace=0.05)
        self.ax_w = self.fig.add_subplot(gs[0])
        self.ax_s = self.fig.add_subplot(gs[1], sharex=self.ax_w)
        self.axes = (self.ax_w, self.ax_s)
        self.fig.subplots_adjust(left=0.055, right=0.99, top=0.98, bottom=0.09)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self)
        # Sharp text on high-DPI screens: when the process is DPI-aware (see main), Tk already works in real
        # pixels, so matplotlib's own HiDPI scaling would draw the plot 1.5-2x too big (cut off). Turn it off
        # and scale the figure's dpi instead, so fonts keep their size.
        scale = float(self.tk.call("tk", "scaling")) / (96 / 72)
        if scale > 1.05:
            self.canvas.get_tk_widget().unbind("<Map>")
            self.canvas._set_device_pixel_ratio(1)
            self.fig.set_dpi(100 * scale)
        self.canvas.get_tk_widget().pack(side="top", fill="both", expand=True, **pad)
        self.canvas.mpl_connect("draw_event", self._on_draw)
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("button_release_event", self._on_release)

    # ---------------------------------------------------------------- folder / csv
    def ask_folder(self) -> None:
        d = filedialog.askdirectory(title="Folder with sounds", initialdir=self.folder or os.getcwd())
        if d:
            self.open_folder(Path(d), None)

    def ask_csv(self) -> None:
        f = filedialog.asksaveasfilename(title="CSV to append annotations to", defaultextension=".csv",
                                         initialfile="annotations.csv", confirmoverwrite=False,
                                         initialdir=self.csv_path.parent if self.csv_path else os.getcwd(),
                                         filetypes=[("CSV", "*.csv")])
        if f:
            self.set_csv(Path(f))

    def open_folder(self, folder: Path, csv_path: Path | None) -> None:
        folder = Path(folder)
        files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXT) \
            if folder.is_dir() else []
        if not files:
            messagebox.showerror("No sounds", f"No audio files ({', '.join(sorted(AUDIO_EXT))}) in\n{folder}")
            return
        self.player.stop()
        self.folder, self.files = folder, files
        if not self.set_csv(Path(csv_path) if csv_path else folder / "annotations.csv", redraw=False):
            return
        done = {r["filename"] for r in self.rows}
        self.idx = next((i for i, f in enumerate(files) if f.name not in done), 0)
        self.load_file()

    def set_csv(self, path: Path, redraw: bool = True) -> bool:
        rows = []
        if path.exists() and path.stat().st_size > 0:
            try:
                with open(path, newline="", encoding="utf-8-sig") as f:
                    rd = csv.DictReader(f)
                    if not set(FIELDS) <= set(rd.fieldnames or []):
                        raise ValueError(f"its header is {rd.fieldnames}, expected {FIELDS}")
                    rows = [{k: (r[k] or "") for k in FIELDS} for r in rd]
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Can't use this CSV", f"{path}\n\n{e}")
                return False
        self.csv_path, self.rows = path, rows
        extra = sorted({r["label"] for r in rows} - set(self.suggested) - {"none", ""})
        self.label_box.config(values=self.suggested + extra)
        self.path_var.set(f"Folder: {self.folder}     CSV: {self.csv_path}")
        if redraw and self.files:
            self.refresh_saved()
        return True

    # ---------------------------------------------------------------- loading + drawing
    def cur_name(self) -> str:
        return self.files[self.idx].name if self.files else ""

    def step(self, d: int) -> None:
        if not self.files:
            return
        if self.onset is not None and self.offset is not None and not messagebox.askyesno(
                "Unsaved selection", "The selected region is not saved. Leave this sound anyway?"):
            return
        new = min(max(self.idx + d, 0), len(self.files) - 1)
        if new == self.idx:
            self.bell()
            self.status.set("This is the " + ("first" if d < 0 else "last") + " sound in the folder.")
            return
        self.idx = new
        self.load_file()

    def load_file(self) -> None:
        f = self.files[self.idx]
        try:
            x, sr = sf.read(str(f), dtype="float32", always_2d=True)
            if len(x) == 0:
                raise ValueError("the file is empty")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Can't read sound", f"{f}\n\n{e}")
            return
        self.player.load(x, sr)
        self.dur = len(x) / sr
        self.onset = self.offset = None
        self._sync_entries()
        self.draw_file(x.mean(axis=1), sr)
        self.refresh_saved()
        self.status.set(f"Loaded {f.name}")
        if self.autoplay.get():
            self.play()

    def draw_file(self, mono: np.ndarray, sr: int) -> None:
        for ax in self.axes:
            ax.cla()
        n = len(mono)
        if n > 20000:  # min/max envelope per block: fast for any length
            b = n // 5000
            blk = mono[:(n // b) * b].reshape(-1, b)
            tt = (np.arange(len(blk)) + 0.5) * b / sr
            self.ax_w.fill_between(tt, blk.min(1), blk.max(1), color="#3b6ea8", lw=0)
        else:
            self.ax_w.plot(np.arange(n) / sr, mono, color="#3b6ea8", lw=0.6)
        peak = max(float(np.abs(mono).max()), 1e-4)
        self.ax_w.set_ylim(-1.08 * peak, 1.08 * peak)
        self.ax_w.set_yticks([])
        self.ax_w.set_ylabel("waveform")
        self.ax_w.tick_params(labelbottom=False)

        nfft = 1024 if sr >= 22050 else 512
        hop = max(nfft // 4, int(np.ceil(n / 3000)))  # at most ~3000 columns
        if hop > nfft:
            nfft = int(2 ** np.ceil(np.log2(hop)))
        y = np.pad(mono, (0, max(0, nfft - n)))
        _, tt, S = spectrogram(y, fs=sr, nperseg=nfft, noverlap=nfft - hop, window="hann", mode="magnitude")
        db = 20 * np.log10(S + 1e-10)
        top = max(float(db.max()), -100.0)  # silent file: dark, not a flat bright colour
        half = hop / sr / 2
        self.ax_s.imshow(db, origin="lower", aspect="auto", cmap="magma", vmin=top - 80, vmax=top,
                         extent=[tt[0] - half, tt[-1] + half, 0, sr / 2000], interpolation="nearest")
        self.ax_s.set_ylabel("spectrogram (kHz)")
        self.ax_s.set_xlabel("time (s)")
        self.ax_w.set_xlim(0, n / sr)
        self.heads = [ax.axvline(0, color=HEAD, lw=1.6, animated=True) for ax in self.axes]
        self.sel_artists, self.ann_artists = [], []
        self.bg = None

    def refresh_saved(self) -> None:
        for a in self.ann_artists:
            a.remove()
        self.ann_artists = []
        self.tree.delete(*self.tree.get_children())
        name = self.cur_name()
        mine = [(i, r) for i, r in enumerate(self.rows) if r["filename"] == name]
        for i, r in mine:
            self.tree.insert("", "end", iid=str(i), values=(r["onset"], r["offset"], r["label"]))
            try:
                a, b = float(r["onset"]), float(r["offset"])
            except ValueError:
                continue
            if b > a:
                for ax in self.axes:
                    self.ann_artists.append(ax.axvspan(a, b, color=SAVED, alpha=0.3, lw=0))
                self.ann_artists.append(self.ax_w.text(a, 0.97, " " + r["label"], va="top", fontsize=9,
                                                       color="#7a4a00", transform=self.ax_w.get_xaxis_transform(),
                                                       clip_on=True))
        state = "  ·  nothing saved yet" if not mine else (
            "  ·  marked: no events" if all(r["label"] == "none" for _, r in mine) else f"  ·  {len(mine)} saved")
        self.file_var.set(f"{self.idx + 1} / {len(self.files)}    {name}    ({self.dur:.2f} s){state}")
        self.canvas.draw_idle()

    def draw_selection(self) -> None:
        for a in self.sel_artists:
            a.remove()
        self.sel_artists = []
        for ax in self.axes:
            if self.onset is not None and self.offset is not None:
                self.sel_artists.append(ax.axvspan(self.onset, self.offset, color=SEL, alpha=0.3, lw=0))
            for t in (self.onset, self.offset):
                if t is not None:
                    self.sel_artists.append(ax.axvline(t, color=SEL, lw=1.3, ls="--"))
        self.canvas.draw_idle()

    # ---------------------------------------------------------------- playhead (blitting = cheap redraws)
    def _on_draw(self, _ev) -> None:
        self.bg = self.canvas.copy_from_bbox(self.fig.bbox)
        self._draw_head(self.player.time())

    def _draw_head(self, t: float) -> None:
        if self.bg is None or not self.heads:
            return
        self.canvas.restore_region(self.bg)
        for h, ax in zip(self.heads, self.axes):
            h.set_xdata([t, t])
            ax.draw_artist(h)
        self.canvas.blit(self.fig.bbox)

    def _tick(self) -> None:
        playing = self.player.playing
        t = self.player.time()
        if playing or t != self._last_t:
            self._draw_head(t)
            self._last_t = t
            self.time_var.set(f"{t:7.3f} / {self.player.duration:.3f} s")
        if playing != self._was_playing:
            self.play_btn.config(text="❚❚  Pause" if playing else "▶  Play")
            self._was_playing = playing
        self._after = self.after(30, self._tick)

    # ---------------------------------------------------------------- transport
    def play(self) -> None:
        try:
            self.player.play()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Can't play", str(e))

    def toggle_play(self) -> None:
        if not self.files:
            return
        if self.player.playing:
            self.player.pause()
        else:
            self.play()

    def stop(self) -> None:
        self.player.stop()

    def nudge(self, dt: float) -> None:
        if self.files:
            self.player.seek(self.player.time() + dt)

    def play_selection(self) -> None:
        if not self.files or not self._typed_times():
            return
        if self.onset is None or self.offset is None or self.offset <= self.onset:
            self.status.set("Set onset and offset first, then Play selection plays just that part.")
            self.bell()
            return
        self.player.close()
        self.player.pos = int(self.onset * self.player.sr)
        try:
            self.player.play(end_s=self.offset)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Can't play", str(e))

    # ---------------------------------------------------------------- mouse
    def _on_press(self, ev) -> None:
        if ev.button == 1 and ev.inaxes in self.axes and ev.xdata is not None and self.files:
            self._press = float(ev.xdata)
            self.canvas.get_tk_widget().focus_set()

    def _on_release(self, ev) -> None:
        if self._press is None:
            return
        a, self._press = self._press, None
        b = float(self.ax_w.transData.inverted().transform((ev.x, ev.y))[0])
        a, b = (float(np.clip(v, 0, self.dur)) for v in (a, b))
        if abs(b - a) >= 0.03:          # drag = select a region
            self.onset, self.offset = round(min(a, b), 3), round(max(a, b), 3)
            self._sync_entries()
            self.draw_selection()
            self.player.seek(self.onset)
        else:                           # click = move the playhead
            self.player.seek(a)

    # ---------------------------------------------------------------- onset / offset / label / save
    def _sync_entries(self) -> None:
        self.on_var.set("" if self.onset is None else f"{self.onset:.3f}")
        self.off_var.set("" if self.offset is None else f"{self.offset:.3f}")

    def _typed_times(self) -> bool:
        vals = []
        for var, name in ((self.on_var, "onset"), (self.off_var, "offset")):
            s = var.get().strip().replace(",", ".")
            try:
                vals.append(None if not s else round(float(np.clip(float(s), 0, self.dur)), 3))
            except ValueError:
                self.status.set(f"'{s}' is not a number of seconds ({name})")
                self.bell()
                return False
        if (vals[0], vals[1]) != (self.onset, self.offset):
            self.onset, self.offset = vals
            self.draw_selection()
        self._sync_entries()
        return True

    def mark_onset(self) -> None:
        if not self.files:
            return
        self.onset = round(self.player.time(), 3)
        if self.offset is not None and self.offset <= self.onset:
            self.offset = None
        self._sync_entries()
        self.draw_selection()

    def mark_offset(self) -> None:
        if not self.files:
            return
        t = round(self.player.time(), 3)
        if self.onset is not None and t < self.onset:
            self.onset, t = t, self.onset
        self.offset = t
        self._sync_entries()
        self.draw_selection()

    def clear_selection(self) -> None:
        self.onset = self.offset = None
        self._sync_entries()
        self.draw_selection()

    def save(self) -> None:
        if not self.files or not self._typed_times():
            return
        label = self.label_box.get().strip()
        if self.onset is None or self.offset is None:
            msg = "Set both onset and offset first (buttons, or drag on the plot)."
        elif self.offset <= self.onset:
            msg = "The offset must be after the onset."
        elif not label:
            msg = "Type a label first."
            self.label_box.focus_set()
        else:
            msg = ""
        if msg:
            self.status.set(msg)
            self.bell()
            return
        row = {"onset": f"{self.onset:.3f}", "offset": f"{self.offset:.3f}", "label": label,
               "filename": self.cur_name()}
        if self._append(row):
            if label not in self.label_box.cget("values"):
                self.label_box.config(values=list(self.label_box.cget("values")) + [label])
            self.status.set(f"Saved  {row['onset']}-{row['offset']} s  '{label}'  ->  {self.csv_path.name}")
            self.clear_selection()
            self.refresh_saved()
            self.canvas.get_tk_widget().focus_set()

    def save_none(self) -> None:
        if not self.files:
            return
        n = sum(r["filename"] == self.cur_name() for r in self.rows)
        if n and not messagebox.askyesno("Already annotated",
                                         f"This sound already has {n} saved row(s). Mark it as 'no events' anyway?"):
            return
        if self._append({"onset": "0.000", "offset": "0.000", "label": "none", "filename": self.cur_name()}):
            self.status.set(f"Saved: no events in {self.cur_name()}")
            self.refresh_saved()

    def _append(self, row: dict) -> bool:
        try:
            new = not self.csv_path.exists() or self.csv_path.stat().st_size == 0
            self.csv_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                if new:
                    w.writeheader()
                w.writerow(row)
        except OSError as e:
            messagebox.showerror("Can't write CSV", f"{self.csv_path}\n\n{e}\n\n(Is it open in Excel?)")
            return False
        self.rows.append(row)
        return True

    def _rewrite(self) -> bool:
        tmp = self.csv_path.with_suffix(".tmp")
        try:
            with open(tmp, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                w.writeheader()
                w.writerows(self.rows)
            os.replace(tmp, self.csv_path)
        except OSError as e:
            messagebox.showerror("Can't write CSV", f"{self.csv_path}\n\n{e}\n\n(Is it open in Excel?)")
            return False
        return True

    def _tree_select(self, _ev) -> None:
        sel = self.tree.selection()
        if sel:
            try:
                self.player.seek(float(self.rows[int(sel[0])]["onset"]))
            except ValueError:
                pass

    def delete_selected(self) -> None:
        sel = self.tree.selection()
        if not sel or not messagebox.askyesno("Delete", f"Delete {len(sel)} saved row(s) from the CSV?"):
            return
        keep = self.rows
        drop = {int(i) for i in sel}
        self.rows = [r for i, r in enumerate(keep) if i not in drop]
        if not self._rewrite():
            self.rows = keep
            return
        self.status.set(f"Deleted {len(drop)} row(s)")
        self.refresh_saved()

    def on_close(self) -> None:
        self.after_cancel(self._after)
        self.player.close()
        self.destroy()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Listen to sounds, mark onset/offset, label, append to a CSV.")
    ap.add_argument("folder", nargs="?", help="folder with the sounds")
    ap.add_argument("--csv", help="CSV to append to (default: FOLDER/annotations.csv)")
    ap.add_argument("--labels", help="text file with suggested labels, one per line (default: labels.txt)")
    a = ap.parse_args(argv)
    folder = Path(a.folder) if a.folder else None
    if a.labels and not Path(a.labels).is_file():
        ap.error(f"no such labels file: {a.labels}")
    labels_file = Path(a.labels) if a.labels else LABELS_FILE
    labels = read_labels(labels_file) if labels_file.is_file() else []
    try:  # sharp text on high-DPI Windows screens
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    app = Annotator(folder, Path(a.csv) if a.csv else None, labels)
    if folder is None:
        app.after(200, app.ask_folder)
    app.mainloop()


if __name__ == "__main__":
    main()
