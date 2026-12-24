"""python -m unittest discover tests"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from supportfunctions import credentialCrypto, CredentialCryptoError

OLD, NEW = credentialCrypto.generateKey(), credentialCrypto.generateKey()
CTX = 'authData/7'
DATA = {'access_token': 'geheim', 'expires_in': 3600, 'permissionScopes': ['a', 'b'], 'pageToken': None, 'naam': 'Zoë', 'leeg': ''}


class CredentialCryptoTest(unittest.TestCase):
    def setUp(self):
        self.crypto = credentialCrypto(OLD)

    def testRoundTripKeepsTypesAndHidesValues(self):
        stored = self.crypto.encryptFields(DATA, CTX)
        self.assertEqual(self.crypto.decryptFields(json.loads(json.dumps(stored)), CTX), DATA)
        self.assertTrue(all(credentialCrypto.isEncrypted(v) for v in stored.values()))
        self.assertNotIn('geheim', json.dumps(stored))
        self.assertNotEqual(stored, self.crypto.encryptFields(DATA, CTX))  # random IV

    def testPlainRowsStillReadable(self):
        mixed = {**DATA, 'access_token': self.crypto.encrypt('geheim', f'{CTX}/access_token')}
        self.assertEqual(self.crypto.decryptFields(DATA, CTX), DATA)
        self.assertEqual(self.crypto.decryptFields(mixed, CTX), DATA)

    def testOtherCustomerOrFieldRefused(self):
        stored = self.crypto.encryptFields(DATA, CTX)
        with self.assertRaises(CredentialCryptoError):
            self.crypto.decryptFields(stored, 'authData/8')
        with self.assertRaises(CredentialCryptoError):
            self.crypto.decrypt(stored['access_token'], f'{CTX}/refresh_token')

    def testTamperedAndWrongKey(self):
        value = self.crypto.encrypt('geheim', CTX)
        i = len(value) // 2
        damaged = value[:i] + ('A' if value[i] != 'A' else 'B') + value[i + 1:]
        for crypto, v in ((self.crypto, damaged), (self.crypto, value[:-8]), (self.crypto, 'enc:v1:'),
                          (self.crypto, 'enc:v1:' + self.crypto.currentKeyId() + ':é'),
                          (credentialCrypto(NEW), value)):
            with self.assertRaises(CredentialCryptoError) as e:
                crypto.decrypt(v, CTX)
            self.assertNotIn('geheim', str(e.exception))
            self.assertNotIn(OLD, str(e.exception))

    def testRotation(self):
        value = self.crypto.encrypt('geheim', CTX)
        both = credentialCrypto(f'{NEW}, {OLD}')
        self.assertEqual(both.decrypt(value, CTX), 'geheim')
        renewed = both.encrypt('geheim', CTX)
        self.assertEqual(credentialCrypto.keyIdOf(renewed), both.currentKeyId())
        self.assertEqual(credentialCrypto(NEW).decrypt(renewed, CTX), 'geheim')

    def testNoKeyNeverFallsBackToPlaintext(self):
        def missing():
            raise Exception('Secret not found')
        for keys in ('', None, 'geen-sleutel', missing):
            crypto = credentialCrypto(keys)
            with self.assertRaises(CredentialCryptoError):
                crypto.encryptFields(DATA, CTX)
            self.assertEqual(crypto.decryptFields(DATA, CTX), DATA)  # plain rows need no key

    def testNoDoubleEncryption(self):
        with self.assertRaises(CredentialCryptoError):
            self.crypto.encrypt(self.crypto.encrypt('x', CTX), CTX)


if __name__ == '__main__':
    unittest.main()
