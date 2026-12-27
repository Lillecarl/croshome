"""PACE-GM and secure messaging against the ICAO 9303 part 11 worked example (appendix G.1).

The APDU transcript and the fixed terminal keys are those in gmrtd's
``pace/pace_test.go`` and ``iso7816/nfc_session_test.go``, which take them
from the ICAO example.
"""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric import ec as pyca_ec
from plugd_emrtd import ec
from plugd_emrtd.card import Card, CardError
from plugd_emrtd.pace import Mapping, Password, kdf, map_generic, parse_card_access, public_key_template, run_pace
from plugd_emrtd.sm import SecureMessaging
from transcript import Transcript

pytestmark = pytest.mark.anyio

ICAO_CARD_ACCESS = bytes.fromhex("31143012060A04007F0007020204020202010202010D")
OUR_CARD_ACCESS = bytes.fromhex("31283012060a04007f000702020402040201020201103012060a04007f00070202040604020102020110")
ICAO_MRZ = Password.mrz("T22000129", "640812", "101031")
K_PI = bytes.fromhex("89DED1B26624EC1E634C1989302849DD")
NONCE = bytes.fromhex("3F00C4D39D153F2B2A214A078D899B22")
K_ENC = bytes.fromhex("F5F0E35C0D7161EE6724EE513A0D9A7F")
K_MAC = bytes.fromhex("FE251C7858B356B24514B3BD5F4297D1")
PACE_GM_TRANSCRIPT = [
    ("0022C1A412800A04007F0007020204020283010184010D", "9000"),
    ("10860000027C0000", "7C12801095A3A016522EE98D01E76CB6B98B42C39000"),
    (
        "10860000457C438141047ACF3EFC982EC45565A4B155129EFBC74650DCBFA6362D896FC70262E0C2CC5E"
        "544552DCB6725218799115B55C9BAA6D9F6BC3A9618E70C25AF71777A9C4922D00",
        "7C43824104824FBA91C9CBE26BEF53A0EBE7342A3BF178CEA9F45DE0B70AA601651FBA3F5730D8C879AA"
        "A9C9F73991E61B58F4D52EB87A0A0C709A49DC63719363CCD13C549000",
    ),
    (
        "10860000457C438341042DB7A64C0355044EC9DF190514C625CBA2CEA48754887122F3A5EF0D5EDD301C"
        "3556F3B3B186DF10B857B58F6A7EB80F20BA5DC7BE1D43D9BF850149FBB3646200",
        "7C438441049E880F842905B8B3181F7AF7CAA9F0EFB743847F44A306D2D28C1D9EC65DF6DB7764B22277"
        "A2EDDC3C265A9F018F9CB852E111B768B326904B59A0193776F0949000",
    ),
    ("008600000C7C0A8508C2B0BD78D94BA86600", "7C0A86083ABB9674BCE93C089000"),
]
TERMINAL_MAPPING_KEY = 0x7F4EF07B9EA82FD78AD689B38D0BC78CF21F249D953BC46F4C6E19259C010F99
TERMINAL_AGREEMENT_KEY = 0xA73FB703AC1436A18E0CFA5ABB3F7BEC7A070E7A6788486BEE230C4A22762595


@pytest.mark.parametrize(
    ("curve", "pyca"),
    [(ec.BRAINPOOL_P256R1, pyca_ec.BrainpoolP256R1()), (ec.BRAINPOOL_P384R1, pyca_ec.BrainpoolP384R1())],
)
def test_curve_constants_agree_with_openssl(curve: ec.Curve, pyca: pyca_ec.EllipticCurve) -> None:
    secret = 0x1234567890ABCDEF1234567890ABCDEF
    expected = pyca_ec.derive_private_key(secret, pyca).public_key().public_numbers()
    point = curve.multiply(secret, curve.generator)
    assert (point.x, point.y) == (expected.x, expected.y)
    assert curve.multiply(curve.order, curve.generator) is None


def test_card_access_of_our_card() -> None:
    infos = parse_card_access(OUR_CARD_ACCESS)
    assert [(i.mapping, i.key_length, i.parameter_id, i.curve) for i in infos] == [
        (Mapping.GM, 32, 16, ec.BRAINPOOL_P384R1),
        (Mapping.CAM, 32, 16, ec.BRAINPOOL_P384R1),
    ]


def test_mrz_password_derives_the_icao_key() -> None:
    assert kdf(ICAO_MRZ.secret, 3, 16) == K_PI


def test_can_password_is_the_digits() -> None:
    assert Password.can("123456").secret == b"123456"
    assert Password.can("123456").reference == 2
    with pytest.raises(ValueError, match="6 digits"):
        Password.can("12345a")


def test_generic_mapping_matches_icao() -> None:
    shared = ec.Point(
        0x60332EF2450B5D247EF6D3868397D398852ED6E8CAF6FFEEF6BF85CA57057FD5,
        0x0840CA7415BAF3E43BD414D35AA4608B93A2CAF3A4E3EA4E82C9C13D03EB7181,
    )
    mapped = map_generic(ec.BRAINPOOL_P256R1, NONCE, shared)
    assert mapped == ec.Point(
        0x8CED63C91426D4F0EB1435E7CB1D74A46723A0AF21C89634F65A9AE87A9265E2,
        0x8C879506743F8611AC33645C5B985C80B5F09A0B83407C1B6A4D857AE76FE522,
    )


def test_public_key_template_matches_icao() -> None:
    chip = ec.Point(
        0x9E880F842905B8B3181F7AF7CAA9F0EFB743847F44A306D2D28C1D9EC65DF6DB,
        0x7764B22277A2EDDC3C265A9F018F9CB852E111B768B326904B59A0193776F094,
    )
    oid = bytes.fromhex("04007F00070202040202")
    assert public_key_template(oid, ec.BRAINPOOL_P256R1.encode(chip)) == bytes.fromhex(
        "7F494F060A04007F000702020402028641049E880F842905B8B3181F7AF7CAA9F0EFB743847F44A306D2D2"
        "8C1D9EC65DF6DB7764B22277A2EDDC3C265A9F018F9CB852E111B768B326904B59A0193776F094"
    )


async def test_pace_gm_runs_the_icao_example() -> None:
    card = Card(Transcript(PACE_GM_TRANSCRIPT))
    keys = iter([TERMINAL_MAPPING_KEY, TERMINAL_AGREEMENT_KEY])
    sm = await run_pace(card, parse_card_access(ICAO_CARD_ACCESS)[0], ICAO_MRZ, keygen=lambda _curve: next(keys))
    assert (sm.k_enc, sm.k_mac, sm.ssc) == (K_ENC, K_MAC, 0)
    assert card.transport.done


async def test_pace_rejects_a_wrong_chip_token() -> None:
    bad = [*PACE_GM_TRANSCRIPT[:-1], (PACE_GM_TRANSCRIPT[-1][0], "7C0A86083ABB9674BCE93C099000")]
    keys = iter([TERMINAL_MAPPING_KEY, TERMINAL_AGREEMENT_KEY])
    with pytest.raises(CardError, match="chip's authentication token"):
        await run_pace(
            Card(Transcript(bad)), parse_card_access(ICAO_CARD_ACCESS)[0], ICAO_MRZ, keygen=lambda _c: next(keys)
        )


async def test_secure_messaging_reads_ef_com() -> None:
    card = Card(
        Transcript(
            [
                (
                    "0CA4020C1D8711011D35E7EB510E21A0DD12380D9AD2B92D8E0828CB68B81D3FAFC000",
                    "990290008E08E083EAA61ADABFCE9000",
                ),
                (
                    "0CB000000D9701048E084AFC933E0CDBE5F000",
                    "871101D8059A9CF835105082CA2B1837E4AEC0990290008E08B36DB56761D706BB9000",
                ),
                (
                    "0CB000040D9701168E0811F7EFC907D1F27400",
                    "87210142E919C115FAF69350B01813D77A9E8D91912A7F717AFD073F199070E61B79C6990290008E083382E3D983F441369000",
                ),
            ]
        )
    )
    card.sm = SecureMessaging(
        k_enc=bytes.fromhex("74B94F408BBB2CD92571FD5B6370A94CCE7A2FA42AE3EB4DA47B97CE6EAA24C6"),
        k_mac=bytes.fromhex("9E28D5D9FF1D979BE752E8926BF0E1D35A440FC0AEFC4AA3BC5610055AC8B113"),
        ssc=0x20,
    )
    assert await card.read_file(0x011E) == bytes.fromhex("60185F0104303130385F36063034303030305C06617563766D6E")
    assert card.sm.ssc == 0x26


async def test_secure_messaging_rejects_a_tampered_answer() -> None:
    card = Card(
        Transcript(
            [
                (
                    "0CA4020C1D8711011D35E7EB510E21A0DD12380D9AD2B92D8E0828CB68B81D3FAFC000",
                    "990290008E08E083EAA61ADABFCF9000",
                )
            ]
        )
    )
    card.sm = SecureMessaging(
        k_enc=bytes.fromhex("74B94F408BBB2CD92571FD5B6370A94CCE7A2FA42AE3EB4DA47B97CE6EAA24C6"),
        k_mac=bytes.fromhex("9E28D5D9FF1D979BE752E8926BF0E1D35A440FC0AEFC4AA3BC5610055AC8B113"),
        ssc=0x20,
    )
    with pytest.raises(CardError, match="MAC"):
        await card.select_file(0x011E)
