# LinShot

A Greenshot-style screenshot tool for Linux. Press **Print Screen**, drag a
region, annotate it right there on the frozen screen, then copy or save. Or
press the red button and record that region as a video instead.

Works on Wayland and X11 (built and tested on Ubuntu 24.04 / GNOME 46 /
Wayland). Python 3 + GTK 4, no compiled parts.

## Install

### From the package (Ubuntu / Debian)

Download `linshot_<version>_all.deb` from the
[Releases page](https://github.com/sumeet-darekar/linshot/releases), then:

```sh
sudo apt install ./linshot_*_all.deb    # pulls in the dependencies
linshot --bind-key                      # as your own user: Print Screen opens LinShot
```

To remove it: `linshot --unbind-key` (gives Print Screen back to GNOME), then
`sudo apt remove linshot`. Both key commands are also in the right-click menu
of the LinShot icon in the app grid.

### From this source tree

```sh
./install.sh      # launcher in ~/.local/bin, app-menu entry, Print Screen binding
./uninstall.sh    # undo all of it and give Print Screen back to GNOME
```

The installer does not copy the code; the launcher points at this folder, so
keep the folder where it is (or re-run `./install.sh` after moving it).

Dependencies (already present on a stock Ubuntu desktop):

```sh
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 \
                 python3-cairo python3-numpy python3-pil
```

Screen recording additionally needs GStreamer (also on a stock Ubuntu
desktop; `./install.sh` tells you if anything is missing):

```sh
sudo apt install gir1.2-gstreamer-1.0 gstreamer1.0-pipewire \
                 gstreamer1.0-plugins-good gstreamer1.0-plugins-ugly
```

**First capture:** the first time you press Print Screen a small LinShot
window appears instead of the shutter. Click *Continue*, then choose *Allow* in
the system prompt. From then on Print Screen opens the shutter directly.
(Chose *Deny* by mistake? Press Print Screen again and use *Try again*, or run
`linshot --reset-permission`.)

## Using it

### 1. The shutter

Print Screen freezes the screen and dims it.

| Action | Result |
| --- | --- |
| Drag | Select a region (a magnifier shows the exact pixel and size) |
| `Enter`, `Space` or `F` | Take the whole screen |
| `L` | Reuse the last region |
| `3s` / `5s` / `10s` buttons | Close the shutter and re-capture after a delay (for menus, hover states) |
| `Esc` or right-click | Cancel |

### 2. The editor

As soon as a region exists the toolbar appears next to it. Everything is drawn
in place, at full resolution.

| Tool | Key | What it does |
| --- | --- | --- |
| Select / move | `V` | Click an annotation to select it; drag to move, handles to resize, `Delete` to remove, arrow keys to nudge |
| Box | `R` | Rectangle outline (`G` toggles solid fill) |
| Ellipse | `E` | Ellipse outline or fill |
| Line | `L` | Straight line |
| Arrow | `A` | Arrow pointing at where you release |
| Pencil | `P` | Freehand drawing |
| Highlighter | `H` | Marker-style highlight (keeps text readable) |
| Underline | `U` | Always-horizontal rule to put under words |
| Text | `T` | Click and type; click existing text to edit it |
| Comment | `C` | Speech bubble: press on the thing you are commenting on, drag to where the bubble should sit, type |
| Step number | `N` | Numbered markers 1, 2, 3… (renumber themselves) |
| Blur | `B` | Blur a region |
| Pixelate | `X` | Mosaic a region |

Other controls:

| Action | Keys |
| --- | --- |
| Colour | Swatches, `1`–`8`, or the rainbow swatch for any colour |
| Thickness / text size / blur strength | Dots in the toolbar, `[` `]`, or the mouse wheel |
| Constrain (square, circle, 45° lines) | Hold `Shift` while dragging |
| Undo / redo | `Ctrl+Z` / `Ctrl+Shift+Z` |
| Adjust the crop | Drag the green handles on the selection |
| Start the selection over | Drag outside it (only while nothing is drawn yet) |
| Move the toolbar out of the way | Drag its grip (left edge) |
| **Copy to clipboard and close** | `Enter` or `Ctrl+C` |
| **Save** to `~/Pictures/Screenshots` | `Ctrl+S` |
| **Save as…** | `Ctrl+Shift+S` (or Shift-click Save) |
| **Record this area as video** | `Ctrl+R` or the red button |
| Close without saving | `Esc` |

While typing text: `Enter` adds a line, `Esc` or `Ctrl+Enter` finishes,
`Ctrl+V` pastes.

A freshly drawn shape stays selected, so its handles and the colour / size
controls apply to it straight away.

### 3. Recording the screen

Select and size the area exactly as for a screenshot (drag the green handles
to resize it), optionally draw on it, then press the red **record** button or
`Ctrl+R`.

* **First time:** GNOME asks which screen to share. Pick the screen the area
  is on and leave *Remember this selection* ticked; later recordings then
  start without asking.
* A small control window counts down 3 seconds, then recording starts. By
  default the window minimises itself so it is not in the picture (untick the
  box during the countdown to keep it open).
* **Stop:** press **Print Screen** again, or use *Stop & save* in the control
  window. *Pause* / *Resume* leave no gap in the video. *Discard* throws the
  recording away. Stopping the share from GNOME's top bar also saves.
* **Annotations are burned in.** Boxes, arrows, text, step numbers and so on
  stay at their place over the live picture for the whole video. Blur and
  pixelate become fixed patches taken from the moment you pressed Print
  Screen: good for covering something that does not move, not a live blur.
* The video is saved to `~/Videos/Screencasts` as MP4 (H.264), or WebM if no
  H.264 encoder is installed. There is no audio.

When the recording stops a review window opens:

| Button | What it does |
| --- | --- |
| Play / seek bar | Watch the result |
| **Start here** / **End here** | Mark the current position as the new beginning / end |
| **Apply trim** | Cut the video down to the marked part (replaces the file) |
| **Save a copy…** | Write the video somewhere else as well |
| **Show in folder** | Open the file manager at the file |
| **Delete** | Remove the recording |

Print Screen works normally again while the review window is open.

### Command line

```
linshot                    capture now
linshot --delay 5          capture in 5 seconds
linshot --file shot.png    annotate an existing PNG
linshot --reset-permission forget a denied screenshot permission
linshot --bind-key         make Print Screen open LinShot (GNOME)
linshot --unbind-key       give Print Screen back to the desktop
```

Settings (last tool, colours, sizes, last region) live in
`~/.config/linshot/config.json`. Add `"save_dir": "/some/folder"` there to
change where `Ctrl+S` saves. Recording settings go in the same file:
`"video_dir"`, `"video_fps"` (default 30), `"video_format"` (`"mp4"` or
`"webm"`), `"video_cursor"` (`false` hides the pointer) and
`"video_countdown"` (seconds, `0` to start at once).

## How it works / good to know

* **Capture** goes through the XDG desktop portal
  (`org.freedesktop.portal.Screenshot`), the only supported way to grab the
  screen on GNOME Wayland. That is why GNOME shows its brief screen flash on
  each capture. Without a portal, `grim`, `gnome-screenshot`, `spectacle`,
  `scrot` or `maim` are used if installed.
* **Permission:** the portal only captures silently for apps the user has
  approved, and GNOME only shows its approval prompt to the app that owns the
  focused window. A screenshot tool has no window when the hotkey is pressed,
  so the first run opens a small setup window to ask from. The portal also
  names apps after their systemd scope, which differs between a shortcut, the
  app grid and a terminal; LinShot moves itself into a scope named after its
  app id at startup so the approval is found again however it was launched.
* **Print Screen** cannot be grabbed by an app on Wayland, so the installer
  registers a GNOME custom shortcut and takes the key off GNOME's built-in
  screenshot UI (restored by `uninstall.sh`). `Shift+Print` and `Alt+Print`
  keep their GNOME behaviour. On other desktops bind the key to
  `~/.local/bin/linshot` yourself.
* **Clipboard:** on Wayland a copied image lives in the app that copied it.
  On GNOME the compositor takes its own copy immediately, so LinShot exits a
  few seconds after you copy. On other desktops it stays running invisibly (no
  window) until another app takes over the clipboard. Pressing Print Screen
  meanwhile reuses that process.
* **Recording** uses the ScreenCast portal, which shares a whole monitor as a
  PipeWire stream; LinShot crops your area out of it and encodes with
  GStreamer. The area cannot change size while recording, because a video
  file has one fixed frame size. An app cannot draw on the live screen under
  Wayland either, so there is no frame around the recorded area; GNOME's
  screen-sharing indicator in the top bar shows that it is running.
* **Window capture** (click a window to grab just it) is not offered: Wayland
  does not tell applications where other windows are.
* Blur and pixelate always work from the original capture and are baked into
  the exported pixels; nothing hidden survives in the saved file.
* Multiple monitors each get their own overlay sharing one coordinate space.
  This path is covered by automated tests but has only been run on a
  single-monitor machine.

## Development

```
linshot/
  app.py        GTK 4 application, overlay windows, clipboard, saving
  record.py     screen recording: ScreenCast portal, GStreamer pipeline, trim
  recui.py      recording control window and review / trim window
  session.py    selection + editor state machine and all drawing (no GTK)
  items.py      annotation objects (box, arrow, text, blur, …)
  effects.py    blur / pixelate
  capture.py    portal capture and fallbacks
  hotkey.py     GNOME Print Screen binding
  draw.py       cairo helpers and the icon set
tests/
  test_session.py   behaviour tests, headless:  python3 tests/test_session.py
  test_capture.py   portal identity rules:      python3 tests/test_capture.py
  test_record.py    recorder with a synthetic video source (crop, overlay,
                    pause, stop, trim):         python3 tests/test_record.py
  render_demo.py    renders a scripted session to PNGs for visual review
```

After copying, a LinShot process can still be running in the background for
a moment (it owns the clipboard). While developing, run
`pkill -f "python3 -m linshot"` so the next launch picks up your changes.

`packaging/build-deb.sh` builds the release package into `dist/` (needs only
`dpkg-deb`). The version comes from `linshot/__init__.py`.

`session.py` never touches GTK, so the whole editor can be driven and rendered
without a display, which is how the tests work.

## License

MIT. See [LICENSE](LICENSE).
