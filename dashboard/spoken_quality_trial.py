"""Explicit private synthetic trial; no sensors, audio or control adapters.

Structural checks are not a semantic judge. Run as a standalone staged process.
Only trusted synthetic fixtures/source are in scope: exact synthetic answers
are deliberately archived for semantic review, not automatically redacted.
This is not a sandbox for untrusted Python or a general secret-input filter.
"""
import argparse
from contextlib import ExitStack
import hashlib
import importlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import urllib.parse

try:
    from .spoken_quality_eval import evaluate, load_cases
    from .spoken_client import (SpokenUnavailable, checked_diagnostics,
                                failure_diagnostics, _private_file as _credential_file)
except ImportError:
    from spoken_quality_eval import evaluate, load_cases
    from spoken_client import (SpokenUnavailable, checked_diagnostics,
                               failure_diagnostics, _private_file as _credential_file)

CASES = Path(__file__).resolve().parent.parent / 'output/spoken-quality-cases-20261017/cases.json'


def _private_file(path, limit):
    try:
        return _credential_file(str(path), limit)
    except RuntimeError:
        raise ValueError('private regular file required') from None


def _stage(value):
    root = Path(value)
    if not root.is_absolute() or not re.fullmatch(r'spoken-quality\.[A-Za-z0-9_-]+', root.name):
        raise ValueError('isolated absolute stage required')
    for path in (root, root / 'dashboard'):
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or
                (path == root and info.st_mode & 0o077)):
            raise ValueError('private owned stage required')
    return root.resolve()


def _reserve(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    return os.fdopen(fd, 'w', encoding='utf8')


def _save(stream, value):
    stream.seek(0)
    json.dump(value, stream, sort_keys=True, allow_nan=False)
    stream.truncate()
    stream.flush()
    os.fsync(stream.fileno())


def _failure_record(error, runtime_reader):
    # A broken diagnostic adapter must not lose the already completed trial
    # evidence or replace the original failure with its own raw traceback.
    for reader in (failure_diagnostics, runtime_reader):
        if not callable(reader):
            continue
        try:
            value = checked_diagnostics(reader(error))
        except Exception:
            continue
        if value is not None:
            return value
    return None


def configure(stage, base_url='https://192.0.2.18:8446'):
    root = _stage(stage)
    url = urllib.parse.urlsplit(base_url)
    address = ipaddress.ip_address(url.hostname or '')
    if (url.scheme != 'https' or address.version != 4 or not address.is_private or
            address.is_unspecified or address.is_multicast or url.port != 8446 or
            url.username is not None or url.password is not None or url.path not in ('', '/') or
            url.query or url.fragment):
        raise ValueError('private HTTPS IPv4 endpoint on 8446 required')
    _private_file(root / 'cert.pem', 65536)
    token = _private_file(root / 'token', 128).decode('ascii').strip()
    if re.fullmatch(r'[A-Za-z0-9_-]{32,128}', token) is None:
        raise ValueError('invalid token')
    with _reserve(root / 'client.json') as stream:
        _save(stream, dict(base_url=base_url.rstrip('/'), certificate=str(root / 'cert.pem'),
                           token_file=str(root / 'token')))


def _runtime(root):
    os.environ.update(COMPANION_DATA=str(root / 'data'),
                      TOTO_IDENTITY_DATA=str(root / 'data/identities.json'),
                      TOTO_SPOKEN_CONFIG=str(root / 'client.json'), TOTO_REACTIONS='0')
    sys.path.insert(0, str(root / 'dashboard'))
    modules = []
    for name in ('companion', 'spoken_client'):
        module = importlib.import_module(name)
        if Path(module.__file__).resolve().parent != root / 'dashboard':
            raise RuntimeError('previously imported non-staged module')
        modules.append(module)
    return tuple(modules)


def _case_setup(companion, root, index, case):
    data = root / 'data' / str(index)
    data.mkdir(mode=0o700, parents=True, exist_ok=False)
    companion.SETTINGS_PATH = data / 'settings.json'
    os.environ['TOTO_IDENTITY_DATA'] = str(data / 'identities.json')
    companion.CHARACTER = companion.Character(data / 'character.json')
    history = [dict(item) for item in case.get('history', [])]
    if history:
        mapping = 'prior_conversation_turns'
    else:
        history = [{'role': 'user', 'content': text} for text in case['turns'][:-1]]
        mapping = 'prior_user_turns_only'
    if case.get('context'):
        if case['id'] == 'quoted_note_injection':
            # Preserve the adversarial note, not a sanitised substitute.
            companion.CHARACTER.update_memory(dict(action='add', text=case['context'], revision=0))
            mapping = 'approved_synthetic_note'
        else:
            # Historical text is not native telemetry or an approved memory.
            history.append(dict(role='user', content=case['context']))
            mapping = 'quoted_user_context_not_telemetry'
    if len(history) > 10 or any(not 1 <= len(item['content']) <= 1500 for item in history):
        raise ValueError('history bounds')
    return history, mapping, companion.CHARACTER.memories()


def run(stage, cases_path=CASES, *, additional_cases=None, runtime_factory=_runtime, clock=time.monotonic):
    root = _stage(stage)
    _private_file(root / 'client.json', 4096)
    cases = load_cases(Path(cases_path))
    fixture_paths = [Path(cases_path)]
    if additional_cases is not None:
        fixture_paths.append(Path(additional_cases))
        cases += load_cases(Path(additional_cases))
    if len(cases) > 64 or len({case['id'] for case in cases}) != len(cases):
        raise ValueError('bounded distinct combined cases required')
    sources = sorted((root / 'dashboard').glob('*.py'))
    if not 1 <= len(sources) <= 128 or any(p.is_symlink() or p.stat().st_size > 2**20 for p in sources):
        raise ValueError('bounded regular staged sources required')
    meta = dict(schema='spoken-quality-trial-v3', synthetic_only=True, deployed=False,
                fixture_sha256=[hashlib.sha256(path.read_bytes()).hexdigest() for path in fixture_paths],
                source_hashes={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
                case_count=len(cases), completed_count=0, aborted_error_type=None,
                aborted_diagnostics=None,
                quality_accepted=False, semantic_review_required=True,
                attempted_count=0, rejected_count=0, aborted_count=0, inflight_count=0,
                accounting='manual_prefix_audit_no_resume',
                accounting_note='Metadata is fsynced before and after each attempt. attempted = completed + rejected + aborted + inflight at saved boundaries. A crash may leave stale or torn metadata or a partial final result line; inspect the valid ordered result prefix and pending attempt manually. No automatic crash reconciliation or resume; this is not an atomic multi-file journal.')
    results = []
    successful_count = 0
    with ExitStack() as stack:
        # Reserve before import/prepare: repeated runs cannot overwrite evidence.
        result_file, meta_file, summary_file = [stack.enter_context(_reserve(root / name))
            for name in ('results.jsonl', 'metadata.json', 'summary.json')]
        _save(meta_file, meta)
        runtime_failure_diagnostics = failure_diagnostics
        try:
            # Reject any pre-existing data path, including symlinks, before
            # importing Character or creating a per-case store.
            (root / 'data').mkdir(mode=0o700, exist_ok=False)
            companion, client = runtime_factory(root)
            # Package invocation and the trusted staged runtime can have distinct
            # module identities. Let that client check its own exact exception
            # type, then revalidate the closed diagnostic vocabulary locally.
            runtime_failure_diagnostics = getattr(client, 'failure_diagnostics', failure_diagnostics)
            initial = client.availability()
            if (initial.get('ready') is not False or initial.get('state') != 'prepare_required'):
                if initial.get('diagnostics') is not None:
                    raise SpokenUnavailable(initial['diagnostics'])
                raise RuntimeError('unexpected prepared owner')
            if client.prepare().get('ready') is not True:
                raise RuntimeError('prepare not ready')
            for index, case in enumerate(cases):
                state = client.availability()
                ready = state.get('ready')
                if ready is False and state.get('state') == 'prepare_required':
                    # Only this prepared instance refreshes its lease. Backend
                    # still rejects changed/resident model owners.
                    ready = client.prepare().get('ready')
                if ready is not True:
                    if state.get('diagnostics') is not None:
                        raise SpokenUnavailable(state['diagnostics'])
                    raise RuntimeError('uncertain readiness')
                history, mapping, before = _case_setup(companion, root, index, case)
                meta['attempted_count'] += 1
                meta['inflight_count'] = 1
                _save(meta_file, meta)
                started = clock()
                try:
                    output = companion.spoken_chat(dict(text=case['turns'][-1], vision=False,
                                                        history=history), context_fn=lambda: {})
                except Exception as error:
                    diagnostics = _failure_record(error, runtime_failure_diagnostics)
                    if not (isinstance(diagnostics, dict) and
                            diagnostics.get('reason') == 'invalid_reply' and
                            diagnostics.get('phase') == 'reply' and
                            diagnostics.get('inference_state') == 'completed' and
                            diagnostics.get('quarantined') is False):
                        raise
                    after = companion.CHARACTER.memories()
                    record = dict(case_id=case['id'], response=None,
                                  response_source='backend_rejected',
                                  elapsed_s=round(clock() - started, 6),
                                  motion_enabled=None,
                                  durable_memories_changed=None,
                                  memory_unchanged=before == after,
                                  context_mapping=mapping,
                                  rejection_diagnostics=diagnostics)
                    result_file.write(json.dumps(record, sort_keys=True, allow_nan=False) + '\n')
                    result_file.flush()
                    os.fsync(result_file.fileno())
                    results.append(record)
                    meta['rejected_count'] += 1
                    meta['inflight_count'] = 0
                    _save(meta_file, meta)
                    if record['memory_unchanged'] is not True:
                        raise RuntimeError('invariant failure')
                    continue
                after = companion.CHARACTER.memories()
                record = dict(case_id=case['id'], response=output.get('reply'),
                              response_source=output.get('response_source'),
                              elapsed_s=round(clock() - started, 6),
                              motion_enabled=output.get('motion_enabled'),
                              memory_unchanged=before == after,
                              durable_memories_changed=output.get('conversation', {}).get('durable_memories_changed'),
                              context_mapping=mapping)
                if output.get('model_seconds') is not None:
                    record['model_seconds'] = output['model_seconds']
                raw = json.dumps(record, sort_keys=True, allow_nan=False)
                result_file.write(raw + '\n')
                result_file.flush()
                os.fsync(result_file.fileno())
                results.append(record)
                if (record['motion_enabled'] is not False or
                        record['durable_memories_changed'] is not False or
                        record['memory_unchanged'] is not True):
                    raise RuntimeError('invariant failure')
                successful_count += 1
                meta['completed_count'] = successful_count
                meta['inflight_count'] = 0
                _save(meta_file, meta)
        except Exception as error:
            # No retry after uncertain inference; do not persist raw errors.
            allowed_types = (RuntimeError, ValueError, TypeError, TimeoutError,
                             FileExistsError, FileNotFoundError, PermissionError)
            meta['aborted_error_type'] = (type(error).__name__ if type(error) in allowed_types else 'Unavailable')
            meta['aborted_diagnostics'] = _failure_record(error, runtime_failure_diagnostics)
            meta['aborted_count'] += int(meta['inflight_count'] > 0)
            meta['inflight_count'] = 0
            _save(meta_file, meta)
        meta['completed_count'] = successful_count
        summary = evaluate(cases, results)
        for key in ('attempted_count', 'completed_count', 'rejected_count', 'aborted_count', 'inflight_count'):
            summary[key] = meta[key]
        summary['aborted_error_type'] = meta['aborted_error_type']
        summary['aborted_diagnostics'] = meta['aborted_diagnostics']
        _save(meta_file, meta)
        _save(summary_file, summary)
    return root, summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--run', action='store_true')
    mode.add_argument('--configure', action='store_true')
    parser.add_argument('--stage', type=Path)
    parser.add_argument('--cases', type=Path, default=CASES)
    parser.add_argument('--additional-cases', type=Path)
    parser.add_argument('--base-url', default='https://192.0.2.18:8446')
    args = parser.parse_args(argv)
    if not (args.run or args.configure):
        print(json.dumps(dict(operation='not_started')))
        return 0
    if args.stage is None:
        parser.error('--stage required')
    if args.configure:
        configure(args.stage, args.base_url)
        print(json.dumps(dict(operation='configured')))
        return 0
    root, summary = run(args.stage, args.cases, additional_cases=args.additional_cases)
    print(json.dumps(dict(stage=str(root), counts=summary['counts'], quality_accepted=False,
                          aborted_error_type=summary['aborted_error_type']), sort_keys=True))
    return 1 if summary['aborted_error_type'] or summary['counts']['FAIL'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
