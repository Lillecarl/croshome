#!/usr/bin/env python3
"""Convert a raw ext4 image to Android sparse format for fastboot.

Why: fastboot (host) fails reading raw images >= ~2 GiB
(`Failed reading from userdata`). A sparse file takes the streaming
"sparse" send path instead, which works at any size.

Usage: raw2sparse.py <input.raw.img> <output.sparse.img>
"""
import os
import struct
import sys

BLK = 4096
SEG_BLKS = 4096  # 16 MiB per chunk
RAW, DONTCARE = 0xCAC1, 0xCAC3


def main(src: str, dst: str) -> None:
    total = os.path.getsize(src)
    nblks = total // BLK
    assert total % BLK == 0, total
    chunks = []
    with open(src, "rb") as f:
        for start in range(0, nblks, SEG_BLKS):
            n = min(SEG_BLKS, nblks - start)
            data = f.read(n * BLK)
            if data.count(0) == len(data):
                chunks.append((DONTCARE, n, b""))
            else:
                chunks.append((RAW, n, data))
    with open(dst, "wb") as out:
        out.write(struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12,
                              BLK, nblks, len(chunks), 0))
        for typ, n, data in chunks:
            out.write(struct.pack("<HHII", typ, 0, n, 12 + len(data)))
            if data:
                out.write(data)
    print(f"chunks: {len(chunks)} sparse bytes: {os.path.getsize(dst)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
