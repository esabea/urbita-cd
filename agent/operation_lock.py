"""Shared POSIX deployment lock."""
import contextlib
import fcntl
import os
import stat

@contextlib.contextmanager
def deployment_lock(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise RuntimeError('Unsafe deployment lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def existing_auth_lock(path):
    """Linux flock on a pre-provisioned inode under ProtectSystem=strict."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise RuntimeError("Unsafe Auth lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = os.stat(path, follow_symlinks=False)
        if not os.path.samestat(info, current):
            raise RuntimeError("Auth lock replaced")
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def vps_operation_lock():
    """Use the installed VPS operations inode. Never create or chmod it."""
    from pathlib import Path
    directory = Path("/var/lib/vps-operations")
    folder = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        parent = os.fstat(folder)
        if (parent.st_uid, parent.st_gid, stat.S_IMODE(parent.st_mode)) != (0, 0, 0o700):
            raise RuntimeError("Unsafe VPS operations directory")
        fd = os.open("operation.lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        try:
            def validate():
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (0, 0, 0o644)
                        or not os.path.samestat(parent, directory.lstat())
                        or not os.path.samestat(info, (directory / "operation.lock").lstat())):
                    raise RuntimeError("Unsafe VPS operations lock")
            validate()
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            validate()
            yield
        finally:
            os.close(fd)
    finally:
        os.close(folder)
