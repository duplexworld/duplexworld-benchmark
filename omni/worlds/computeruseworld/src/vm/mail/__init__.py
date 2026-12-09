# ComputerUseWorld mail backend package (uploaded to the VM as cuw_mail): server, stores, seeds, bridge
"""The mail backend for the ``thunderbird`` app.

In plain words: the VM gets its own tiny post office. Dovecot's IMAP program keeps the user's mailbox in a Maildir,
a small Python SMTP server takes outgoing mail (keeping a copy of everything sent, for the checker, and dropping a
copy into the user's own inbox when they mail themselves), and a Thunderbird add-on (``addon/``, the CUW Bridge)
lets the world's tools act inside the running Thunderbird, so every change shows on screen.

Modules (all stdlib only, Python 3.8+, so they run under the VM's /usr/bin/python3 and on the host):

- ``message`` build RFC 5322 messages from seed entries, prepare raw.eml files, summarize a raw message
- ``maildir`` the server-side mailbox (Maildir++): create folders, deliver, list, read flags, keywords, ids
- ``mboxstore`` Thunderbird's Local Folders (mbox files with X-Mozilla-Status), written while Thunderbird is closed
- ``mailserver`` the SMTP sink and the IMAP listener that runs Dovecot's ``imap`` pre-authenticated per connection
- ``profile`` write a Thunderbird profile for the seeded account, install the bridge add-on, edit prefs.js
- ``seed`` the scenario mail seed (``data/scenarios/<id>/mail/seed.json``): check, bundle, ids, apply
- ``tbproc`` find and close this user's Thunderbird
- ``bridge`` the client for the add-on's 127.0.0.1 command socket inside Thunderbird
- ``build_xpi`` zip ``addon/`` into ``cuw-bridge.xpi``

In the VM this folder is uploaded as ``/home/user/.cuw/cuw_mail/`` next to ``cuw_app_ops/``; the setup step is
``cd /home/user/.cuw && python3 -m cuw_mail.seed <bundle.json>`` (``seed.py``). ``dev/`` is test kit only.
"""

VERSION = "cuw-mail-1.1"
