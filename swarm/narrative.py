"""Narrative taxonomy and copycat detection (pure functions; H.O.M.E.R wraps them)."""
from __future__ import annotations

import re
from collections import defaultdict, deque

LEXICON: dict[str, tuple[str, ...]] = {
    "ai": ("ai", "gpt", "agent", "bot", "neural", "llm", "grok", "claude", "openai", "robot", "agi", "model", "sentient"),
    "dog": ("dog", "doge", "shib", "inu", "puppy", "pup", "woof", "bonk", "wif", "hound", "corgi"),
    "cat": ("cat", "kitty", "kitten", "meow", "neko", "popcat", "mew", "purr"),
    "frog": ("pepe", "frog", "kek", "toad", "ribbit"),
    "politics": ("trump", "maga", "biden", "harris", "vote", "election", "putin", "president", "kamala", "congress"),
    "celeb": ("elon", "musk", "kanye", "drake", "swift", "taylor", "diddy", "mrbeast", "tate", "kardashian"),
    "food": ("pizza", "burger", "taco", "sushi", "ramen", "coffee", "cheese", "banana", "chicken", "fries", "donut"),
    "animal": ("monkey", "ape", "bear", "bull", "fish", "whale", "penguin", "hamster", "duck", "pig", "cow", "wolf"),
    "anime": ("anime", "waifu", "naruto", "goku", "senpai", "chan", "kun", "manga", "otaku"),
    "crypto_meta": ("sol", "pump", "moon", "gem", "100x", "rug", "degen", "wagmi", "hodl", "alpha", "pumpfun", "solana"),
    "event": ("olympic", "world", "cup", "movie", "game", "update", "news", "breaking"),
}
_WORD = re.compile(r"[a-z0-9]+")


def words(*texts: str) -> list[str]:
    out: list[str] = []
    for t in texts:
        out += _WORD.findall((t or "").lower())
    return out


def categorize(name: str, symbol: str) -> str:
    ws = words(name, symbol)
    sset = set(ws)
    best, hit = "other", 0
    for cat, keys in LEXICON.items():
        n = sum(1 for k in keys if k in sset or any(w.startswith(k) and len(k) >= 4 for w in ws))
        if n > hit:
            best, hit = cat, n
    return best


def norm_symbol(s: str) -> str:
    return "".join(_WORD.findall((s or "").lower()))


class CopycatIndex:
    """Rolling index of recently launched names for copycat similarity and 'heat' (how many launches share a word lately).

    Similarity is the best Jaccard overlap of word sets among recent tokens sharing at least one word, with an exact (normalised)
    symbol match counting as 1.0. Entries older than ``horizon_s`` are expired lazily."""

    def __init__(self, horizon_s: float = 6 * 3600):
        self.horizon = horizon_s
        self.q: deque = deque()                       # (ts, mint, wordset, symbol_norm)
        self.by_word: dict[str, set] = defaultdict(set)
        self.by_sym: dict[str, set] = defaultdict(set)
        self.sets: dict[str, frozenset] = {}

    def _expire(self, now: float) -> None:
        while self.q and now - self.q[0][0] > self.horizon:
            _, mint, ws, sym = self.q.popleft()
            for w in ws:
                self.by_word[w].discard(mint)
                if not self.by_word[w]:
                    del self.by_word[w]
            self.by_sym[sym].discard(mint)
            if not self.by_sym[sym]:
                del self.by_sym[sym]
            self.sets.pop(mint, None)

    def query(self, mint: str, name: str, symbol: str, now: float) -> tuple[float, int, str | None]:
        """(similarity to the closest earlier launch, number of earlier launches sharing a word, that launch's mint)."""
        self._expire(now)
        ws = frozenset(w for w in words(name, symbol) if len(w) >= 3)
        sym = norm_symbol(symbol)
        best, who = 0.0, None
        if sym and len(sym) >= 2:
            others = self.by_sym.get(sym, set()) - {mint}
            if others:
                best, who = 1.0, next(iter(others))
        shared: set = set()
        for w in ws:
            shared |= self.by_word.get(w, set())
        shared.discard(mint)
        for m in shared:
            o = self.sets.get(m)
            if o:
                j = len(ws & o) / max(len(ws | o), 1)
                if j > best:
                    best, who = j, m
        return best, len(shared), who

    def add(self, mint: str, name: str, symbol: str, now: float) -> None:
        ws = frozenset(w for w in words(name, symbol) if len(w) >= 3)
        sym = norm_symbol(symbol)
        self.q.append((now, mint, ws, sym))
        self.sets[mint] = ws
        for w in ws:
            self.by_word[w].add(mint)
        self.by_sym[sym].add(mint)
