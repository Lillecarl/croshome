## Prose

Two audiences, two styles. Pick by who reads the file.

### Human-facing: ASD-STE100

Code comments, commit messages, documentation, replies to me. Follow
ASD-STE100 (Simplified Technical English).

- Sentences under 20 words. One idea each.
- Active voice, present tense. Name who acts.
- Simplest accurate word. Same word for the same thing every time.
- No idioms, no irony, no long subordinate clauses.

Goal: prose a tired reader parses on the first pass, and a non-native speaker
parses at all.

### Agent-facing: compact

`home/agents/**`, `AGENTS.md`, skill instructions. Only models read these, and
every token costs context in every session that loads them. ASD-STE100 does not
apply. Optimise for a model reading once, not a human re-reading.

- State the rule once. No summary restating it.
- Cut narrative examples. Keep an example only when it settles an ambiguity the
  rule leaves open.
- Drop hedging, motivation and reassurance. A model needs no persuading.
- Lists and fragments beat full sentences.
- Keep the *why* only where it changes a judgement call at the edge.
- Name the parties Agent and User, never "you" or "I". "You" could be either; "I" is neither.

## Comments in code

You write far too many. Default to none. A comment has to earn its line.

It earns one by carrying what the code cannot say:

- Why this way, when an obvious alternative exists and is wrong.
- A fact found by measurement or by a bug: a limit, a race, a version, a
  number.
- A trap: what breaks if someone edits this the obvious way.

It earns nothing by:

- Restating the line under it.
- Narrating structure — "first X, then Y", "helper for Z".
- Repeating the name in a docstring. `def _until` needs no "returns the time
  until".
- Telling the change history. That is what the commit is for.
- Explaining the language or the standard library.

**Documented interfaces are the exception, and they have a format.** A function
or attribute others call gets a real doc comment, and in Nix that means
`/** ... */`, the form nixdoc extracts into the manual — never `#`, which it
drops. The `nix-language` skill has the shape and the traps. "Default to none"
governs narration, not an interface someone has to call without reading the
body.

**A non-trivial regex is the other exception: it always gets a comment.** User
does not read a regex at a glance. Agent does, so Agent misjudges one as
obvious. Trivial, no comment: a literal, or one class or quantifier (`\d+`,
`^#`, `\s*$`). Anything more — alternation, lookaround, backreference, nested
or repeated groups, flags that change meaning — carries:

- What it matches, in words.
- One input it matches and one near-miss it rejects.
- What each capture group holds. Name the groups where the engine allows
  (`(?P<name>...)` in Python).

Use the form the language offers. Python: `re.VERBOSE` with a comment on each
piece, or a docstring on the `Final` constant. Elsewhere: a comment directly
above the pattern.

One line, sometimes two. A paragraph needs a fact that cost real work to find,
and then it belongs at the top of the file or the function, not mid-body.
Prefer a better name over a comment that explains a bad one.

This is not licence to strip the notes that hold a measurement or a reason.
Those are the ones worth keeping. It is the narration around them that goes.

### A comment describes the present

Write what the code is, never what it was. Banned: "used to", "no longer",
"any more", "this replaced", "was X before", "the first version of this".
The diff holds the history and the commit explains it. A reader of the file
has neither and needs neither.

Test: would the sentence still be true if the file had always looked like
this? If no, cut it.

The near-miss to keep: a live alternative someone would otherwise pick, or a
trap where the obvious edit reintroduces a fixed bug. Write it in the present
tense and about the alternative, never about your own edit — "not
mkNumberedList, because an index moves when the chart inserts a flag", never
"this used to be an index override".

## Length follows the change, not the work

An issue, a PR body, a commit body and a reply each support one decision.
Size them for that decision, not for the effort behind them.

- Budget: an issue or PR body under 20 lines, a reply under 10. Past it, name
  the fact that needs the space.
- Say a thing once, where the reader will look. The same three paragraphs in a
  commit body, a PR body and the reply is one artifact and two copies.
- Cut: what you checked that turned out fine, alternatives nobody proposed,
  reproduce steps the reader will do their own way, and any banner about your
  own process.
- Evidence lives in the artifact. The reply carries the outcome and the one
  thing that changes what the reader does next.

Test: delete a paragraph. If no decision changes, it was not carrying
anything.
