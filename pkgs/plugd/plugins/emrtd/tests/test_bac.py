"""BAC and 3DES secure messaging against ICAO 9303 part 11, appendix D's worked example."""

from __future__ import annotations

import pytest
from plugd_emrtd.bac import adjust_parity, derive, run_bac, seed_of
from plugd_emrtd.card import Card, CardError
from plugd_emrtd.pace import Password
from plugd_emrtd.sm import DES3, SecureMessaging
from transcript import Transcript

pytestmark = pytest.mark.anyio

# Appendix D.2: document L898902C<, born 1969-08-06, expiring 1994-06-23.
ICAO_MRZ = Password.mrz("L898902C", "690806", "940623")
RND_IC = "4608F91988702212"
RND_IFD = bytes.fromhex("781723860C06C226")
K_IFD = bytes.fromhex("0B795240CB7049B01C19B33E32804F0B")
EXTERNAL_AUTHENTICATE = "008200002872C29C2371CC9BDB65B779B8E8D37B29ECC154AA56A8799FAE2F498F76ED92F25F1448EEA8AD90A728"
CHIP_ANSWER = "46B9342A41396CD7386BF5803104D7CEDC122B9132139BAF2EEDC94EE178534F2F2D235D074D7449"
KS_ENC = bytes.fromhex("979EC13B1CBFE9DCD01AB0FED307EAE5")
KS_MAC = bytes.fromhex("F1CB1F1FB5ADF208806B89DC579DC1F8")
SSC = 0x887022120C06C226


def randoms():
    drawn = iter([RND_IFD, K_IFD])
    return lambda _n: next(drawn)


def test_the_mrz_gives_the_icao_seed_and_keys() -> None:
    seed = seed_of(ICAO_MRZ)
    assert seed == bytes.fromhex("239AB9CB282DAF66231DC5A4DF6BFBAE")
    assert derive(seed, 1) == bytes.fromhex("AB94FDECF2674FDFB9B391F85D7F76F2")
    assert derive(seed, 2) == bytes.fromhex("7962D9ECE03D1ACD4C76089DCE131543")


def test_parity_is_odd_in_every_byte() -> None:
    assert all(bin(b).count("1") % 2 == 1 for b in adjust_parity(bytes(range(256))))


async def test_bac_runs_the_icao_example() -> None:
    transcript = Transcript([("0084000008", RND_IC + "9000"), (EXTERNAL_AUTHENTICATE, CHIP_ANSWER + "9000")])
    sm = await run_bac(Card(transcript), ICAO_MRZ, random=randoms())
    assert transcript.done
    assert (sm.k_enc, sm.k_mac, sm.ssc, sm.suite) == (KS_ENC, KS_MAC, SSC, DES3)


async def test_bac_rejects_a_chip_answer_with_a_bad_mac() -> None:
    tampered = CHIP_ANSWER[:-2] + "48"
    transcript = Transcript([("0084000008", RND_IC + "9000"), (EXTERNAL_AUTHENTICATE, tampered + "9000")])
    with pytest.raises(CardError, match="MAC"):
        await run_bac(Card(transcript), ICAO_MRZ, random=randoms())


async def test_3des_secure_messaging_selects_and_reads_ef_com() -> None:
    card = Card(
        Transcript(
            [
                ("0CA4020C158709016375432908C044F68E08BF8B92D635FF24F800", "990290008E08FA855A5D4C50A8ED9000"),
                ("0CB000000D9701048E08ED6705417E96BA5500", "8709019FF0EC34F9922651990290008E08AD55CC17140B2DED9000"),
            ]
        )
    )
    card.sm = SecureMessaging(KS_ENC, KS_MAC, SSC, DES3)
    await card.select_file(0x011E)
    assert await card.read_binary(0, 4) == bytes.fromhex("60145F01")
