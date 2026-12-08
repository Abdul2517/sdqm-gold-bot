This folder holds the only two things that can unlock Version A and demo trading. Nothing in the code writes to it.

version_a_confirmed.json  - one entry per open item you or your mentor have CONFIRMED, for example:
  {"U10": {"answer": "what Domain Break is, in your words", "confirmed_by": "Abdul Wahab", "date": "2026-11-20"}}
  An entry only counts if it has both "answer" and "confirmed_by". Version A also needs a coded implementation of each
  confirmed rule before it can run, so confirming an item does not by itself make Version A trade.

approvals.json            - your explicit approval of demo execution per version, for example:
  {"B2": true}     Version B2 (experimental, 2.2R fallback target). {"B": true} approves Version B. Only the JSON value true counts. Anything else means "not approved".
  Leave it as {} to keep every order blocked (the default).

  {"smoke_test": true}   unlocks ONLY the command `python -m sdqm smoke-test` (one tiny demo trade, closed again, flagged as a test).
                         It does not approve Version A or B and `trade` stays refused. Set it back to {} when you are done.
