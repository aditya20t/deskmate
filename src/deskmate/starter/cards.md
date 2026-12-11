# Review deck

Each card needs a heading, a question, an answer and a schedule line.

### S0001 | dsa | hash maps
Q: Two Sum can be solved in one pass. What does the hash map store?
A: Each value seen so far, mapped to its index. For every number, look up target - number before adding it.
Box: 1 | Due: {today}

### S0002 | ml | precision and recall
Q: A spam filter has high precision but low recall. What does the user notice?
A: Mail marked as spam really is spam, but plenty of spam still reaches the inbox.
Box: 1 | Due: {today}

### S0003 | ml | attention scaling
Q: Why is the dot product in attention divided by the square root of the key dimension?
A: The variance of the dot product grows with the dimension. Scaling keeps softmax out of the region where one weight is near 1 and gradients vanish.
Box: 1 | Due: {today}
