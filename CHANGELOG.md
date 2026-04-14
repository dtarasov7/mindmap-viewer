# Changelog

All notable changes to this project will be documented in this file.

## [1.1.0] - 2026-04-13

### Changed

- Bumped project version to `1.1.0`
- Reworked presentation mode in TUI into a hierarchical drill-down workflow with focus levels `2..5`
- Reworked web presentation mode to follow the same hierarchical navigation model as TUI

### Added

- Context-aware `n` / `p` navigation across the full selected presentation level in both TUI and web
- Presentation focus-level switching on keys `2..5` while presentation mode is active
- Active presentation-path emphasis in TUI
- Active path and subtree emphasis in web, with softer text and lines for non-active branches
- Web-side wrap-width control aligned with CLI wrapping behavior

### Notes

- `--presentation` now starts hierarchical presentation mode with focus at level `2`
- Web mode still uses right-sided layout
- TUI continues to support both `--layout right` and `--layout both`

## [1.0.0] - 2026-04-13

### Added

- Initial public release of `mindmap-viewer.py`
- Interactive TUI mindmap viewer for Markmap-style Markdown and PlantUML mindmap / WBS files
- Folding by visible depth, scrolling, fit, and presentation mode in TUI
- Built-in web viewer served directly by Python with local vendored JavaScript assets
- Local asset integrity verification for vendored browser dependencies
- English and Russian documentation, architecture diagrams, and changelog files

### Notes

- TUI supports `--layout right` and `--layout both`
- Web mode currently uses right-sided layout
