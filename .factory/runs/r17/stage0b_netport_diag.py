"""stage-0b: diagnose why the NET_PORT CONNECT rule didn't allow connect.

Matrix:
  1. rule attr passed via create_string_buffer + byref
  2. rule size wrong (8) -> expect EINVAL (proves kernel knows type 2)
  3. connect with bind-before-connect (explicit source)
  4. connect to ::1 vs 127.0.0.1
  5. raw socket() + connect() syscall path
  6. CONNECT rule on port 0? and on 65535?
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

P_ALLOW = 45701
P_DENY = 45702

buf = ctypes.create_string_buffer(struct.pack("<QQ", CONN_TCP, P_ALLOW), 16)
rc = sc(SYS_LL_ADD, ctypes.c_long(fd), ctypes.c_long(RT_NET),
        ctypes.cast(buf, ctypes.c_void_p), ctypes.c_uint64(16))
print("add rule(byref buf) rc", rc, "errno", ctypes.get_errno())

# wrong-size probe on a scratch fd
fd2 = sc(SYS_LL_CREATE, ctypes.c_char_p(attr), ctypes.c_size_t(len(attr)),
         ctypes.c_uint64(0))
rc = sc(SYS_LL_ADD, ctypes.c_long(fd2), ctypes.c_long(RT_NET),
        ctypes.cast(buf, ctypes.c_void_p), ctypes.c_uint64(8))
print("add rule size=8 rc", rc, "errno(EINVAL expected)", ctypes.get_errno())
rc = sc(SYS_LL_ADD, ctypes.c_long(fd2), ctypes.c_long(99),
        ctypes.cast(buf, ctypes.c_void_p), ctypes.c_uint64(16))
print("add rule type=99 rc", rc, "errno(EINVAL expected)", ctypes.get_errno())
os_close = ctypes.CDLL(None).close

srv_a = socket.socket(); srv_a.bind(("127.0.0.1", P_ALLOW)); srv_a.listen(5)
srv_d = socket.socket(); srv_d.bind(("127.0.0.1", P_DENY)); srv_d.listen(5)

libc.prctl(PR_NNP, 1, 0, 0, 0)
assert sc(SYS_LL_RESTRICT, ctypes.c_long(fd), ctypes.c_uint64(0)) == 0
print("restricted")

def try_connect(port, label):
    try:
        c = socket.create_connection(("127.0.0.1", port), timeout=3)
        print(label, "OK"); c.close()
    except OSError as e:
        print(label, "errno", e.errno)

try_connect(P_ALLOW, "connect allow-port:")
try_connect(P_DENY, "connect deny-port:")

# raw socket path
s = socket.socket()
try:
    s.connect(("127.0.0.1", P_ALLOW))
    print("raw connect allow:", "OK")
except OSError as e:
    print("raw connect allow: errno", e.errno)
s.close()

srv_a.close(); srv_d.close()
print("STAGE0B_END")
