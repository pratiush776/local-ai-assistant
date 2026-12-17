"""Cardinal words for literal English durations and clock times."""

_SMALL = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
VALUES = {name: i for i, name in enumerate(_SMALL) if i}
for i, name in enumerate(_TENS, start=2):
    VALUES[name] = i * 10
    VALUES.update(
        {f"{name} {one}": i * 10 + j for j, one in enumerate(_SMALL[1:10], start=1)}
    )
