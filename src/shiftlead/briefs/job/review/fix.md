## What this pull request is

This pull request is **an audit's wording fix** (design §4.9c *An audit may fix the docs itself*, *What the review stage reads*): it has no entry and no *Done when*. An audit found documents that say less than, or other than, what the code already does, and changed their wording to match; nothing else belongs in it.

Read each changed sentence against the code at the pull request's head. End `ship` where every one says what the code does. End `changes-wanted` naming each sentence that says what the code does not; and name as **a finding the code must answer** each sentence that would change what the code should do, since whether a sentence catches the text up with the code or changes what the code should do is yours to say. The rework takes such a sentence out of this pull request and files its finding as an entry of its own.
