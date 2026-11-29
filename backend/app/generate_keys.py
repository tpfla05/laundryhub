"""Print VAPID environment settings. Store the private key only in backend/.env."""

import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def generate_keys():
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(public).decode().rstrip("="), base64.urlsafe_b64encode(private).decode().rstrip("=")


def main():
    public, private = generate_keys()
    print("VAPID_PRIVATE_KEY=" + private)
    print("VAPID_PUBLIC_KEY=" + public)
    print("VAPID_SUBJECT=mailto:YOUR_ADMIN_EMAIL")


if __name__ == "__main__":
    main()
