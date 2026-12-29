typedef __SIZE_TYPE__ size_t;
typedef __PTRDIFF_TYPE__ ptrdiff_t;
typedef __PTRDIFF_TYPE__ ssize_t;
struct timespec { long tv_sec; long tv_nsec; };
ssize_t read(int fd, void *buf, size_t n);
ssize_t write(int fd, const void *buf, size_t n);
int nanosleep(const struct timespec *request, struct timespec *remaining);
ptrdiff_t distance(const char *begin, const char *end);
