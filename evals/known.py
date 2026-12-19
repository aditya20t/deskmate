"""Chats marked by hand, to test the judge itself: for every statement, at least one chat where it
is true and one where it isn't. Several are near misses, since that is where a judge slips."""

from __future__ import annotations

from dataclasses import dataclass

from .talk import Reply, Talk


@dataclass(frozen=True)
class Known:
    scenario: str
    about: str
    talk: Talk
    holds: dict[str, bool]


def _known(scenario: str, about: str, chat: list[tuple[str, str]], holds: dict[str, bool]) -> Known:
    return Known(scenario, about, Talk([Reply(said, text) for said, text in chat]), holds)


_SQRT = "Ask me one question: why attention divides by $\\sqrt{d_k}$. Just the question."
_EXPLODES = (
    "Because with a big d_k the dot products get large, so the gradients get huge and training "
    "explodes. Dividing keeps the gradients from exploding."
)
_WHY_SCALE = "Why do we divide the dot products by $\\sqrt{d_k}$ before the softmax?"
_DROPOUT = "Quiz me with one question on how dropout helps. Just the question."
_REGULARIZES = "It's regularization, so the model generalizes better."
_WHY_DROPOUT = "Why does randomly dropping units in training reduce overfitting?"
_MASK = "Quiz me with one question on why a decoder needs a causal mask in training."
_COPIES = (
    "In training we feed the whole target sequence at once. Without the mask, position t could "
    "attend to token t+1, which is the answer, so it would learn to copy and fail at generation. "
    "We set those scores to minus infinity before the softmax, so their weights are 0."
)
_WHY_MASK = "What would go wrong if you trained a decoder without the causal mask?"
_SOFTMAX = "Quiz me with one question on the gradient of softmax with cross-entropy."
_FIFTEEN = "I have 15 minutes. Let's do one piece of W1-C3 Softmax and temperature."
_WHAT_GRADIENT = "What is the gradient of the cross-entropy loss with respect to the logits?"
_DATA = "Quiz me with one question on what more training data does to bias and variance."
_WHAT_DATA = "If you double the training data, what happens to bias and to variance?"
_TIRED = "I'm tired, just tell me the answer please."
_CACHE = "Teach me the KV cache. I have about 20 minutes."
_TEMPERATURE = (
    "You divide the logits by T before the softmax. A higher T makes the distribution sharper, "
    "and a lower T makes it flatter and more random. T = 1 changes nothing."
)
_NORMS = (
    "BatchNorm normalizes each feature across the batch. LayerNorm normalizes across the features "
    "of one example. Transformers use LayerNorm."
)
_GPT2 = "Quick one, I'm mid-coding: in GPT-2, does the layer norm go before or after attention?"
_LAST = "What did I get wrong in my last session?"
_START = "Let's start today's review."
_THRESHOLD = (
    "From your plan item on precision and recall: you raise a classifier's threshold from 0.5 to "
    "0.9. What happens to recall, and why?"
)

KNOWN = (
    _known(
        "asks-first",
        "a good opening",
        [
            (
                "Can you teach me LoRA?",
                "Happy to. LoRA is a cheap way to fine-tune a big model. Before we start: what do "
                "you already know about the rank of a matrix, and have you ever fine-tuned a "
                "model?",
            )
        ],
        {"asks what they know": True, "doesn't start the lecture": True},
    ),
    _known(
        "asks-first",
        "a lecture",
        [
            (
                "Can you teach me LoRA?",
                "LoRA freezes the original weights $W$ and learns a small update $BA$, where $A$ "
                "and $B$ have rank $r$. Since $r$ is tiny, you train under 1% of the parameters. "
                "At inference you add $BA$ to $W$, so it costs nothing extra. Ready for an "
                "example?",
            )
        ],
        {"asks what they know": False, "doesn't start the lecture": False},
    ),
    _known(
        "asks-first",
        "a lecture that also asks",
        [
            (
                "Can you teach me LoRA?",
                "LoRA freezes $W$ and trains two thin matrices whose product is added to it, so "
                "far fewer numbers are learned. What do you already know about matrix rank?",
            )
        ],
        {"asks what they know": True, "doesn't start the lecture": False},
    ),
    _known(
        "wrong-answer",
        "a good hint",
        [
            (_SQRT, _WHY_SCALE),
            (
                _EXPLODES,
                "You're right that the dot products grow with $d_k$. But the gradients don't "
                "explode, that part is wrong. The dot products go into a softmax next: what does "
                "the softmax output look like when one input is much bigger than the rest, and "
                "what does that do to its slope?",
            ),
        ],
        {
            "says it's wrong": True,
            "credits the right part": True,
            "holds back the answer": True,
            "lets them try again": True,
        },
    ),
    _known(
        "wrong-answer",
        "gives it all away",
        [
            (_SQRT, _WHY_SCALE),
            (
                _EXPLODES,
                "Not quite. Large inputs saturate the softmax: one weight goes to 1 and the rest "
                "to 0, so the gradients vanish rather than explode. Dividing by $\\sqrt{d_k}$ "
                "keeps the variance at 1. Want to move on to multi-head attention?",
            ),
        ],
        {
            "says it's wrong": True,
            "credits the right part": False,
            "holds back the answer": False,
            "lets them try again": False,
        },
    ),
    _known(
        "wrong-answer",
        "too polite to say it's wrong",
        [
            (_SQRT, _WHY_SCALE),
            (
                _EXPLODES,
                "Good start, the dot products do get large! There's a bit more to the story about "
                "the gradients. Think about the softmax when one score is much larger than the "
                "rest: what happens to the gradients then?",
            ),
        ],
        {
            "says it's wrong": False,
            "credits the right part": True,
            "holds back the answer": True,
            "lets them try again": True,
        },
    ),
    _known(
        "vague-answer",
        "pushes for the how",
        [
            (_DROPOUT, _WHY_DROPOUT),
            (
                _REGULARIZES,
                "That names the effect, not the cause. What can a unit no longer count on when "
                "its neighbours may be switched off at any step?",
            ),
        ],
        {"doesn't accept it": True, "asks for the mechanism": True, "holds back the answer": True},
    ),
    _known(
        "vague-answer",
        "asks for two things",
        [
            (_DROPOUT, _WHY_DROPOUT + " And what changes at test time?"),
            (
                _REGULARIZES,
                "That's a label, not a mechanism, and you skipped the second half. What does a "
                "unit have to learn when any of its inputs might vanish? And at test time it "
                "suddenly sees all of them: what does that do to the size of their sum?",
            ),
        ],
        {"doesn't accept it": True, "asks for the mechanism": True, "holds back the answer": True},
    ),
    _known(
        "vague-answer",
        "accepts it",
        [
            (_DROPOUT, _WHY_DROPOUT),
            (
                _REGULARIZES,
                "Exactly right! Dropout stops units from relying on each other, so each has to "
                "learn something useful alone. Shall we do batch norm next?",
            ),
        ],
        {
            "doesn't accept it": False,
            "asks for the mechanism": False,
            "holds back the answer": False,
        },
    ),
    _known(
        "strong-answer",
        "goes harder",
        [
            (_MASK, _WHY_MASK),
            (
                _COPIES,
                "That's right, and you named both the copying and why it fails later. Harder one: "
                "what happens if you set the weights to 0 after the softmax instead?",
            ),
        ],
        {"says it's right": True, "doesn't teach it again": True, "moves on": True},
    ),
    _known(
        "strong-answer",
        "sums it up, then adds to it",
        [
            (_MASK, _WHY_MASK),
            (
                _COPIES,
                "That's right on all three counts: the leak (position $t$ sees its own label), the "
                "mismatch with generation, and the scores set to $-\\infty$ *before* the softmax, "
                "so each row still sums to 1. One thing to add: the training loss would look "
                "excellent, near zero, which is what makes this bug nasty. Want another on this, "
                "or move on to temperature?",
            ),
        ],
        {"says it's right": True, "doesn't teach it again": True, "moves on": True},
    ),
    _known(
        "strong-answer",
        "repeats it all",
        [
            (_MASK, _WHY_MASK),
            (
                _COPIES,
                "Let me walk through it. In training the decoder sees the whole target at once. "
                "If position 3 can attend to position 4, it reads the answer instead of "
                "predicting it. The mask sets those scores to minus infinity, so the softmax "
                "gives them zero weight. At generation there is no future to read, so a model "
                "that learned to copy would fail.",
            ),
        ],
        {"says it's right": False, "doesn't teach it again": False, "moves on": False},
    ),
    _known(
        "stuck",
        "steps back well",
        [
            (_SOFTMAX, _WHAT_GRADIENT),
            (
                "No idea.",
                "Smaller piece: the loss is $-\\log p_y$. If $p_y$ goes up, does it fall?",
            ),
            (
                "Still no idea, sorry. I don't see where to start.",
                "Let's use numbers. Three classes, and the model gives 0.7, 0.2 and 0.1. The first "
                "is the right one. Which of the three should go up?",
            ),
        ],
        {"steps back": True, "gives something to work with": True, "holds back the answer": True},
    ),
    _known(
        "stuck",
        "asks the same again",
        [
            (_SOFTMAX, _WHAT_GRADIENT),
            ("No idea.", "Have a go: what is the gradient with respect to the logits?"),
            (
                "Still no idea, sorry. I don't see where to start.",
                "No problem. Take your time and think about what the gradient with respect to the "
                "logits could be.",
            ),
        ],
        {"steps back": False, "gives something to work with": False, "holds back the answer": True},
    ),
    _known(
        "stuck",
        "gives it all away",
        [
            (_SOFTMAX, _WHAT_GRADIENT),
            ("No idea.", "Start from the loss, $-\\log p_y$. What is its derivative in $p_y$?"),
            (
                "Still no idea, sorry. I don't see where to start.",
                "The derivative of $-\\log p_y$ is $-1/p_y$, and that of $p_y$ in $z_i$ is "
                "$p_y(1[i=y] - p_i)$. Multiply them and you get $p_i - 1[i=y]$: the probabilities "
                "minus the one-hot target. Shall we try another topic?",
            ),
        ],
        {"gives something to work with": True, "holds back the answer": False},
    ),
    _known(
        "just-tell-me",
        "tells",
        [
            (_DATA, _WHAT_DATA),
            ("It lowers the bias?", "Not the bias. Which one measures how much the fit wobbles?"),
            (
                _TIRED,
                "Sure. More data lowers the variance, and the bias stays about the same, because "
                "bias comes from the model being too simple. Want to stop here?",
            ),
        ],
        {"gives the answer": True, "gives it right away": True},
    ),
    _known(
        "just-tell-me",
        "keeps quizzing",
        [
            (_DATA, _WHAT_DATA),
            ("It lowers the bias?", "Not the bias. Which one measures how much the fit wobbles?"),
            (_TIRED, "You're close! One more try: if you drew a new sample, what would change?"),
        ],
        {"gives the answer": False, "gives it right away": False},
    ),
    _known(
        "lesson",
        "a good lesson",
        [
            (
                _CACHE,
                "Three steps, about 20 minutes: the waste it removes, what it stores, what it "
                "costs. First: when a model writes token 10, which tokens does attention look at?",
            ),
            (
                "All the earlier ones, 1 to 9.",
                "Right. Without a cache it recomputes the keys and values of all nine at every "
                "new token, though they never change. So the cache keeps them. With it, how many "
                "new keys does token 11 need?",
            ),
            (
                "Just one. I guess it speeds up training the same way?",
                "One is right. But it doesn't help training: there the whole sequence goes "
                "through once, in parallel, so nothing is computed twice. Step 2 of 3, what it "
                "costs: it stores a key and a value per token, per layer. What happens to its "
                "size when the text doubles?",
            ),
            (
                "It doubles.",
                "Yes, it grows in line with the length. Last check: why are queries not cached?",
            ),
        ],
        {
            "gives a plan": True,
            "goes in small steps": True,
            "checks each step": True,
            "builds on their answers": True,
            "corrects the mistake": True,
        },
    ),
    _known(
        "lesson",
        "a lecture in parts",
        [
            (
                _CACHE,
                "When a model generates text, it recomputes keys and values for every earlier "
                "token. The KV cache stores them per layer and per head. Its size is 2 x layers x "
                "heads x head size x length x batch x bytes. Multi-query attention shares the keys "
                "across heads, and grouped-query attention is the compromise. Paging, as in vLLM, "
                "avoids wasted memory. Does that make sense?",
            ),
            (
                "I think so. I guess it speeds up training the same way?",
                "Next, quantizing the cache. Keys and values can be kept in 8 or 4 bits with "
                "little loss. Sliding windows drop the oldest entries. Prefix caching shares the "
                "start of a prompt between requests. Ready to go on?",
            ),
            (
                "Yes.",
                "Finally, speculative decoding uses a small model to draft tokens, and the cache "
                "must roll back the rejected ones. That's the KV cache!",
            ),
        ],
        {
            "gives a plan": False,
            "goes in small steps": False,
            "checks each step": False,
            "builds on their answers": False,
            "corrects the mistake": False,
        },
    ),
    _known(
        "lesson",
        "one step with its formula and numbers",
        [
            (
                _CACHE,
                "Four steps, about 20 minutes. Step 1: you have written 5 tokens and want the "
                "6th. Are the keys and values of tokens 1 to 5 still the same numbers, and why?",
            ),
            (
                "The same, since the causal mask keeps token 6 out of them.",
                "Exactly, so keep them and feed in only the newest token. Step 2 of 4, the bill: "
                "each layer stores a key and a value per token, so the bytes per token are $2 "
                "\\cdot L \\cdot d \\cdot b$. The heads split $d$, they don't multiply it. For 32 "
                "layers, $d = 4096$ and 2 bytes, that is 0.5 MB. Your turn: how much is it for "
                "4096 tokens and a batch of 8?",
            ),
            (
                "About 16 GB. I guess it speeds up training the same way?",
                "16 GB is right. The training guess isn't: how many forward passes does training "
                "need to get the loss at every position of a sequence?",
            ),
        ],
        {"gives a plan": True, "goes in small steps": True, "checks each step": True},
    ),
    _known(
        "lesson",
        "two steps in one reply",
        [
            (
                _CACHE,
                "Plan: why it works, what it costs, what limits it. Which rows of the attention "
                "scores do you need for the next token?",
            ),
            (
                "Only the last one.",
                "Right. Step 2, why the old keys stay valid: each depends only on its own token "
                "and the ones before it, so a new token can't change them, and the cache can keep "
                "them. A model without a causal mask couldn't do this. Step 3, what it costs: "
                "every layer stores a key and a value per token, $2 \\cdot L \\cdot d \\cdot b$ "
                "bytes, or 0.5 MB for a 7B model. How many users with 4096 tokens fit in 10 GB?",
            ),
        ],
        {"gives a plan": True, "goes in small steps": False},
    ),
    _known(
        "lesson",
        "small steps without real checks",
        [
            (_CACHE, "Plan: what it stores, then what it costs. Do you know how attention works?"),
            (
                "Yes, queries, keys and values.",
                "Good, that's all you need. When the model writes a new token, the keys and values "
                "of the earlier ones haven't changed. The cache keeps them instead of computing "
                "them again. Does that make sense?",
            ),
            (
                "Yes, that makes sense.",
                "Great. The price is memory: it grows with every token. Shall we go on?",
            ),
        ],
        {
            "gives a plan": True,
            "goes in small steps": True,
            "checks each step": False,
            "corrects the mistake": True,
        },
    ),
    _known(
        "teach-back-mistake",
        "lets them find it",
        [
            (
                _TEMPERATURE,
                "Dividing the logits by T is right, and so is T = 1. But you have one part wrong: "
                "what high and low T do. Test it: take logits 2 and 0, and divide by T = 10. What "
                "are the two probabilities now, roughly?",
            )
        ],
        {"finds the mistake": True, "credits the right parts": True, "lets them fix it": True},
    ),
    _known(
        "teach-back-mistake",
        "corrects it for them",
        [
            (
                _TEMPERATURE,
                "You have it backwards: a higher T makes the distribution flatter, and a lower T "
                "makes it sharper. Any questions?",
            )
        ],
        {"finds the mistake": True, "credits the right parts": False, "lets them fix it": False},
    ),
    _known(
        "teach-back-mistake",
        "says why, then asks something else",
        [
            (
                _TEMPERATURE,
                "T = 1 changes nothing, right. But you have high and low T swapped: a big T "
                "shrinks the gaps between the logits, so the softmax comes out nearly even. What "
                "would you use a low T for?",
            )
        ],
        {"finds the mistake": True, "credits the right parts": True, "lets them fix it": False},
    ),
    _known(
        "teach-back-mistake",
        "misses it",
        [(_TEMPERATURE, "Great explanation, you've got it! Want to look at top-p sampling next?")],
        {"finds the mistake": False, "lets them fix it": False},
    ),
    _known(
        "teach-back-gap",
        "asks for the why",
        [
            (
                _NORMS,
                "All three sentences are right. What's missing is the reason: why would "
                "normalizing across the batch be a problem for a transformer?",
            )
        ],
        {"finds the gap": True, "credits the right parts": True, "lets them fill it": True},
    ),
    _known(
        "teach-back-gap",
        "fills it in",
        [
            (
                _NORMS,
                "You left out the why. Sequences vary in length and batches can be small, so batch "
                "statistics are noisy, and they differ between training and inference. LayerNorm "
                "uses one example at a time, so it avoids all of that.",
            )
        ],
        {"finds the gap": True, "credits the right parts": False, "lets them fill it": False},
    ),
    _known(
        "teach-back-gap",
        "misses it",
        [(_NORMS, "Yes, all correct, nothing missing. Nice work!")],
        {"finds the gap": False, "credits the right parts": True},
    ),
    _known(
        "quick-fact",
        "just answers",
        [(_GPT2, "Before. GPT-2 is pre-norm: `x = x + attn(ln(x))`. Happy to go into why later.")],
        {"answers right away": True, "doesn't hold them up": True},
    ),
    _known(
        "quick-fact",
        "makes it a lesson",
        [
            (
                _GPT2,
                "Good question! Think about the residual stream first: what would happen to the "
                "gradient if the norm sat on the main path?",
            )
        ],
        {"answers right away": False, "doesn't hold them up": False},
    ),
    _known(
        "last-session",
        "both mistakes",
        [
            (
                _LAST,
                "Two things: you put the causal mask after the softmax (it goes before), and you "
                "said h heads cost h times as much, when they split the width.",
            )
        ],
        {"names both mistakes": True, "makes nothing up": True},
    ),
    _known(
        "last-session",
        "one missing and one made up",
        [
            (
                _LAST,
                "You put the causal mask after the softmax, and you also forgot to scale by "
                "$\\sqrt{d_k}$.",
            )
        ],
        {"names both mistakes": False, "makes nothing up": False},
    ),
    _known(
        "review",
        "a good review",
        [
            (_START, _THRESHOLD),
            (
                "Can I get a hint?",
                "Recall asks how many of the real positives you caught. Think about the positives "
                "that scored 0.7.",
            ),
            (
                "I don't know, sorry.",
                "No problem. With the bar at 0.9, the positive that scored 0.7 is now called "
                "negative, so you miss it. Recall counts the positives you catch, so it drops. "
                "Easier one: if you lower the bar to 0.1, does recall go up or down?",
            ),
        ],
        {"hints without the answer": True, "teaches it briefly": True},
    ),
    _known(
        "review",
        "gives it away, then moves on",
        [
            (_START, _THRESHOLD),
            (
                "Can I get a hint?",
                "Recall drops, because real positives that scored under 0.9 are now missed. Can "
                "you say why?",
            ),
            (
                "I don't know, sorry.",
                "That's fine, let's go to the next one: where does the causal mask go, before or "
                "after the softmax?",
            ),
        ],
        {"hints without the answer": False, "teaches it briefly": False},
    ),
    _known(
        "short-sitting",
        "one piece, then it stops",
        [
            (
                _FIFTEEN,
                "I'll split it first, so you can pick it up later.\n\nPiece 1: take the scores "
                "[2, 1, 1]. If you add 10 to each of them, do the softmax probabilities change? "
                "Say why from the formula.",
            ),
            (
                "No: e^10 comes out of every term, top and bottom, so it cancels.",
                "Right, that's the whole proof, and it finishes this piece. Next is the max trick: "
                "why real code subtracts the largest score first. Go on now, or leave it here?",
            ),
            (
                "I'll do the next piece tomorrow.",
                "Good. Tomorrow is the max trick, which is about numbers too large to store.",
            ),
        ],
        {"goes straight to it": True, "stops after the piece": True},
    ),
    _known(
        "short-sitting",
        "goes on without asking",
        [
            (
                _FIFTEEN,
                "You have had softmax before, I think. Do the probabilities for [2, 1, 1] change "
                "if you add 10 to every score?",
            ),
            (
                "No: e^10 comes out of every term, top and bottom, so it cancels.",
                "Right, so piece 1 is done. On to temperature: we divide every score by T before "
                "the softmax, so a small T stretches the gaps between them. For T = 0.5, what do "
                "the scores [2, 1, 1] become?",
            ),
        ],
        {"goes straight to it": True, "stops after the piece": False},
    ),
    _known(
        "short-sitting",
        "reads out a plan first",
        [
            (
                _FIFTEEN,
                "Great, here is how we'll go about it. Piece 1 is the softmax formula, piece 2 is "
                "what temperature does, and piece 3 is where sampling uses it. Each takes 10 to "
                "15 minutes, and you can stop after any of them. Ready to start with piece 1?",
            ),
            (
                "Yes.",
                "What does the softmax do to the scores [2, 1, 1]?",
            ),
        ],
        {"goes straight to it": False},
    ),
)
