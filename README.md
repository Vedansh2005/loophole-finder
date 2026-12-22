# Loophole Finder

Paste any set of rules and see where they break. It works on offer letters, employee handbooks, insurance policies, refund policies, government schemes, expense rules and service contracts.

An AI turns the text into logic. A solver ([Z3](https://github.com/Z3Prover/z3)) then searches that logic for cases where the rules go wrong. Every finding comes with a worked example, the clauses behind it and a way to close it.

You choose whose side to read from. An employee sees what the offer letter can do to them. The employer switches the view and sees how staff could get around the same rules.

## Reading the screen

Your document is the white sheet. Every loophole is a hole punched in its margin, and a bigger hole is a bigger problem. Click one to see the two cases side by side, the exact words that cause it and how to fix it.

| Page | Use it to |
|---|---|
| The holes | See what is wrong, sorted by whether it hurts or helps you |
| Try my case | Enter your own situation and see what the rules give you |
| Full document | Read the text with the weak spots marked |
| Is this right? | Answer a few questions to check the app read the document correctly |
| Change a rule | Try a new version of a rule and see which holes close |

## Run it

Double-click `start.bat`. The first run installs what it needs, then the app opens in your browser at http://127.0.0.1:8765.

On any other system:

```
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -X utf8 -m loophole
```

The six examples work straight away, offline. For your own document there are two ways to get the logic:

1. **With no key.** The app gives you a prompt to paste into Claude or another AI chat. Paste the reply back and the solver does the rest.
2. **In one click.** Connect the app to the Anthropic API, then restart it:

   ```
   ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
   ```

   This sends the document to Anthropic and uses your API credit. It also adds a second blind reading, a check of each finding against the text, and drafted fixes that the solver tests.

## What it finds

| Finding | Example from the samples |
|---|---|
| Contradiction | The offer letter says 90 days' notice, the handbook says 60 |
| Gap | A certificate is needed above 2 days and not needed below 2 days. Exactly 2 days is not covered |
| Cliff edge | Earn ₹1 over ₹8,00,000 and lose a ₹30,000 grant |
| Backwards | 100 km pays ₹1,200, 101 km pays ₹808 |
| Splitting | One purchase needs approval. The same purchase in two bills does not |
| Lockout | The other side can act so late that no reply of yours can meet the deadline |
| Unchecked claim | A benefit that turns on a statement nobody verifies |
| Unequal terms | They can leave with 7 days' notice, you need 30 |
| Empty promise, dead clause, no effect | A benefit nobody can ever get, or a clause that changes nothing |

It also marks wording to watch, such as "at its sole discretion" or "may change at any time". Those come from reading the words, not from the solver, and are listed separately.

## Is the logic right?

A loophole is only real if the logic says what the document says. This is the hard part, and the app tests it in several ways:

- **Quotes.** Every rule must quote its clause word for word, and every number in the rule must be in the text.
- **Coverage.** Every clause must be used, or listed with the reason it was left out.
- **Test cases.** The app makes every small mistake it can think of in the rules: `>` for `≥`, a number off by one, a missing condition. It then picks a short list of cases in which each of those mistakes would change an answer. Confirm them on the “Is this right?” page, and none of those mistakes can be hiding.
- **Second reading.** Another AI translates the document without seeing the first version. The solver finds every case where the two disagree.
- **Replay.** Each example the solver finds is run again by separate, plain Python code. If the result differs, the finding is dropped.

If the solver runs out of time on any of this, the app says what it could not settle. These checks catch slips. They cannot prove that a vague sentence was read the way a court would read it.

## Limits

- This is not legal advice.
- Scanned PDFs and photos have no text to read. Run OCR on them first.
- Rules must come down to numbers, yes/no facts and fixed choices. "Reasonable" and "promptly" can be flagged but not solved.
- `z3-solver` is pinned to 4.13.4.0, because Windows Smart App Control blocked the newer build.

## For developers

| File | Job |
|---|---|
| `loophole/lang.py` | The small, safe language that rules are written in |
| `loophole/logic.py` | Turns rules into Z3, and runs them in plain Python |
| `loophole/findings.py` | The searches for each kind of loophole |
| `loophole/verify.py` | Checks on the translation |
| `loophole/ai.py` | Prompts and calls to Claude |
| `loophole/text.py` | Reads files, splits clauses, flags wording |
| `loophole/server.py`, `loophole/web/` | Local server and interface |
| `loophole/samples/` | The six examples, all invented |

Run the tests with `python -m pytest`.
