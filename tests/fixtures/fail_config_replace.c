#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

static unsigned int matches;
static int (*next_rename)(const char *, const char *);
static int (*next_renameat)(int, const char *, int, const char *);
static pthread_once_t once = PTHREAD_ONCE_INIT;

static void initialize(void) {
    next_rename = dlsym(RTLD_NEXT, "rename");
    next_renameat = dlsym(RTLD_NEXT, "renameat");
}

static int reject_once(const char *target) {
    const char *wanted = getenv("ULTRAKB_TEST_REPLACE_TARGET");
    if (!wanted || !target || strcmp(wanted, target)) return 0;
    unsigned int occurrence = __atomic_add_fetch(&matches, 1, __ATOMIC_SEQ_CST);
    const char *log = getenv("ULTRAKB_TEST_REPLACE_LOG");
    if (log) {
        int fd = (int)syscall(SYS_openat, AT_FDCWD, log,
                             O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
        if (fd >= 0) {
            char line[160];
            int bytes = snprintf(line, sizeof(line),
                "{\"pid\":%ld,\"occurrence\":%u,\"injected_errno\":%d}\n",
                (long)getpid(), occurrence, occurrence == 1 ? EIO : 0);
            if (bytes > 0 && bytes < (int)sizeof(line))
                (void)syscall(SYS_write, fd, line, (size_t)bytes);
            (void)syscall(SYS_close, fd);
        }
    }
    if (occurrence == 1) { errno = EIO; return 1; }
    return 0;
}

int rename(const char *source, const char *target) {
    (void)pthread_once(&once, initialize);
    if (reject_once(target)) return -1;
    if (!next_rename) { errno = ENOSYS; return -1; }
    return next_rename(source, target);
}

int renameat(int source_fd, const char *source, int target_fd, const char *target) {
    (void)pthread_once(&once, initialize);
    if (reject_once(target)) return -1;
    if (!next_renameat) { errno = ENOSYS; return -1; }
    return next_renameat(source_fd, source, target_fd, target);
}
