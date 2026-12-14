# Kindle delivery prototype (feature/kindle-delivery)

This is an experimental branch, not a published release. Build with
`python scripts/build_plugin.py` and install `dist/kanzi.xpi` in Zotero.
Keep a backup of the Zotero profile before testing. Do not test delivery to
important books first.

## Workflow

In Kanzi > **Send to Kindle**, search by Zotero title, tag, citekey or
collection/subcollection. Select items across searches and pick the exact PDF
or EPUB attachment. **Send selected to Kindle** emails them directly; the
original Zotero filenames are preserved. Email settings and sent-file history
are collapsed after setup. USB and website staging are no longer choices in
the manager; historical files and records remain untouched.

The configured Python environment needs `keyring`. In **Email settings**,
enter the SMTP server, port, approved sender, Kindle address and encryption.
Enter the app password separately with **Save app password in Keychain**. The
password passes through a mode-0600 temporary file removed immediately; it is
not stored in settings or process arguments.

Kanzi checks its own register before each send. Prior SMTP acceptance or a
recorded USB copy of the same Zotero attachment prevents another send; website
staging does not count as delivery. A second click while a send is running is
also skipped. A sent selection is cleared. Kanzi cannot inspect Amazon's
Kindle library: SMTP acceptance does **not** prove Amazon delivered the file.
Changing an attachment's bytes without changing its Zotero identity does not
automatically authorize resending it.

After SMTP acceptance, Kanzi tags the parent Zotero item `kindle`. Opening the
manager backfills this tag for previous SMTP records. On later imports, an
exact normalized title or filename-stem match binds new clippings to the
recorded attachment only if all clippings under that title are dated after
the send. Ambiguous or older entries remain for review; routine sends need
no manual Kindle-title entry.

For Namecheap Private Email, Kanzi defaults to `mail.privateemail.com`,
port `465`, SSL. In Private Email settings, enable SMTP under **Connect
third-party apps** and create an application password for the sender mailbox.
In Amazon **Manage Your Content and Devices > Preferences > Personal Document
Settings**, find your `@kindle.com` address and approve the Private Email
sender. Enter both addresses in Kanzi and click **Save email settings**; this
persists only non-secret fields. Then save the app password separately using
**Save app password in Keychain**. Do a single small test send
after setup and verify receipt on the Kindle before bulk delivery.

Kanzi stores the send register in `deliveries.json` in its private runtime
directory, with library ID, Zotero item key and attachment key. Manual
clipping mappings retain precedence. Different sent attachments sharing a
title or missing targets do not silently map elsewhere. If the title needs
correction, expand the relevant sent-file entry. Recheck all clippings to
reconsider existing entries.
Files keep their original Zotero attachment filenames (no Zotero keys or
timestamps in the visible file name). Kanzi stores the Zotero keys in its
delivery register instead. Files with the same name from different items are
staged in separate directories; Kanzi does not overwrite an existing Kindle
file. Previously staged files are not renamed or removed automatically.

## Known limits

- Kindle exports a display title in My Clippings, not a stable Zotero or
  Kindle document ID. Amazon may change the title during conversion. No
  automatic destination guarantee is possible *before* verifying that title.
- The website route is a handoff, not an API integration. SMTP needs an
  Amazon-approved sender and may be blocked by mail-provider attachment limits.
- Citekey searching relies on Kanzi's latest Zotero index; run an import to
  refresh it after changing Better BibTeX citekeys.
- Delivery records are local to this Zotero profile. Back up `deliveries.json`
  with your Kanzi runtime state.
- No automatic Kindle detection, file-format conversion for USB, or tracking
  delivery acknowledgements is implemented. Manual testing in Zotero and on
  a physical Kindle is required before merging.
