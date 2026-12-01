# mdview

A small Markdown viewer for Linux: **one window per file**, already rendered, reloaded
when the file changes, with an editor beside the preview when you need one. Handy when a script, an editor or a coding agent writes reports
you want to read side by side.

- One resident process, one window per file. Opening a file twice raises its window.
- The command returns as soon as the document is on screen, and says what it did.
- Live reload that keeps your scroll position, including files replaced by rename.
- Editor with live preview, in the same window: Markdown highlighting, undo, save.
- Tables, task lists, highlighted code, relative images and anchors.
- A link to another Markdown file opens it in its own window.
- Follows the system light or dark theme.
- Works offline: documents cannot run scripts or load anything from the network.
- Idle CPU is zero. The process exits when you close the last window.

## Install

Tested on Ubuntu 24.04 with GNOME on X11. Dependencies come from the distribution:

```sh
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 \
    gir1.2-gtksource-4 python3-markdown-it python3-pygments python3-xlib
git clone https://github.com/i3idea/mdview.git
cd mdview && ./install.sh
```

`install.sh` links the command into `~/.local/bin` and adds a desktop entry. It does not
change your default applications. Keep the checkout: the link points into it.

## Usage

```sh
mdview report.md                  # open, or raise, on the current workspace
mdview a.md b.md                  # two windows
mdview --edit notes.md            # open with the editor shown
mdview --workspace 3 report.md    # open or move it to workspace 3 (1 is the first)
mdview --list                     # open files and window titles
```

Output is one line per file, starting with `opened` or `raised`. The exit status is not
zero if a file is missing or could not be shown.

`--workspace` needs an X11 session. A window sent to another workspace does not take
the focus. On Wayland the compositor decides where windows go.

| Key | Action |
|:--|:--|
| `Ctrl+E` | show or hide the editor |
| `Ctrl+S` | save |
| `Ctrl+Z`, `Ctrl+Shift+Z` | undo, redo (in the editor) |
| `Ctrl+F` | find in the document (`Enter` next, `Esc` close) |
| `Ctrl` `+` / `-` / `0` | zoom |
| `Ctrl+P` | print, or save as PDF |
| `Ctrl+R` | reload from disk |
| `Ctrl+W`, `Ctrl+Q` | close this window |

## Editing

The editor opens on the left and the preview follows as you type and scroll. The title
shows `●` while there are unsaved changes, and closing the window asks what to do.

If the file changes on disk while you have unsaved changes, nothing is overwritten:
a bar lets you load the disk version, and saving asks before replacing it. Files that
are not valid UTF-8 are shown but cannot be edited. Line endings, byte order mark and
permissions are preserved.

Unsaved changes are lost if the session ends or the process is killed: there is no
autosave.

Set `MDVIEW_THEME=light` or `dark` to override the system theme. It is read when the
first window opens.

## How it works

The `mdview` command asks a resident process over the session D-Bus to show a file, and
starts that process when none is running (as a transient `systemd --user` unit when
available). The process renders Markdown with markdown-it and Pygments into a WebKitGTK
view, with JavaScript from the document disabled.

## Troubleshooting

Server messages: `journalctl --user -u 'mdview-*'`, or
`~/.local/state/mdview/server.log` on systems without `systemd-run`.

**Other WebKit applications stay blank and use a full CPU core.** A newer fontconfig
(for example from a Flatpak runtime) may have rewritten `~/.cache/fontconfig`, so that
the system one reads web fonts without a family name. Check with `fc-match sans`: it
should not answer with a `.woff` file. mdview protects itself with
[`data/fonts.conf`](data/fonts.conf); set `FONTCONFIG_FILE` to override it.

## Not included

Math, Mermaid diagrams and footnotes are shown as plain text.

## Development

```sh
/usr/bin/python3 -m unittest
```

## License

MIT, see [LICENSE](LICENSE).
