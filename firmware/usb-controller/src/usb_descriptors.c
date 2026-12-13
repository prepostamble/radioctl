#include <USBconstant.h>

/* Reuse the core's CDC descriptors and replace its product string. */
#define ProductDescriptor static DefaultProductDescriptor
#include <USBconstant.c>
#undef ProductDescriptor

__code uint16_t ProductDescriptor[15] = {
    sizeof(ProductDescriptor) | (DTYPE_String << 8),
    'U', 'S', 'B', ' ', 'C', 'o', 'n', 't', 'r', 'o', 'l', 'l', 'e', 'r',
};
