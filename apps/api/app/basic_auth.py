from __future__ import annotations

import os
import re

import bcrypt

from app.config import get_settings

_USERNAME_RE = re.compile(r'[A-Za-z0-9._-]{1,64}')
_FILENAME = 'public-auth.htpasswd'


def _htpasswd_path():
    return get_settings().gatehouse_data_dir / _FILENAME


def _read_line():
    try:
        text = _htpasswd_path().read_text(encoding='utf-8')
    except OSError:
        return None
    line = text.strip()
    return line or None


def status():
    line = _read_line()
    if not line or ':' not in line:
        return {'configured': False, 'username': None}
    username = line.split(':', 1)[0]
    if not username:
        return {'configured': False, 'username': None}
    return {'configured': True, 'username': username}


def users_line():
    return _read_line()


def _write_line(line):
    path = _htpasswd_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + _FILENAME + '.tmp.' + str(os.getpid()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, (line + chr(10)).encode('ascii'))
        os.replace(tmp, path)
    except:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    finally:
        os.close(fd)


def hash_credentials(username, password):
    if not isinstance(username, str) or not _USERNAME_RE.fullmatch(username):
        raise ValueError('invalid username')
    if not isinstance(password, str):
        raise ValueError('invalid password')
    encoded = password.encode('utf-8')
    if len(encoded) < 12 or len(encoded) > 72:
        raise ValueError('password must be 12 to 72 bytes')
    if any(ord(char) < 32 or ord(char) == 127 for char in password):
        raise ValueError('password must not contain control characters')
    return bcrypt.hashpw(encoded, bcrypt.gensalt(rounds=12)).decode('ascii')


def set_credentials(username, password):
    hashed = hash_credentials(username, password)
    line = username + ':' + hashed
    from app import publish_k8s
    if publish_k8s.enabled():
        publish_k8s.write_users_secret(line)
    _write_line(line)
    return status()
