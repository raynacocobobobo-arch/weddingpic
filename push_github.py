#!/usr/bin/env python3
"""Upload the sanitized source tree via one normal Git commit; never force-push."""
from pathlib import Path
import subprocess
import tempfile
import shutil
import hashlib

SOURCE = Path(__file__).resolve().parent
REMOTE = 'https://github.com/raynacocobobobo-arch/weddingpic.git'
BRANCH = 'main'

def git(*args, cwd=None):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True).strip()

def allowed(p):
    rel = p.relative_to(SOURCE)
    parts = rel.parts
    if any(x in {'.git', 'node_modules', 'demo-data', '__pycache__'} for x in parts): return False
    if rel.as_posix().startswith('data/uploads/') or rel.as_posix() == 'data/inquiries.json': return False
    if p.name.startswith('.env') and p.name != '.env.example': return False
    if '.bak' in p.name or p.suffix in {'.log', '.zip', '.gz', '.pyc'} or p.name == '.DS_Store': return False
    return p.is_file() and not p.is_symlink()

def main():
    files = sorted(p for p in SOURCE.rglob('*') if allowed(p))
    assert (SOURCE/'server.mjs').is_file() and (SOURCE/'public/admin.html').is_file()
    with tempfile.TemporaryDirectory(prefix='weddingpic-push-') as tmp:
        repo = Path(tmp)/'repo'
        git('clone', '--branch', BRANCH, '--single-branch', REMOTE, str(repo))
        for src in files:
            dst = repo/src.relative_to(SOURCE)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        git('add', '--', *[p.relative_to(SOURCE).as_posix() for p in files], cwd=repo)
        if git('status', '--porcelain', cwd=repo):
            git('commit','-m','Import sanitized wedding portfolio with localhost passwordless demo',cwd=repo)
            print(git('push','origin',f'HEAD:{BRANCH}',cwd=repo))
        local = git('rev-parse','HEAD',cwd=repo)
        remote = git('ls-remote','origin',f'refs/heads/{BRANCH}',cwd=repo).split()[0]
        if local != remote: raise RuntimeError('Remote HEAD does not match local commit')
        git('fetch','origin',BRANCH,cwd=repo)
        for src in files:
            rel=src.relative_to(SOURCE).as_posix()
            payload=src.read_bytes()
            expected=hashlib.sha1(f'blob {len(payload)}\0'.encode()+payload).hexdigest()
            actual=git('rev-parse',f'{remote}:{rel}',cwd=repo)
            if expected!=actual: raise RuntimeError(f'Blob mismatch: {rel}')
        print(f'Confirmed {len(files)} files at {remote}')
        print(REMOTE.removesuffix('.git')+'/commit/'+remote)

if __name__=='__main__': main()
