"""stage-0 probe: LANDLOCK_RULE_NET_PORT (rule type 2) live on this kernel.

Run as a fresh process (restrict_self is irreversible). Probes:
  A. ruleset created with net bits (ABI >= 4) + NET_PORT rule on one port
  B. connect() to the allowed port succeeds
  C. connect() to a different listening port is kernel-denied (EACCES)
  D. bind() on the allowed port is kernel-denied (only CONNECT granted)
"""
import ctypes, os, socket, struct, sys, threading

SYS_LL_CREATE_RULESET = 444
SYS_LL_ADD_RULE = 445
SYS_LL_RESTRICT_SELF = 446
LL_CREATE_RULESET_VERSION = 1 << 0
LL_RULE_PATH_BUNDLED_FD = 1
LL_RULE_NET_PORT = 2
NET_BIND_TCP = 1 << 0
NET_CONNECT_TCP = 1 << 1
PR_SET_NO_NEW_PRIVS = 38

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long


def sc(num, *args):
    return libc.syscall(ctypes.c_long(num), *args)


abi = sc(SYS_LL_CREATE_RULESET, None, 0, LL_CREATE_RULESET_VERSION)
print(f"ABI={abi}")
assert abi >= 4, "need ABI >= 4 for NET_PORT"

# allow port 45601, deny everything else; fs handled to keep ruleset sane
fs_mask = 0x004  # READ_FILE
net_bits = NET_BIND_TCP | NET_CONNECT_TCP
attr = struct.pack("<QQQ", fs_mask, net_bits, 0)
fd = sc(SYS_LL_CREATE_RULESET, ctypes.c_char_p(attr),
        ctypes.c_size_t(len(attr)), ctypes.c_uint64(0))
print(f"create_ruleset fd={fd} errno={ctypes.get_errno()}")
assert fd >= 0

ALLOW_PORT = 45601
net_attr = struct.pack("<QQ", NET_CONNECT_TCP, ALLOW_PORT)
rc = sc(SYS_LL_ADD_RULE, ctypes.c_long(fd), ctypes.c_long(LL_RULE_NET_PORT),
        ctypes.c_char_p(net_attr), ctypes.c_uint64(0))
print(f"add_rule NET_PORT port={ALLOW_PORT} rc={rc} errno={ctypes.get_errno()}")
assert rc == 0

# upstream listeners BEFORE restriction (this process is the "world")
def serve(port):
    srv = socket.socket()
    srv.bind(("127.0.0.1", port))
    srv.listen(5)
    return srv

srv_allow = serve(ALLOW_PORT)
srv_other = serve(45602)

if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
    sys.exit("prctl failed")
if sc(SYS_LL_RESTRICT_SELF, ctypes.c_long(fd), ctypes.c_uint64(0)) != 0:
    sys.exit("restrict_self failed")
print("restricted")

# B: connect to allowed port
try:
    c = socket.create_connection(("127.0.0.1", ALLOW_PORT), timeout=3)
    c.close()
    print("B connect allowed-port: OK (expected)")
except OSError as e:
    print(f"B connect allowed-port: FAIL errno={e.errno} (expected OK)")

# C: connect to a different port — must be EACCES
try:
    c = socket.create_connection(("127.0.0.1", 45602), timeout=3)
    c.close()
    print("C connect other-port: OK (expected EACCES)  <-- REGRESSION")
except PermissionError as e:
    print(f"C connect other-port: EACCES (expected)")
except OSError as e:
    print(f"C connect other-port: errno={e.errno} (expected EACCES)")

# D: bind on the allowed port — must be EACCES (never granted BIND_TCP)
try:
    b = socket.socket()
    b.bind(("127.0.0.1", ALLOW_PORT))
    print("D bind allowed-port: OK (expected EACCES)  <-- REGRESSION")
except PermissionError as e:
    print(f"D bind allowed-port: EACCES (expected)")
except OSError as e:
    print(f"D bind allowed-port: errno={e.errno} (expected EACCES)")

srv_allow.close()
srv_other.close()
print("STAGE0_END")
