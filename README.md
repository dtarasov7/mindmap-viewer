# mindmap-viewer


[![Python](https://img.shields.io/badge/Python-3.8%2B-blue?logo=python)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.1.0-blue.svg)](CHANGELOG.md)

## Screenshots
![mindmap-viewer screenshot 1](images/mindmap-viewer1.png)
![mindmap-viewer screenshot 2](images/mindmap-viewer2.png)

`mindmap-viewer` is a local viewer for mindmaps in:

- Markmap-style Markdown bullet format (`.mm`)
- PlantUML mindmap / WBS format (`@startmindmap`, `@startwbs`)

The TUI renderer is fully local and implemented in Python. The project also includes a built-in web viewer served by Python itself, without nginx or external services.

## Features

- Interactive terminal rendering with a mindmap-like 2D layout
- Built-in browser viewer served by the Python process
- Support for both one-sided and two-sided layouts
- Folding by visible depth with keys `2`, `3`, `4`, `5`
- Reset to fully expanded view with `0` or `Esc`
- Hierarchical presentation mode in TUI and web
- Horizontal and vertical scrolling when the map does not fit
- Configurable text wrapping width for regular nodes and the root node
- Hotkeys supported in both English and Russian keyboard layouts

## Requirements

- Python 3
- A real terminal for interactive mode
- UTF-8 encoded input files

The script uses only the Python standard library.

## Usage

```bash
python3 mindmap-viewer.py path/to/file.mm
python3 mindmap-viewer.py path/to/file.puml
```

Print a static text rendering and exit:

```bash
python3 mindmap-viewer.py path/to/file.mm --dump
```

Start the graphical web viewer via the built-in HTTP server:

```bash
python3 mindmap-viewer.py path/to/file.mm --web
python3 mindmap-viewer.py path/to/file.puml --web --host 0.0.0.0 --port 8080
python3 mindmap-viewer.py path/to/file.mm --web --presentation
python3 mindmap-viewer.py path/to/file.mm --web --max-text-width 20 --root-text-width 12
```

## Command-line Options

```bash
python3 mindmap-viewer.py FILE [--dump] [--web] [--presentation] [--host HOST] [--port PORT] [--max-text-width N] [--root-text-width N] [--layout right|both]
```

- `--dump`
  Print the current rendered scene as plain text and exit.
- `--web`
  Start the built-in HTTP server and open the same mindmap in a browser as an interactive SVG scene.
- `--presentation`
  Start immediately in hierarchical presentation mode with focus at level `2`.
- `--host HOST`
  Host / interface for `--web`. Default: `127.0.0.1`.
- `--port PORT`
  TCP port for `--web`. Default: `8000`.
- `--max-text-width N`
  Maximum wrapped width for non-root nodes. Default: `28`.
- `--root-text-width N`
  Maximum wrapped width for the central root topic. Default: `36`.
- `--layout right|both`
  Layout mode:
  - `right`: all branches go to the right of the root
  - `both`: the first half of second-level branches is placed on the right, the second half on the left
  - TUI supports both modes, web currently always uses `right`

## Interactive Controls

### Navigation

- `Up` / `Down` / `Left` / `Right`
- `h` `j` `k` `l`
- Russian layout equivalents: `р` `о` `л` `д`
- `PgUp` / `PgDn`
- `g` / `п` to jump to the top
- `G` / `П` to jump to the bottom

### View Modes

- `2`, `3`, `4`, `5`
  In normal mode: show nodes up to the selected depth.
  In presentation mode: change the presentation focus level to `2..5`.
- `0` or `Esc`
  Expand all levels and exit presentation mode.
- `m` / `ь`
  Toggle presentation mode.
- `n` / `т`
  Next node of the current presentation level in tree order.
- `p` / `з`
  Previous node of the current presentation level in tree order.

### Layout / View

- `+` / `=`
  Increase horizontal branch spacing.
- `-`
  Decrease horizontal branch spacing.
- `f` / `а`
  Fit the current scene and re-center it.
- `q` / `й`
  Quit.

## Two-sided Layout

When `--layout both` is enabled in TUI:

- the first half of second-level branches is rendered on the right
- the second half is rendered on the left
- ordering follows a clockwise traversal
- the first branch is at the upper-right
- the last branch is at the upper-left

## Supported Input

### Markmap

Supported:

- plain bullet trees
- fenced markdown blocks
- nested bullet hierarchy

### PlantUML

Supported:

- `@startmindmap`
- `@startwbs`
- outline nodes written as `*`, `**`, `***`, ...

For PlantUML mindmaps, inline `\n` inside node text is converted to line breaks in the TUI.

## Notes

- The TUI renderer is designed to feel closer to a browser-style mindmap than a plain indented outline, but it is still a terminal renderer.
- In TUI presentation mode, the active presentation path is emphasized with bold text.
- `--dump` is useful for quick validation without entering curses mode.
- `--web` does not need curses and does not rely on nginx: Python serves the HTML, JavaScript, and parsed tree JSON directly.
- The web viewer vendors its browser-side JavaScript dependencies locally, so it can work in isolated environments without internet access.
- In web mode, the `Wrap Width` setting starts from `--max-text-width` and affects only non-root nodes.
- In web mode, the central topic width stays tied to `--root-text-width`.
- In web presentation mode, text and lines outside the active presentation path and subtree are rendered more softly.

## Author

**Tarasov Dmitry**
- Email: dtarasov7@gmail.com

## Attribution
Parts of this code were generated with assistance
