"""stage-0e: is the no-PATH-rule EACCES real kernel connect denial, or a
getaddrinfo/NSS artifact misattributed by errno? Raw socket connect only."""
import ctypes, os, socket, struct, sys

SYS_LL_CREATE = 444
SYS_LL_ADD = 445
SYS_LL_RESTRICT = 446
VER = 1 << 0
RT_NET = 2
BIND_TCP = 1 << 0
CONN_TCP = 1 << 1
PR_NNP = 38

variant = sys.argv[1]          # "nopath" | "path"
PORT = 45801

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long


def sc(n, *a):
    return libc.syscall(ctypes.c_long(n), *a)


attr = struct.pack("<QQQ", 0x004, BIND_TCP | CONN_TCP, 0)
fd = sc(SYS_LL_CREATE, ctypes.c_char_p(attr), ctypes.c_size_t(len(attr)),
        ctypes.c_uint64(0))
if variant == "path":
    p_rule = struct.pack("<Qi", 0x004, os.open("/", os.O_PATH))
    rc = sc(SYS_LL_ADD, ctypes.c_long(fd), ctypes.c_long(1),
            ctypes.c_char_p(p_rule), ctypes.c_uint64(0))
    print("PATH rule rc", rc)

n_rule = struct.pack("<QQ", CONN_TCP, PORT)
rc = sc(SYS_LL_ADD, ctypes.c_long(fd), ctypes.c_long(RT_NET),
        ctypes.c_char_p(n_rule), ctypes.c_uint64(0))
print("NET rule rc", rc)

srv = socket.socket(); srv.bind(("127.0.0.1", PORT)); srv.listen(5)

libc.prctl(PR_NNP, 1, 0, 0, 0)
assert sc(SYS_LL_RESTRICT, ctypes.c_long(fd), ctypes.c_uint64(0)) == 0

# RAW connect — numeric IP, no getaddrinfo, no NSS
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    s.connect(("127.0.0.1", PORT))
    print(f"{variant} RAW connect: OK")
except OSError as e:
    print(f"{variant} RAW connect: {type(e).__name__} errno={e.errno}")
s.close()

# and the same via create_connection for contrast
try:
    socket.create_connection(("127.0.0.1", PORT), timeout=3).close()
    print(f"{variant} create_connection: OK")
except OSError as e:
    print(f"{variant} create_connection: {type(e).__name__} errno={e.errno}")
srv.close()
print("STAGE0E_END")
