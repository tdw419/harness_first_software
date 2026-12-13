"""Child-side Landlock enforcement shim (r4b).

Run as::

    python -m harness_first.common._landlock_exec SPEC_JSON -- CMD ...

The shim applies PR_SET_NO_NEW_PRIVS, builds a default-deny Landlock
ruleset, restricts itself, and then execvpe()s CMD — so the sandboxed
process never needs preexec_fn (thread-safe) and the parent's poll loop
sees an ordinary child.

Two-tier honest ladder (kernel truth, never assumption):
  * full      — all fs bits handled; ro trees get read+execute, rw
                trees full access, tcp connect/bind denied (ABI >= 4),
                abstract-unix-socket + signal scopes handled (ABI >= 6)
                — all in ONE ruleset. Works on mainline kernels.
  * read_only — honest fallback for exotic kernels: only READ_FILE
                rules are added, so reads are confined to the allowlist
                but writes are NOT. The shim reports the enforced mode
                through caps_file so proof cards stay 100% truthful.

ABI struct truth (uapi/linux/landlock.h):
  struct landlock_path_beneath_attr { __u64 allowed_access;
      __s32 parent_fd; } __attribute__((packed));   ->  "<Qi"
  struct landlock_ruleset_attr { __u64 handled_access_fs;
      __u64 handled_access_net; __u64 handled_access_scopes; } — fixed
      8-byte offsets, buffer size gated by the probed ABI so the kernel
      reads exactly the fields this kernel knows.

x86_64 syscall numbers; exits 126 with the kernel's errno spelled out
if even the degraded tier can't enforce, so the ladder probe falls
through honestly. The spec file is unlinked before restriction.

r18: when the spec activates network confinement, a classic-BPF
seccomp filter (stdlib-only, no libseccomp, no CAP_SYS_ADMIN, no user
namespaces) is installed next to the Landlock ruleset, denying
AF_INET/AF_INET6 SOCK_DGRAM (UDP), SOCK_RAW and IPPROTO_MPTCP (262,
landlock-lsm/linux#54) with EACCES — gaps Landlock ABI v8 does not
see. Installation truth is reported in caps["seccomp_net"].
"""
from __future__ import annotations

import ctypes
import errno
import json
import os
import platform
import stat
import struct
import sys

PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2

SYS_LL_CREATE_RULESET = 444
SYS_LL_ADD_RULE = 445
SYS_LL_RESTRICT_SELF = 446

LL_CREATE_RULESET_VERSION = 1 << 0   # VERSION probe (1<<1 is ERRATA)
LL_RULE_PATH_BUNDLED_FD = 1

# handled_access_fs bits (ABI 1 base + ABI 2/3 additions)
_FS_ABI1 = [0x001, 0x002, 0x004, 0x008, 0x010, 0x020, 0x040,
            0x080, 0x100, 0x200, 0x400, 0x800, 0x1000]   # EXECUTE..DELETE
_FS_REFER = 0x2000          # ABI 2
_FS_TRUNCATE = 0x4000       # ABI 3
_FS_IOCTL_DEV = 0x8000      # ABI 5
# Access bits valid on non-directory inodes (files, char devs like /dev/null).
# Directory-only bits (READ_DIR, REMOVE_*, MAKE_*, REFER) fail EINVAL on files.
_FS_FILE_ONLY = 0x001 | 0x002 | 0x004 | _FS_TRUNCATE | _FS_IOCTL_DEV

# handled_access_net bits (ABI 4) — SEPARATE bit space from fs
_NET_BIND_TCP = 1 << 0
_NET_CONNECT_TCP = 1 << 1

# rule types (landlock_add_rule)
LL_RULE_NET_PORT = 2      # ABI >= 4: struct landlock_net_port_attr

# handled_access_scopes bits (ABI 6)
_SCOPE_ABSTRACT_UNIX_SOCKET = 1 << 0
_SCOPE_SIGNAL = 1 << 1

_READ_FILE = 0x004

# --- r18: seccomp-BPF network closure (classic BPF, stdlib only) ---
# Landlock ABI v8 does NOT restrict UDP (SOCK_DGRAM), raw IP sockets or
# Multipath TCP (landlock-lsm/linux#54); a classic-BPF seccomp filter
# installed alongside the ruleset closes those gaps. Zero root, zero
# user namespaces (works with apparmor_restrict_unprivileged_userns=1).
AUDIT_ARCH_X86_64 = 0xC000003E
__NR_SOCKET = 41
AF_INET_NUM = 2
AF_INET6_NUM = 10
SOCK_DGRAM_NUM = 2
SOCK_RAW_NUM = 3
IPPROTO_MPTCP = 262
SECCOMP_RET_ALLOW = 0x7FFF0000
SECCOMP_RET_ERRNO = 0x00050000

# BPF instruction classes (uapi/linux/filter.h)
_BPF_LD_ABS_W = 0x20     # BPF_LD | BPF_W | BPF_ABS
_BPF_JEQ = 0x15          # BPF_JMP | BPF_JEQ
_BPF_RET = 0x06          # BPF_RET | BPF_K
_BPF_AND_K = 0x54        # BPF_ALU | BPF_AND | BPF_K

# seccomp_data field offsets (uapi/linux/seccomp.h)
_SD_NR = 0
_SD_ARCH = 4
_SD_ARG0 = 16
_SD_ARG1 = 24
_SD_ARG2 = 32


def _bpf(code: int, jt: int, jf: int, k: int) -> bytes:
    """struct sock_filter { __u16 code; __u8 jt; __u8 jf; __u32 k; }."""
    return struct.pack("<HBBI", code, jt, jf, k)


def _build_seccomp_net_bpf() -> bytes:
    """Classic BPF: on __NR_socket, deny AF_INET/AF_INET6 SOCK_DGRAM /
    SOCK_RAW and IPPROTO_MPTCP with ERRNO|EACCES; allow everything else.
    Jump offsets are computed against the fixed 15-instruction layout:
       0 LD arch; 1 JEQ arch; 2 LD nr; 3 JEQ socket; 4 LD args[0];
       5 JEQ AF_INET; 6 JEQ AF_INET6; 7 LD args[1]; 8 AND 0xf;
       9 JEQ SOCK_DGRAM; 10 JEQ SOCK_RAW; 11 LD args[2]; 12 JEQ MPTCP;
       13 RET ALLOW; 14 RET ERRNO|EACCES.
    The socket ``type`` is masked with 0xf so flag-ORed creation paths
    (SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC) are caught too."""
    allow, deny = 13, 14

    def off(i: int, target: int) -> int:
        return target - i - 1

    ins = [
        _bpf(_BPF_LD_ABS_W, 0, 0, _SD_ARCH),
        None,   # 1: JEQ AUDIT_ARCH_X86_64
        _bpf(_BPF_LD_ABS_W, 0, 0, _SD_NR),
        None,   # 3: JEQ __NR_socket
        _bpf(_BPF_LD_ABS_W, 0, 0, _SD_ARG0),
        None,   # 5: JEQ AF_INET
        None,   # 6: JEQ AF_INET6
        _bpf(_BPF_LD_ABS_W, 0, 0, _SD_ARG1),
        _bpf(_BPF_AND_K, 0, 0, 0xF),
        None,   # 9: JEQ SOCK_DGRAM
        None,   # 10: JEQ SOCK_RAW
        _bpf(_BPF_LD_ABS_W, 0, 0, _SD_ARG2),
        None,   # 12: JEQ IPPROTO_MPTCP
        _bpf(_BPF_RET, 0, 0, SECCOMP_RET_ALLOW),
        _bpf(_BPF_RET, 0, 0, SECCOMP_RET_ERRNO | errno.EACCES),
    ]
    ins[1] = _bpf(_BPF_JEQ, 0, off(1, allow), AUDIT_ARCH_X86_64)
    ins[3] = _bpf(_BPF_JEQ, 0, off(3, allow), __NR_SOCKET)
    ins[5] = _bpf(_BPF_JEQ, 1, 0, AF_INET_NUM)       # INET -> skip to type check
    ins[6] = _bpf(_BPF_JEQ, 0, off(6, allow), AF_INET6_NUM)
    ins[9] = _bpf(_BPF_JEQ, off(9, deny), 0, SOCK_DGRAM_NUM)
    ins[10] = _bpf(_BPF_JEQ, off(10, deny), 0, SOCK_RAW_NUM)   # else fall to proto
    ins[12] = _bpf(_BPF_JEQ, off(12, deny), 0, IPPROTO_MPTCP)  # else fall to ALLOW
    return b"".join(ins)


def _install_seccomp_net_filter(libc) -> tuple[bool, str]:
    """Install the socket filter via PR_SET_SECCOMP (requires only the
    already-set NO_NEW_PRIVS — no CAP_SYS_ADMIN, no user namespaces).
    Returns (installed, reason). ``buf``/``fprog`` stay alive locals
    through the prctl call: the kernel copies the program during the
    prctl, but ctypes must not reclaim the backing store mid-call."""
    if platform.machine() != "x86_64":
        return False, f"unsupported arch {platform.machine()}"
    prog = _build_seccomp_net_bpf()
    buf = ctypes.create_string_buffer(prog, len(prog))
    # struct sock_fprog { unsigned short len; struct sock_filter *filter; }
    fprog = struct.pack("<H6xQ", len(prog) // 8, ctypes.addressof(buf))
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, fprog, 0, 0) != 0:
        return False, f"prctl(SECCOMP) errno={ctypes.get_errno()}"
    return True, ""


def _fs_mask(abi: int) -> int:
    bits = list(_FS_ABI1)
    if abi >= 2:
        bits.append(_FS_REFER)
    if abi >= 3:
        bits.append(_FS_TRUNCATE)
    if abi >= 5:
        bits.append(_FS_IOCTL_DEV)
    return sum(bits)


def _ro_rule_mask(abi: int) -> int:
    mask = 0x001 | _READ_FILE | 0x008        # EXECUTE | READ_FILE | READ_DIR
    if abi >= 2:
        mask |= _FS_REFER
    return mask


def _syscall(libc, number, *args) -> int:
    libc.syscall.restype = ctypes.c_long
    return libc.syscall(ctypes.c_long(number), *args)


def _pack_attrs(abi: int, fs: int, net: int = 0, scopes: int = 0) -> bytes:
    """struct landlock_ruleset_attr — fixed offsets, size gated by the
    probed ABI: fs always present, net from ABI 4, scopes from ABI 6."""
    buf = struct.pack("<Q", fs)
    if abi >= 4:
        buf += struct.pack("<Q", net)
    if abi >= 6:
        buf += struct.pack("<Q", scopes)
    return buf


def _pack_rule(parent_fd: int, access: int) -> bytes:
    """struct landlock_path_beneath_attr { u64 allowed_access;
    s32 parent_fd } __attribute__((packed)) — access FIRST, packed."""
    return struct.pack("<Qi", access, parent_fd)


def _add_rule(libc, ruleset_fd: int, path: str, access: int) -> None:
    pfd = os.open(path, os.O_PATH | os.O_CLOEXEC)
    try:
        if not stat.S_ISDIR(os.fstat(pfd).st_mode):
            access &= _FS_FILE_ONLY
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


def _pack_net_port_rule(port: int) -> bytes:
    """struct landlock_net_port_attr { __u64 allowed_access;
    __u64 port } — port in HOST byte order, 4th landlock_add_rule arg
    is flags (must be 0), never a size."""
    return struct.pack("<QQ", _NET_CONNECT_TCP, port)


def _add_net_port_rule(libc, ruleset_fd: int, port: int) -> None:
    """Grant CONNECT_TCP (never BIND_TCP) on one TCP port, ABI >= 4."""
    rule = _pack_net_port_rule(port)
    rc = _syscall(libc, SYS_LL_ADD_RULE, ctypes.c_long(ruleset_fd),
                  ctypes.c_long(LL_RULE_NET_PORT),
                  ctypes.c_char_p(rule), ctypes.c_uint64(0))
    if os.environ.get("HFS_LANDLOCK_DEBUG"):
        print(f"[ll-debug] add_rule net_port={port} "
              f"access={_NET_CONNECT_TCP:#x} rc={rc} "
              f"errno={ctypes.get_errno()}", file=sys.stderr)
    if rc != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), f"tcp/{port}")


def _create_ruleset(libc, abi: int, fs: int, net: int, scopes: int) -> int:
    attr = _pack_attrs(abi, fs, net, scopes)
    return _syscall(libc, SYS_LL_CREATE_RULESET, ctypes.c_char_p(attr),
                    ctypes.c_size_t(len(attr)), ctypes.c_uint64(0))


def _build_ruleset(libc, spec: dict, abi: int, full: bool, with_net: bool):
    """Create one ruleset handling fs + net + scopes (ABI-gated) and add
    the allowlist rules. Degrades gracefully — and honestly, via the
    caps flags — if this kernel refuses net or scopes bits.
    Returns (fd, caps) or (None, reason)."""
    fs_handled = _fs_mask(abi) if full else _READ_FILE
    ro_mask = _ro_rule_mask(abi) if full else _READ_FILE
    rw_mask = fs_handled
    net_bits = (_NET_BIND_TCP | _NET_CONNECT_TCP
                if with_net and abi >= 4 and spec.get("net", True) else 0)
    scopes_bits = (_SCOPE_ABSTRACT_UNIX_SOCKET | _SCOPE_SIGNAL
                   if spec.get("scopes", False) and abi >= 6 else 0)
    fd = _create_ruleset(libc, abi, fs_handled, net_bits, scopes_bits)
    if fd < 0 and scopes_bits:
        scopes_bits = 0         # scopes refused — retry without, say so
        fd = _create_ruleset(libc, abi, fs_handled, net_bits, scopes_bits)
    if fd < 0 and net_bits:
        net_bits, scopes_bits = 0, 0    # net refused — retry fs-only
        fd = _create_ruleset(libc, abi, fs_handled, net_bits, scopes_bits)
    if os.environ.get("HFS_LANDLOCK_DEBUG"):
        print(f"[ll-debug] mode={mode_of(full)} net={bool(net_bits)} "
              f"scopes={bool(scopes_bits)} fs={fs_handled:#x} "
              f"create={fd} errno={ctypes.get_errno()}", file=sys.stderr)
    if fd < 0:
        return None, f"create_ruleset errno={ctypes.get_errno()}"
    try:
        for path in spec.get("ro", []):
            _add_rule(libc, fd, path, ro_mask)
        for path in spec.get("rw", []):
            _add_rule(libc, fd, path, rw_mask)
        if full and os.path.exists("/dev/null"):
            # The POSIX bit bucket is always writable under the full
            # tier: pytest >= 9 (LoggingPlugin's default log-file
            # handler) and countless POSIX tools open it O_WRONLY at
            # startup. Writing to /dev/null discards the bytes, so it
            # grants no read/write access to real state; _add_rule strips
            # directory-only bits automatically on non-directory inodes.
            _add_rule(libc, fd, "/dev/null", rw_mask)
        # r17: LANDLOCK_RULE_NET_PORT allowlist — CONNECT_TCP only, and
        # ONLY while the net bits survived ruleset creation (a kernel
        # that refused the net bits denies everything, which is the
        # safe direction; the ports must NOT be reported as allowed).
        net_ports: list[int] = []
        if net_bits and abi >= 4:
            for port in spec.get("allow_tcp_ports") or []:
                if isinstance(port, int) and 1 <= port <= 65535:
                    _add_net_port_rule(libc, fd, port)
                    net_ports.append(port)
    except OSError as exc:
        os.close(fd)
        return None, f"add_rule failed ({exc})"
    return fd, {"mode": mode_of(full), "net": bool(net_bits),
                "abi": abi, "scopes": bool(scopes_bits),
                "net_ports": net_ports}


def mode_of(full: bool) -> str:
    return "full" if full else "read_only"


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

    # 2.5 r18: seccomp-BPF network closure — install alongside Landlock
    # whenever network confinement is active. Landlock ABI v8 does not
    # see UDP / SOCK_RAW / IPPROTO_MPTCP; the classic-BPF filter denies
    # them with EACCES at socket() creation. Only net-active specs get
    # it (an allow_net=True workload never reaches this shim — the
    # parent wraps it plain), and on install failure the Landlock
    # enforcement stands alone with seccomp_net reported False.
    seccomp_net = False
    if spec.get("net", True):
        seccomp_net, seccomp_reason = _install_seccomp_net_filter(libc)
        if not seccomp_net:
            print(f"landlock shim: seccomp net filter NOT installed "
                  f"({seccomp_reason}) — Landlock governs alone",
                  file=sys.stderr)

    # 3-4. tier comes from the spec — the PARENT probes tiers with
    #      fresh processes (restrict_self is irreversible, so each
    #      candidate tier gets its own process; no in-process laddering)
    tier = spec.get("tier")
    if tier not in ("full", "read_only_net", "read_only"):
        print(f"landlock shim: spec has no valid tier "
              f"(got {tier!r}) — parent must probe first", file=sys.stderr)
        return 126
    caps = None
    full = tier == "full"
    with_net = tier in ("full", "read_only_net")
    fd, caps = _build_ruleset(libc, spec, abi, full=full, with_net=with_net)
    if fd is None:
        print(f"landlock shim: {caps}", file=sys.stderr)
        return 126
    assert isinstance(caps, dict)

    # 5. report what was ACTUALLY enforced (written pre-restriction;
    #    full mode would deny the write itself afterwards)
    caps["seccomp_net"] = seccomp_net
    caps_path = spec.get("caps_file")
    if caps_path:
        try:
            with open(caps_path, "w") as fh:
                json.dump(caps, fh)
        except OSError:
            pass

    # 6. enforce — one restrict_self over the composed ruleset
    if _syscall(libc, SYS_LL_RESTRICT_SELF, ctypes.c_long(fd),
                ctypes.c_uint64(0)) != 0:
        print(f"landlock shim: restrict_self failed "
              f"(errno={ctypes.get_errno()})", file=sys.stderr)
        os.close(fd)
        return 126
    os.close(fd)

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
