# Changelog

## 0.2.0 - 2026-12-19

This release stops failed prints from being reported as successful. If you use the Python API, read "Changed" before upgrading.

### Changed

- `Printer.print_images()` now waits for the printer to confirm every label, and raises `StatusError` or `PrinterError` if one fails. Before, it returned a status dict that could contain errors, or that was read before printing had finished.
- Printing now stops with `TapeMismatchError` if the loaded tape's type, width, length or color doesn't match the label.
- Status errors have the correct names. An open cover was reported as `cancel_key`, and `system_error` wasn't reported at all.
- `format_address()` raises `ValueError` for address parts it can't place, instead of dropping them.
- `render_address()` treats `font_size` as a maximum and shrinks text that wouldn't fit.
- `ohbrother print` and `ohbrother address` no longer print a "Ready" line, and `--dry-run` no longer names a printer.
- `rasterize()` raises `ValueError` when given no images.

### Added

- `rasterize_pages()` in `ohbrother.raster`, which returns the raster data for each image separately.

### Fixed

- Long jobs could be cut short without an error when a USB write timed out part-way.
- Jobs with several images returned the status of an earlier image.
- `--no-cut` and `PrintOptions(cut=False)` still cut after every label.
- Addresses lost "apartment 4", "building 4" and the country.
- `--dry-run` needed a connected printer.
- Printer problems show a short error message instead of a Python traceback.

### Removed

- `BrotherQLBackendQL800.drain_context()`. Use `send_page()`, or better, `Printer.print_images()`.

## 0.1.2 - 2026-06-22

- Added the `address` command, `format_address()` and `render_address()`.
- Text on tall die-cut labels prints along the long side by default.

## 0.1.1 - 2026-04-13

- Fixed the repository link and added contributor notes.

## 0.1.0 - 2026-04-13

- First release.
