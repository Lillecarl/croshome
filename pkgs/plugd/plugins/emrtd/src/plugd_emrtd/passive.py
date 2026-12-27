"""Passive Authentication (ICAO 9303-11 section 5.1): the chip's files against the issuing country's CSCAs.

Details in a :class:`Check` are fixed strings and file names, never file
contents: a verdict goes to apps and logs, card data does not.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from asn1crypto import algos, cms, core, keys
from asn1crypto import x509 as ax509
from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec as cec
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from plugd_emrtd import ec, tlv

if TYPE_CHECKING:
    import datetime
    from collections.abc import Mapping

    from cryptography.hazmat.primitives.asymmetric.types import CertificatePublicKeyTypes

LDS_SECURITY_OBJECT: Final = "2.23.136.1.1.1"
EF_SOD_TAG: Final = 0x77
#: Data groups a verdict requires: the MRZ and the face.
REQUIRED: Final = ("DG1", "DG2")
HASHES: Final[dict[str, type[hashes.HashAlgorithm]]] = {
    "sha1": hashes.SHA1,
    "sha224": hashes.SHA224,
    "sha256": hashes.SHA256,
    "sha384": hashes.SHA384,
    "sha512": hashes.SHA512,
}
NAMED: Final[dict[ec.Curve, type[cec.EllipticCurve]]] = {
    ec.BRAINPOOL_P256R1: cec.BrainpoolP256R1,
    ec.BRAINPOOL_P384R1: cec.BrainpoolP384R1,
    ec.BRAINPOOL_P512R1: cec.BrainpoolP512R1,
    ec.SECP256R1: cec.SECP256R1,
    ec.SECP384R1: cec.SECP384R1,
    ec.SECP521R1: cec.SECP521R1,
}


class Step(StrEnum):
    SECURITY_OBJECT = "security-object"
    DATA_GROUPS = "data-groups"
    SIGNED_DIGEST = "signed-digest"
    SIGNATURE = "signature"
    ISSUER = "issuer"
    VALIDITY = "validity"
    REVOCATION = "revocation"
    #: Chip Authentication: the read runs it, and :func:`verify` reports what the read found.
    CHIP = "chip"


class State(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    SKIPPED = "skipped"


class Result(StrEnum):
    VALID = "valid"
    INVALID = "invalid"
    #: Nothing failed, but a check could not run: no current revocation list, say.
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True)
class Check:
    step: Step
    state: State
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Verdict:
    checks: tuple[Check, ...]
    #: Subject of the document signer certificate, RFC 4514.
    signer: str = ""
    #: Subject of the CSCA that issued it.
    issuer: str = ""

    @property
    def result(self) -> Result:
        states = {c.state for c in self.checks}
        if State.FAIL in states:
            return Result.INVALID
        if State.SKIPPED in states:
            return Result.INCOMPLETE
        return Result.VALID


@dataclass(frozen=True, slots=True)
class Authority:
    """A trusted CSCA certificate and its key."""

    certificate: x509.Certificate
    key: CertificatePublicKeyTypes

    @property
    def subject(self) -> str:
        return self.certificate.subject.rfc4514_string()


@dataclass(frozen=True, slots=True)
class Trust:
    authorities: tuple[Authority, ...]
    #: A revocation list already checked by :func:`load_crl`.
    crl: x509.CertificateRevocationList | None = None


class _Failed(Exception):
    pass


class DataGroupHash(core.Sequence):
    _fields = [("number", core.Integer), ("hash", core.OctetString)]  # noqa: RUF012 - asn1crypto's spec


class DataGroupHashes(core.SequenceOf):
    _child_spec = DataGroupHash


class LdsSecurityObject(core.Sequence):
    _fields = [  # noqa: RUF012 - asn1crypto's spec
        ("version", core.Integer),
        ("hash_algorithm", algos.DigestAlgorithm),
        ("hashes", DataGroupHashes),
        ("lds_version_info", core.Any, {"optional": True}),
    ]


def _domain(params: keys.SpecifiedECDomain) -> tuple[int, int, int, bytes, int]:
    curve = params["curve"]
    return (
        params["field_id"]["parameters"].native,
        int.from_bytes(curve["a"].native),
        int.from_bytes(curve["b"].native),
        params["base"].native,
        params["order"].native,
    )


def _explicit(curve: ec.Curve) -> tuple[int, int, int, bytes, int]:
    size = curve.size
    base = b"\x04" + curve.generator.x.to_bytes(size) + curve.generator.y.to_bytes(size)
    return (curve.p, curve.a, curve.b, base, curve.order)


def curve_of(params: keys.ECDomainParameters) -> ec.Curve:
    """The known curve that EC domain parameters name or spell out; raises ValueError for any other."""
    if params.name == "named":
        name = params.chosen.native
        for curve in NAMED:
            if curve.name.lower() == name:
                return curve
        raise ValueError(f"unsupported named curve {name}")
    if params.name == "specified":
        wanted = _domain(params.chosen)
        for curve in NAMED:
            if _explicit(curve) == wanted:
                return curve
        raise ValueError("explicit EC parameters of no known curve")
    raise ValueError("implicit EC parameters")


def public_key(certificate_der: bytes) -> CertificatePublicKeyTypes:
    """A certificate's key.

    ICAO certificates carry explicit EC parameters, and ``cryptography``
    loads those only when they are secp256r1's. Others are matched against
    the named curves' numbers here.
    """
    try:
        return x509.load_der_x509_certificate(certificate_der).public_key()
    except UnsupportedAlgorithm:
        pass
    spki = ax509.Certificate.load(certificate_der)["tbs_certificate"]["subject_public_key_info"]
    params = spki["algorithm"]["parameters"]
    if spki["algorithm"]["algorithm"].native != "ec" or params.name != "specified":
        raise _Failed("unsupported public key")
    try:
        curve = curve_of(params)
    except ValueError as exc:
        raise _Failed(str(exc)) from None
    return cec.EllipticCurvePublicKey.from_encoded_point(NAMED[curve](), spki["public_key"].native)


def load_authority(der: bytes) -> Authority:
    return Authority(x509.load_der_x509_certificate(der), public_key(der))


def _verify_x509(
    key: CertificatePublicKeyTypes,
    signature: bytes,
    data: bytes,
    hash_algorithm: hashes.HashAlgorithm | None,
    params: object,
) -> None:
    """A certificate's or CRL's signature; *params* is cryptography's ``signature_algorithm_parameters``."""
    if hash_algorithm is None:
        raise _Failed("no hash algorithm")
    if isinstance(key, cec.EllipticCurvePublicKey):
        key.verify(signature, data, cec.ECDSA(hash_algorithm))
    elif isinstance(key, rsa.RSAPublicKey) and isinstance(params, padding.PSS | padding.PKCS1v15):
        key.verify(signature, data, params, hash_algorithm)
    else:
        raise _Failed("unsupported signature algorithm")


def _signed_by(certificate: x509.Certificate, authority: Authority) -> bool:
    if certificate.issuer != authority.certificate.subject:
        return False
    try:
        _verify_x509(
            authority.key,
            certificate.signature,
            certificate.tbs_certificate_bytes,
            certificate.signature_hash_algorithm,
            certificate.signature_algorithm_parameters,
        )
    except Exception:
        return False
    return True


def load_crl(der: bytes, authorities: tuple[Authority, ...]) -> x509.CertificateRevocationList:
    """A revocation list one of *authorities* signed; raise :exc:`ValueError` otherwise."""
    crl = x509.load_der_x509_crl(der)
    for authority in authorities:
        if crl.issuer != authority.certificate.subject:
            continue
        try:
            _verify_x509(
                authority.key,
                crl.signature,
                crl.tbs_certlist_bytes,
                crl.signature_hash_algorithm,
                crl.signature_algorithm_parameters,
            )
        except Exception:
            continue
        return crl
    raise ValueError("the revocation list is signed by no trusted CSCA")


def _digest(name: str, data: bytes) -> bytes:
    algorithm = HASHES.get(name)
    if algorithm is None:
        raise _Failed(f"unsupported hash {name}")
    return hashlib.new(algorithm.name, data).digest()


def _verify_signer_info(key: CertificatePublicKeyTypes, signer: cms.SignerInfo, digest: str) -> None:
    algorithm: cms.SignedDigestAlgorithm = signer["signature_algorithm"]
    signature = signer["signature"].native
    # The signature covers the attributes as a DER SET, not as the [0] IMPLICIT field they travel in.
    data = b"\x31" + signer["signed_attrs"].dump()[1:]
    kind = algorithm.signature_algo
    if kind == "ecdsa" and isinstance(key, cec.EllipticCurvePublicKey):
        key.verify(signature, data, cec.ECDSA(HASHES[digest]()))
    elif kind == "rsassa_pss" and isinstance(key, rsa.RSAPublicKey):
        params = algorithm["parameters"]
        pss_hash = HASHES[params["hash_algorithm"]["algorithm"].native]()
        mgf_hash = HASHES[params["mask_gen_algorithm"]["parameters"]["algorithm"].native]()
        key.verify(signature, data, padding.PSS(padding.MGF1(mgf_hash), params["salt_length"].native), pss_hash)
    elif kind == "rsassa_pkcs1v15" and isinstance(key, rsa.RSAPublicKey):
        key.verify(signature, data, padding.PKCS1v15(), HASHES[digest]())
    else:
        raise _Failed(f"unsupported signature {kind}")


@dataclass(frozen=True, slots=True)
class _Sod:
    econtent: bytes
    hash_algorithm: str
    hashes: dict[int, bytes]
    signer: cms.SignerInfo
    certificate_der: bytes
    certificate: x509.Certificate


def _parse_sod(sod: bytes) -> _Sod:
    [outer] = tlv.parse(sod)
    if outer.tag != EF_SOD_TAG:
        raise _Failed("EF.SOD is not tagged 0x77")
    info = cms.ContentInfo.load(outer.value)
    info.native  # noqa: B018 - parses the whole tree, so a malformed one fails here and not mid-check
    if info["content_type"].native != "signed_data":
        raise _Failed("EF.SOD holds no signed data")
    signed = info["content"]
    encap = signed["encap_content_info"]
    if encap["content_type"].dotted != LDS_SECURITY_OBJECT:
        raise _Failed("EF.SOD signs no LDS security object")
    content = encap["content"]
    econtent = content.native if isinstance(content.native, bytes) else content.contents
    lds = LdsSecurityObject.load(econtent)
    hash_algorithm = lds["hash_algorithm"]["algorithm"].native
    if hash_algorithm not in HASHES:
        raise _Failed(f"unsupported hash {hash_algorithm}")
    signers = list(signed["signer_infos"])
    certificates = list(signed["certificates"] or [])
    if len(signers) != 1 or len(certificates) != 1:
        raise _Failed(f"{len(signers)} signers and {len(certificates)} certificates, not one each")
    [signer] = signers
    if not signer["signed_attrs"]:
        raise _Failed("the signer has no signed attributes")
    certificate_der = certificates[0].chosen.dump()
    return _Sod(
        econtent=econtent,
        hash_algorithm=hash_algorithm,
        hashes={h["number"].native: h["hash"].native for h in lds["hashes"]},
        signer=signer,
        certificate_der=certificate_der,
        certificate=x509.load_der_x509_certificate(certificate_der),
    )


def _data_groups(files: Mapping[str, bytes], sod: _Sod) -> Check:
    missing = [name for name in REQUIRED if name not in files]
    if missing:
        return Check(Step.DATA_GROUPS, State.FAIL, f"not read: {', '.join(missing)}")
    groups = sorted((int(name[2:]), name) for name in files if name.startswith("DG"))
    for number, name in groups:
        if _digest(sod.hash_algorithm, files[name]) != sod.hashes.get(number):
            return Check(Step.DATA_GROUPS, State.FAIL, f"{name} does not match its signed hash")
    return Check(Step.DATA_GROUPS, State.PASS, ", ".join(name for _, name in groups))


def _signed_digest(sod: _Sod) -> Check:
    digest = sod.signer["digest_algorithm"]["algorithm"].native
    attributes = {a["type"].native: a["values"] for a in sod.signer["signed_attrs"]}
    content_types = attributes.get("content_type")
    digests = attributes.get("message_digest")
    if not content_types or content_types[0].dotted != LDS_SECURITY_OBJECT:
        return Check(Step.SIGNED_DIGEST, State.FAIL, "the signed content type is not an LDS security object")
    if not digests or digests[0].native != _digest(digest, sod.econtent):
        return Check(Step.SIGNED_DIGEST, State.FAIL, "the signed digest does not match the security object")
    return Check(Step.SIGNED_DIGEST, State.PASS, digest)


def _signature(sod: _Sod) -> Check:
    digest = sod.signer["digest_algorithm"]["algorithm"].native
    try:
        _verify_signer_info(public_key(sod.certificate_der), sod.signer, digest)
    except _Failed as exc:
        return Check(Step.SIGNATURE, State.FAIL, str(exc))
    except Exception:
        return Check(Step.SIGNATURE, State.FAIL, "the document signer's signature does not verify")
    return Check(Step.SIGNATURE, State.PASS, sod.signer["signature_algorithm"].signature_algo)


def _validity(certificate: x509.Certificate, issuers: list[Authority], now: datetime.datetime) -> Check:
    def current(c: x509.Certificate) -> bool:
        return c.not_valid_before_utc <= now <= c.not_valid_after_utc

    if not current(certificate):
        return Check(Step.VALIDITY, State.FAIL, "the document signer certificate is not valid now")
    if not issuers:
        return Check(Step.VALIDITY, State.SKIPPED, "no trusted issuer")
    if not any(current(a.certificate) for a in issuers):
        return Check(Step.VALIDITY, State.FAIL, "the CSCA certificate is not valid now")
    return Check(Step.VALIDITY, State.PASS)


def _revocation(certificate: x509.Certificate, trust: Trust, now: datetime.datetime) -> Check:
    crl = trust.crl
    if crl is None:
        return Check(Step.REVOCATION, State.SKIPPED, "no revocation list")
    if crl.next_update_utc is None or crl.next_update_utc < now:
        return Check(Step.REVOCATION, State.SKIPPED, "the revocation list is out of date")
    if crl.issuer != certificate.issuer:
        return Check(Step.REVOCATION, State.SKIPPED, "the revocation list is another CSCA's")
    if crl.get_revoked_certificate_by_serial_number(certificate.serial_number) is not None:
        return Check(Step.REVOCATION, State.FAIL, "the document signer certificate is revoked")
    return Check(Step.REVOCATION, State.PASS, f"list of {crl.last_update_utc:%Y-%m-%d}")


def verify(files: Mapping[str, bytes], trust: Trust, now: datetime.datetime) -> Verdict:
    """Passive Authentication of *files*, the chip's files by name as :mod:`plugd_emrtd.document` reads them.

    Never raises: a malformed file is a failed check. The verdict holds no
    :attr:`Step.CHIP` check: the read makes that one. A DG14 the SOD does
    not sign fails the data groups check, so a chip pass counts only here.
    """
    try:
        sod = _parse_sod(files["EF.SOD"])
    except KeyError:
        return _skip_rest([Check(Step.SECURITY_OBJECT, State.FAIL, "EF.SOD not read")])
    except _Failed as exc:
        return _skip_rest([Check(Step.SECURITY_OBJECT, State.FAIL, str(exc))])
    except Exception:
        return _skip_rest([Check(Step.SECURITY_OBJECT, State.FAIL, "EF.SOD is malformed")])
    checks = [Check(Step.SECURITY_OBJECT, State.PASS, sod.hash_algorithm)]
    for step, run in (
        (Step.DATA_GROUPS, lambda: _data_groups(files, sod)),
        (Step.SIGNED_DIGEST, lambda: _signed_digest(sod)),
        (Step.SIGNATURE, lambda: _signature(sod)),
    ):
        try:
            checks.append(run())
        except _Failed as exc:
            checks.append(Check(step, State.FAIL, str(exc)))
        except Exception:
            checks.append(Check(step, State.FAIL, "malformed"))
    certificate = sod.certificate
    issuers = [a for a in trust.authorities if _signed_by(certificate, a)]
    if issuers:
        checks.append(Check(Step.ISSUER, State.PASS))
    else:
        checks.append(Check(Step.ISSUER, State.FAIL, "no trusted CSCA issued the document signer"))
    checks.append(_validity(certificate, issuers, now))
    checks.append(_revocation(certificate, trust, now))
    return Verdict(
        tuple(checks),
        signer=certificate.subject.rfc4514_string(),
        issuer=issuers[0].subject if issuers else "",
    )


def _skip_rest(checks: list[Check]) -> Verdict:
    done = {c.step for c in checks}
    rest = (s for s in Step if s not in done and s is not Step.CHIP)
    return Verdict(tuple(checks) + tuple(Check(s, State.SKIPPED) for s in rest))
