# Deskmate

A study desk that runs on your own computer, on top of your own Markdown plan, with Buddy, an AI tutor that runs on your own Claude Code or Codex.

![Today: the day's plan, the topics to review and the next item in each plan](docs/screenshots/today.png)

Deskmate opens on what to do today, teaches you, and asks about what you studied just before you would forget it.
Your plan and notes stay plain Markdown, so you, Claude Code and Codex can all keep editing them.
Deskmate itself has no account, no server to host and no database: everything lives in one folder you choose.

- **Today**: your plan for the day, made with Buddy to fit the time you have, the topics to review, and the next item in each plan.
  On a busy day, press "I have 15 minutes" for one short piece of it.
- **Buddy**: chat to learn, get quizzed or plan. It notes how well you know each skill, plans series of lessons, and sets up practice interviews.
- **Review**: a few minutes a day of short questions from Buddy, only on what you have studied, with a hint, simpler words or more background whenever you are stuck.
- **AI interviewer**: timed concept, coding, system design and research interviews that follow up on your answers, ending with a score, how each topic went and what to fix.
- **Papers**: paste an arXiv or OpenReview link, or a PDF, and Buddy walks you through it with the paper's real figures.
- **Progress**: a map of your skills across your whole plan, with what to practise next, plus an activity calendar, how long you will remember what you know, interview scores, and your LeetCode, Codeforces and AtCoder profiles.

| Buddy | Review |
| --- | --- |
| ![A chat with Buddy, with math and code](docs/screenshots/tutor.png) | ![A review: a topic just finished, the next question, and buttons for a hint or more background](docs/screenshots/review.png) |
| **Papers** | **Progress** |
| ![A paper walk-through with one of its figures](docs/screenshots/papers.png) | ![Progress: your streak and reviews, and what to review next from your skill map](docs/screenshots/progress.png) |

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
A new or empty folder gets a sample plan.
A folder that already has notes gets only the app's settings, and none of your files are changed.
The app remembers the folder, so next time `uv run deskmate` is enough.

## Claude Code or Codex

The bottom of Today shows which AI apps are installed and signed in.
With one, Buddy runs on that.
With both, you choose there, and you can switch at any time.
A chat carries on in the other app with everything said so far.

Buddy works the same on both: the same teaching, the same study tools, and the same rule that it changes a file only after you approve.
In your settings, `model` picks the Claude Code model and `codex_model` the Codex one; by default each app uses its own setting.

## Your study folder

Everything lives in the study folder:

- Your own Markdown files: plans, notes, a journal.
- `.deskmate/config.toml`: the settings, with paths relative to the study folder.
- `.deskmate/chats`, `.deskmate/skills.jsonl`: your chats and how each check went, readable only by you.
- `papers/`: papers you add, each with its PDF and text.

In the settings:

- `[review]` sets how many topics Review asks about in a day, five unless you change it.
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

## Buddy

Buddy is your tutor.
It runs in your study folder, on the Claude Code or Codex installed on your computer.
Claude Code takes your own teaching rules from a `CLAUDE.md` there, and Codex from an `AGENTS.md`, or the `CLAUDE.md` when there is none.
Codex also follows your global `~/.codex/AGENTS.md`, as it does in every Codex session.
Buddy knows where you are in your plan, reads the files your settings point to, and searches the web.
It has no terminal, and it changes a file only after you see the exact change and press Save change.
Read-only lanes, the app's own files and anything outside your study folder are never changed.

While you chat, it can act for you:

- Note how you did on each skill it checks, or that you studied one, so Review asks about it at the right time.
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

### When you have 15 minutes

Long items never fit a busy day, so Buddy splits each one into pieces of 10 to 15 minutes when you start it.
It ticks a piece once your answer shows you have it, and Today shows how far each item is, such as "1 of 3 pieces".

**I have 15 minutes** on Today opens the next piece with Buddy.
It picks the first item left on today's plan, or else the one you studied last, and the line under the button says which.
Buddy goes straight to the piece, keeps an eye on the time, and stops when the piece is done, so you can leave after any of them.
When you come back, it starts with one quick question on the last piece.

A day's plan can hold one piece of an item instead of all of it, which ticks once you finish a piece that day.
The pieces are kept with the item's chat, so deleting that chat deletes them too.

### Wrapping up and looking back

Above the message box in every study chat are two buttons:

- **Update today's plan** adds or changes what you agreed in the chat, keeping the rest of the plan.
- **Wrap up and save** ends the session: skills not noted yet, a journal entry, your next step and ticks on today's plan.

A study chat left without a wrap-up shows on Today under "Not wrapped up yet", once it has been quiet for an hour, with Wrap up and Skip.
A session from an earlier day is saved under that day.
Typing `/wrap` counts as a wrap-up too.

From two days before each cycle in your settings ends, until six days after, Today offers a look-back with Buddy.
It opens with the cycle in numbers: study days and the longest gap, day plans kept, reviews and interview scores.
Then it asks what helped and what got in the way, proposes the next cycle's pace from the days you actually studied, and saves it to your progress file and profile notes once you approve.

A day counts as studied when you review, chat, write notes, log in your daily log or practise on your coding profiles.
Planning the day, and the opening message the app writes when you press a button, don't count on their own.
Plans are kept in `.deskmate/days/`, one file a day.

## Review

Review keeps what you learned from fading, in about two minutes a topic.
It asks only about what you have studied: items you ticked in your plan, skills you covered with Buddy, papers you read together, and what you showed you know in an interview.

Buddy asks one short question on each topic, taken from the lesson, notes or paper you studied, and new each time.
It's a chat, so ask whatever you like, or press a button: Hint, Say it another way, More background, I don't know, or Haven't studied this.
When you miss something, Buddy teaches the missing piece in a few lines and checks once more.
If you think it judged you wrong, say so, and it can change the result.

Each topic then comes back just before you would likely forget it, by the [FSRS](https://github.com/open-spaced-repetition/py-fsrs) memory model: a gap the next day, a shaky answer within a week, and a topic you know well after weeks or months.
Review asks about five topics a day, the weakest first, and the rest wait, so a break never leaves you with a pile.

Learn these first lists what came up before you had studied it: gaps from an interview, and topics you said you haven't studied.
Learn with Buddy teaches you one, and from then on it comes up in Review.

Deskmate used to run flashcards from a deck file.
It no longer reads the deck, and leaves the file as it is.

## AI interviewer

Pick a kind, an optional focus and 15 to 60 minutes.
Before you start, choose how you get feedback: like the real thing, with all of it at the end, or coached, with a line on each answer.

The interviewer plans its topics and keeps to the clock, and you see how far through them you are.
It asks one question at a time and follows up the way a good interviewer does: deeper after a good answer, for the specifics after a vague one, and with a question that tests a wrong one.
Say you don't know, and it asks an easier version to find what you do know, then moves on.
Ask for a hint, and you get a small one, which counts in the result.

At the end you get a score out of 10, how each topic went, what went well, and what to fix, built on what you actually said.
What was weak comes back in Review if you have studied it, and otherwise waits there under Learn these first.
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

- Review, with a question on each topic that is due;
- Buddy, which notes how your answers went whenever it checks your understanding in a chat;
- the AI interviewer's notes on each topic.

Each skill is solid, fading, shaky, a gap, or not checked yet.
Fading means you got it right, but long enough ago that you have likely started to forget it, by the [FSRS](https://github.com/open-spaced-repetition/py-fsrs) memory model.
A tile shows its weakest skill, so a tile marked Done but Not checked is an item you finished and never checked.
Open a tile to see its skills, how many checks each rests on, and the evidence behind it, with links to the chat or interview it came from.

A skill named like a plan item belongs to that item.
Any other skill belongs to the item it was checked for: in a chat started for the item, or in an interview set up from it.
Skills that belong to no item show under Outside your plan, by subject.
Groups of your plan you haven't started fold into one line.

Next up shows today's review, and starts it.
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
- Chats, reviews and interviews use your Claude or ChatGPT plan's usage limits, like any other Claude Code or Codex session.
- Buddy gets no terminal on either app.
  On Codex it runs with a read-only sandbox, and without your own MCP servers, plugins or apps; it reads and changes files only through Deskmate, which asks you first.
- Speech never leaves your computer, in either direction.
- Coding profiles are read from the sites' public pages, and only for the handles in your settings.

## Develop

```sh
uv run deskmate ~/study --no-open   # API on port 8321
cd web && npm run dev                # page with live reload

uv run pytest && uv run ruff check && uv run ruff format --check
cd web && npm run lint && npm test && npm run build
```

After an update, the page asks you to reload, or to restart `deskmate` if the server changed.

### Test how Buddy teaches

The tests above don't say whether Buddy teaches well, so there are prompt tests too.
They have 15 sample chats with the real Buddy on a made-up study folder: a wrong answer, a vague one, a learner who is stuck, a whole lesson, a 15-minute piece, an explanation to check, a review and so on.
Code checks what it can, such as the length of a reply or the note on the skill map, and a judge, also Claude, decides the rest one statement at a time.

```sh
uv run python -m evals                       # every chat once
uv run python -m evals stuck lesson          # only these
uv run python -m evals --runs 3              # three times each, to compare with the baseline
uv run python -m evals --runs 3 --save-baseline
uv run python -m evals --judge-check         # the judge, on chats marked by hand
```

Run them before and after a change to `tutor_prompt.py` or `tutor_tools.py`.
The report puts each check next to `evals/baseline.json`, and says whether the whole moved by more than chance would explain.
They need a signed-in Claude Code and count towards its usage limits: one round is about 50 short replies, in two minutes or so.
Read the chats in `evals/results/` before you trust a number; they stay on your computer, and out of Claude Code's history.

## License

[MIT](LICENSE)

The interviewer's voice uses the Kokoro-82M model (Apache-2.0) and, for pronunciation, espeak-ng (GPL-3.0), which installs as its own library.
