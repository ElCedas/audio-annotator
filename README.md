# Audio annotator

A small desktop app for labelling sound events. Go through a folder of recordings, mark where each sound
starts and ends, give it any label, and save everything to one CSV file.

![The app with a 10-second street recording open: waveform and spectrogram, one saved region in orange, a new selection in blue, and the Onset, Offset, Label and Save controls below](images/app.png)

*Orange: a region already saved. Blue: the new selection, not saved yet. Red line: the playhead.*

- Waveform and spectrogram, with a playhead that moves in real time
- **Onset** and **Offset** buttons, or drag across the plot to select a region
- **Play selection** to check just the marked part
- Any label you like, with suggestions from an editable list
- **Previous / Next sound** to move through the folder; it resumes at the first sound with nothing saved
- Saved regions are drawn on the plot and can be deleted

## Install

You need Python 3.10 or newer, from [python.org](https://www.python.org/downloads/).

**Windows:** double-click `setup.bat` once, then `start.bat` whenever you want to label. You can also drop a
folder of sounds on `start.bat`.

**From a terminal, on any system:**

```
python -m venv .venv
.venv\Scripts\activate            (macOS / Linux: source .venv/bin/activate)
python -m pip install -r requirements.txt
python annotator.py path/to/folder
```

Only tested on Windows. On Linux you may also need the system packages `python3-tk` and `libportaudio2`.

## Use

![The whole app window: folder and file buttons at the top, the plot in the middle, then the playback, Onset, Offset, Label and Save controls, and the list of saved rows](images/app_window.png)

1. Open a folder of sounds (`.wav`, `.flac`, `.ogg`, `.mp3`, `.aif`, `.aiff`).
2. Press **Play**, then **Onset** when the sound starts and **Offset** when it ends. You can also drag across
   the plot, or type the times in seconds.
3. Pick or type a label and press **Save**. Repeat for every event in the recording.
4. If there is nothing to label, press **No events in this sound**, so the file still counts as done.
5. Press **Next sound**.

Click the plot to move the playhead. Select a saved row to jump to it, or delete it with **Delete selected**.

| option | meaning |
|---|---|
| `folder` | folder with the sounds; if left out, a window asks for it |
| `--csv FILE` | where to save (default: `annotations.csv` inside the folder) |
| `--labels FILE` | labels to suggest, one per line (default: `labels.txt` next to the app) |

## What an annotation looks like

This street recording has three bursts of machinery noise. Each one is a region with a start, an end and a label:

![Waveform and spectrogram of the recording, with three orange regions labelled machinery](images/annotation.png)

They are saved as three rows in the CSV:

```csv
onset,offset,label,filename
4.474,5.667,machinery,025_sonyc_12_027389.wav
8.436,9.188,machinery,025_sonyc_12_027389.wav
9.568,10.000,machinery,025_sonyc_12_027389.wav
```

## Output

Each **Save** adds one row to the CSV straight away. Times are in seconds.

```csv
onset,offset,label,filename
1.250,2.480,dog_bark,street_01.wav
4.000,6.315,alert,street_01.wav
0.000,0.000,none,street_02.wav
```

A row with the label `none` means the sound was checked and has no events. Close the CSV in Excel before
saving, because Excel locks the file.

## Your own labels

Edit `labels.txt`, one label per line. They are only suggestions: you can type anything in the label box, and
labels already used in the CSV are added to the list.

## Licence

[MIT](LICENSE): free to use, change and share, including commercially.

The recording in the pictures is from [SONYC-UST v2](https://zenodo.org/records/3966543), licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The labels are our own.
