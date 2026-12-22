"""Protect credentials with DPAPI, macOS Keychain or Linux Secret Service."""
import base64
import ctypes
import os
import sys
from ctypes import wintypes


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def transform(raw, decrypt=False):
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out = Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError('Windows 无法解密本机 API 密钥，请重新输入')
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


def desktop_cipher(create=False):
    # A single Keychain key per user. Settings contain only authenticated ciphertext.
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        if sys.platform=='linux':
            from keyring.backends.SecretService import Keyring
        else:
            from keyring.backends.macOS import Keyring
        vault=Keyring()
        service='com.smartbox.desktop'
        name='SmartBox API encryption key'
        secret=vault.get_password(service,name)
        if not secret and create:
            secret=base64.b64encode(AESGCM.generate_key(bit_length=256)).decode()
            vault.set_password(service,name,secret)
        if not secret:
            raise ValueError()
        return AESGCM(base64.b64decode(secret))
    except Exception:
        if sys.platform=='linux':
            raise OSError('无法访问 Secret Service，请先解锁系统密钥环') from None
        raise OSError('无法访问 macOS 钥匙串，请解锁登录钥匙串或重新设置 API 密钥') from None


def seal(value):
    if value and sys.platform in ('darwin','linux'):
        nonce=os.urandom(12)
        body=desktop_cipher(True).encrypt(nonce,value.encode(),b'SmartBox')
        return ('linux:' if sys.platform=='linux' else 'macos:') + base64.b64encode(nonce+body).decode()
    if value and os.name == 'nt':
        return 'dpapi:' + base64.b64encode(transform(value.encode())).decode()
    return value


def unseal(value):
    if value.startswith(('macos:','linux:')):
        if sys.platform != ('linux' if value.startswith('linux:') else 'darwin'):
            raise OSError('需要重新设置本机 API 密钥')
        try:
            blob=base64.b64decode(value[6:])
            return desktop_cipher().decrypt(blob[:12],blob[12:],b'SmartBox').decode()
        except OSError:
            raise
        except Exception:
            raise OSError('无法解密密钥，请解锁登录钥匙串或重新设置 API 密钥') from None
    if value.startswith('dpapi:'):
        return transform(base64.b64decode(value[6:]), decrypt=True).decode()
    return value
