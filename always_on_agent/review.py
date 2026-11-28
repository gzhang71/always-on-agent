"""Review-ready, deterministic result bundles; exporting never publishes changes."""
import hashlib
import json
from pathlib import Path
import shutil


def bundle(db, job_id, destination):
    job = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    if not job:
        raise ValueError('Unknown job')
    attempt = db.execute('SELECT id FROM attempts WHERE job_id=? ORDER BY id DESC LIMIT 1', (job_id,)).fetchone()
    if not attempt:
        raise ValueError('Job has no attempt evidence')
    attempt_id = attempt[0]
    artifact = db.execute('SELECT * FROM artifact_revisions WHERE attempt_id=? ORDER BY id DESC LIMIT 1', (attempt_id,)).fetchone()
    receipts = [dict(r) for r in db.execute('SELECT * FROM verification_runs WHERE attempt_id=? ORDER BY finished', (attempt_id,))]
    payload = json.loads(job['payload'])
    outcome = db.execute('SELECT * FROM outcomes WHERE attempt_id=?', (attempt_id,)).fetchone()
    provider = db.execute('SELECT * FROM provider_state WHERE key=?', (payload.get('provider_key', 'codex:default'),)).fetchone()
    result = {'job': job_id, 'attempt': attempt_id, 'status': job['status'], 'goal': payload.get('prompt', job['acceptance']),
              'base': payload.get('_base_commit'), 'contract_digest': payload.get('_contract_digest'),
              'artifact': dict(artifact) if artifact else None, 'verification': receipts,
              'execution': dict(outcome) if outcome else None, 'last_error': job['last_error'],
              'provider': dict(provider) if provider else None,
              'limitations': ['No automatic merge or publication.', 'Review semantic correctness and task scope before merging.']}
    if not payload.get('_contract', {}).get('regression'):
        result['limitations'].append('No repository regression suite declared in the pinned contract.')
    target = Path(destination).expanduser().resolve()
    patch = Path(artifact['path']).read_bytes() if artifact else None
    if artifact and hashlib.sha256(patch).hexdigest() != artifact['digest']:
        raise ValueError('Saved patch digest mismatch')
    target.mkdir(parents=True, exist_ok=False)
    target.chmod(0o700)
    try:
        if patch is not None:
            (target / 'changes.patch').write_bytes(patch)
        (target / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        lines = [f'# Job {job_id}: {job["status"]}', '', str(result['goal'] or 'No goal recorded'), '',
                 f'Base: `{result["base"]}`', f'Attempt: {attempt_id}', '', '## Execution', '',
                 f'Error: {job["last_error"] or "None recorded"}', '',
                 f'Patch SHA-256: `{artifact["digest"] if artifact else "No patch recorded"}`', '',
                 '## Validation', '']
        for receipt in receipts:
            lines += [f'- {receipt["key"]}: **{receipt["verdict"]}** ({receipt["category"]})', '', '```text', receipt['output'], '```', '']
        if not receipts:
            lines += ['No validation receipts.', '']
        lines += ['## Limitations', ''] + ['- ' + s for s in result['limitations']]
        (target / 'REVIEW.md').write_text('\n'.join(lines) + '\n')
        for path in target.iterdir():
            path.chmod(0o600)
    except BaseException:
        shutil.rmtree(target)
        raise
    return {'directory': str(target), 'job': job_id, 'status': job['status']}
