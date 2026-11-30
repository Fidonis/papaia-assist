import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

d = Path(sys.argv[1])
now = datetime.now(UTC)


def key():
    return ec.generate_private_key(ec.SECP384R1())


def name(n):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, n)])


def save(stem, cert, k):
    (d / f"{stem}.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    p = d / f"{stem}.key"
    p.write_bytes(
        k.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    p.chmod(0o600)


cak = key()
ca = (
    x509.CertificateBuilder()
    .subject_name(name("dev-ca"))
    .issuer_name(name("dev-ca"))
    .public_key(cak.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(now)
    .not_valid_after(now + timedelta(days=2))
    .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
    .sign(cak, hashes.SHA384())
)
save("ca", ca, cak)
for stem, cn, eku, san in (
    ("server", "localhost", ExtendedKeyUsageOID.SERVER_AUTH, True),
    ("assist-core", "assist-core", ExtendedKeyUsageOID.CLIENT_AUTH, False),
):
    k = key()
    b = (
        x509.CertificateBuilder()
        .subject_name(name(cn))
        .issuer_name(ca.subject)
        .public_key(k.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=2))
        .add_extension(x509.ExtendedKeyUsage([eku]), critical=False)
    )
    if san:
        b = b.add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False
        )
    save(stem, b.sign(cak, hashes.SHA384()), k)
