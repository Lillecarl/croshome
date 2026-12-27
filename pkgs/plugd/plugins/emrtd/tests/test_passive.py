"""Passive Authentication against a fake country PKI, one test per check."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import ec as cec
from cryptography.hazmat.primitives.asymmetric import rsa
from pki import DAY, DG1, DG2, NOW, Country, Csca, files
from plugd_emrtd.passive import NAMED, Result, State, Step, Trust, Verdict, load_authority, load_crl, verify
from test_document import SOD as GARBAGE_SOD

if TYPE_CHECKING:
    from plugd_emrtd import ec


@pytest.fixture(scope="module")
def country() -> Country:
    return Country()


def trust(country: Country, crl: bytes | None = None) -> Trust:
    authorities = (load_authority(country.csca.der),)
    return Trust(authorities, load_crl(crl or country.csca.crl(), authorities))


def states(verdict: Verdict) -> dict[Step, State]:
    return {c.step: c.state for c in verdict.checks}


def failed(verdict: Verdict) -> list[Step]:
    return [c.step for c in verdict.checks if c.state is not State.PASS]


@pytest.mark.parametrize("curve", list(NAMED), ids=lambda c: c.name)
def test_curve_constants_are_the_named_curves(curve: ec.Curve) -> None:
    assert curve.contains(curve.generator)
    assert curve.multiply(curve.order, curve.generator) is None
    point = cec.derive_private_key(1, NAMED[curve]()).public_key().public_numbers()
    assert (point.x, point.y) == (curve.generator.x, curve.generator.y)


def test_the_fixture_certificates_carry_explicit_parameters(country: Country) -> None:
    with pytest.raises(UnsupportedAlgorithm):
        x509.load_der_x509_certificate(country.csca.der).public_key()
    with pytest.raises(UnsupportedAlgorithm):
        x509.load_der_x509_certificate(country.signer_der).public_key()


def test_a_genuine_document_is_valid(country: Country) -> None:
    verdict = verify(files(country.sod().der()), trust(country), NOW)
    assert failed(verdict) == []
    assert verdict.result is Result.VALID
    assert verdict.signer == "CN=Document Signer,C=UT"
    assert verdict.issuer == "CN=CSCA,C=UT"


def test_an_rsa_pss_document_signer_is_valid() -> None:
    country = Country()
    key = rsa.generate_private_key(65537, 2048)
    signer = country.csca.issue(key)
    verdict = verify(files(country.sod(signer_der=signer, key=key).der()), trust(country), NOW)
    assert failed(verdict) == []


def test_a_changed_data_group_fails(country: Country) -> None:
    verdict = verify(files(country.sod().der(), DG1=DG1 + b"\x00"), trust(country), NOW)
    assert failed(verdict) == [Step.DATA_GROUPS]
    assert verdict.result is Result.INVALID
    assert "DG1" in next(c.detail for c in verdict.checks if c.step is Step.DATA_GROUPS)


def test_a_data_group_the_security_object_lacks_fails(country: Country) -> None:
    sod = country.sod(groups={1: DG1, 2: DG2}).der()
    assert failed(verify(files(sod), trust(country), NOW)) == [Step.DATA_GROUPS]


def test_a_missing_face_fails(country: Country) -> None:
    document = files(country.sod().der())
    del document["DG2"]
    assert failed(verify(document, trust(country), NOW)) == [Step.DATA_GROUPS]


def test_an_unknown_hash_fails_the_security_object(country: Country) -> None:
    verdict = verify(files(country.sod(hash_algorithm="md5").der()), trust(country), NOW)
    assert states(verdict)[Step.SECURITY_OBJECT] is State.FAIL
    assert all(c.state is State.SKIPPED for c in verdict.checks[1:])


def test_a_wrong_signed_digest_fails(country: Country) -> None:
    verdict = verify(files(country.sod(digest=bytes(32)).der()), trust(country), NOW)
    assert failed(verdict) == [Step.SIGNED_DIGEST]


def test_a_signature_by_another_key_fails(country: Country) -> None:
    impostor = cec.generate_private_key(cec.BrainpoolP384R1())
    verdict = verify(files(country.sod(key=impostor).der()), trust(country), NOW)
    assert failed(verdict) == [Step.SIGNATURE]


def test_a_stranger_csca_fails_the_issuer(country: Country) -> None:
    stranger = Country()
    verdict = verify(files(stranger.sod().der()), trust(country), NOW)
    assert states(verdict)[Step.ISSUER] is State.FAIL
    assert verdict.result is Result.INVALID


def test_a_same_named_csca_with_another_key_fails_the_issuer(country: Country) -> None:
    twin = Country(Csca(common=country.csca.common))
    verdict = verify(files(twin.sod().der()), trust(country), NOW)
    assert states(verdict)[Step.ISSUER] is State.FAIL


def test_an_expired_document_signer_fails(country: Country) -> None:
    verdict = verify(files(country.sod().der()), trust(country), NOW + 3100 * DAY)
    assert states(verdict)[Step.VALIDITY] is State.FAIL


def test_an_expired_csca_fails() -> None:
    country = Country(Csca(after=NOW - DAY))
    verdict = verify(files(country.sod().der()), trust(country), NOW)
    assert states(verdict)[Step.VALIDITY] is State.FAIL


def test_a_revoked_document_signer_fails(country: Country) -> None:
    verdict = verify(files(country.sod().der()), trust(country, country.csca.crl(revoked=(7,))), NOW)
    assert failed(verdict) == [Step.REVOCATION]
    assert verdict.result is Result.INVALID


def test_no_revocation_list_is_incomplete(country: Country) -> None:
    authorities = (load_authority(country.csca.der),)
    verdict = verify(files(country.sod().der()), Trust(authorities), NOW)
    assert states(verdict)[Step.REVOCATION] is State.SKIPPED
    assert verdict.result is Result.INCOMPLETE


def test_an_out_of_date_revocation_list_is_incomplete(country: Country) -> None:
    stale = country.csca.crl(last=NOW - 60 * DAY, next_=NOW - DAY)
    verdict = verify(files(country.sod().der()), trust(country, stale), NOW)
    assert states(verdict)[Step.REVOCATION] is State.SKIPPED
    assert verdict.result is Result.INCOMPLETE


def test_a_revocation_list_from_a_stranger_is_refused(country: Country) -> None:
    twin = Csca(common=country.csca.common)
    with pytest.raises(ValueError, match="no trusted CSCA"):
        load_crl(twin.crl(), (load_authority(country.csca.der),))


@pytest.mark.parametrize("sod", [GARBAGE_SOD, b"", b"\x77\x05\x30\x03\x02\x01", b"\x30\x00"])
def test_a_malformed_security_object_fails_without_raising(country: Country, sod: bytes) -> None:
    verdict = verify(files(sod), trust(country), NOW)
    assert states(verdict)[Step.SECURITY_OBJECT] is State.FAIL
    assert [c.step for c in verdict.checks] == [s for s in Step if s is not Step.CHIP]


def test_no_security_object_fails(country: Country) -> None:
    document = files(b"")
    del document["EF.SOD"]
    assert states(verify(document, trust(country), NOW))[Step.SECURITY_OBJECT] is State.FAIL


def test_details_carry_no_file_contents(country: Country) -> None:
    secret = b"\x61\x05\x5f\x1fSECRETNAME"
    verdict = verify(files(country.sod().der(), DG1=secret), trust(country), NOW)
    text = repr(verdict)
    assert "SECRETNAME" not in text
    assert secret.hex() not in text


def test_the_pinned_cscas_load() -> None:
    from pathlib import Path

    from plugd_emrtd import Emrtd

    paths = sorted(Path(Emrtd.Config().cscas).glob("*.der"))
    authorities = [load_authority(p.read_bytes()) for p in paths]
    assert len(authorities) == 3
    assert all("C=SE" in a.subject for a in authorities)
