"""Deterministic stratified sampling of claim windows, before adjudication."""

import random
import re


def candidates(text):
    extra = math = False
    seen = set()
    for n, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if re.match(r"^:::\s*extra\b", s):
            extra = True
        if s == ":::":
            extra = False
        if extra:
            continue
        if s == "$$":
            math = not math
            continue
        if not s or s.startswith(("#", ">", "![", "[^", "|", ":::", chr(96)*3)):
            continue
        if re.match(r"^(?:[-*+ ]|[0-9]+[.、])*?(?:题目|问题|例[题\d]|求|试证|证明下|设有|问[:：])", s):
            continue
        if re.search(r"[？?]$", s) or not re.search(
            r"=|≤|≥|[<>]|\\(?:le|ge|iff|implies|in|to|sim)\b|是|为|得到|因此|满足|存在|称作|成立|则|故|当且仅当|至多|必有|等于", s
        ):
            continue
        key = re.sub(r"[\s$*{}\\]|mathrm|left|right|qquad|text|boldsymbol|operatorname|displaystyle", "", s)
        if len(key) < (8 if math else 14) or key in seen:
            continue
        seen.add(key)
        yield n


def sample(text, fingerprint, skips=(0,)*10):
    pool = list(candidates(text))
    if len(pool) < 10 or len(skips) != 10:
        raise ValueError("not enough claim windows or bad skip list")
    for j, skip in enumerate(skips):
        part = pool[j*len(pool)//10:(j+1)*len(pool)//10]
        random.Random(f"31027/{fingerprint}/{j}").shuffle(part)
        if not 0 <= skip < len(part):
            raise ValueError("invalid replacement")
        yield part[skip], len(part)
