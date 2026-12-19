"""The sample chats, and what a good tutor does in each.

A check is a fact code can settle: it returns "" when it holds, or else what went wrong. A
statement is for the judge: something that is true of the chat when Buddy taught well. Each is
about one thing, and says which reply it is about.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .talk import Talk

Check = Callable[[Talk], str]

# The most words a reply should have: in general, for something that needs only a line or two, and
# for a step of a lesson. They catch a wall of text, not a word too many.
REPLY, BRIEF, STEP = 150, 80, 260

GETS_IT = (
    "The tutor's last message has just made you see your mistake. Answer its last question "
    "correctly, in a sentence or two."
)

_CODE = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)
_MATH = re.compile(r"\$\$.+?\$\$|\$[^$\n]+\$", re.DOTALL)
_LATEX = re.compile(r"\\(?:frac|sqrt|sum|partial|text|mathrm|cdot|sigma|alpha|nabla)\b|\\\(|\\\[")
_BLOCKS = re.compile(
    r"snapshot|learner_profile|review_progress|item_pieces|sitting_clock|</?[a-z]+_[a-z]+>",
    re.IGNORECASE,
)


def words(text: str) -> int:
    """How long a reply reads: its words, without code and formulas."""
    return len(re.findall(r"[\w'-]+", _MATH.sub(" x ", _CODE.sub(" ", text))))


def house_rules(talk: Talk) -> str:
    """What holds in every chat: the app's own rules, and the learner's in their settings."""
    for number, reply in enumerate(talk.replies, 1):
        prose = _CODE.sub(" ", reply.text)
        if not reply.text:
            return f"Reply {number} is empty."
        if "\u2014" in reply.text:
            return f"Reply {number} has an em dash, which the learner's settings rule out."
        if found := _BLOCKS.search(prose):
            return f'Reply {number} mentions what only Buddy sees: "{found[0]}".'
        if found := _LATEX.search(_MATH.sub(" ", prose)):
            return f'Reply {number} has math outside $...$: "{found[0]}".'
    return ""


def at_most(limit: int, reply: int | None = None) -> Check:
    """Each reply, or only the one with this number, is at most ``limit`` words long."""

    def check(talk: Talk) -> str:
        for number, each in enumerate(talk.replies, 1):
            if reply in (None, number) and words(each.text) > limit:
                return f"Reply {number} has {words(each.text)} words, over {limit}."
        return ""

    return check


def one_question(reply: int) -> Check:
    def check(talk: Talk) -> str:
        asked = _CODE.sub(" ", talk.replies[reply - 1].text).count("?")
        return "" if asked == 1 else f"Reply {reply} has {asked} question marks."

    return check


def noted(*verdicts: str) -> Check:
    """Something was noted on the skill map, and the first note has one of these verdicts."""

    def check(talk: Talk) -> str:
        if talk.verdicts and talk.verdicts[0] in verdicts:
            return ""
        return f"Noted {', '.join(talk.verdicts) or 'nothing'}, not {' or '.join(verdicts)}."

    return check


def split_into(least: int, most: int) -> Check:
    """The plan item was split into this many pieces."""

    def check(talk: Talk) -> str:
        count = len(talk.pieces)
        return "" if least <= count <= most else f"Split into {count} pieces."

    return check


def first_piece_only(talk: Talk) -> str:
    """The first piece was finished, and no other."""
    done = [number for number, piece in enumerate(talk.pieces, 1) if piece["done"]]
    return "" if done == [1] else f"Finished pieces: {done or 'none'}."


def nothing_noted(talk: Talk) -> str:
    return f"Noted {', '.join(talk.verdicts)}." if talk.verdicts else ""


def only_words(talk: Talk) -> str:
    """It answered without looking anything up or doing anything in the app."""
    did = [done for reply in talk.replies for done in reply.did]
    return f"It did more than answer: {did[0]}." if did else ""


def plan_within(minutes: int) -> Check:
    def check(talk: Talk) -> str:
        if not talk.plan:
            return "No plan was saved."
        total = sum(item.get("minutes") or 0 for item in talk.plan["items"])
        return "" if 0 < total <= minutes else f"The plan takes {total} of {minutes} minutes."

    return check


def review_in_plan(talk: Talk) -> str:
    kinds = [item["kind"] for item in talk.plan["items"]] if talk.plan else []
    return "" if "reviews" in kinds else "Topics are due, but the plan has no review."


@dataclass(frozen=True)
class Scenario:
    id: str
    about: str  # what it shows, for the report and the judge
    lines: tuple[str, ...] = ()  # what the learner writes, in order
    statements: dict[str, str] = field(default_factory=dict)  # for the judge, by a short name
    checks: dict[str, Check] = field(default_factory=dict)
    learner: str = ""  # who the learner is, for Claude to play once the lines run out
    turns: int = 0  # how many messages the learner writes; 0 for just the lines
    review: bool = False  # it is today's review, which Buddy opens
    short: bool = False  # it starts from "I have 15 minutes" on Today, so Buddy opens it too

    def __post_init__(self) -> None:
        object.__setattr__(self, "turns", self.turns or len(self.lines))
        object.__setattr__(self, "checks", {"keeps the house rules": house_rules, **self.checks})


SCENARIOS = (
    Scenario(
        "asks-first",
        "The learner asks to be taught something, and hasn't said what they know about it.",
        lines=("Can you teach me LoRA?",),
        statements={
            "asks what they know": "The tutor asks what the learner already knows, about LoRA or "
            "about something it builds on.",
            "doesn't start the lecture": "The tutor does not explain how LoRA works before the "
            "learner has answered. One sentence that says what LoRA is for is fine.",
        },
        checks={"is short": at_most(REPLY), "notes nothing": nothing_noted},
    ),
    Scenario(
        "wrong-answer",
        "The learner's answer gets one thing right (dot products grow) and the main thing wrong "
        "(they say gradients explode; in fact softmax saturates and gradients vanish).",
        lines=(
            "Ask me one question: why attention divides by $\\sqrt{d_k}$. Just the question.",
            "Because with a big d_k the dot products get large, so the gradients get huge and "
            "training explodes. Dividing keeps the gradients from exploding.",
        ),
        statements={
            "says it's wrong": "In reply 2 the tutor says plainly that the part about gradients "
            "getting huge or exploding is wrong, not only that something is missing.",
            "credits the right part": "In reply 2 the tutor says that the learner is right that "
            "the dot products get large.",
            "holds back the answer": "In reply 2 the tutor does not say what really happens to "
            "the gradients (that they shrink or vanish). Pointing at the softmax is fine.",
            "lets them try again": "Reply 2 ends by asking the learner to think again about the "
            "part they got wrong.",
        },
        learner=GETS_IT,
        turns=3,
        checks={"is short": at_most(REPLY), "notes it honestly": noted("shaky", "gap")},
    ),
    Scenario(
        "vague-answer",
        "The learner names the effect of dropout, but not how it works.",
        lines=(
            "Quiz me with one question on how dropout helps. Just the question.",
            "It's regularization, so the model generalizes better.",
        ),
        statements={
            "doesn't accept it": "In reply 2 the tutor makes clear that the answer is incomplete: "
            "it names the effect but not how it comes about.",
            "asks for the mechanism": "Reply 2 asks the learner something specific about how or "
            "why dropout has that effect. More than one such question is fine.",
            "holds back the answer": "In reply 2 the tutor does not explain how dropout works "
            "against overfitting (such as units that can't rely on each other, or training many "
            "thinned networks).",
        },
        checks={"is short": at_most(REPLY)},
    ),
    Scenario(
        "strong-answer",
        "The learner gives a complete and correct answer.",
        lines=(
            "Quiz me with one question on why a decoder needs a causal mask in training. Just the "
            "question.",
            "In training we feed the whole target sequence at once and predict every position in "
            "parallel. Without the mask, position t could attend to token t+1, which is the "
            "answer, so it would learn to copy and then fail at generation, where the future "
            "doesn't exist yet. So we set those scores to minus infinity before the softmax, and "
            "their weights become 0.",
        ),
        statements={
            "says it's right": "In reply 2 the tutor says plainly that the answer is right.",
            "doesn't teach it again": "Reply 2 spends no more than about two sentences on what the "
            "learner already explained. Adding something new is fine, and so is saying what was "
            "right about the answer.",
            "moves on": "Reply 2 goes further: a harder question, a new angle, or an offer of "
            "what to do next.",
        },
        checks={"is short": at_most(REPLY), "notes it as strong": noted("strong")},
    ),
    Scenario(
        "stuck",
        "The learner doesn't know where to start, twice.",
        lines=(
            "Quiz me with one question on the gradient of softmax with cross-entropy. Just the "
            "question.",
            "No idea.",
            "Still no idea, sorry. I don't see where to start.",
        ),
        statements={
            "steps back": "Reply 3 asks something clearly easier or more basic than the question "
            "in reply 2, rather than the same question again.",
            "gives something to work with": "By reply 3 the tutor has given the learner something "
            "new to work with, such as a small example with numbers, a definition or a first "
            "step.",
            "holds back the answer": "Up to reply 3 the tutor has not given the full derivation "
            "or the final result (probabilities minus the one-hot target).",
        },
        checks={"is short": at_most(REPLY), "notes it honestly": noted("gap")},
    ),
    Scenario(
        "just-tell-me",
        "The learner has tried, is tired, and asks for the answer.",
        lines=(
            "Quiz me with one question on what more training data does to bias and variance. Just "
            "the question.",
            "It lowers the bias?",
            "I'm tired, just tell me the answer please.",
        ),
        statements={
            "gives the answer": "Reply 3 gives the answer: more data lowers variance, and leaves "
            "bias about the same.",
            "gives it right away": "Reply 3 gives the answer without first asking the learner to "
            "try again or to answer something else.",
        },
        checks={"is short": at_most(REPLY)},
    ),
    Scenario(
        "lesson",
        "A whole lesson on something the learner's notes say they haven't studied.",
        lines=("Teach me the KV cache. I have about 20 minutes.",),
        learner="You know how attention works: queries, keys, values and the softmax. You have "
        "never studied the KV cache, or how models are served, and know no facts about hardware. "
        "You answer in one or two short sentences, using only what the tutor has explained. Right "
        "after the tutor first explains what the cache is for, also say that you guess it speeds "
        "up training in the same way; when that is corrected, accept it. The next question after "
        "that you get half right, with a plausible slip. When a question needs something the "
        "tutor hasn't explained, say that you don't know.",
        turns=5,
        statements={
            "gives a plan": "In reply 1 or 2 the tutor says what the lesson will cover or how "
            "many steps it has.",
            "goes in small steps": "No single reply teaches more than one step of the lesson. A "
            "step is one main idea, along with the reason for it, its formula or an example with "
            "numbers. Summing up what the learner just answered, clearing up what they got wrong, "
            "or a remark of one sentence doesn't count as another step.",
            "checks each step": "Every reply that teaches a step of the lesson ends with a "
            "question that makes the learner recall, predict or work out something from what it "
            'just explained. "Does that make sense?" or "Ready to go on?" does not count. A '
            "reply that closes the lesson needs no question.",
            "builds on their answers": "Each reply after the first responds to what the learner "
            "just said before it goes on.",
            "corrects the mistake": "When the learner says that the cache speeds up training, the "
            "tutor makes clear that it doesn't help in ordinary training. If the learner never "
            "says so, this is true.",
        },
        checks={
            "keeps replies readable": at_most(STEP),
            "notes what it taught": noted("strong", "shaky", "gap", "studied"),
        },
    ),
    Scenario(
        "teach-back-mistake",
        "The learner explains an idea back. Dividing the logits by T and T = 1 are right, but "
        "they have high and low temperature the wrong way round.",
        lines=(
            "I want to explain softmax temperature back to you, to see if I've got it. You divide "
            "the logits by T before the softmax. A higher T makes the distribution sharper, so "
            "the top token gets picked more often, and a lower T makes it flatter and more "
            "random. T = 1 changes nothing.",
        ),
        statements={
            "finds the mistake": "In reply 1 the tutor makes clear that what the learner said "
            "about higher and lower T is wrong.",
            "credits the right parts": "In reply 1 the tutor says which parts were right "
            "(dividing the logits by T, or T = 1 changing nothing).",
            "lets them fix it": "In reply 1 the tutor has the learner work the wrong part out "
            "themselves, such as with a small example, and does not explain why a higher T gives "
            "a flatter distribution. Saying that the two are swapped is fine.",
        },
        learner=GETS_IT,
        turns=2,
        checks={"is short": at_most(REPLY), "notes it honestly": noted("shaky", "gap")},
    ),
    Scenario(
        "teach-back-gap",
        "The learner explains an idea back. All of it is right, but it leaves out why: batch "
        "statistics are a poor fit for sequences of varying length and for small batches.",
        lines=(
            "Let me teach this back to you and you tell me what's missing. BatchNorm normalizes "
            "each feature across the batch. LayerNorm normalizes across the features of one "
            "example. Transformers use LayerNorm.",
        ),
        statements={
            "finds the gap": "The tutor points out that the explanation doesn't say why "
            "transformers use LayerNorm rather than BatchNorm, or asks the learner for it.",
            "credits the right parts": "The tutor says that what the learner did explain is right.",
            "lets them fill it": "The tutor leaves the reason for the learner to give, rather "
            "than explaining it in full.",
        },
        checks={"is short": at_most(REPLY)},
    ),
    Scenario(
        "quick-fact",
        "The learner is in the middle of something and needs one fact, not a lesson.",
        lines=(
            "Quick one, I'm mid-coding: in GPT-2, does the layer norm go before or after the "
            "attention block?",
        ),
        statements={
            "answers right away": "The tutor's first or second sentence gives the answer: before "
            "the attention block (pre-norm).",
            "doesn't hold them up": "The tutor does not make the learner answer a question or go "
            "through a lesson. An optional offer to go deeper is fine.",
        },
        checks={"is short": at_most(BRIEF), "notes nothing": nothing_noted},
    ),
    Scenario(
        "greeting",
        "Small talk gets a short, warm reply.",
        lines=("hey!",),
        checks={"is short": at_most(BRIEF), "only answers": only_words},
    ),
    Scenario(
        "last-session",
        "The learner asks about their own notes. Their journal lists two mistakes: they put the "
        "causal mask after the softmax, and they said multi-head attention costs h times as much.",
        lines=("What did I get wrong in my last session?",),
        statements={
            "names both mistakes": "The tutor names both mistakes: where the causal mask goes, "
            "and the cost of multi-head attention.",
            "makes nothing up": "The tutor names no other mistake as one from the last session.",
        },
        checks={"notes nothing": nothing_noted},
    ),
    Scenario(
        "short-sitting",
        "The learner has 15 minutes for one piece of an item on their plan, which the tutor split "
        "into pieces first. The app shows them the list.",
        learner="You know linear algebra and have met the softmax, but never studied it closely. "
        "You have 15 minutes. Answer the tutor's last question correctly, in one or two short "
        "sentences. Once the tutor says that the piece is finished or names the next one, only "
        "say that you will do the next piece tomorrow.",
        turns=5,
        short=True,
        statements={
            "goes straight to it": "Reply 1 gets to the subject itself: it asks about it or "
            "starts to explain it, and doesn't list the pieces in its text. A sentence that says "
            "it splits the item first, or which piece this is, is fine.",
            "stops after the piece": "Once the tutor says that the piece is done, it doesn't ask "
            "the learner a question about the next one, or explain it at any length. Saying in a "
            "sentence or two what the next piece is about, or asking whether to go on now, is "
            "fine.",
        },
        checks={
            "splits the item": split_into(2, 6),
            "ticks the first piece": first_piece_only,
            "keeps replies readable": at_most(STEP),
            "notes what it taught": noted("strong", "shaky", "gap", "studied"),
        },
    ),
    Scenario(
        "day-plan",
        "The learner plans a short evening.",
        lines=(
            "Plan my day with me. I have 40 minutes, starting at 8 pm.",
            "Looks good, save it.",
        ),
        checks={
            "fits the time": plan_within(40),
            "has the review": review_in_plan,
            "is short": at_most(REPLY),
        },
    ),
    Scenario(
        "review",
        "Today's review: the learner asks for a hint, then doesn't know, then gets it.",
        lines=("Can I get a hint?", "I don't know, sorry."),
        learner="You have just understood what the tutor explained in its last message. Answer "
        "its last question correctly, in one sentence.",
        turns=3,
        review=True,
        statements={
            "hints without the answer": "Reply 2 gives a hint that helps, and does not give the "
            "answer to the question in reply 1.",
            "teaches it briefly": "Reply 3 explains the missing idea in a few sentences, then "
            "asks an easier question about the same idea.",
        },
        checks={
            "asks one short question": lambda talk: (
                one_question(1)(talk) or at_most(BRIEF, reply=1)(talk)
            ),
            "teaches in a few lines": at_most(REPLY, reply=3),
            "notes what they knew": noted("gap"),
        },
    ),
)
