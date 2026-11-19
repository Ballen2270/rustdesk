"""Cross-process window ownership and input transactions for activity workers."""

from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import tomllib


def require_gateways(spec, repo, devices):
    missing = set(devices) - gateway_ports(spec, repo).keys()
    if missing:
        raise ValueError('Missing gateway for ' + ', '.join(sorted(missing)))


def reserve_window(device, rect, root=Path('/private/tmp')):
    x, y, w, h = rect
    directory = root / f'rustdesk-fuben-windows-{device}'
    directory.mkdir(mode=0o700, exist_ok=True)
    with (directory / 'registry').open('a') as registry:
        fcntl.flock(registry, fcntl.LOCK_EX)
        for path in directory.glob('*.lock'):
            with path.open() as existing:
                try:
                    fcntl.flock(existing, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    ox, oy, ow, oh = json.load(existing)
                    if x < ox + ow and ox < x + w and y < oy + oh and oy < y + h:
                        raise RuntimeError(f'{device}: window overlaps another worker')
        slot = (directory / ('-'.join(map(str, rect)) + '.lock')).open('a+')
        try:
            fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
            slot.seek(0)
            slot.truncate()
            json.dump(rect, slot)
            slot.flush()
        except BaseException:
            slot.close()
            raise
        return slot


@contextmanager
def input_transaction(device, shared, root=Path('/private/tmp')):
    if not shared:
        yield True
        return
    with (root / f'rustdesk-fuben-input-{device}.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def gateway_ports(spec, repo):
    path = spec.get('env', {}).get('RUSTDESK_DEVICES_CONFIG')
    if not path:
        return {}
    fleet = tomllib.loads((repo / path).read_text())
    return {entry['name']: entry['gateway_port'] for entry in fleet['device']
            if entry.get('gateway_port')}


def validate_shared(cfg, max_windows=1):
    shared = cfg.get('shared_device', False)
    if type(shared) is not bool:
        raise ValueError('shared_device must be boolean')
    if shared and (len(cfg['windows']) > max_windows or cfg.get('autocal', False)):
        raise ValueError('Shared workers require fixed windows and autocal:false')
    return shared


def device_locks(devices, shared):
    locks = []
    try:
        for device in sorted(devices):
            for tag in ('device', 'jianhui', 'menpai', 'mijing', 'zhuagui', 'fuben'):
                lock = Path(f'/private/tmp/rustdesk-{tag}-{device}.lock').open('a')
                locks.append(lock)
                mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
                fcntl.flock(lock, mode | fcntl.LOCK_NB)
    except BaseException:
        for lock in locks:
            lock.close()
        raise
    return locks


def worker_lease(port, root=Path('/private/tmp')):
    return (root / f'rustdesk-gateway-worker-{port}.lock').open('a')
