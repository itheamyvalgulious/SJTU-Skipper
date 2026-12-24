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


# Ten positional strata. Risk cues describe the content, never the grade.
CUES = (
    r"当且仅当|仅当|必要|充分|除非|假设|前提|满足|任意|所有|必然|恒有|存在|唯一|若|不能",
    r"证明|反证|归纳|推导|因此|于是|从而|故|可得|推出|代入|化简|等价|\\(?:implies|iff|Rightarrow)",
    r"边界|极限|特例|反例|退化|收敛|无穷|最[大小优坏短]|临界|不等式|例外|趋于|\\(?:lim|infty)",
    r"\\(?:int|oint|sum|prod|frac|partial|nabla|sqrt)|[∫∑∇]",
)


def risk(line):
    relations = len(re.findall(r"[=<>≤≥]|\\(?:ge|le|ne|sim|to)\b", line))
    return sum(bool(re.search(c, line)) for c in CUES) + int(relations >= 2)


def sample(text, fingerprint):
    """Yield (stratum, size, ordinary lines, stress line). Lines are one-based."""
    pool = list(candidates(text))
    if len(pool) < 40:
        raise ValueError("need four distinct windows per stratum")
    lines = text.splitlines()
    for j in range(10):
        part = pool[j*len(pool)//10:(j+1)*len(pool)//10]
        random.Random(f"31027/{fingerprint}/{j}").shuffle(part)
        stress = max(part[3:], key=lambda n: risk(lines[n-1]))
        yield j+1, len(part), tuple(part[:3]), stress
