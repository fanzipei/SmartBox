"""Protect API credentials with the current Windows user's DPAPI key."""
import base64
import ctypes
import os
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


def seal(value):
    if value and os.name == 'nt':
        return 'dpapi:' + base64.b64encode(transform(value.encode())).decode()
    return value


def unseal(value):
    if value.startswith('dpapi:'):
        return transform(base64.b64decode(value[6:]), decrypt=True).decode()
    return value
