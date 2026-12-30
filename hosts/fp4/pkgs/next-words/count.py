"""The words that most often follow each common word, from a corpus of sentences.

Reads gzip text, one sentence a line, such as OPUS' OpenSubtitles mono files.
Writes one line per word that has followers, most common word first: the
word, a tab, its followers, best first, separated by spaces, a tab, how often
each followed it, a tab, and how often anything in the vocabulary did. The
keyboard weighs a follower by how much likelier the word makes it than it is
alone (domicile-svelte#104); a reader of the first two columns alone sees the
older format. Only words in the frequency list count, so names and typos
drop out.
"""

from __future__ import annotations

import argparse
import re
import sys
import zlib
from pathlib import Path
from typing import TYPE_CHECKING, Final

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The shell's word: letters, marks and apostrophes (predict.ts wordBefore).
WORD: Final = re.compile(r"[^\W\d_](?:[^\W\d_]|')*")
#: Pairs counted before they are merged into the totals.
CHUNK: Final = 4_000_000
READ: Final = 1 << 20


def lines_of(path: Path) -> Iterator[str]:
    """Lines of a gzip file. A file cut short (a byte range) ends at its last whole line."""
    inflate = zlib.decompressobj(zlib.MAX_WBITS | 16)
    rest = b""
    with path.open("rb") as file:
        while block := file.read(READ):
            try:
                data = rest + inflate.decompress(block)
            except zlib.error:
                break
            *whole, rest = data.split(b"\n")
            for line in whole:
                yield line.decode("utf-8", errors="replace")
            if inflate.eof:
                break


def vocabulary(path: Path, size: int) -> dict[str, int]:
    """The first ``size`` words of a frequency list, each with its rank."""
    words: dict[str, int] = {}
    for line in path.read_text().splitlines():
        word = line.split(" ", 1)[0]
        if word and word not in words:
            words[word] = len(words)
            if len(words) == size:
                break
    return words


def totals(
    lines: Iterator[str], ids: dict[str, int], heads: int
) -> tuple[np.ndarray, np.ndarray]:
    """Each pair's code (first id x vocabulary size + second id) and count, codes sorted."""
    span = len(ids)
    codes = np.empty(0, dtype=np.int64)
    counts = np.empty(0, dtype=np.int64)
    pending: list[int] = []

    def merge() -> None:
        nonlocal codes, counts
        new, new_counts = np.unique(
            np.array(pending, dtype=np.int64), return_counts=True
        )
        joined = np.concatenate([codes, new])
        weights = np.concatenate([counts, new_counts])
        order = np.argsort(joined, kind="stable")
        joined, weights = joined[order], weights[order]
        starts = np.flatnonzero(np.r_[True, joined[1:] != joined[:-1]])
        codes, counts = joined[starts], np.add.reduceat(weights, starts)
        pending.clear()

    for line in lines:
        previous = -1
        for word in WORD.findall(line.lower()):
            current = ids.get(word, -1)
            if 0 <= previous < heads and current >= 0:
                pending.append(previous * span + current)
            previous = current
        if len(pending) >= CHUNK:
            merge()
    if pending:
        merge()
    return codes, counts


def table(
    codes: np.ndarray, counts: np.ndarray, words: list[str], followers: int
) -> list[str]:
    span = len(words)
    heads, tails = np.divmod(codes, span)
    # By head, then by count, most first: a stable sort on count, then on head.
    order = np.argsort(-counts, kind="stable")
    order = order[np.argsort(heads[order], kind="stable")]
    lines: list[str] = []
    start = 0
    while start < len(order):
        head = heads[order[start]]
        end = start
        while end < len(order) and heads[order[end]] == head:
            end += 1
        best = order[start : start + followers]
        names = " ".join(words[tails[at]] for at in best)
        often = " ".join(str(counts[at]) for at in best)
        lines.append(
            f"{words[head]}\t{names}\t{often}\t{counts[order[start:end]].sum()}"
        )
        start = end
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("corpus", type=Path)
    parser.add_argument(
        "words", type=Path, help="frequency list, a word and its count a line"
    )
    parser.add_argument("--vocabulary", type=int, default=50_000)
    parser.add_argument("--heads", type=int, default=20_000)
    parser.add_argument("--followers", type=int, default=16)
    args = parser.parse_args()
    ids = vocabulary(args.words, args.vocabulary)
    codes, counts = totals(lines_of(args.corpus), ids, args.heads)
    print(
        f"{int(counts.sum())} pairs, {len(codes)} distinct", file=sys.stderr, flush=True
    )
    sys.stdout.write("\n".join(table(codes, counts, list(ids), args.followers)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
