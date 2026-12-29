#include "point.h"
typedef struct Handle Handle;
typedef struct Frame {
    struct Point origin;
    Handle *handle;
} Frame;
#define BASE_VALUE 4
int left_api(Frame *frame);
