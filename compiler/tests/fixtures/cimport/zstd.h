typedef struct ZSTD_CCtx_s ZSTD_CCtx;
typedef struct ZSTD_DCtx_s ZSTD_DCtx;
typedef __SIZE_TYPE__ size_t;
#define ZSTD_VERSION_MAJOR 1
#define ZSTD_VERSION_MINOR 5
#define ZSTD_VERSION_NUMBER (ZSTD_VERSION_MAJOR * 10000 + ZSTD_VERSION_MINOR * 100)
ZSTD_CCtx *ZSTD_createCCtx(void);
ZSTD_DCtx *ZSTD_createDCtx(void);
size_t ZSTD_compress(void *dst, size_t max, const void *src, size_t size, int level);
size_t ZSTD_decompress(void *dst, size_t max, const void *src, size_t size);
static inline int helper(void) { return ZSTD_VERSION_MAJOR; }
