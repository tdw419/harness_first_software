"""stage-0c: NET_PORT rule matrix with correct flags=0 semantics.

Controls: PATH_BENEATH rule via same call shape (should rc=0),
NET_PORT CONNECT + BIND rules on one port, then live behavior:
connect/bind on allowed vs denied ports.
"""
import ctypes, socket, struct, sys

SYS_LL_CREATE = 444
SYS_LL_ADD = 445
SYS_LL_RESTRICT = 446
VER = 1 << 0
RT_PATH = 1
RT_NET = 2
BIND_TCP = 1 << 0
CONN_TCP = 1 << 1
PR_NNP = 38

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long


def sc(n, *a):
    return libc.syscall(ctypes.c_long(n), *a)


abi = sc(SYS_LL_CREATE, None, 0, VER)
print("ABI", abi)

attr = struct.pack("<QQQ", 0x004, BIND_TCP | CONN_TCP, 0)
fd = sc(SYS_LL_CREATE, ctypes.c_char_p(attr), ctypes.c_size_t(len(attr)),
        ctypes.c_uint64(0))
print("fd", fd, "errno", ctypes.get_errno())

P_ALLOW = 45801
P_DENY = 45802

# control: PATH_BENEATH via c_char_p
p_rule = struct.pack("<Qi", 0x004, os_fd := __import__("os").open("/", __import__("os").O_PATH))
rc = sc(SYS_LL_ADD, ctypes.c_long(fd), ctypes.c_long(RT_PATH),
        ctypes.c_char_p(p_rule), ctypes.c_uint64(0))
print("add PATH rule rc", rc, "errno", ctypes.get_errno())

# NET_PORT CONNECT on P_ALLOW
n_rule = struct.pack("<QQ", CONN_TCP, P_ALLOW)
rc = sc(SYS_LL_ADD, ctypes.c_long(fd), ctypes.c_long(RT_NET),
        ctypes.c_char_p(n_rule), ctypes.c_uint64(0))
print("add NET CONN rule rc", rc, "errno", ctypes.get_errno())

# NET_PORT BIND on P_ALLOW
b_rule = struct.pack("<QQ", BIND_TCP, P_ALLOW)
rc = sc(SYS_LL_ADD, ctypes.c_long(fd), ctypes.c_long(RT_NET),
        ctypes.c_char_p(b_rule), ctypes.c_uint64(0))
print("add NET BIND rule rc", rc, "errno", ctypes.get_errno())

srv_a = socket.socket(); srv_a.bind(("127.0.0.1", P_ALLOW)); srv_a.listen(5)
srv_d = socket.socket(); srv_d.bind(("127.0.0.1", P_DENY)); srv_d.listen(5)

libc.prctl(PR_NNP, 1, 0, 0, 0)
assert sc(SYS_LL_RESTRICT, ctypes.c_long(fd), ctypes.c_uint64(0)) == 0
print("restricted")

def t(label, fn):
    try:
        fn(); print(label, "OK")
    except OSError as e:
        print(label, "errno", e.errno)

t("connect allow:", lambda: socket.create_connection(("127.0.0.1", P_ALLOW), timeout=3).close())
t("connect deny:", lambda: socket.create_connection(("127.0.0.1", P_DENY), timeout=3).close())
t("bind allow:", lambda: (lambda s: (s.bind(("127.0.0.1", 45803)), s.close()))(socket.socket()))
t("connect allow v6-loopback-name:", lambda: socket.create_connection(("localhost", P_ALLOW), timeout=3).close())

srv_a.close(); srv_d.close()
print("STAGE0C_END")
