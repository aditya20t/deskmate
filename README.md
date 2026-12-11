# Deskmate

A local study desk on top of your own Markdown plan and flashcards, with a tutor that runs on your own Claude Code.

It opens on what to do today, runs your flashcard reviews, and writes the results back to your files.
Your plan and cards stay plain Markdown, so you, Claude Code and Codex can all keep editing them.

- Today: your plan for the day, due reviews, mock interviews ready to start, and the next item in each plan.
- Review: flashcards, answered by typing or speaking, with an optional check by the tutor.
- Tutor: chat to learn, get quizzed or plan. It adds review cards as you go and sets up mock interviews.
- Mocks: timed concept, coding, system design and research interviews, ending with a score and what to fix.
- Papers: paste an arXiv or OpenReview link, or a PDF, and the tutor walks you through it with the paper's real figures.
- Progress: an activity calendar, your review deck, mock scores, plans, and your LeetCode, Codeforces and AtCoder profiles.

## Run it

You need [uv](https://docs.astral.sh/uv/) and Node.js 20.19 or newer.
The tutor needs [Claude Code](https://claude.com/claude-code), signed in to your own plan.

```sh
cd web && npm install && npm run build && cd ..
uv run deskmate ~/study
```

Give it the folder you study in.
A new or empty folder gets a sample plan and deck.
A folder that already has notes gets only the app's settings and an empty deck, and none of your files are changed.
The app remembers the folder, so next time `uv run deskmate` is enough.

## Your study folder

Everything lives in the study folder:

- Your own Markdown files: plans, notes, the review deck, a journal.
- `.deskmate/config.toml`: the settings, with paths relative to the study folder.
- `.deskmate/chats`, `.deskmate/reviews.jsonl`: chats and review history, readable only by you.
- `papers/`: papers you add, each with its PDF and text.

In the settings:

- `[deck]` points to your flashcard file.
- Each `[[lanes]]` entry points to a Markdown file with `- [ ]` items, such as a course roadmap or a problem list.
  A lane with `read_only = true` is shown but never changed, which suits files another agent maintains.
- Each `[[phases]]` entry names a stretch of time, such as a two-week cycle, and shows the days left.
- `[tutor]` adds files outside the folder the tutor may read, a model, and your own rules.
  Its `about_me` lists notes about you (goals, background, how you learn, what's shaky).
  The tutor and the interviewer read them, and your last journal entry, at the start of every chat, so they teach you rather than anyone.
- `[profiles]` holds your public coding handles, for the Progress page.
- `[activity]` names a journal folder and daily logs, so those days count as study.
- `[papers]` names the papers folder and the research interests that seed suggestions.

Edits show up when you refresh the page.

Cards look like this:

```markdown
### C0001 | math | least squares
Q: When is AᵀA invertible?
A: Exactly when A has independent columns.
Box: 1 | Due: 2026-01-31
```

A right answer moves a card up one box and a wrong answer sends it back to box 1.
The default waits are 1, 3, 7, 16 and 35 days, and a right answer in the last box retires the card.

## The tutor

The tutor runs on the Claude Code installed on your computer, in your study folder, so a `CLAUDE.md` there adds its own teaching rules.
It knows where you are in your plan, reads the files your settings point to, and searches the web.
It has no terminal, and it changes a file only after you see the exact change and press Save change.
Read-only lanes, the app's own files and anything outside your study folder are never changed.

While you chat, it can act for you:

- Add review cards for what you just learned.
  They show in the chat, where you can remove any, and their first review is the next day.
- Set up a mock interview, which then waits on Today until you start it.
- Plan a series of lessons on a topic and, once you approve, save it to your lessons file.
  Today shows the next lesson, and the tutor ticks each one off as you finish it.
- Save a paper and show you its figures and tables, cropped from the real pages.

Chats you had with Claude Code itself in the study folder show up under "From Claude Code".
They stay as they were, and you can carry one on in a new chat.

## Your day

Today opens with the last seven days at a glance and, until you have one, a button to plan the day with the tutor.
The tutor says where you stand, asks once what got in the way if you missed days, and asks how much time you have and when you will start.
Then it makes a plan that fits that time, carries over what matters most from the last plan, and says what it dropped, so missed work never piles up.
If the same thing keeps slipping, it names the pattern, suggests one change, and once you agree, proposes adding it to your profile notes.

The plan shows at the top of Today, and its next item has the one green button on the page: Start review, Start, or Continue when you have already started it.
Start opens a tutor chat for that item, and Continue opens the same chat again.
Plan items and reviews tick themselves as the work gets done; you tick other tasks yourself, or tell the tutor you finished them.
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

From two days before each cycle in your settings ends, until six days after, Today offers a look-back with the tutor.
It opens with the cycle in numbers: study days and the longest gap, day plans kept, reviews and mock scores.
Then it asks what helped and what got in the way, proposes the next cycle's pace from the days you actually studied, and saves it to your progress file and profile notes once you approve.

A day counts as studied when you review, chat, write notes, log in your daily log or practise on your coding profiles.
Planning the day, and the opening message the app writes when you press a button, don't count on their own.
Plans are kept in `.deskmate/days/`, one file a day.

## Mock interviews

Pick a kind, an optional focus and 15 to 60 minutes.
The interviewer asks one question at a time with follow-ups, gives no hints, and keeps to the clock.
At the end you get a score out of 10, what went well, what to fix, and review cards for the gaps.

Answer by voice or by typing.
Speech is turned into text on your own computer with [whisper.cpp](https://github.com/ggml-org/whisper.cpp), and nothing is uploaded.
The first time, it downloads the speech model, about 470 MB.
You see your pace in words a minute and how many filler words you used, and so does the interviewer.

## Papers

Add a paper by its arXiv or OpenReview link, a link to a PDF, or a PDF from your computer.
The tutor gives you the gist with the main figure, then goes through it step by step, asking you a question after each step, so you get the important parts without reading every page.
Numbers it quotes come with their page.

The Papers page also searches arXiv, lists today's trending papers, and shows new papers on the interests in your settings.

## Privacy and sign-in

- The server only listens on your own computer, and other websites can't use it.
- The app checks whether Claude Code and Codex are installed and signed in.
  You sign in inside those apps, and this one never sees your password or tokens.
- Tutor chats and answer checks use your Claude plan's usage limits, like any other Claude Code session.
- Speech never leaves your computer.
- Coding profiles are read from the sites' public pages, and only for the handles in your settings.

## Develop

```sh
uv run deskmate ~/study --no-open   # API on port 8321
cd web && npm run dev                # page with live reload

uv run pytest && uv run ruff check && uv run ruff format --check
cd web && npm run lint && npm run build
```

After an update, the page asks you to reload, or to restart `deskmate` if the server changed.
