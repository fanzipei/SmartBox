"""Per-user OpenAI-compatible providers and workspace onboarding."""
import os
from pathlib import Path
from urllib.parse import urlsplit


def validate_provider(url, model, key):
    from .core import engine
    if engine:
        engine.endpoint(url,model,bool(key))
    try:
        endpoint = urlsplit(url)
        _ = endpoint.port
    except ValueError as exc:
        raise ValueError('API 地址格式无效') from exc
    if (not endpoint.hostname or endpoint.username is not None or endpoint.fragment or endpoint.query
            or endpoint.scheme not in ('https','http') or any(c.isspace() for c in url)):
        raise ValueError('请填写完整的 API Base URL，不要包含密钥、参数或空格')
    if not model.strip():
        raise ValueError('请填写模型名称')
    if not key and endpoint.hostname not in ('localhost','127.0.0.1','::1'):
        raise ValueError('请填写 API Key，本机免密接口可留空')


def resolve_provider(store, changes, prefix, *, validate=True):
    """Resolve one provider under the store lock, without changing saved settings."""
    def field(name):
        name = prefix + name
        value = changes[name] if name in changes else store.get(name)
        if not isinstance(value, str):
            raise ValueError('模型连接参数格式无效')
        return value.strip()

    url, model = field('base_url'), field('model')
    action = changes.get(prefix+'key_action', '')
    changed = url.rstrip('/') != store.get(prefix+'base_url').strip().rstrip('/')
    if action not in ('', 'reuse', 'clear'):
        raise ValueError('密钥选项无效')
    if action == 'clear':
        if not changed or urlsplit(url).hostname not in ('localhost', '127.0.0.1', '::1'):
            raise ValueError('仅切换到本机免密地址时可移除原密钥')
        key = ''
    else:
        key = field('api_key')
        supplied = bool(changes.get(prefix+'api_key', '').strip())
        if changed and not supplied and action != 'reuse' and store.get(prefix+'api_key'):
            raise ValueError('接口地址已更改，请重新输入 API Key 或确认将已保存的密钥用于新地址')
    if validate:
        validate_provider(url, model, key)
    return url, model, key


def prepare(store, changes):
    for prefix in ('', 'myllm_'):
        enabled = not prefix or changes.get('myllm_enabled', store.get('myllm_enabled'))
        resolve_provider(store, changes, prefix, validate=enabled)
        if changes.get(prefix+'key_action') == 'clear':
            changes[prefix+'api_key'] = ''
    for name in ('base_url','model','api_key','myllm_base_url','myllm_model','myllm_api_key','myllm_visual_model'):
        if name in changes:
            changes[name]=changes[name].strip()


def accessible(path):
    try:
        with os.scandir(path):
            return True
    except (OSError,ValueError):
        return False


def setup(store):
    if not store.desktop_setup:
        return ''
    if not store.get('vault_confirmed'):
        return 'first'
    if not accessible(store.get('vault')):
        return 'unavailable'
    if not store.get('base_url') or not store.get('model'):
        return 'provider'
    if store.get('myllm_enabled') and (not store.get('myllm_base_url') or not store.get('myllm_model')):
        return 'provider'
    return ''


def select_vault(store, value, confirm):
    if not value.strip() or not Path(value).expanduser().is_absolute():
        raise ValueError('请选择绝对路径')
    target=Path(value).expanduser().resolve()
    if (target==store.home or target.is_relative_to(store.home) or store.home.is_relative_to(target)):
        raise ValueError('资料目录不能和 SmartBox 的程序数据目录重叠')
    previous=Path(store.get('vault'))
    changed=target!=previous
    if changed and store.get('vault_confirmed') and not confirm:
        raise ValueError('请确认切换资料目录。原文件将保留在原处。')
    if not changed and store.get('vault_confirmed') and not accessible(target):
        raise ValueError('原目录仍不可访问，请重新连接磁盘或选择其他目录')
    target.mkdir(parents=True, exist_ok=True)
    if not accessible(target):
        raise ValueError('无法读取所选目录，请检查权限')
    if changed:
        # Keep previous IDs and manual edits when switching back. Never move user files.
        store.db.execute('INSERT OR REPLACE INTO vault_members SELECT id,? FROM files WHERE deleted=0',(str(previous),))
        store.db.execute('UPDATE files SET deleted=1,revision=revision+1 WHERE deleted=0')
        store.db.execute("""UPDATE files SET deleted=0,revision=revision+1,
                        parse_state=CASE WHEN parse_state='reading' THEN 'pending' ELSE parse_state END
                        WHERE id IN (SELECT id FROM vault_members WHERE root=?)""",(str(target),))
        store.db.execute('DELETE FROM vault_members WHERE root=?',(str(target),))
        store._presentation_export_snapshot=None
    return str(target)
