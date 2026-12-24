"""Encryption for credentials that are stored in a database (OAuth tokens, API keys).

The key never lives in the database: it comes from `secrets` (Key Vault or credentials.yaml), so a database dump,
a backup or a leaked database login does not reveal the tokens. It does not protect against somebody who can read
the key itself, for example with root access on the machine the app runs on.

Used by several repos that share one database, so the format is a contract:

    enc:v1:<key id>:<Fernet token>          Fernet = AES-128-CBC + HMAC-SHA256, package `cryptography`
    plaintext inside the token: JSON [<context>, <value>]

- `context` says where the value belongs, e.g. 'authData/7/access_token'. It is checked on decryption, so a value
  that was copied to another row (another customer) is refused.
- `key id` is a short fingerprint of the key. It only serves clear errors and key rotation.
- Several keys, comma separated: the first one encrypts, all of them decrypt.

Error messages never contain a value or a key.
"""
import hashlib
import json

_PREFIX = 'enc:v1:'


class CredentialCryptoError(Exception):
    """Missing or invalid key, or a value that cannot be decrypted."""


class credentialCrypto():
    """crypto = credentialCrypto(lambda: s.get('credentialsKey'))

    `keys` is the key string, or a function that returns it. A function is called on first use, so an app
    starts without the key and only fails (with a clear error) when it needs it. There is no fallback to
    plaintext: without a valid key, encrypting raises.
    """

    def __init__(self, keys):
        self._keys = keys
        self._loaded = None

    @staticmethod
    def generateKey() -> str:
        from cryptography.fernet import Fernet
        return Fernet.generate_key().decode('ascii')

    @staticmethod
    def isEncrypted(value) -> bool:
        return isinstance(value, str) and value.startswith(_PREFIX)

    @staticmethod
    def keyIdOf(value: str) -> str:
        """The key id an encrypted value was made with."""
        return value[len(_PREFIX):].partition(':')[0]

    def _fernets(self) -> dict:
        """{key id: Fernet}, in the order of the keys."""
        if self._loaded is None:
            from cryptography.fernet import Fernet
            try:
                raw = self._keys() if callable(self._keys) else self._keys
            except Exception as e:
                raise CredentialCryptoError(f'credentials key not available: {e}') from None
            keys = [k.strip() for k in str(raw or '').split(',') if k.strip()]
            if not keys:
                raise CredentialCryptoError('credentials key is empty')
            loaded = {}
            for i, key in enumerate(keys, 1):
                try:
                    fernet = Fernet(key.encode('utf-8'))
                except ValueError:
                    raise CredentialCryptoError(f'credentials key {i} of {len(keys)} is not a valid Fernet key '
                                                '(make one with credentialCrypto.generateKey())') from None
                loaded[hashlib.sha256(key.encode('utf-8')).hexdigest()[:8]] = fernet
            self._loaded = loaded
        return self._loaded

    def currentKeyId(self) -> str:
        """Id of the key that encrypts. Raises CredentialCryptoError without a valid key."""
        return next(iter(self._fernets()))

    def encrypt(self, value, context: str) -> str:
        """Encrypt any JSON value (str, int, list, None, ...)."""
        if self.isEncrypted(value):
            raise CredentialCryptoError(f'{context}: value is already encrypted')
        keyId = self.currentKeyId()
        payload = json.dumps([context, value]).encode('utf-8')
        return f"{_PREFIX}{keyId}:{self._fernets()[keyId].encrypt(payload).decode('ascii')}"

    def decrypt(self, value: str, context: str):
        """The original value. Raises CredentialCryptoError for a wrong key, a changed value or another context."""
        from cryptography.fernet import InvalidToken
        if not self.isEncrypted(value):
            raise CredentialCryptoError(f'{context}: value is not encrypted')
        keyId, _, token = value[len(_PREFIX):].partition(':')
        fernet = self._fernets().get(keyId)
        if fernet is None:
            raise CredentialCryptoError(f'{context}: encrypted with key {keyId}, available: {", ".join(self._fernets())}')
        try:
            storedContext, plain = json.loads(fernet.decrypt(token.encode('utf-8')))
        except (InvalidToken, ValueError):
            raise CredentialCryptoError(f'{context}: value is damaged or was changed') from None
        if storedContext != context:
            raise CredentialCryptoError(f'{context}: value belongs to {storedContext}')
        return plain

    def encryptFields(self, data: dict, context: str) -> dict:
        """Encrypt every top-level value of a dict; the keys stay readable. Context per field: '<context>/<key>'."""
        return {k: self.encrypt(v, f'{context}/{k}') for k, v in data.items()}

    def decryptFields(self, data: dict, context: str) -> dict:
        """The reverse. Values that are not encrypted yet are returned as they are, so rows from before the
        encryption keep working until they are converted."""
        return {k: self.decrypt(v, f'{context}/{k}') if self.isEncrypted(v) else v for k, v in data.items()}
