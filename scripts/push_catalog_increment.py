"""Fast metadata-only catalog increment push over a single SSH connection.

Skips Docker image rebuild and full code test suites when only appending verified
catalog works to an already deployed identity release. Preserves all production
safety invariants: deploy locks, SHA-256 verification, dry-run validation before
stopping services, pre-import SQLite backup + restore drill, preexisting-row
immutability checks, and post-restart health verification.
"""
import argparse
import codecs
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import threading
import time

REMOTE_SCRIPT = r'''
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

expected_sha = sys.argv[1]
if os.geteuid() != 0 or not re.fullmatch('[a-f0-9]{64}', expected_sha):
    raise RuntimeError('Root operator and explicit manifest SHA-256 required')

root = Path('/opt/shared-booklist-identity')
state = Path('/var/lib/shared-booklist-identity')
config = Path('/etc/shared-booklist-identity')
project = 'shared-booklist-identity'
domain = 'account.sharedbooklist.xyz'
port = 8444

for p in (root, state, config, *root.parents):
    if p.is_symlink():
        raise RuntimeError('Refusing linked deployment path')

incoming = root / 'incoming' / ('fast-increment-' + uuid.uuid4().hex)
incoming.mkdir(parents=True, mode=0o700)
manifest_path = incoming / 'catalog-increment.json'
digest = hashlib.sha256()
size = 0
with manifest_path.open('xb') as output:
    for chunk in iter(lambda: sys.stdin.buffer.read(1024 * 1024), b''):
        size += len(chunk)
        if size > 64 * 1024 * 1024:
            raise RuntimeError('Manifest too large')
        digest.update(chunk)
        output.write(chunk)
if digest.hexdigest() != expected_sha:
    raise RuntimeError('Transferred manifest checksum mismatch')
os.chown(manifest_path, 0, 10001)
manifest_path.chmod(0o640)

release = (state / 'release.txt').read_text(encoding='utf-8').strip()
if not re.fullmatch('[a-f0-9]{40}', release):
    raise RuntimeError('Invalid active release')
checkout = root / 'releases' / release
definition = config / ('compose-' + release + '.json')
database = state / 'data' / 'booklist.sqlite3'
if not checkout.is_dir() or not definition.is_file() or not database.is_file():
    raise RuntimeError('Missing active release checkout, compose file, or database')

sys.path.insert(0, str(checkout))
from scripts.catalog_preservation import capture, verify


def run(*args, capture_out=False, timeout=600):
    res = subprocess.run(args, check=True, text=True,
                         stdout=subprocess.PIPE if capture_out else None, timeout=timeout)
    return res.stdout.strip() if capture_out else None


def anonymous_snapshot():
    ids = run('docker', 'ps', '-aq', '--filter',
              'label=com.docker.compose.project=shared-booklist-predeploy', capture_out=True).split()
    if not ids:
        raise RuntimeError('Expected anonymous containers were not found')
    rows = json.loads(run('docker', 'inspect', *ids, capture_out=True))
    return {row['Name']: {'id': row['Id'], 'image': row['Image'],
                          'started_at': row['State']['StartedAt'],
                          'ports': row['HostConfig']['PortBindings']} for row in rows}


with open('/opt/shared-booklist/deploy.lock', 'a') as shared_lock, open(root / 'deploy.lock', 'a') as own_lock:
    deadline = time.monotonic() + 30
    for stream in (shared_lock, own_lock):
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Another deployment holds the lock; retry later')
                time.sleep(1)

    anonymous_before = anonymous_snapshot()
    command = ['docker', 'compose', '-p', project, '-f', str(definition)]
    out_dir = '/var/lib/shared-booklist-identity/catalog-increments/fast-' + expected_sha[:12]

    print('PHASE dry_run_validate_manifest', flush=True)
    dry_out = run(
        *command, 'run', '-T', '--rm', '--no-deps',
        '-v', str(manifest_path.resolve()) + ':/tmp/catalog-increment.json:ro',
        'tools', 'python', 'scripts/import_catalog_increment.py',
        '--manifest', '/tmp/catalog-increment.json',
        '--sha256', expected_sha,
        '--output', out_dir,
        capture_out=True, timeout=300,
    )
    print(dry_out, flush=True)
    dry_receipt = json.loads(next(
        line.split(' ', 1)[1] for line in dry_out.splitlines()
        if line.startswith('CATALOG_INCREMENT_SUCCESS ')
    ))
    if dry_receipt.get('would_create', 0) == 0:
        print('CATALOG_FAST_PUSH_SUCCESS ' + json.dumps({
            'success': True, 'release': release, 'manifest_sha256': expected_sha,
            'created_works': 0, 'existing_works': dry_receipt.get('existing_works', 0),
            'downtime_skipped': True, 'anonymous_services_modified': False,
        }), flush=True)
        sys.exit(0)

    stopped = False
    try:
        print('PHASE stop_backup_and_append_works', flush=True)
        run(*command, 'stop', 'app', 'scheduler', 'backup', 'proxy')
        stopped = True
        run(*command, 'run', '-T', '--rm', '--no-deps', 'backup', 'python', 'scripts/sqlite_backup.py',
            '--source', '/var/lib/shared-booklist-identity/booklist.sqlite3',
            '--output-dir', '/backups', '--verify-restore')
        preserved = capture(database)
        apply_out = run(
            *command, 'run', '-T', '--rm', '--no-deps',
            '-v', str(manifest_path.resolve()) + ':/tmp/catalog-increment.json:ro',
            'tools', 'python', 'scripts/import_catalog_increment.py',
            '--manifest', '/tmp/catalog-increment.json',
            '--sha256', expected_sha,
            '--output', out_dir, '--apply',
            capture_out=True, timeout=600,
        )
        print(apply_out, flush=True)
        inc_receipt = json.loads(next(
            line.split(' ', 1)[1] for line in apply_out.splitlines()
            if line.startswith('CATALOG_INCREMENT_SUCCESS ')
        ))
        if not inc_receipt.get('success') or not inc_receipt.get('preexisting_rows_unchanged'):
            raise RuntimeError('Catalog increment did not preserve existing rows')
        verify(database, preserved)
        print('PREEXISTING_IDENTITY_DATA_VERIFIED', flush=True)
        run(*command, 'up', '-d', '--no-build', '--wait', '--wait-timeout', '120')
        stopped = False
        run(*command, 'exec', '-T', 'app', 'python', 'scripts/predeploy_health.py')
        run('curl', '--noproxy', '*', '--fail', '--silent', '--show-error',
            '--resolve', f'{domain}:{port}:127.0.0.1', '-o', '/dev/null',
            f'https://{domain}:{port}/health/')
        if anonymous_snapshot() != anonymous_before:
            raise RuntimeError('Anonymous containers changed unexpectedly')
        summary = {
            'success': True,
            'release': release,
            'manifest_sha256': expected_sha,
            'created_works': inc_receipt['created_works'],
            'existing_works': inc_receipt['existing_works'],
            'created_tags': inc_receipt['created_tags'],
            'preexisting_rows_unchanged': True,
            'anonymous_services_modified': False,
        }
        print('CATALOG_FAST_PUSH_SUCCESS ' + json.dumps(summary), flush=True)
    except BaseException:
        if stopped:
            subprocess.run(command + ['up', '-d', '--no-build'], check=False)
        raise
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True, help='Validated catalog-increment JSON file')
    parser.add_argument('--server-host', required=True, help='Target server IP or hostname')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*', args.server_host):
        parser.error('Invalid --server-host')
    manifest_path = args.manifest.resolve(strict=True)
    raw = manifest_path.read_bytes()
    doc = json.loads(raw)
    if doc.get('format') != 1 or doc.get('count') != len(doc.get('works', [])) or not doc.get('works'):
        raise SystemExit('Invalid catalog increment manifest')
    sha256 = hashlib.sha256(raw).hexdigest()
    total_bytes = len(raw)
    total_kb = total_bytes / 1024.0
    print(json.dumps({'manifest': str(manifest_path), 'count': doc['count'], 'sha256': sha256}, ensure_ascii=False), flush=True)
    print(f'正在通过单次 SSH 连接快速推送 {doc["count"]} 本书目增量（{total_kb:.1f} KB，免重建镜像，全程只需输入 1 次 SSH 密码）...', flush=True)

    remote = 'python3 -u -c ' + shlex.quote(REMOTE_SCRIPT) + ' ' + shlex.quote(sha256)
    command = [
        'ssh', '-o', 'ConnectTimeout=20', '-o', 'ConnectionAttempts=3',
        '-o', 'StrictHostKeyChecking=yes', '-o', 'ForwardAgent=no',
        '-o', 'ClearAllForwardings=yes', '-o', 'ServerAliveInterval=15',
        '-o', 'ServerAliveCountMax=4', '-T', 'root@' + args.server_host, remote,
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def stream_manifest():
        sent = 0
        last_report = 0.0
        started = None
        announced = False
        try:
            view = memoryview(raw)
            while sent < total_bytes:
                chunk = view[sent:sent + 65536]
                process.stdin.write(chunk)
                process.stdin.flush()
                sent += len(chunk)
                if sent < 262144:
                    continue
                now = time.monotonic()
                if started is None:
                    started = now
                if not announced or now - last_report >= 1.0 or sent == total_bytes:
                    pct = (sent * 100.0) / total_bytes
                    prefix = '\n' if not announced else '\r'
                    print(f'{prefix}清单上传进度：{sent / 1024.0:.1f} / {total_kb:.1f} KB ({pct:.0f}%)', end='', flush=True)
                    announced = True
                    last_report = now
            if announced:
                print('\n清单上传完成，正在服务器上执行校验、备份与增量写入...', flush=True)
        except OSError:
            pass
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass

    feeder = threading.Thread(target=stream_manifest, daemon=True)
    feeder.start()
    server_receipt = None
    decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
    pending = ''
    while chunk := process.stdout.read1(4096):
        text = decoder.decode(chunk)
        print(text, end='', flush=True)
        pending += text
        while '\n' in pending:
            line, pending = pending.split('\n', 1)
            if line.startswith('CATALOG_FAST_PUSH_SUCCESS '):
                server_receipt = json.loads(line.split(' ', 1)[1])
    feeder.join(timeout=5)
    code = process.wait()
    if code:
        raise SystemExit(f'快速增量导入未完成（退出码：{code}）。请查看上方输出，切勿盲目恢复旧数据。')
    if not server_receipt or not server_receipt.get('success') or server_receipt.get('manifest_sha256') != sha256:
        raise SystemExit('SSH 结束但未收到匹配的成功回执。')
    print('CATALOG_FAST_PUSH_VERIFIED ' + sha256, flush=True)


if __name__ == '__main__':
    main()
