import errno
import json
import os
import stat
import tempfile


class UnsafePathError(Exception):
    pass


def ensure_dir(path, mode=0o755, uid=0, gid=0):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            os.mkdir(path, mode)
        except FileExistsError:
            pass
        st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        raise UnsafePathError("%s is not a directory" % path)
    if st.st_uid != uid or st.st_gid != gid:
        os.chown(path, uid, gid, follow_symlinks=False)
    if stat.S_IMODE(st.st_mode) != mode:
        os.chmod(path, mode)
    return path


def atomic_write(path, data, mode=0o644, uid=0, gid=0):
    if isinstance(data, str):
        data = data.encode("utf-8")
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.rename(tmp, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def write_json(path, payload, mode=0o644, uid=0, gid=0):
    atomic_write(path, json.dumps(payload, indent=1, sort_keys=True) + "\n", mode, uid, gid)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (FileNotFoundError, ValueError):
        return default


def read_kv(path):
    result = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.rstrip("\r\n")
                if "=" not in line:
                    continue
                key, _, value = line.partition("=")
                result[key.strip()] = value
    except FileNotFoundError:
        pass
    return result


def read_lines(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return [line.strip() for line in handle if line.strip()]
    except FileNotFoundError:
        return []


def remove(path):
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return False


def is_within(child, parent):
    child = os.path.realpath(child)
    parent = os.path.realpath(parent)
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def open_dir_nofollow(path):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        return os.open(path, flags)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafePathError("%s is not a real directory" % path)
        raise


def _open_child_dir(parent_fd, name, create, uid, gid, mode):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, dir_fd=parent_fd)
    except FileNotFoundError:
        if not create:
            raise
        os.mkdir(name, mode, dir_fd=parent_fd)
        fd = os.open(name, flags, dir_fd=parent_fd)
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafePathError("%s is not a real directory" % name)
        raise
    st = os.fstat(fd)
    if st.st_uid != uid:
        os.close(fd)
        raise UnsafePathError("%s is not owned by the account" % name)
    return fd


def user_dir_chain(home, parts, uid, gid, create=False, mode=0o750):
    fd = open_dir_nofollow(home)
    try:
        if os.fstat(fd).st_uid != uid:
            raise UnsafePathError("Home directory is not owned by the account")
        for part in parts:
            if part in ("", ".", "..") or "/" in part:
                raise UnsafePathError("Invalid path component")
            child = _open_child_dir(fd, part, create, uid, gid, mode)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def verify_user_path(home, path):
    home = os.path.normpath(home)
    path = os.path.normpath(path)
    if not path.startswith(home + "/"):
        raise UnsafePathError("Path is outside the home directory")
    real_home = os.path.realpath(home)
    expected = os.path.join(real_home, os.path.relpath(path, home))
    real = os.path.realpath(path)
    if real != expected:
        raise UnsafePathError("Path resolves through a symbolic link")
    if not is_within(real, real_home) or real == real_home:
        raise UnsafePathError("Path is outside the home directory")
    return real


def regular_file_in(dir_fd, name):
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return stat.S_ISREG(st.st_mode)


def create_file_in(dir_fd, name, data, uid, gid, mode=0o640):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(name, flags, mode, dir_fd=dir_fd)
    try:
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
        os.write(fd, data.encode("utf-8"))
    finally:
        os.close(fd)


def tail_file(path, max_bytes):
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            return handle.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""
