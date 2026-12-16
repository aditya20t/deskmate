# Deskmate

A study desk that runs on your own computer, on top of your own Markdown plan and flashcards, with Buddy, an AI tutor that runs on your own Claude Code or Codex.

![Today: the day's plan, reviews due and the next item in each plan](docs/screenshots/today.png)

Deskmate opens on what to do today, runs your flashcard reviews, and writes the results back to your files.
Your plan and cards stay plain Markdown, so you, Claude Code and Codex can all keep editing them.
Deskmate itself has no account, no server to host and no database: everything lives in one folder you choose.

- **Today**: your plan for the day, made with Buddy to fit the time you have, due reviews, and the next item in each plan.
- **Buddy**: chat to learn, get quizzed or plan. It adds review cards as you go, plans series of lessons, and sets up practice interviews.
- **Review**: spaced-repetition flashcards, answered by typing or speaking, with an optional check of your answer by Buddy, and fixed on the spot when a card is wrong.
- **AI interviewer**: timed concept, coding, system design and research interviews that follow up on your answers, ending with a score, how each topic went and what to fix.
- **Papers**: paste an arXiv or OpenReview link, or a PDF, and Buddy walks you through it with the paper's real figures.
- **Progress**: a map of your skills across your whole plan, with what to practise next, plus an activity calendar, your review deck, interview scores, and your LeetCode, Codeforces and AtCoder profiles.

| Buddy | Review |
| --- | --- |
| ![A chat with Buddy, with math, code and review cards it added](docs/screenshots/tutor.png) | ![A flashcard with the answer checked by Buddy, and when it comes back after each grade](docs/screenshots/review.png) |
| **Papers** | **Progress** |
| ![A paper walk-through with one of its figures](docs/screenshots/papers.png) | ![Progress: your streak and reviews, and what to practise next from your skill map](docs/screenshots/progress.png) |

It has a dark theme and works on a phone too.

<p align="center">
  <img src="docs/screenshots/today-dark.png" alt="Today in the dark theme" width="62%">
  &nbsp;
  <img src="docs/screenshots/tutor-phone.png" alt="A chat with Buddy on a phone" width="19%">
</p>

## Get started

You need:

- macOS or Linux.
- [uv](https://docs.astral.sh/uv/) and Node.js 20.19 or newer.
- [Claude Code](https://code.claude.com/docs/en/setup) or [Codex](https://developers.openai.com/codex/cli), installed and signed in to your own plan.

```sh
git clone https://github.com/aditya20t/deskmate.git
cd deskmate
cd web && npm install && npm run build && cd ..
uv run deskmate ~/study
```

Give it the folder you study in.
A new or empty folder gets a sample plan and deck.
A folder that already has notes gets only the app's settings and an empty deck, and none of your files are changed.
The app remembers the folder, so next time `uv run deskmate` is enough.

## Claude Code or Codex

The bottom of Today shows which AI apps are installed and signed in.
With one, Buddy runs on that.
With both, you choose there, and you can switch at any time.
A chat carries on in the other app with everything said so far, and the review answer check moves with it.

Buddy works the same on both: the same teaching, the same study tools, and the same rule that it changes a file only after you approve.
In your settings, `model` picks the Claude Code model and `codex_model` the Codex one; by default each app uses its own setting.

## Your study folder

Everything lives in the study folder:

- Your own Markdown files: plans, notes, the review deck, a journal.
- `.deskmate/config.toml`: the settings, with paths relative to the study folder.
- `.deskmate/chats`, `.deskmate/reviews.jsonl`, `.deskmate/skills.jsonl`: chats, review history and how Buddy's checks went, readable only by you.
- `papers/`: papers you add, each with its PDF and text.

In the settings:

- `[deck]` points to your flashcard file.
- Each `[[lanes]]` entry points to a Markdown file with `- [ ]` items, such as a course roadmap or a problem list.
  A lane with `read_only = true` is shown but never changed, which suits files another agent maintains.
- Each `[[phases]]` entry names a stretch of time, such as a two-week cycle, and shows the days left.
- `[buddy]` adds files outside the folder Buddy may read, a model, and your own rules.
  Settings from before Buddy had its name say `[tutor]`, which still works.
  Its `about_me` lists notes about you (goals, background, how you learn, what's shaky).
  Buddy and the interviewer read them, and your last journal entry, at the start of every chat, so they teach you rather than anyone.
- `[profiles]` holds your public LeetCode, Codeforces and AtCoder usernames, for the Progress page.
  You can also add them on Progress, or ask Buddy to, and each one is looked up on its site before it is saved.
- `[activity]` names a journal folder and daily logs, so those days count as study.
- `[papers]` names the papers folder and the research interests that seed suggestions.

Edits show up when you refresh the page.

Cards look like this:

```markdown
### C0001 | math | least squares
Q: When is AᵀA invertible?
A: Exactly when A has independent columns.
Due: 2026-01-31
```

The last line says when the card comes back:

- `Due: 2026-01-31` on that day.
- `Due: after A3` once plan item or unit A3 is done, for a card on something you haven't studied yet.
  Name the item by its code, such as `C1-K2`, or a unit by the code its heading starts with, such as `A3` for `### A3. Least squares`, or by its title.
  A unit is done when all its items are ticked.
- `Due: retired` never.

In Review you say how you did: missed it, partly, or got it.
If Buddy checked your answer, the button that matches its verdict is marked.
Each card then comes back just before you would likely forget it, by the [FSRS](https://github.com/open-spaced-repetition/py-fsrs) memory model, and each button shows when that would be.
A card you missed last time shows the answer you gave then, under the right one.

Press Edit on a card, or E, to fix its topic, question or answer, split it into two cards, retire it or delete it.
Its schedule stays as it was.

Decks from older versions of Deskmate, with lines like `Box: 2 | Due: 2026-01-31`, still work.
The first rating in Deskmate rewrites the line, starting the card as remembered for as long as its box used to wait.

## Buddy

Buddy is your tutor.
It runs in your study folder, on the Claude Code or Codex installed on your computer.
Claude Code takes your own teaching rules from a `CLAUDE.md` there, and Codex from an `AGENTS.md`, or the `CLAUDE.md` when there is none.
Codex also follows your global `~/.codex/AGENTS.md`, as it does in every Codex session.
Buddy knows where you are in your plan, reads the files your settings point to, and searches the web.
It has no terminal, and it changes a file only after you see the exact change and press Save change.
Read-only lanes, the app's own files and anything outside your study folder are never changed.

While you chat, it can act for you:

- Add review cards for what you just learned, or got wrong: a card from a mistake asks so the same confusion comes up again.
  They show in the chat, where you can remove any, and their first review is the next day.
  A card on something you haven't studied yet waits for the plan item that teaches it.
- Set up a practice interview, which then waits on Today until you start it.
- Plan a series of lessons on a topic and, once you approve, save it to your lessons file.
  Today shows the next lesson, and Buddy ticks each one off as you finish it.
- Save a paper and show you its figures and tables, cropped from the real pages.
- Save your coding profiles when you give it your usernames.

Chats you had with Claude Code itself in the study folder show up under "From Claude Code".
They stay as they were, and you can carry one on in a new chat.

## Your day

Today opens with the last seven days at a glance and, until you have one, a button to plan the day with Buddy.
Buddy says where you stand, asks once what got in the way if you missed days, and asks how much time you have and when you will start.
Then it makes a plan that fits that time, carries over what matters most from the last plan, and says what it dropped, so missed work never piles up.
If the same thing keeps slipping, it names the pattern, suggests one change, and once you agree, proposes adding it to your profile notes.

The plan shows at the top of Today, and its next item has the one green button on the page: Start review, Start, or Continue when you have already started it.
Start opens a chat with Buddy for that item, and Continue opens the same chat again.
Plan items and reviews tick themselves as the work gets done; you tick other tasks yourself, or tell Buddy you finished them.
A plan can include the next of your lessons.

Below the plan, Up next shows the next item in each lane.
Once today has a plan, each lane folds to one line, and opening it shows the item's links, progress and buttons.
Each item has one chat: Study this on a lane and Start on the plan open the same one, and the button says Continue once it exists.
Chats started from a button are named after what they are for, such as the item, so the chat list stays easy to scan.

Above the message box in every study chat are two buttons:

- **Update today's plan** adds or changes what you agreed in the chat, keeping the rest of the plan.
- **Wrap up and save** ends the session: review cards, a journal entry, your next step and ticks on today's plan.

A study chat left without a wrap-up shows on Today under "Not wrapped up yet", once it has been quiet for an hour, with Wrap up and Skip.
A session from an earlier day is saved under that day.
Typing `/wrap` counts as a wrap-up too.

From two days before each cycle in your settings ends, until six days after, Today offers a look-back with Buddy.
It opens with the cycle in numbers: study days and the longest gap, day plans kept, reviews and interview scores.
Then it asks what helped and what got in the way, proposes the next cycle's pace from the days you actually studied, and saves it to your progress file and profile notes once you approve.

A day counts as studied when you review, chat, write notes, log in your daily log or practise on your coding profiles.
Planning the day, and the opening message the app writes when you press a button, don't count on their own.
Plans are kept in `.deskmate/days/`, one file a day.

## AI interviewer

Pick a kind, an optional focus and 15 to 60 minutes.
Before you start, choose how you get feedback: like the real thing, with all of it at the end, or coached, with a line on each answer.

The interviewer plans its topics and keeps to the clock, and you see how far through them you are.
It asks one question at a time and follows up the way a good interviewer does: deeper after a good answer, for the specifics after a vague one, and with a question that tests a wrong one.
Say you don't know, and it asks an easier version to find what you do know, then moves on.
Ask for a hint, and you get a small one, which counts in the result.

At the end you get a score out of 10, how each topic went, what went well, what to fix, and review cards for the gaps, built on what you actually said.
The cards show on the report, where you can remove any.
Go over it with Buddy, which takes your gaps one at a time, and when you plan a day, Buddy knows which topics were weak.

Answer by voice or by typing.
Your words appear as you speak: each phrase is written down at its pause by [whisper.cpp](https://github.com/ggml-org/whisper.cpp) on your own computer, and nothing is uploaded.
The first time, it downloads the speech model, about 470 MB, or a 140 MB one on computers with less than 8 GB of memory.
You see your pace in words a minute and how many filler words you used, and so does the interviewer.

Turn on Read the questions aloud, and the interviewer speaks each question as it writes it, in a natural voice from [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) that also runs on your computer.
While you listen, the interviewer writes each reply twice: for the screen, with its formulas and code, and as it would say it across the table, which is what you hear.
So $\frac{\partial p_i}{\partial z_j}$ on the screen is "the derivative of p i with respect to z j" out loud, and a code block is described rather than read.
The voice downloads once, about 120 MB, from Hugging Face or GitHub, whichever is faster; Intel Macs, which Kokoro's runtime doesn't support, use the browser's voice instead.

Turn on Talk hands-free for a conversation: the mic opens when it's your turn, and once you pause, your answer is sent after a short countdown you can stop.
Speak over the interviewer, and it stops talking and listens, as it would in the room.
Both speech models are let go after ten minutes without use, so they don't hold on to memory between sessions.

## Skills

Progress shows your plan as a map: every item of each lane as a tile, in the plan's order, coloured by how well you know it.
A skill is one idea you can be checked on, such as "KV cache", and three things check it:

- your review cards, whose topic is the skill they check;
- the AI interviewer's notes on each topic;
- Buddy, which notes how each of your answers went whenever it checks your understanding in a chat.

Each skill is solid, fading, shaky, a gap, or not tested yet.
Fading means you got it right, but long enough ago that you have likely started to forget it, by the [FSRS](https://github.com/open-spaced-repetition/py-fsrs) memory model.
A tile shows its weakest skill, so a tile marked Done but Not tested is an item you finished and never checked.
Open a tile to see its skills, how many checks each rests on, and the evidence behind it, with links to the chat or interview it came from.

A skill named like a plan item belongs to that item.
Any other skill belongs to the item it was checked for: in a chat started for the item, on a card added there, or in an interview set up from it.
Skills that belong to no item show under Outside your plan, by subject.
Groups of your plan you haven't started fold into one line.

Next up picks your three weakest skills, or items you finished but never checked, and Practise them opens a chat where Buddy asks a fresh question on each, never a card's own wording.
After each answer it notes how it went, teaches what was missing, and checks once more, so the map changes as you practise.
This week shows which skills got solid, started fading or turned out weak.
Buddy sees the map too, so it brings back weak skills and names skills the same way each time.

## Papers

Add a paper by its arXiv or OpenReview link, a link to a PDF, or a PDF from your computer.
Buddy gives you the gist with the main figure, then goes through it step by step, asking you a question after each step, so you get the important parts without reading every page.
Numbers it quotes come with their page.

The Papers page also searches arXiv, lists today's trending papers, and shows new papers on the interests in your settings.

## Privacy and safety

- The server only listens on your own computer, and other websites can't use it.
- The app checks whether Claude Code and Codex are installed and signed in.
  You sign in inside those apps, and Deskmate never sees your password or tokens.
- Chats with Buddy and answer checks use your Claude or ChatGPT plan's usage limits, like any other Claude Code or Codex session.
- Buddy gets no terminal on either app.
  On Codex it runs with a read-only sandbox, and without your own MCP servers, plugins or apps; it reads and changes files only through Deskmate, which asks you first.
- Speech never leaves your computer, in either direction.
- Coding profiles are read from the sites' public pages, and only for the handles in your settings.

## Develop

```sh
uv run deskmate ~/study --no-open   # API on port 8321
cd web && npm run dev                # page with live reload

uv run pytest && uv run ruff check && uv run ruff format --check
cd web && npm run lint && npm run build
```

After an update, the page asks you to reload, or to restart `deskmate` if the server changed.

## License

[MIT](LICENSE)

The interviewer's voice uses the Kokoro-82M model (Apache-2.0) and, for pronunciation, espeak-ng (GPL-3.0), which installs as its own library.
