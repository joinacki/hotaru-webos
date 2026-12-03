/* Conservative diagnostic suppression. No raw payloads or known credential fields.
 * This is defense in depth, not a guarantee of detecting arbitrary encoded secrets. */
#ifndef HOTARU_LOG_PRIVACY_H
#define HOTARU_LOG_PRIVACY_H

#include <ctype.h>
#include <stdbool.h>
#include <string.h>

static inline bool log_contains_folded(const char *s, const char *needle) {
    for (; *s; s++) {
        size_t i = 0;
        while (needle[i] && s[i] && tolower((unsigned char)s[i]) == tolower((unsigned char)needle[i])) i++;
        if (!needle[i]) return true;
    }
    return false;
}

static inline bool log_sensitive(const char *s) {
    const char *markers[] = {
        "access_token",   "refresh_token", "client_secret", "authorization:",   "bearer ",       "basic ",
        "code=",          "password=",      "rp_regist_key", "rp_key",           "request body:", "response body:",
        "customdata1",    "customdata2",   "session_id=",   "cookie:",          "set-cookie:",   "/oauth/token/",
        "received json:", "sending json:", "json was:",     "registration key", "account token",
    };
    if (!s || strchr(s, '\n') || strchr(s, '\r')) return true;
    for (size_t i = 0; i < sizeof(markers) / sizeof(markers[0]); i++)
        if (log_contains_folded(s, markers[i])) return true;
    return false;
}

static inline bool log_protocol_dump(const char *s) {
    if (!s) return true;
    while (*s == ' ' || *s == '\t') s++;
    if (*s == '{' || *s == '[' || log_contains_folded(s, "offset 0  1  2")) return true;
    /* libchiaki hexdump rows: hex offset followed by two-digit byte groups. */
    const char *p = s;
    while (isxdigit((unsigned char)*p)) p++;
    if (p == s || *p != ' ') return false;
    while (*p == ' ') p++;
    return p[0] && p[1] && isxdigit((unsigned char)p[0]) && isxdigit((unsigned char)p[1]) &&
           (p[2] == ' ' || p[2] == '\0');
}

#endif
