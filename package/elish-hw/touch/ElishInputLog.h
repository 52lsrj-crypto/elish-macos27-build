// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef ELISH_INPUT_LOG_H
#define ELISH_INPUT_LOG_H

#include <stdarg.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif
int printf(const char *, ...);
int vsnprintf(char *, size_t, const char *, va_list);
#ifdef __cplusplus
}
#endif

static inline void elish_input_log(const char *format, ...) __attribute__((format(printf, 1, 2)));
static inline void elish_input_log(const char *format, ...)
{
    char message[256];
    va_list args;
    va_start(args, format);
    int length = vsnprintf(message, sizeof(message), format, args);
    va_end(args);
    if (length > 0)
        printf("%s", message);
}

#endif
