#!/usr/bin/env python3
"""
HB Sentinel - near-duplicate story detection

Cross-feed dedupe used to rely on identical canonical URLs or identical normalised headlines,
which misses the common case: the same wire story republished under a rewritten headline.

This module scores overlap with shingles, Jaccard, MinHash and one exact headline rule.
Everything is deterministic and standard-library only:

1. `shingles(text)` turns the first part of a title+summary into overlapping n-grams.
2. `signature(shingles)` is a MinHash sketch: 64 fixed permutations, so two sketches can be
   compared with a single pass and stored compactly.
3. `bands(signature)` splits the sketch into 16 band keys. Two documents sharing any band key
   are candidates (locality-sensitive hashing), which keeps the comparison count small instead
   of comparing every new item with every stored one.
4. `jaccard(a, b)` is the exact score; only candidates that pass the LSH filter pay for it.

Two kinds of evidence decide a group, and `group_evidence()` is the single place that does it:

* the **headline**, by `headline_extension()`: one headline is the other with a qualifier added
  or dropped at either end, which is how the wires republish a story; and
* the **content**, by Jaccard over the title+summary, which still catches two outlets that
  rewrote the headline but carried the same text.

The headline is tested separately because a summary comparison drowns the one part both copies
actually share: two outlets that write their own summary turn a perfect headline match into
0.14. The headline rule is exact rather than a score, so a substituted fact ("Ohio" for
"Texas") cannot slip through on a long headline; the caller's threshold
(`WATCHDOG_SIMILARITY`, default 0.7) tunes the content comparison and, at 0, disables the pass.
Near-duplicates are grouped into the same story; they are never silently discarded.
"""
import hashlib
import re

SHINGLE_WORDS = 4
SIGNATURE_SIZE = 64
BAND_COUNT = 16
ROWS_PER_BAND = SIGNATURE_SIZE // BAND_COUNT
PRIME = (1 << 61) - 1
TEXT_LIMIT = 500
HEADLINE_LIMIT = 200
DEFAULT_THRESHOLD = 0.7
# Below five words a headline is too generic for "the same headline plus a qualifier" to mean
# anything: "Acme Fiber raises prices" would match almost any follow-up.
MIN_HEADLINE_WORDS = 5
MIN_CONTENT_SHINGLES = 8

_WORD_RE = re.compile(r"[a-z0-9]+")


def _hash_bytes(value):
    return int.from_bytes(hashlib.blake2b(value.encode("utf-8"), digest_size=8).digest(), "big")


def _coefficients(size=SIGNATURE_SIZE):
    """Fixed (a, b) pairs, derived from the index so the sketch never changes between runs."""
    pairs = []
    for index in range(size):
        a = _hash_bytes(f"a:{index}") % (PRIME - 1) + 1
        b = _hash_bytes(f"b:{index}") % PRIME
        pairs.append((a, b))
    return tuple(pairs)


COEFFICIENTS = _coefficients()


def normalise(text, limit=TEXT_LIMIT):
    """Lower-case words, punctuation dropped, capped so cost per item is bounded."""
    words = _WORD_RE.findall((text or "").lower())
    return " ".join(words)[:limit]


def shingles(text, size=SHINGLE_WORDS):
    """Overlapping word n-grams. Very short text becomes a single shingle (or none)."""
    words = _WORD_RE.findall((text or "").lower())
    if not words:
        return set()
    if len(words) <= size:
        return {" ".join(words)}
    return {" ".join(words[index:index + size])
            for index in range(len(words) - size + 1)}


def signature(shingle_set):
    """64-value MinHash sketch; empty input has an empty sketch."""
    if not shingle_set:
        return ()
    hashes = [_hash_bytes(shingle) for shingle in shingle_set]
    return tuple(min((a * value + b) % PRIME for value in hashes)
                 for a, b in COEFFICIENTS)


def bands(minhash):
    """(band index, band key) pairs for locality-sensitive candidate lookup."""
    out = []
    for band in range(BAND_COUNT):
        start = band * ROWS_PER_BAND
        chunk = minhash[start:start + ROWS_PER_BAND]
        if len(chunk) < ROWS_PER_BAND:
            break
        out.append((band, format(_hash_bytes(",".join(str(value) for value in chunk)), "x")))
    return out


def jaccard(left, right):
    """Exact Jaccard similarity of two shingle sets, in 0.0-1.0."""
    if not left or not right:
        return 0.0
    union = len(left | right)
    return len(left & right) / union if union else 0.0


def containment(left, right):
    """Share of the *smaller* set that both sets have, in 0.0-1.0.

    Used for reporting how much two headlines have in common. Grouping does not use it on its
    own: a substituted fact at the end of a long headline still leaves 6/7 of the shingles
    shared, so `headline_extension()` is the rule that decides.
    """
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def similarity(left_text, right_text):
    """Convenience: shingles + Jaccard for two strings."""
    return jaccard(shingles(left_text), shingles(right_text))


def document_text(title, excerpt=""):
    """The canonical text a sketch is built from: headline plus the bounded summary."""
    return normalise(f"{title or ''} {excerpt or ''}")


def headline_text(title):
    """The headline alone: the part of an item that names the event, bounded."""
    return normalise(title, HEADLINE_LIMIT)


def headline_shingles(title, size=SHINGLE_WORDS):
    """Overlapping n-grams of the headline only, without the summary that dilutes them."""
    return shingles(headline_text(title), size)


def headline_words(title):
    """The headline as a bounded word list, for the extension test."""
    return _WORD_RE.findall(headline_text(title))


def headline_extension(left_title, right_title):
    """Whether one headline is the other with a qualifier added or dropped at either end.

    This is the shape a republished wire story takes: "FTC sues Acme Fiber over deceptive
    billing" and "FTC sues Acme Fiber over deceptive billing practices". It is deliberately
    exact: a substituted fact, an inserted word or a reordered headline is a different
    headline, and has to earn a group from the content comparison instead. The shorter
    headline must be a real one (`MIN_HEADLINE_WORDS`) so a generic stub cannot absorb
    everything that starts the same way.
    """
    left = headline_words(left_title)
    right = headline_words(right_title)
    if not left or not right:
        return False
    if len(left) <= len(right):
        shorter, longer = left, right
    else:
        shorter, longer = right, left
    if len(shorter) < MIN_HEADLINE_WORDS:
        return False
    return shorter == longer[:len(shorter)] or shorter == longer[len(longer) - len(shorter):]


def group_evidence(title, excerpt, other_title, other_excerpt, threshold=DEFAULT_THRESHOLD):
    """Whether two items are the same story, and which evidence says so.

    Returns `None` when they are not, or a dict:

    * `method` — `headline` or `content`, the evidence that decided it;
    * `score` — 1.0 for a headline extension, the Jaccard score for content;
    * `headline`, `body` — both measures, so a caller can show what was and was not shared.

    Headline agreement is checked first because it is the signal a republished wire story
    keeps; content agreement remains, so two outlets that rewrote the headline but carried the
    same text still group. A threshold of 0 disables grouping entirely.
    """
    if threshold <= 0:
        return None
    body = shingles(document_text(title, excerpt))
    other_body = shingles(document_text(other_title, other_excerpt))
    body_score = None
    if len(body) >= MIN_CONTENT_SHINGLES and other_body:
        body_score = jaccard(body, other_body)
    headline_score = containment(headline_shingles(title), headline_shingles(other_title))
    if headline_extension(title, other_title):
        return {"method": "headline", "score": 1.0,
                "headline": headline_score, "body": body_score}
    if body_score is not None and body_score >= threshold:
        return {"method": "content", "score": body_score,
                "headline": headline_score, "body": body_score}
    return None
