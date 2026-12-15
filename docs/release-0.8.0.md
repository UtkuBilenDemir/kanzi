# Kanzi 0.8.0

Send selected Zotero PDF and EPUB attachments to Kindle by email from the
**Send to Kindle** tab. Search across titles, tags, citekeys and collections,
keep selections across searches, and choose the exact attachment. Sent parent
items receive the `kindle` tag.

The sending menu now has **email only**. SMTP settings and deduplicated
send history are tucked away until needed. Existing USB and website staging
records/files are preserved, but those routes are no longer in the menu.

Kanzi skips repeat sends of an attachment already recorded as SMTP-accepted
(or copied by the earlier USB route), and blocks overlapping clicks. It
matches later clippings to the sent attachment only when a new title match
is unambiguous; other titles remain for review.

## Set up email

Enter SMTP server, port, approved sender address, Kindle `@kindle.com` address,
and SSL/STARTTLS under **Email settings**. Install Python `keyring` in the
interpreter configured in Kanzi and use **Save app password in Keychain**.
Namecheap Private Email defaults to `mail.privateemail.com`, port 465, SSL;
enable SMTP and create an application password in Private Email settings.
Approve the sender under Amazon Personal Document Settings.

**Limitations:** SMTP acceptance is not Amazon delivery confirmation. Kanzi
can check only its own local send history, not Amazon's Kindle library; files
sent outside Kanzi are unknown to it. The Keychain setup was exercised on
macOS; other OS keyring backends have not been verified for this release.

## Upgrade

Install `kanzi.xpi` through Zotero's Plugins screen and restart Zotero.
Existing mappings, delivery history and previously staged files remain
untouched.
