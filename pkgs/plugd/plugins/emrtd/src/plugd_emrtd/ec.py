"""Short Weierstrass curve arithmetic over prime fields.

PACE generic mapping makes a new generator for every session, and no
library in the venv does point arithmetic on a generator of the caller's
choice: ``cryptography`` hides the curve behind fixed key types. The keys
here are ephemeral, so this code does not try to be constant-time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class Point:
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class Curve:
    """A curve ``y^2 = x^3 + ax + b`` over GF(*p*); ``None`` stands for the point at infinity."""

    name: str
    p: int
    a: int
    b: int
    generator: Point
    order: int

    @property
    def size(self) -> int:
        """Bytes in one coordinate."""
        return (self.p.bit_length() + 7) // 8

    def contains(self, point: Point) -> bool:
        x, y = point.x, point.y
        if not (0 <= x < self.p and 0 <= y < self.p):
            return False
        return (y * y - (x * x * x + self.a * x + self.b)) % self.p == 0

    def add(self, first: Point | None, second: Point | None) -> Point | None:
        if first is None:
            return second
        if second is None:
            return first
        p = self.p
        if first.x == second.x:
            if (first.y + second.y) % p == 0:
                return None
            slope = (3 * first.x * first.x + self.a) * pow(2 * first.y, -1, p) % p
        else:
            slope = (second.y - first.y) * pow(second.x - first.x, -1, p) % p
        x = (slope * slope - first.x - second.x) % p
        return Point(x, (slope * (first.x - x) - first.y) % p)

    def multiply(self, scalar: int, point: Point | None) -> Point | None:
        result: Point | None = None
        addend = point
        while scalar:
            if scalar & 1:
                result = self.add(result, addend)
            addend = self.add(addend, addend)
            scalar >>= 1
        return result

    def encode(self, point: Point) -> bytes:
        """The uncompressed encoding: ``04 || x || y``."""
        return b"\x04" + point.x.to_bytes(self.size) + point.y.to_bytes(self.size)

    def decode(self, data: bytes) -> Point:
        """Parse an uncompressed point and check that it lies on the curve."""
        if len(data) != 1 + 2 * self.size or data[0] != 0x04:
            raise ValueError(f"not an uncompressed {self.name} point: {len(data)} bytes")
        point = Point(int.from_bytes(data[1 : 1 + self.size]), int.from_bytes(data[1 + self.size :]))
        if not self.contains(point):
            raise ValueError(f"point is not on {self.name}")
        return point


# RFC 5639, sections 3.4 and 3.6.
BRAINPOOL_P256R1: Final = Curve(
    name="brainpoolP256r1",
    p=0xA9FB57DBA1EEA9BC3E660A909D838D726E3BF623D52620282013481D1F6E5377,
    a=0x7D5A0975FC2C3057EEF67530417AFFE7FB8055C126DC5C6CE94A4B44F330B5D9,
    b=0x26DC5C6CE94A4B44F330B5D9BBD77CBF958416295CF7E1CE6BCCDC18FF8C07B6,
    generator=Point(
        0x8BD2AEB9CB7E57CB2C4B482FFC81B7AFB9DE27E1E3BD23C23A4453BD9ACE3262,
        0x547EF835C3DAC4FD97F8461A14611DC9C27745132DED8E545C1D54C72F046997,
    ),
    order=0xA9FB57DBA1EEA9BC3E660A909D838D718C397AA3B561A6F7901E0E82974856A7,
)
BRAINPOOL_P384R1: Final = Curve(
    name="brainpoolP384r1",
    p=0x8CB91E82A3386D280F5D6F7E50E641DF152F7109ED5456B412B1DA197FB71123ACD3A729901D1A71874700133107EC53,
    a=0x7BC382C63D8C150C3C72080ACE05AFA0C2BEA28E4FB22787139165EFBA91F90F8AA5814A503AD4EB04A8C7DD22CE2826,
    b=0x04A8C7DD22CE28268B39B55416F0447C2FB77DE107DCD2A62E880EA53EEB62D57CB4390295DBC9943AB78696FA504C11,
    generator=Point(
        0x1D1C64F068CF45FFA2A63A81B7C13F6B8847A3E77EF14FE3DB7FCAFE0CBD10E8E826E03436D646AAEF87B2E247D4AF1E,
        0x8ABE1D7520F9C2A45CB1EB8E95CFD55262B70B29FEEC5864E19C054FF99129280E4646217791811142820341263C5315,
    ),
    order=0x8CB91E82A3386D280F5D6F7E50E641DF152F7109ED5456B31F166E6CAC0425A7CF3AB6AF6B7FC3103B883202E9046565,
)

#: ICAO 9303 part 11, table 6: standardised domain parameters by ID.
STANDARDISED: Final[dict[int, Curve]] = {13: BRAINPOOL_P256R1, 16: BRAINPOOL_P384R1}
