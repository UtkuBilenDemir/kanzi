# Kanzi Zotero Plugin

This is a hybrid Zotero plugin wrapper around the current Python importer. Zotero owns the user interface and writes native annotations through Zotero APIs; the Python project still performs parsing, matching, planning, EPUB positioning, and PDF positioning.

## Use

1. Install `kanzi.xpi` in Zotero through `Tools > Plugins`.
2. Open `Tools > Kanzi...`.
3. Choose Update, Retry unresolved, or Recheck all, then select the cumulative Kindle `My Clippings.txt`.
4. Review every proposed annotation, maintenance, deletion, relation, and link operation.
5. Apply the selected operations and inspect the Results summary.

The XPI contains the importer Python source. On startup it extracts that source into the Zotero profile, where it keeps private mappings and generated audit artifacts. Python 3.11 or newer must be installed on the host; PDF positioning also requires Poppler (`pdftotext`, `pdftohtml`, and `pdfinfo`) and optionally uses `qpdf` for encrypted files. The plugin uses `match-overrides.json` there as the persistent source of title mappings and ignored titles.

The **Send to Kindle** tab sends selected PDFs/EPUBs by SMTP using an app password in the OS keyring (`keyring` must be installed in the configured Python). It skips attachments already present in its local SMTP acceptance history; it cannot check Amazon's Kindle library or guarantee delivery. See the [main README](../README.md#send-to-kindle-by-email) for setup and limitations.

## Build XPI

From the repository root:

```sh
python scripts/build_plugin.py
```

The output is `dist/kanzi.xpi`.

The plugin manifest targets Zotero `6.999` through `10.0.*`.
