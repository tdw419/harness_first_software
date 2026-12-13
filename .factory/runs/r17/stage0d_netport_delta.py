"""stage-0d: binary search 0a-vs-0c delta. Variants:
  V1: 0a + PATH rule added (port 45601)
  V2: 0a without PATH rule, port 45801
Same skeleton otherwise.
"""
import ctypes, os, socket, struct, sys

SYS_LL_CREATE = 444
SYS_LL_ADD = 445
SYS_LL_RESTRICT = 446
VER = 1 << 0
RT_PATH = 1
RT_NET = 2
BIND_TCP = 1 << 0
CONN_TCP = 1 << 1
PR_NNP = 38

variant = sys.argv[1]
PORT = 45601 if variant == "V1" else 45801
ADD_PATH = variant == "V1"

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long


def sc(n, *a):
    return libc.syscall(ctypes.c_long(n), *a)


abi = sc(SYS_LL_CREATE, None, 0, VER)
attr = struct.pack("<QQQ", 0x004, BIND_TCP | CONN_TCP, 0)
fd = sc(SYS_LL_CREATE, ctypes.c_char_p(attr), ctypes.c_size_t(len(attr)),
        ctypes.c_uint64(0))

if ADD_PATH:
    p_rule = struct.pack("<Qi", 0x004, os.open("/", os.O_PATH))
    rc = sc(SYS_LL_ADD, ctypes.c_long(fd), ctypes.c_long(RT_PATH),
            ctypes.c_char_p(p_rule), ctypes.c_uint64(0))
    print("PATH rule rc", rc, "errno", ctypes.get_errno())

n_rule = struct.pack("<QQ", CONN_TCP, PORT)
rc = sc(SYS_LL_ADD, ctypes.c_long(fd), ctypes.c_long(RT_NET),
        ctypes.c_char_p(n_rule), ctypes.c_uint64(0))
print(f"NET CONN rule port={PORT} rc", rc, "errno", ctypes.get_errno())

srv = socket.socket(); srv.bind(("127.0.0.1", PORT)); srv.listen(5)

libc.prctl(PR_NNP, 1, 0, 0, 0)
assert sc(SYS_LL_RESTRICT, ctypes.c_long(fd), ctypes.c_uint64(0)) == 0

try:
    socket.create_connection(("127.0.0.1", PORT), timeout=3).close()
    print(f"{variant} connect allowed-port: OK")
except OSError as e:
    print(f"{variant} connect allowed-port: errno {e.errno}")
srv.close()
print("STAGE0D_END")
