"""FENCED_HOME_LAYOUT_HELPER: metadata-only, fixed program run inside one helper."""
import json
import os
import stat
import sys


def reconcile(root, layout, repair=False):
    uid, gid = layout['owner']['uid'], layout['owner']['gid']
    result = dict(created=[], repaired=[], root_owned=[], errors=[], repair_search=False)
    descriptors = {}
    previous_umask = None
    def error(path, reason): result['errors'].append({'path': path, 'reason': reason})
    def open_dir(name, parent=None):
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        descriptors[''] = open_dir(root)
        top = os.fstat(descriptors[''])
        if (top.st_uid, top.st_gid) != (uid, gid):
            error('.', 'home root owner differs; refusing layout reconciliation'); return result
        previous_umask = os.umask(0)  # Exact modes for newly created directories only.
        result['repair_search'] = top.st_mode & 0o005 != 0o005
        existing = {}
        # Preflight existing entries and file leaves before creating/chowning anything.
        for entry in layout['entries']:
            path = entry['path']; parent, _, leaf = path.rpartition('/')
            if parent not in descriptors: continue
            try:
                info = os.stat(leaf, dir_fd=descriptors[parent], follow_symlinks=False)
            except FileNotFoundError: continue
            if not stat.S_ISDIR(info.st_mode): error(path, 'symlink or wrong type'); continue
            existing[path] = info
            # Hidden by the projection: only its real-directory type matters.
            # Do not open it, inspect contents, require ownership or repair it.
            if entry['kind'] == 'folder-mountpoint': continue
            if info.st_uid == 0 and uid != 0:
                result['root_owned'].append(path)
                if not repair: continue
            elif (info.st_uid, info.st_gid) != (uid, gid):
                error(path, 'foreign owner ' + str(info.st_uid) + ':' + str(info.st_gid)); continue
            elif info.st_mode & 0o700 != 0o700:
                error(path, 'existing mode lacks owner read/write/search; mode is preserved'); continue
            try: descriptors[path] = open_dir(leaf, descriptors[parent])
            except PermissionError:
                result['repair_search'] = True
                error(path, 'directory traversal denied'); continue
            current = os.fstat(descriptors[path])
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino): error(path, 'directory changed during check')
        for path in layout['files']:
            parent, _, leaf = path.rpartition('/')
            if parent not in descriptors: continue
            try: info = os.stat(leaf, dir_fd=descriptors[parent], follow_symlinks=False)
            except FileNotFoundError: continue
            if not stat.S_ISREG(info.st_mode): error(path, 'symlink or wrong file target type')
        for path in result['root_owned']:
            parts = path.split('/')[:-1]
            for i in range(1, len(parts)+1):
                ancestor = existing.get('/'.join(parts[:i]))
                if ancestor and ancestor.st_uid != 0 and ancestor.st_mode & 0o005 != 0o005:
                    result['repair_search'] = True
        if result['errors'] or (result['root_owned'] and not repair): return result
        # Check pinned directories still occupy the expected names before mutation.
        for path, fd in descriptors.items():
            if not path: continue
            parent, _, leaf = path.rpartition('/')
            named = os.stat(leaf, dir_fd=descriptors[parent], follow_symlinks=False)
            pinned = os.fstat(fd)
            before = existing[path]
            if (named.st_dev, named.st_ino, named.st_uid, named.st_gid) != (pinned.st_dev, pinned.st_ino, before.st_uid, before.st_gid):
                error(path, 'directory changed before reconciliation')
        if result['errors']: return result
        for entry in layout['entries']:
            path = entry['path']; parent, _, leaf = path.rpartition('/')
            if path in existing:
                if entry['kind'] == 'folder' and repair and existing[path].st_uid == 0 and uid != 0:
                    os.fchown(descriptors[path], uid, gid); result['repaired'].append(path)
                continue
            if repair: continue  # Only the unprivileged pass creates missing folders.
            if parent not in descriptors: error(path, 'parent unavailable'); break
            os.mkdir(leaf, int(entry['mode'], 8), dir_fd=descriptors[parent])
            if entry['kind'] == 'folder':
                descriptors[path] = open_dir(leaf, descriptors[parent])
            result['created'].append(path)
        if not repair:
            for path, fd in descriptors.items():
                info = os.fstat(fd)
                if (info.st_uid, info.st_gid) != (uid, gid) or info.st_mode & 0o700 != 0o700:
                    error(path or '.', 'owner or writability check failed')
    except (OSError, ValueError, KeyError) as exc:
        error(locals().get('path', '.'), 'metadata operation failed (' + type(exc).__name__ + ')')
    finally:
        for fd in descriptors.values(): os.close(fd)
        if previous_umask is not None: os.umask(previous_umask)
    return result


if __name__ == '__main__':
    value = json.loads(sys.argv[1])
    print(json.dumps(reconcile('/home/agent', value['layout'], value['repair'])))
