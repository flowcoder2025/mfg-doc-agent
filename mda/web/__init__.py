"""Web screens (plan 5.12, ``docs/WEB.md``): login, the inbox and uploads, the review screen
with its forms, page images, the inbound CSV export (its rows: ``mda.exports``).

* ``views``: the request handlers. They read through ``mda.screens`` and write only through
  ``mda.review_writes``, ``mda.ledger`` and ``mda.jobs``.
* ``middleware``: the content security policy, and 400 for a form that cannot be read.
* ``uploads``, ``logs``: where a large upload waits, and the log of a 500.
* ``templates/``, ``assets/``: the HTML, one style sheet and one script.
"""
