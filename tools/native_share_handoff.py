"""Read-only, deterministic Native publication handoff planner.

Only verified captured files are read. This version has no apply, network,
Native, AWS or permission mutation interface. A dry-run is never a writer fence.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False) + '\n').encode()


def integer(value: object) -> bool:
    return type(value) is int and value >= 0


def read_no_symlinks(path: Path) -> bytes:
    """Open each lexical component with NOFOLLOW; never resolve then accept."""
    absolute = path.absolute()
    if '..' in absolute.parts:
        raise ValueError('Captured path traversal is forbidden')
    directory = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for component in absolute.parts[1:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(absolute.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError('Captured input is not a regular file')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                return stream.read()
        finally:
            os.close(fd)
    except OSError as error:
        raise ValueError('Captured path is unavailable or has a symlink component') from error
    finally:
        os.close(directory)


def captured(record: dict, directory: Path) -> bytes:
    target = Path(record['snapshot'])
    root = directory.absolute() / 'captured'
    if not target.is_absolute() or '..' in target.parts or not target.is_relative_to(root):
        raise ValueError('Captured file leaves the pinned capture directory')
    raw = read_no_symlinks(target)
    if sha(raw) != record['sha256'] or len(raw) != record['bytes']:
        raise ValueError('Captured file hash/length mismatch')
    return raw


def plan(manifest_file: Path, expected_sha256: str) -> dict:
    raw = read_no_symlinks(manifest_file)
    if sha(raw) != expected_sha256:
        raise ValueError('Inventory manifest hash mismatch')
    manifest = json.loads(raw)
    state_record = manifest['state']
    state_raw = captured(state_record, manifest_file.parent)
    state = json.loads(state_raw)
    if state.get('version') != 1 or any(not isinstance(state.get(k), list) for k in ('grants', 'sources', 'operations')):
        raise ValueError('Unsupported or incomplete Native local state')
    captures = {}
    for record in manifest['all_captured']:
        if record.get('status') != 'captured_stable_whole_file':
            continue
        captured(record, manifest_file.parent)
        old = captures.get(record['source'])
        if old is not None and old['sha256'] != record['sha256']:
            raise ValueError('Conflicting captured versions for one source path')
        captures[record['source']] = record
    receipts = []
    for index, operation in enumerate(state['operations']):
        intent = operation.get('intent', {})
        request = intent.get('requestJson')
        if not isinstance(request, str) or sha(request.encode()) != intent.get('requestDigest'):
            raise ValueError('Native operation request digest mismatch')
        receipts.append({'state_pointer': f'/operations/{index}', 'phase': operation.get('phase'),
            'share_id': intent.get('shareId'), 'operation_id': intent.get('operationId'),
            'accepted_snapshot': operation.get('snapshot'), 'raw_operation': operation})
    transfers = []
    personal = Path(manifest['actual_project_root']) / 'personal_content'
    for index, grant in enumerate(state['grants']):
        issues = []
        sid, owner = grant.get('share_id'), grant.get('owner_id')
        if any(not isinstance(x, str) or not x or x in ('.', '..') or '/' in x or '\\' in x for x in (sid, owner)):
            issues.append('invalid_grant_identity')
        if grant.get('resource_type') != 'study_publication':
            issues.append('unsupported_grant_kind')
        if grant.get('publication_state') != 'ready':
            issues.append('grant_not_ready')
        if grant.get('audience') not in ('anyone_with_link', 'named_subjects') or not isinstance(grant.get('subjects'), list) or any(not isinstance(x, str) for x in grant.get('subjects', [])):
            issues.append('invalid_access_metadata')
        for key in ('snapshot_version', 'schema_version', 'frozen_at_ms', 'created_at_ms', 'expires_at_ms', 'view_count', 'last_viewed_at_ms'):
            if not integer(grant.get(key)):
                issues.append('invalid_' + key)
        source = [s for s in state['sources'] if s.get('owner') == owner and s.get('definition') == grant.get('source_definition_id')]
        if len(source) != 1:
            issues.append('source_fence_missing_or_ambiguous')
        elif source[0].get('closed') is not False:
            issues.append('source_closed')
        related = [op for op in state['operations'] if op.get('intent', {}).get('shareId') == sid]
        if any((op.get('intent', {}).get('ownerId'), op.get('intent', {}).get('sourceDefinitionId'), op.get('intent', {}).get('sourceExecutionId')) != (owner, grant.get('source_definition_id'), grant.get('source_execution_id')) for op in related):
            issues.append('operation_identity_mismatch')
        if any(op.get('phase') == 0 for op in related):
            issues.append('capturing_or_unknown_operation')
        if any(op.get('phase') not in (0, 1, 2) for op in related):
            issues.append('unknown_operation_phase')
        pointers = {}
        for op in related:
            if op.get('phase') != 1:
                continue
            pointer = op.get('snapshot')
            if not isinstance(pointer, dict):
                issues.append('ready_operation_missing_snapshot'); continue
            version = pointer.get('snapshotVersion')
            if version in pointers and pointers[version] != pointer:
                issues.append('conflicting_accepted_version')
            pointers[version] = pointer
        current_version = grant.get('snapshot_version')
        current = pointers.get(current_version)
        if current is None or (current.get('snapshotKey'), current.get('contentDigest')) != (grant.get('snapshot_key'), grant.get('content_digest')):
            issues.append('current_grant_not_backed_by_exact_ready_receipt')
        ordered = sorted(v for v in pointers if type(v) is int)
        if integer(current_version) and (current_version < 1 or len(ordered) != current_version or any(number != index + 1 for index, number in enumerate(ordered))):
            issues.append('incomplete_accepted_version_history')
        versions = []
        for version, pointer in sorted(pointers.items(), key=lambda x: str(x[0])):
            key, digest = pointer.get('snapshotKey'), pointer.get('contentDigest')
            prefix = f'shares/{owner}/{sid}/snapshots/'
            if (type(version) is not int or version < 1 or not isinstance(key, str) or not key.startswith(prefix)
                    or not re.fullmatch(re.escape(prefix) + str(version) + r'-[A-Za-z0-9_-]+/snapshot\.json', key)
                    or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)):
                issues.append('invalid_accepted_snapshot_pointer'); continue
            record = captures.get(str(personal / key))
            if record is None:
                issues.append('missing_accepted_snapshot_bytes'); continue
            body = captured(record, manifest_file.parent)
            if sha(body) != digest:
                issues.append('snapshot_digest_mismatch'); continue
            snapshot = json.loads(body)
            publication = snapshot.get('publication', {})
            native = publication.get('native_study', {})
            if (publication.get('share_id'), publication.get('publication_id'), publication.get('snapshot_version'), native.get('definition_id'), native.get('execution_id')) != (sid, grant.get('resource_id'), version, grant.get('source_definition_id'), grant.get('source_execution_id')):
                issues.append('snapshot_identity_mismatch')
            objects, roster = snapshot.get('objects'), publication.get('objects')
            if not isinstance(objects, list) or not isinstance(roster, list) or len(objects) != len(roster):
                issues.append('invalid_object_roster'); continue
            object_captures = []
            for obj, visible in zip(objects, roster):
                if obj.get('display') != visible or obj.get('key') != key.removesuffix('snapshot.json') + 'objects/' + str(visible.get('object_id')) + '.arrow':
                    issues.append('object_identity_mismatch'); continue
                data = captures.get(str(personal / obj['key']))
                if data is None or data['sha256'] != visible.get('sha256') or data['bytes'] != visible.get('bytes'):
                    issues.append('missing_or_mismatched_object_bytes'); continue
                object_captures.append({'sha256': data['sha256'], 'bytes': data['bytes'], 'snapshot': data['snapshot']})
            versions.append({'accepted_pointer': pointer, 'snapshot_capture': record, 'objects': object_captures})
        transfers.append({'state_pointer': f'/grants/{index}', 'raw_grant': grant,
            'source_control': source, 'raw_related_operations': related, 'accepted_versions': versions,
            'blockers': sorted(set(issues + ['native_writer_fence_not_established', 'native_snapshot_decoder_required'])), 'write_admitted': False})
    global_blockers = ['unresolved_operation_without_transfer'] if any(op.get('phase') not in (1, 2) for op in state['operations']) else []
    result = {'format': 'epoch-native-share-handoff-dry-run/v1', 'inventory_sha256': expected_sha256,
        'native_state_sha256': sha(state_raw), 'status': 'no_current_grants' if not transfers and not global_blockers else 'blocked_pending_fence_or_evidence',
        'global_blockers': global_blockers,
        'transfers': transfers, 'retained_operation_receipts': receipts, 'raw_source_controls': state['sources'],
        'preservation': 'Raw grants/access fields/source controls/operation receipts are carried untouched. No new grant, plan, role or version is created.',
        'live_writes': 0, 'network_calls': 0, 'migration_authorized_by_this_output': False}
    result['plan_sha256'] = sha(canonical(result))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = plan(args.inventory.absolute(), args.sha256)
    raw = canonical(result)
    if args.output.exists():
        if args.output.read_bytes() != raw:
            raise ValueError('Existing output differs; preserve it and choose another path')
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
    print(json.dumps({'status': result['status'], 'transfers': len(result['transfers']),
        'retained_receipts': len(result['retained_operation_receipts']), 'plan_sha256': result['plan_sha256']}))

if __name__ == '__main__':
    main()
