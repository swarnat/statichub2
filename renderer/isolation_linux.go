package main

/*
#include <linux/filter.h>
#include <linux/audit.h>
#if defined(__x86_64__)
#define NATIVE_ARCH AUDIT_ARCH_X86_64
#elif defined(__aarch64__)
#define NATIVE_ARCH AUDIT_ARCH_AARCH64
#else
#error Unsupported seccomp architecture
#endif
#include <linux/seccomp.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <errno.h>
#include <stddef.h>

// Allow only native runtime and file operations. In particular no sockets,
// io_uring, pidfd_getfd or exec. Apply to all Go threads, fail closed.
#define ALLOW(name) BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, SYS_##name, 0, 1), BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ALLOW)
static int restrict_process(void) {
 struct sock_filter rules[] = {
 BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, arch)),
 BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, NATIVE_ARCH, 1, 0),
 BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_KILL_PROCESS),
 BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, nr)),
 ALLOW(read), ALLOW(write), ALLOW(close), ALLOW(openat), ALLOW(mkdirat),
 ALLOW(newfstatat), ALLOW(fstat), ALLOW(readlinkat), ALLOW(fcntl),
 ALLOW(lseek), ALLOW(statx), ALLOW(epoll_ctl), ALLOW(epoll_create1),
 ALLOW(epoll_pwait), ALLOW(eventfd2), ALLOW(mmap), ALLOW(munmap),
 ALLOW(madvise), ALLOW(mprotect), ALLOW(brk), ALLOW(futex),
 ALLOW(sched_yield), ALLOW(sched_getaffinity), ALLOW(clock_gettime),
 ALLOW(nanosleep), ALLOW(clock_nanosleep), ALLOW(getpid), ALLOW(gettid),
 ALLOW(tgkill), ALLOW(rt_sigaction), ALLOW(rt_sigprocmask),
 ALLOW(rt_sigreturn), ALLOW(sigaltstack), ALLOW(clone), ALLOW(clone3),
 ALLOW(rseq), ALLOW(set_robust_list), ALLOW(getrandom),
 ALLOW(exit), ALLOW(exit_group),
 BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ERRNO|EPERM)
 };
 struct sock_fprog prog = {sizeof(rules)/sizeof(rules[0]),rules};
 if (prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0)) return -1;
 return syscall(SYS_seccomp,SECCOMP_SET_MODE_FILTER,SECCOMP_FILTER_FLAG_TSYNC,&prog);
}
*/
import "C"

import (
	"os"
	"runtime/debug"
	"syscall"
)

func isolate() bool {
	debug.SetMemoryLimit(128 << 20)
	limit := &syscall.Rlimit{Cur: 1536 << 20, Max: 1536 << 20}
	return syscall.Setrlimit(syscall.RLIMIT_AS, limit) == nil && C.restrict_process() == 0
}

func main() {
	if !isolate() {
		os.Exit(10)
	}
	if err := render("content", "rendered"); err != nil {
		switch err {
		case badData:
			os.Exit(11)
		case missing:
			os.Exit(12)
		case execution:
			os.Exit(13)
		default:
			os.Exit(14)
		}
	}
}
