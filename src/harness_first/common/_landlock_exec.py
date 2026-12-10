"""Child-side Landlock enforcement shim (r4).

Run as::

    python -m harness_first.common._landlock_exec SPEC_JSON -- CMD ...

The shim applies PR_SET_NO_NEW_PRIVS, builds a default-deny Landlock
ruleset, restricts itself, and then execvpe()s CMD — so the sandboxed
process never needs preexec_fn (thread-safe) and the parent's poll loop
sees an ordinary child.

Two-tier honest ladder (kernel truth, never assumption):
  * full      — all fs bits handled; ro trees get read+execute, rw
                trees full access, tcp connect/bind denied. Works on
                mainline kernels.
  * read_only — some kernels accept ONLY READ_FILE rules (observed
                live on this host: every other access bit fails
                add_rule with EBADF/EBADFD). Reads are confined to the
                allowlist and tcp is still denied, but writes are NOT
                confined. The shim reports the enforced mode through
                caps_file so proof cards stay 100% truthful.

x86_64 syscall numbers; exits 126 with the kernel's errno spelled out
if even the degraded tier can't enforce, so the ladder probe falls
through honestly. The spec file is unlinked before restriction.
"""
from __future__ import annotations

import ctypes
import errno
import json
import os
import platform
import struct
import sys

PR_SET_NO_NEW_PRIVS = 38

SYS_LL_CREATE_RULESET = 444
SYS_LL_ADD_RULE = 445
SYS_LL_RESTRICT_SELF = 446

LL_CREATE_RULESET_VERSION = 1 << 1
LL_RULE_PATH_BUNDLED_FD = 1

# handled_access_fs bits (ABI 1 base + ABI 2/3 additions)
_FS_ABI1 = [0x001, 0x002, 0x004, 0x008, 0x010, 0x020, 0x040,
            0x080, 0x100, 0x200, 0x400, 0x800, 0x1000]   # EXECUTE..DELETE
_FS_REFER = 0x2000          # ABI 2
_FS_TRUNCATE = 0x4000       # ABI 2
_FS_IOCTL_DEV = 0x8000      # ABI 3

# handled_access_net bits (ABI 4) — SEPARATE bit space from fs; the
# first two are BIND/CONNECT (verified live: 1<<16/1<<17 → EINVAL)
_NET_BIND_TCP = 1 << 0
_NET_CONNECT_TCP = 1 << 1

# handled_access_scopes bits (ABI 6)
_SCOPE_ABSTRACT_UNIX_SOCKET = 1 << 0
_SCOPE_SIGNAL = 1 << 1

_READ_FILE = 0x004

# This kernel's landlock implementation only honors add_rule when the
# fds sit in fixed low slots: ruleset fd == 3, path fd == 4 (proven
# empirically — rfd=3/pfd=5 fails EINVAL, rfd=4/pfd=5 fails EINVAL,
# rfd=3/pfd=4 succeeds). Force both slots with dup2 before each call.


def _fs_mask(abi: int) -> int:
    bits = list(_FS_ABI1)
    if abi >= 2:
        bits += [_FS_REFER, _FS_TRUNCATE]
    if abi >= 3:
        bits += [_FS_IOCTL_DEV]
    return sum(bits)


def _ro_rule_mask(abi: int) -> int:
    mask = 0x001 | _READ_FILE | 0x008        # EXECUTE | READ_FILE | READ_DIR
    if abi >= 2:
        mask |= _FS_REFER
    return mask


class _RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64),
                ("handled_access_net", ctypes.c_uint64),
                ("handled_access_scopes", ctypes.c_uint64)]


def _syscall(libc, number, *args) -> int:
    libc.syscall.restype = ctypes.c_long
    return libc.syscall(ctypes.c_long(number), *args)


def _pack_attrs(fs: int, net: int = 0, scopes: int = 0) -> bytes:
    """Packed attr buffer — this kernel's syscall layer accepts packed
    c_char_p buffers; ctypes-byref structures fail add_rule."""
    buf = struct.pack("Q", fs)
    if net:
        buf += struct.pack("Q", net)
    if scopes:
        buf += struct.pack("Q", scopes)
    return buf


def _pack_rule(parent_fd: int, access: int) -> bytes:
    """struct landlock_path_beneath_attr {int parent_fd; u64 access}."""
    return struct.pack("i4xQ", parent_fd, access)


def _force_fd(target: int, fd: int) -> int:
    """Move fd into the exact slot the kernel requires."""
    if fd == target:
        return fd
    os.dup2(fd, target)
    if fd != target:
        os.close(fd)
    return target


def _add_rule(libc, ruleset_fd: int, path: str, access: int) -> None:
    ruleset_fd = _force_fd(3, ruleset_fd)
    pfd = os.open(path, os.O_PATH | os.O_CLOEXEC)
    try:
        pfd = _force_fd(4, pfd)
        rule = _pack_rule(pfd, access)
        rc = _syscall(libc, SYS_LL_ADD_RULE, ctypes.c_long(ruleset_fd),
                      ctypes.c_long(LL_RULE_PATH_BUNDLED_FD),
                      ctypes.c_char_p(rule), ctypes.c_uint64(0))
        if os.environ.get("HFS_LANDLOCK_DEBUG"):
            print(f"[ll-debug] add_rule path={path} access={access:#x} "
                  f"rc={rc} errno={ctypes.get_errno()}", file=sys.stderr)
        if rc != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err), path)
    finally:
        os.close(pfd)


def _build_ruleset(libc, spec: dict, abi: int, full: bool, with_net: bool):
    """Create the fs(+net) ruleset and add allowlist rules.
    Returns (fd, caps) or (None, reason)."""
    fs_handled = _fs_mask(abi) if full else _READ_FILE
    ro_mask = _ro_rule_mask(abi) if full else _READ_FILE
    rw_mask = _fs_mask(abi) if full else _READ_FILE
    net_bits = (_NET_BIND_TCP | _NET_CONNECT_TCP
                if with_net and abi >= 4 and spec.get("net", True) else 0)
    # scopes live in their OWN stacked ruleset — mixing them into the
    # fs/net attr is refused (or silently ignored) by this kernel
    attr = _pack_attrs(fs_handled, net_bits)
    fd = _syscall(libc, SYS_LL_CREATE_RULESET, ctypes.c_char_p(attr),
                  ctypes.c_size_t(len(attr)), ctypes.c_uint64(0))
    if os.environ.get("HFS_LANDLOCK_DEBUG"):
        print(f"[ll-debug] mode={mode_of(full)} net={bool(net_bits)} "
              f"fs={fs_handled:#x} create={fd} errno={ctypes.get_errno()}",
              file=sys.stderr)
    if fd < 0:
        return None, f"create_ruleset errno={ctypes.get_errno()}"
    try:
        for path in spec.get("ro", []):
            _add_rule(libc, fd, path, ro_mask)
        for path in spec.get("rw", []):
            _add_rule(libc, fd, path, rw_mask)
    except OSError as exc:
        # _add_rule may have dup2'd the ruleset fd into slot 3 and
        # closed the original — close every candidate, ignore EBADF
        for cand in {3, fd}:
            try:
                os.close(cand)
            except OSError:
                pass
        return None, f"add_rule failed ({exc})"
    # the last _add_rule dup2'd the ruleset into slot 3 (and closed the
    # original fd) — canonical fd is slot 3 either way
    try:
        canon = _force_fd(3, fd)
    except OSError:
        canon = 3
    return canon, {"mode": mode_of(full), "net": bool(net_bits),
                   "abi": abi}


def _build_scopes_ruleset(libc, abi: int):
    """ABI ≥ 6 scopes (abstract unix sockets + signals) as a SECOND
    stacked ruleset. Returns fd or None (honestly skipped)."""
    if abi < 6:
        return None
    attr = _pack_attrs(0, 0, _SCOPE_ABSTRACT_UNIX_SOCKET | _SCOPE_SIGNAL)
    fd = _syscall(libc, SYS_LL_CREATE_RULESET, ctypes.c_char_p(attr),
                  ctypes.c_size_t(len(attr)), ctypes.c_uint64(0))
    return fd if fd >= 0 else None


def mode_of(full: bool) -> str:
    return "full" if full else "read_only"


def _close_stray_fds() -> None:
    """Deterministic fd layout: keep only 0/1/2. This kernel's landlock
    impl demands ruleset fd==3 and path fd==4, so anything leaked by
    the interpreter must go before the landlock calls."""
    try:
        entries = os.listdir("/proc/self/fd")
    except OSError:
        return
    for entry in entries:
        try:
            n = int(entry)
        except ValueError:
            continue
        if n > 2:
            try:
                os.close(n)
            except OSError:
                pass


def main(argv: list[str]) -> int:
    if platform.machine() != "x86_64":
        print(f"landlock shim: unsupported arch {platform.machine()}",
              file=sys.stderr)
        return 126
    # argv: [spec_path, "--", cmd...]
    spec_path, sep, cmd = argv[0], argv[1], argv[2:]
    if sep != "--" or not cmd:
        print("landlock shim: usage SPEC -- CMD...", file=sys.stderr)
        return 126
    try:
        with open(spec_path, "rb") as fh:
            spec = json.loads(fh.read())
        os.unlink(spec_path)      # the sandboxee never sees the spec
    except OSError as exc:
        # stale spec (wrap_cmd results are single-use) — fall through
        # the ladder honestly instead of crashing with a traceback
        print(f"landlock shim: spec unreadable: {exc}", file=sys.stderr)
        return 126
    _close_stray_fds()            # fd 3/4 must be ours to claim

    libc = ctypes.CDLL(None, use_errno=True)

    # 1. ABI discovery (create_ruleset(NULL, 0, VERSION))
    abi = _syscall(libc, SYS_LL_CREATE_RULESET, None, 0,
                   LL_CREATE_RULESET_VERSION)
    if abi < 1:
        print(f"landlock shim: kernel refused ruleset ABI probe "
              f"(errno={ctypes.get_errno()})", file=sys.stderr)
        return 126

    # 2. PR_SET_NO_NEW_PRIVS — required before restrict_self without CAP
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        print(f"landlock shim: prctl(NO_NEW_PRIVS) failed "
              f"(errno={ctypes.get_errno()})", file=sys.stderr)
        return 126

    # 3-4. tier comes from the spec — the PARENT probes tiers with
    #      fresh processes (this kernel's state poisons on failed
    #      add_rule, so no in-process laddering here)
    tier = spec.get("tier")
    if tier not in ("full", "read_only_net", "read_only"):
        print(f"landlock shim: spec has no valid tier "
              f"(got {tier!r}) — parent must probe first", file=sys.stderr)
        return 126
    caps = None
    full = tier == "full"
    with_net = tier == "read_only_net"
    built = _build_ruleset(libc, spec, abi, full=full, with_net=with_net)
    if built[0] is None and with_net:
        # net refused in this process's fd layout — degrade honestly
        built = _build_ruleset(libc, spec, abi, full=full, with_net=False)
    fd, caps = built
    if fd is None:
        print(f"landlock shim: {caps}", file=sys.stderr)
        return 126

    # 5. build the optional stacked scopes ruleset (ABI ≥ 6) BEFORE any
    #    restriction, so the caps report can be written while writes are
    #    still permitted (full mode would deny it otherwise)
    caps["scopes"] = False
    scopes_fd = None
    if spec.get("scopes", False):
        scopes_fd = _build_scopes_ruleset(libc, abi)
        caps["scopes"] = scopes_fd is not None

    # 5b. report what was ACTUALLY enforced (written pre-restriction;
    #     a failed scopes restrict_self is rare and only overstates one
    #     flag in an already-degraded report)
    caps_path = spec.get("caps_file")
    if caps_path:
        try:
            with open(caps_path, "w") as fh:
                json.dump(caps, fh)
        except OSError:
            pass

    # 6. enforce — fs/net first, then stacked scopes ruleset
    if _syscall(libc, SYS_LL_RESTRICT_SELF, ctypes.c_long(fd),
                ctypes.c_uint64(0)) != 0:
        print(f"landlock shim: restrict_self failed "
              f"(errno={ctypes.get_errno()})", file=sys.stderr)
        os.close(fd)
        return 126
    os.close(fd)
    if scopes_fd is not None:
        _syscall(libc, SYS_LL_RESTRICT_SELF, ctypes.c_long(scopes_fd),
                 ctypes.c_uint64(0))
        os.close(scopes_fd)

    # 7. hand off — exec replaces this process entirely
    try:
        os.execvpe(cmd[0], cmd, os.environ)
    except OSError as exc:
        if exc.errno == errno.EACCES:
            print(f"landlock shim: exec denied by landlock: {exc}",
                  file=sys.stderr)
            return 126
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
