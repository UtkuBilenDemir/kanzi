# Kanzi 0.7.3

Fix parsing Kindle clippings whose detail line says `Your Highlight on Location ...` (also notes and bookmarks in this format). Previously these entries were classified as `unknown` and excluded from import, even when the book matched a Zotero item.

Install `kanzi.xpi` in Zotero and restart. For clippings already present in a previous run, select **Recheck all clippings** (full re-import) so they are reconsidered. Review the pending additions before applying them. Individual highlights can still fail positioning if their text does not match the attached PDF or EPUB.
