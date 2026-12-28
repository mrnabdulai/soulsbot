// SPDX-License-Identifier: GPL-3.0-or-later
// Soulsbot console agent: reads one process's memory and holds a virtual pad.
// Pad code: PS5 DevLoop (GPL-3.0-or-later), included unchanged; its own server is not started.
#define main devloop_main
#include "main.c" // PS5_DevLoop/payload/main.c, see build.sh
#undef main
#include <netinet/tcp.h>
#include <sys/sysctl.h>
#include <sys/user.h>

#define PORT 9113
#define PAD_TIMEOUT_US 700000 // no pad packet for this long: let go of everything

typedef struct { uint32_t app_id; uint64_t unknown1; char title_id[10]; char unknown2[0x3c]; } app_info_t;
int sceKernelGetAppInfo(pid_t pid, app_info_t *info);

static uint64_t g_last_pad;

static int xfer(int s, void *p, size_t n, int out)
{
    for (size_t d = 0; d < n;) {
        ssize_t k = out ? send(s, (char *)p + d, n - d, 0) : recv(s, (char *)p + d, n - d, 0);
        if (k <= 0) return -1;
        d += (size_t)k;
    }
    return 0;
}

// The SDK's mdbg_copyout also answers 0 for memory that is not there, so make the call here and check
// how much arrived. It swaps this process's credentials while it runs: never during a pad insert.
#ifndef SYS_mdbg_call
#define SYS_mdbg_call 573
#endif
static uint64_t g_authid;
static uint8_t g_caps[16];

static int mem_begin(void) // once per request, not per read
{
    static const uint8_t all[16] = {[0 ... 15] = 0xff};
    pthread_mutex_lock(&g_pad.lock);
    g_authid = kernel_get_ucred_authid(getpid());
    if (!g_authid || kernel_get_ucred_caps(getpid(), g_caps)) { pthread_mutex_unlock(&g_pad.lock); return -1; }
    kernel_set_ucred_authid(getpid(), 0x4800000000000006ull);
    kernel_set_ucred_caps(getpid(), all);
    return 0;
}

static void mem_end(void)
{
    kernel_set_ucred_authid(getpid(), g_authid);
    kernel_set_ucred_caps(getpid(), g_caps);
    pthread_mutex_unlock(&g_pad.lock);
}

static int rd(int pid, uint64_t a, void *o, size_t n) // between mem_begin and mem_end
{
    uint64_t cmd[2] = {1, 0x12};
    struct { int32_t pid; uint64_t src, dst, len; } arg = {pid, a, (uint64_t)o, n};
    struct { int32_t status; uint64_t len; } res;
    size_t got = 0;
    while (got < n) {
        memset(&res, 0, sizeof res);
        if (syscall(SYS_mdbg_call, cmd, &arg, &res) == -1 || !res.len) break;
        got += res.len; arg.src += res.len; arg.dst += res.len; arg.len -= res.len;
    }
    return got == n ? 0 : -1;
}

static void *watchdog(void *x)
{
    (void)x;
    for (;; usleep(50000))
        if (g_pad.open && g_last_pad && monotonic_us() - g_last_pad > PAD_TIMEOUT_US) {
            pad_hold(0, 128, 128, 128, 128, 0, 0);
            g_last_pad = 0;
        }
    return NULL;
}

static int ps_list(char *o, size_t cap)
{
    int mib[4] = {CTL_KERN, KERN_PROC, KERN_PROC_PROC, 0};
    size_t n = 0, u = 0;
    if (sysctl(mib, 4, NULL, &n, NULL, 0)) return snprintf(o, cap, "err sysctl %d\n", errno);
    n += 65536;
    char *b = malloc(n);
    if (!b || sysctl(mib, 4, b, &n, NULL, 0)) { free(b); return snprintf(o, cap, "err sysctl %d\n", errno); }
    for (char *p = b; p + sizeof(int) < b + n;) {
        struct kinfo_proc *k = (struct kinfo_proc *)p;
        if (k->ki_structsize <= 0) break;
        app_info_t i; memset(&i, 0, sizeof i);
        sceKernelGetAppInfo(k->ki_pid, &i);
        if (u + 128 < cap) u += (size_t)snprintf(o + u, cap - u, "%d %.9s %s\n", k->ki_pid, i.title_id[0] ? i.title_id : "-", k->ki_comm);
        p += k->ki_structsize;
    }
    free(b);
    return (int)u;
}

// Requests: u8 op, u32 length, payload. Replies: i32 status, u32 length, payload.
//  'R' i32 pid, u64 addr, u32 n            raw memory
//  'C' i32 pid, u16 count, then per chain: u64 base, u8 depth, u16 n, i32 off[depth]
//      each chain: base is read as a pointer, every offset but the last is followed; n bytes come from the last.
//      Reply: per chain u8 ok + n bytes, preceded by u64 console time in us.
//  'P' u32 buttons, u8 lx ly rx ry l2 r2   hold this pad state
//  'B' the 10 bytes of 'P', then a 'C' request: act and look in one round trip
//  'L'                                     process list
//  'Q'                                     leave the console
//  'T' text                                a DevLoop command ("pad open", "pad evict ID", ...)
static int32_t handle(uint8_t op, uint8_t *in, uint32_t n, uint8_t *o, size_t cap, uint32_t *plen)
{
    uint32_t len = 0; int32_t st = 0;
    if (op == 'B' && n >= 16) { // pad state, then a 'C' request
        handle('P', in, 10, o, cap, plen); in += 10; n -= 10; op = 'C';
    }
    if (op == 'R' && n == 16) {
        int32_t pid; uint64_t a; uint32_t want;
        memcpy(&pid, in, 4); memcpy(&a, in + 4, 8); memcpy(&want, in + 12, 4);
        if (want > cap) st = -2;
        else if (!(st = mem_begin())) { if (!(st = rd(pid, a, o, want))) len = want; mem_end(); }
    } else if (op == 'C' && n >= 6) {
        int32_t pid; uint16_t c; memcpy(&pid, in, 4); memcpy(&c, in + 4, 2);
        uint64_t now = monotonic_us(); memcpy(o, &now, 8); len = 8;
        size_t q = 6;
        if ((st = mem_begin())) { *plen = 0; return st; }
        for (int i = 0; i < c; i++) {
            uint64_t a; uint8_t dep; uint16_t want;
            if (q + 11 > n) { st = -3; break; }
            memcpy(&a, in + q, 8); dep = in[q + 8]; memcpy(&want, in + q + 9, 2); q += 11;
            if (q + 4u * dep > n || len + 1 + want > cap) { st = -3; break; }
            int bad = 0;
            for (int k = 0; k < dep && !bad; k++) {
                int32_t off; uint64_t p = 0; memcpy(&off, in + q + 4 * k, 4);
                bad = rd(pid, a, &p, 8) || p < 0x10000;
                a = p + (int64_t)off;
            }
            q += 4u * dep;
            memset(o + len + 1, 0, want);
            if (!bad) bad = rd(pid, a, o + len + 1, want) != 0;
            o[len] = !bad; len += 1u + want;
        }
        mem_end();
    } else if (op == 'P' && n == 10) {
        uint32_t bt; memcpy(&bt, in, 4);
        if (!g_pad.open) st = -4;
        else { pad_hold(bt, in[4], in[5], in[6], in[7], in[8], in[9]); g_last_pad = monotonic_us(); }
    } else if (op == 'L' && cap >= 65536) len = (uint32_t)ps_list((char *)o, 65536);
    else if (op == 'Q') _exit(0);
    else if (op == 'T' && cap >= 65536) {
        int p[2];
        if (socketpair(AF_UNIX, SOCK_STREAM, 0, p)) st = -5;
        else {
            handle_command(p[0], (char *)in); close(p[0]);
            for (ssize_t k; len < 60000 && (k = recv(p[1], o + len, 60000 - len, 0)) > 0;) len += (uint32_t)k;
            close(p[1]);
        }
    } else st = -1;
    *plen = len;
    return st;
}

static void *serve(void *arg)
{
    int s = (int)(intptr_t)arg, one = 1;
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
    size_t cap = 4u << 20;
    uint8_t *in = malloc(65536), *out = malloc(cap + 16), h[5];
    while (in && out && !xfer(s, h, 5, 0)) {
        uint32_t n, len = 0; memcpy(&n, h + 1, 4);
        if (n >= 65536 || xfer(s, in, n, 0)) break;
        in[n] = 0;
        int32_t st = handle(h[0], in, n, out + 8, cap, &len);
        memcpy(out, &st, 4); memcpy(out + 4, &len, 4);
        if (xfer(s, out, 8 + len, 1)) break;
    }
    free(in); free(out); close(s);
    return NULL;
}

// The same requests in datagrams, for the fight: u32 sequence, u8 op, payload -> u32 sequence, i32 status, payload.
// A lost packet costs one short resend here, not a second of TCP recovery. Old sequences are dropped.
static void *serve_udp(void *x)
{
    (void)x;
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(PORT), .sin_addr.s_addr = htonl(INADDR_ANY)};
    if (bind(s, (struct sockaddr *)&a, sizeof a)) { log_line("soulsbot: no datagram port"); return NULL; }
    static uint8_t in[2048], out[1408];
    uint32_t newest = 0;
    for (;;) {
        struct sockaddr_in who; socklen_t l = sizeof who;
        ssize_t n = recvfrom(s, in, sizeof in - 1, 0, (struct sockaddr *)&who, &l);
        if (n < 5) continue;
        uint32_t seq, len = 0; memcpy(&seq, in, 4);
        if (in[4] != 'B' && in[4] != 'C') continue;
        if (seq == 0) newest = 0; // a new session
        if (seq < newest) continue;
        newest = seq;
        int32_t st = handle(in[4], in + 5, (uint32_t)n - 5, out + 8, sizeof out - 8, &len);
        memcpy(out, &seq, 4); memcpy(out + 4, &st, 4);
        sendto(s, out, 8 + len, 0, (struct sockaddr *)&who, l);
    }
}

int main(void)
{
    signal(SIGPIPE, SIG_IGN);
    sceUserServiceInitialize(NULL);
    int s = socket(AF_INET, SOCK_STREAM, 0), one = 1;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(PORT), .sin_addr.s_addr = htonl(INADDR_ANY)};
    if (bind(s, (struct sockaddr *)&a, sizeof a) || listen(s, 4)) { log_line("soulsbot: port in use"); return 1; }
    pthread_t t;
    pthread_create(&t, NULL, insert_thread, NULL);
    pthread_create(&t, NULL, watchdog, NULL);
    pthread_create(&t, NULL, serve_udp, NULL);
    log_line("soulsbot: listening on %d, pid %d", PORT, (int)getpid());
    for (;;) {
        struct sockaddr_in who; socklen_t l = sizeof who;
        int c = accept(s, (struct sockaddr *)&who, &l);
        if (c < 0) { if (errno == EINTR) continue; break; }
        if (pthread_create(&t, NULL, serve, (void *)(intptr_t)c)) close(c); else pthread_detach(t);
    }
    return 0;
}
