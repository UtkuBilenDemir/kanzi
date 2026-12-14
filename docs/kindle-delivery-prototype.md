# Kindle delivery prototype (feature/kindle-delivery)

This is an experimental branch, not a published release. Build with
`python scripts/build_plugin.py` and install `dist/kanzi.xpi` in Zotero.
Keep a backup of the Zotero profile before testing. Do not test delivery to
important books first.

## Workflow

In Kanzi > **Send to Kindle**, search for a Zotero item by title, tag or
citekey, and/or filter by collection/subcollection name or path. Searching an
ancestor collection includes items in its subcollections. Tick the desired
items; they remain in **Selected items** when you search again. Choose one
attached PDF/EPUB per item using inline radio buttons and select a delivery
method using inline radio buttons:

- **USB:** enter the mounted Kindle root path in the tab. Kanzi copies PDFs into its
  `documents` folder without overwriting. EPUB is deliberately refused for
  USB: use the Amazon conversion routes for EPUB.
- **Website:** Kanzi stages selected PDFs/EPUBs in its runtime
  `send-to-kindle/` folder. Click **Reveal file for upload** for each prepared
  file and **Open Amazon Send to Kindle**, then upload it yourself. This is a
  handoff, **not** a website upload or delivery confirmation; Kanzi cannot
  observe the result.
- **SMTP:** provide SMTP server, port, approved sender address, Kindle email
  address, and SSL or STARTTLS. The host Python environment needs `keyring`
  installed. Enter the application password in Kanzi and click **Save app
  password in Keychain**. Kanzi transfers it through a temporary mode-0600
  file removed immediately, without putting the secret in settings or on
  the process command line.
  An SMTP acceptance receipt is required before Kanzi records the delivery.
  SMTP acceptance is **not** proof that Amazon delivered the book.
  SMTP reads the original Zotero attachment directly. It does not create a
  second staged file and is not blocked by copies from the website route.
  Before sending, Kanzi checks its local delivery register for the same
  library, Zotero item, and attachment. SMTP acceptance or USB-copy records
  block subsequent sends of that attachment, including repeated clicks and
  sends from another manager window. A website-staged file is not treated as
  delivered. Kanzi cannot query the contents of an Amazon Kindle account or
  verify that an accepted email arrived in the Kindle library; it only knows
  what this Kanzi installation recorded. An accepted send is not repeated
  automatically even if the attachment file is later changed.
  Kanzi tags the parent Zotero item `kindle` after SMTP acceptance; opening the
  manager also backfills this tag for earlier recorded SMTP sends. Website
  staging is not tagged as delivered.
  On later imports, Kanzi binds a clipping title to the sent attachment only
  when it exactly matches the normalized Zotero title or filename stem and
  every clipping under that title is dated after the send. Duplicate sends of
  the same attachment are safe; different attachments sharing a Kindle title
  remain unresolved for review. No title entry is required for routine sends.
  Email is the default route in the manager. Email configuration, other
  transfer methods, past website-staged copies, and sent-file history are
  collapsed unless needed. Sent-file history deduplicates earlier repeats
  without deleting the original delivery records.

For Namecheap Private Email, Kanzi defaults to `mail.privateemail.com`,
port `465`, SSL. In Private Email settings, enable SMTP under **Connect
third-party apps** and create an application password for the sender mailbox.
In Amazon **Manage Your Content and Devices > Preferences > Personal Document
Settings**, find your `@kindle.com` address and approve the Private Email
sender. Enter both addresses in Kanzi and click **Save email settings**; this
persists only non-secret fields. Then save the app password separately using
**Save app password in Keychain**. Do a single small test send
after setup and verify receipt on the Kindle before bulk delivery.

After delivery, inspect `My Clippings.txt` and paste the **exact Kindle
title** beside the pending record. Nothing is mapped until confirmation.
Kanzi stores confirmed titles in `deliveries.json` in its private runtime
directory, with library ID, Zotero item key and attachment key. When importing,
confirmed records override fuzzy matching and select that attachment. Manual
mapping takes precedence; a conflicting manual mapping blocks confirmation.
Duplicate confirmed titles or missing targets cannot silently match another
item. A failed text-position match on a registered delivery is not retried on
another attachment. Recheck all clippings to reconsider existing entries.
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
