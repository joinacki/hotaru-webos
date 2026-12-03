/* psn_http.h - fail-closed policy for the application's own PSN HTTPS requests.
 * The pinned libchiaki transport has its own TLS handling; not covered here. */
#ifndef HOTARU_PSN_HTTP_H
#define HOTARU_PSN_HTTP_H

#include <curl/curl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define PSN_HTTP_MAX_RESPONSE (64u * 1024u)

struct http_buf {
    char *data;
    size_t len;
};

static inline void psn_wipe(void *ptr, size_t n) {
    volatile unsigned char *p = ptr;
    while (n--) *p++ = 0;
}

static inline size_t http_write_cb(char *ptr, size_t size, size_t nmemb, void *user) {
    struct http_buf *b = user;
    if (!b || (size && nmemb > SIZE_MAX / size)) return 0;
    size_t n = size * nmemb;
    if (!n || b->len > PSN_HTTP_MAX_RESPONSE || n > PSN_HTTP_MAX_RESPONSE - b->len) return 0;
    char *p = realloc(b->data, b->len + n + 1);
    if (!p) return 0;
    b->data = p;
    memcpy(b->data + b->len, ptr, n);
    b->len += n;
    b->data[b->len] = '\0';
    return n;
}

static inline void http_buf_free(struct http_buf *b) {
    if (b->data) psn_wipe(b->data, b->len + 1);
    free(b->data);
    b->data = NULL;
    b->len = 0;
}

static inline bool psn_http_configure(CURL *h, const char *url, struct http_buf *out) {
    if (!h || !url || !out) return false;
    /* Never perform a transfer after any policy option has failed. No redirect
     * is needed for either PSN endpoint; never forward credentials elsewhere. */
    return curl_easy_setopt(h, CURLOPT_URL, url) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_PROTOCOLS_STR, "https") == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_REDIR_PROTOCOLS_STR, "https") == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_FOLLOWLOCATION, 0L) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_SSL_VERIFYPEER, 1L) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_SSL_VERIFYHOST, 2L) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_SSLVERSION, (long)CURL_SSLVERSION_TLSv1_2) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_SSL_OPTIONS, (long)CURLSSLOPT_NO_PARTIALCHAIN) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_VERBOSE, 0L) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_NOSIGNAL, 1L) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_CONNECTTIMEOUT, 10L) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_TIMEOUT, 30L) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_WRITEFUNCTION, http_write_cb) == CURLE_OK &&
           curl_easy_setopt(h, CURLOPT_WRITEDATA, out) == CURLE_OK;
}

#endif
