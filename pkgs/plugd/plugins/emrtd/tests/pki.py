"""A fake country PKI: CSCA, document signer, EF.SOD and CRL, made per test.

Certificates carry explicit EC parameters, as real ICAO ones do, so the
tests meet the trap ``cryptography`` sets for them.
"""

from __future__ import annotations

import datetime
import hashlib
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Final

from asn1crypto import cms, keys
from asn1crypto import x509 as ax509
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec as cec
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID
from plugd_emrtd import ec, tlv
from plugd_emrtd.passive import LDS_SECURITY_OBJECT, LdsSecurityObject
from test_holder import TD1, dg1, dg2, dg7, iso19794_5, picture

NOW: Final = datetime.datetime(2026, 6, 1, tzinfo=datetime.UTC)
DAY: Final = datetime.timedelta(days=1)
DG1: Final = dg1(TD1)
DG2: Final = dg2(iso19794_5(picture("JPEG2000")))
DG7: Final = dg7(picture("JPEG2000", "L"))
DG14: Final = b"\x6e\x01\x00"


def name(common: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "UT"),
            x509.NameAttribute(NameOID.COMMON_NAME, common),
        ]
    )


def explicit(der: bytes, signer: cec.EllipticCurvePrivateKey, curve: ec.Curve) -> bytes:
    """*der* with its EC key's curve spelled out as numbers, signed again by *signer*."""
    certificate = ax509.Certificate.load(der)
    tbs = certificate["tbs_certificate"]
    size = curve.size
    domain = keys.SpecifiedECDomain(
        {
            "version": "ecdpVer1",
            "field_id": {"field_type": "prime_field", "parameters": curve.p},
            "curve": {"a": curve.a.to_bytes(size), "b": curve.b.to_bytes(size)},
            "base": b"\x04" + curve.generator.x.to_bytes(size) + curve.generator.y.to_bytes(size),
            "order": curve.order,
            "cofactor": 1,
        }
    )
    tbs["subject_public_key_info"] = keys.PublicKeyInfo(
        {
            "algorithm": {"algorithm": "ec", "parameters": keys.ECDomainParameters("specified", domain)},
            "public_key": tbs["subject_public_key_info"]["public_key"],
        }
    )
    tbs_der = tbs.dump(force=True)
    signature = signer.sign(tbs_der, cec.ECDSA(hashes.SHA512()))
    return ax509.Certificate(
        {
            "tbs_certificate": ax509.TbsCertificate.load(tbs_der),
            "signature_algorithm": {"algorithm": "sha512_ecdsa"},
            "signature_value": signature,
        }
    ).dump()


@dataclass
class Csca:
    common: str = "CSCA"
    before: datetime.datetime = NOW - 365 * DAY
    after: datetime.datetime = NOW + 3650 * DAY
    key: cec.EllipticCurvePrivateKey = field(default_factory=lambda: cec.generate_private_key(cec.BrainpoolP512R1()))

    @cached_property
    def der(self) -> bytes:
        named = (
            x509.CertificateBuilder()
            .subject_name(name(self.common))
            .issuer_name(name(self.common))
            .public_key(self.key.public_key())
            .serial_number(1)
            .not_valid_before(self.before)
            .not_valid_after(self.after)
            .sign(self.key, hashes.SHA512())
        )
        return explicit(named.public_bytes(Encoding.DER), self.key, ec.BRAINPOOL_P512R1)

    def issue(
        self,
        key: cec.EllipticCurvePrivateKey | rsa.RSAPrivateKey,
        *,
        serial: int = 7,
        before: datetime.datetime = NOW - 30 * DAY,
        # Years ahead, so test_plugin's wall-clock verdicts stay valid.
        after: datetime.datetime = NOW + 3000 * DAY,
    ) -> bytes:
        named = (
            x509.CertificateBuilder()
            .subject_name(name("Document Signer"))
            .issuer_name(name(self.common))
            .public_key(key.public_key())
            .serial_number(serial)
            .not_valid_before(before)
            .not_valid_after(after)
            .sign(self.key, hashes.SHA512())
        ).public_bytes(Encoding.DER)
        if isinstance(key, rsa.RSAPrivateKey):
            return named
        return explicit(named, self.key, ec.BRAINPOOL_P384R1)

    def crl(
        self,
        revoked: tuple[int, ...] = (),
        *,
        last: datetime.datetime = NOW - DAY,
        next_: datetime.datetime = NOW + 30 * DAY,
    ) -> bytes:
        builder = x509.CertificateRevocationListBuilder().issuer_name(name(self.common))
        builder = builder.last_update(last).next_update(next_)
        for serial in revoked:
            builder = builder.add_revoked_certificate(
                x509.RevokedCertificateBuilder().serial_number(serial).revocation_date(last).build()
            )
        return builder.sign(self.key, hashes.SHA512()).public_bytes(Encoding.DER)


@dataclass
class Sod:
    """What goes into an EF.SOD; :meth:`der` builds it."""

    signer_der: bytes
    key: cec.EllipticCurvePrivateKey | rsa.RSAPrivateKey
    groups: dict[int, bytes] = field(default_factory=lambda: {1: DG1, 2: DG2, 14: DG14})
    hash_algorithm: str = "sha256"
    #: Bytes that replace the signed digest of the security object.
    digest: bytes | None = None
    pss: bool = False

    def der(self) -> bytes:
        lds = LdsSecurityObject(
            {
                "version": 0,
                "hash_algorithm": {"algorithm": self.hash_algorithm},
                "hashes": [
                    {"number": n, "hash": hashlib.new(self.hash_algorithm, data).digest()}
                    for n, data in self.groups.items()
                ],
            }
        )
        econtent = lds.dump()
        attributes = cms.CMSAttributes(
            [
                {"type": "content_type", "values": [LDS_SECURITY_OBJECT]},
                {"type": "message_digest", "values": [self.digest or hashlib.sha256(econtent).digest()]},
            ]
        )
        if isinstance(self.key, rsa.RSAPrivateKey):
            algorithm: dict[str, object] = {
                "algorithm": "rsassa_pss",
                "parameters": {
                    "hash_algorithm": {"algorithm": "sha256"},
                    "mask_gen_algorithm": {"algorithm": "mgf1", "parameters": {"algorithm": "sha256"}},
                    "salt_length": 32,
                },
            }
            signature = self.key.sign(
                attributes.dump(), padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256()
            )
        else:
            algorithm = {"algorithm": "sha256_ecdsa"}
            signature = self.key.sign(attributes.dump(), cec.ECDSA(hashes.SHA256()))
        certificate = ax509.Certificate.load(self.signer_der)
        signer = cms.SignerInfo(
            {
                "version": "v1",
                "sid": {
                    "issuer_and_serial_number": {
                        "issuer": certificate.issuer,
                        "serial_number": certificate.serial_number,
                    }
                },
                "digest_algorithm": {"algorithm": "sha256"},
                "signed_attrs": attributes,
                "signature_algorithm": algorithm,
                "signature": signature,
            }
        )
        signed = cms.SignedData(
            {
                "version": "v3",
                "digest_algorithms": [{"algorithm": "sha256"}],
                "encap_content_info": {"content_type": LDS_SECURITY_OBJECT, "content": econtent},
                "certificates": [certificate],
                "signer_infos": [signer],
            }
        )
        return tlv.encode(0x77, cms.ContentInfo({"content_type": "signed_data", "content": signed}).dump())


def files(sod: bytes, **extra: bytes) -> dict[str, bytes]:
    return {"EF.COM": b"\x60\x00", "DG1": DG1, "DG2": DG2, "DG14": DG14, "EF.SOD": sod} | extra


@dataclass
class Country:
    """One CSCA with one document signer, and a valid EF.SOD from it."""

    csca: Csca = field(default_factory=Csca)
    signer_key: cec.EllipticCurvePrivateKey = field(
        default_factory=lambda: cec.generate_private_key(cec.BrainpoolP384R1())
    )

    @cached_property
    def signer_der(self) -> bytes:
        return self.csca.issue(self.signer_key)

    def sod(self, **overrides: object) -> Sod:
        return replace(Sod(self.signer_der, self.signer_key), **overrides)  # type: ignore[arg-type]
