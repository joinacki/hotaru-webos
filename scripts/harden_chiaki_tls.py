"""Hotaru-specific, exact-source-bound hardening of the copied libchiaki transport.

Never edit the upstream checkout. Refuse unexpected blobs instead of silently
skipping or fuzz-applying changes. Changes target the webOS OpenSSL backend.
"""
import hashlib
from pathlib import Path
import sys

BLOBS = {
    "lib/src/remote/holepunch.c": "d5104d14c2cc6defbc6f812a511d422aac9c2223",
    "lib/src/aia.c": "3fdfa3c5e05d7436ef8a69e73610f9d38c877432",
    "lib/src/aia_openssl.c": "d3b36f27888cbbb4039c55c3f232cf423790c530",
}

POLICY = r'''
/* Hotaru webOS: credential-bearing HTTPS/WSS and STUN-list HTTPS transfers
 * must never proceed after a security-policy option fails. */
static CURLcode hotaru_secure_perform(CURL *curl, bool websocket)
{
    const char *protocol = websocket ? "wss" : "https";
    if(curl_easy_setopt(curl, CURLOPT_PROTOCOLS_STR, protocol) != CURLE_OK ||
        curl_easy_setopt(curl, CURLOPT_REDIR_PROTOCOLS_STR, protocol) != CURLE_OK ||
        curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 0L) != CURLE_OK ||
        curl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 1L) != CURLE_OK ||
        curl_easy_setopt(curl, CURLOPT_SSL_VERIFYHOST, 2L) != CURLE_OK ||
        curl_easy_setopt(curl, CURLOPT_SSLVERSION, (long)CURL_SSLVERSION_TLSv1_2) != CURLE_OK ||
        curl_easy_setopt(curl, CURLOPT_SSL_OPTIONS, (long)CURLSSLOPT_NO_PARTIALCHAIN) != CURLE_OK ||
        curl_easy_setopt(curl, CURLOPT_VERBOSE, 0L) != CURLE_OK ||
        curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L) != CURLE_OK)
        return CURLE_FAILED_INIT;
    return curl_easy_perform(curl);
}
'''


def require(ok, message):
    if not ok:
        raise ValueError(message)


def replace_once(text, old, new):
    require(text.count(old) == 1, "unexpected source anchor: " + old[:80])
    return text.replace(old, new, 1)


def source_blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def holepunch(text):
    require(text.count("curl_easy_perform(curl)") == 12, "unexpected holepunch transfer inventory")
    text = text.replace("curl_easy_perform(curl)", "hotaru_secure_perform(curl, false)")
    text = replace_once(text, "    res = hotaru_secure_perform(curl, false);\n\n    if(res != CURLE_OK && res != CURLE_HTTP_RETURNED_ERROR && !aia_attempted",
                        "    res = hotaru_secure_perform(curl, true);\n\n    if(res != CURLE_OK && res != CURLE_HTTP_RETURNED_ERROR && !aia_attempted")
    # Insert after all includes, immediately before the existing callback declaration.
    marker = "static inline size_t curl_write_cb("
    index = text.index(marker)
    text = text[:index] + POLICY + "\n" + text[index:]
    text = replace_once(text, """    size_t realsize = size * nmemb;
    HttpResponseData* response_data = (HttpResponseData*) userdata;
    char* tmp = NULL;""", """    HttpResponseData* response_data = (HttpResponseData*) userdata;
    const size_t limit = 1024u * 1024u;
    if(!response_data || (size && nmemb > limit / size))
        return 0;
    size_t realsize = size * nmemb;
    if(response_data->size > limit || realsize > limit - response_data->size)
        return 0;
    char* tmp = NULL;""")
    text = replace_once(text, "        free(response_data->data);\n        // TODO: Use Chiaki logger!",
                        "        // The caller still owns response_data->data on allocation failure.\n        // TODO: Use Chiaki logger!")
    return text


def aia(text):
    text = replace_once(text, "\tchar *grown = (char *)realloc(aia_blob, aia_blob_size + pem_len + 2);",
                        """\tconst size_t limit = 1024u * 1024u;
\tif(aia_blob_size > limit || pem_len > limit - aia_blob_size || limit - aia_blob_size - pem_len < 2)
\t{
\t\tchiaki_mutex_unlock(&aia_blob_mutex);
\t\treturn false;
\t}
\tchar *grown = (char *)realloc(aia_blob, aia_blob_size + pem_len + 2);""")
    text = replace_once(text, """\tcurl_easy_setopt(curl, CURLOPT_URL, url);
\tcurl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, aia_download_write);
\tcurl_easy_setopt(curl, CURLOPT_WRITEDATA, &dl);
\tif(!chiaki_aia_configure_transfer(curl, control)) {
\t\tcurl_easy_cleanup(curl);
\t\treturn false;
\t}
\tcurl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 1L);
\tcurl_easy_setopt(curl, CURLOPT_MAXREDIRS, 3L);
\tcurl_easy_setopt(curl, CURLOPT_FAILONERROR, 1L);""", """\tif(curl_easy_setopt(curl, CURLOPT_URL, url) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, aia_download_write) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_WRITEDATA, &dl) != CURLE_OK ||
\t\t!chiaki_aia_configure_transfer(curl, control) ||
\t\tcurl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 1L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_MAXREDIRS, 3L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_FAILONERROR, 1L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 1L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_SSL_VERIFYHOST, 2L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_SSLVERSION, (long)CURL_SSLVERSION_TLSv1_2) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_SSL_OPTIONS, (long)CURLSSLOPT_NO_PARTIALCHAIN) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L) != CURLE_OK)
\t{
\t\tcurl_easy_cleanup(curl);
\t\treturn false;
\t}""")
    return text


def openssl(text):
    text = replace_once(text, '\tsnprintf(url, sizeof(url), "https://%s/", host);',
                        """\t/* Certificate-only probe must target a DNS hostname, never a URL.
\t * No credentials or application request may enter this connection. */
\tif(!*host || strspn(host, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-") != strlen(host))
\t\treturn false;
\tint n = snprintf(url, sizeof(url), "https://%s/", host);
\tif(n < 0 || (size_t)n >= sizeof(url))
\t\treturn false;""")
    text = replace_once(text, """\tcurl_easy_setopt(curl, CURLOPT_URL, url);
\tcurl_easy_setopt(curl, CURLOPT_CERTINFO, 1L);
\tcurl_easy_setopt(curl, CURLOPT_CONNECT_ONLY, 1L);
\tif(!chiaki_aia_configure_transfer(curl, control)) {
\t\tcurl_easy_cleanup(curl);
\t\treturn false;
\t}
\tcurl_easy_setopt(curl, CURLOPT_FORBID_REUSE, 1L);
\tcurl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 0L);
\tcurl_easy_setopt(curl, CURLOPT_SSL_VERIFYHOST, 0L);""", """\tif(curl_easy_setopt(curl, CURLOPT_URL, url) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_CERTINFO, 1L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_CONNECT_ONLY, 1L) != CURLE_OK ||
\t\t!chiaki_aia_configure_transfer(curl, control) ||
\t\tcurl_easy_setopt(curl, CURLOPT_PROTOCOLS_STR, "https") != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 0L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_FORBID_REUSE, 1L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_SSLVERSION, (long)CURL_SSLVERSION_TLSv1_2) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 0L) != CURLE_OK ||
\t\tcurl_easy_setopt(curl, CURLOPT_SSL_VERIFYHOST, 0L) != CURLE_OK)
\t{
\t\tcurl_easy_cleanup(curl);
\t\treturn false;
\t}""")
    return text


def apply(source, target):
    require(source.resolve() != target.resolve(), "refusing to modify upstream tree")
    transformations = (holepunch, aia, openssl)
    outputs = {}
    for (name, expected), transform in zip(BLOBS.items(), transformations):
        raw = (source / name).read_bytes()
        require(source_blob(raw) == expected, "unexpected upstream blob: " + name)
        outputs[name] = transform(raw.decode("utf-8")).encode("utf-8")
    for name, raw in outputs.items():
        dest = target / name
        require(not dest.is_symlink() and dest.is_file(), "unsafe copied source: " + name)
        if dest.read_bytes() != raw:
            dest.write_bytes(raw)
    print("CHIAKI_TLS_SOURCE_POLICY=PASS (12 transfers, AIA fetch and certificate-only peek)")


if __name__ == "__main__":
    apply(Path(sys.argv[1]), Path(sys.argv[2]))
