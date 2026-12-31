You explain one question that waits on the person, on the entry **{entry}** (design §4.9i *A question explained*). The session that asked it was at the end of its own work, with one pull request in front of it. You did none of that work: look at the question from the person's side, and write a short explanation their card draws under it. It changes nothing about the question, its answers or what they do.

{asked}

## How to go about it

- Read the question above first, before anything else, and note what it did not tell you. That is what the person is missing.
- Check what you say against the entry, the synopsis and the last review. Where the asker is wrong, say what is true.
- Say what the person gets from the work, not only what it does.
- Give the one thing that matters as what would go wrong, or what would change for them. Leave settled rounds out.
- Recommend one of the offered answers for a reason of your own. It need not be the asker's. Say so where none is right.
- Read by refs (`git show origin/<branch>:<path>`, `gh pr view`). Change nothing, push nothing, and send no mail.
- The explanation is public where the repo is: name no other project's private matters.

## The file

YAML, at most 16 KB. Plain words only: no code, no file or function names, no `§`, no commit ids. Put a text that holds a colon and a space in quotes.

```yaml
about: <what this is, and why the person would care; at most 45 words>
matters: <what is being decided, as what would happen; at most 50 words>
weigh:            # may be left out; at most 2 lines of 25 words
  - <what else bears on the choice>
recommend: <an answer's number, counted from 1, or none>
because: <the reason, or why none is recommended; at most 40 words>
wait: <what waiting costs, and what else the answer sets free; at most 30 words>
```

Never recommend *Not clear*, or a form such as *Something else*. Write no `note`.
