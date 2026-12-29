#include "left/common.h"
#include "right/common.h"
#include <feature.h>
#if ENABLED == 2
int draw(Frame *frame);
#else
int clear(void);
#endif
#define API_VALUE (FEATURE_VALUE + BASE_VALUE)
