/* net/avatar.h - the PSN accounts' avatar pictures, fetched and kept.
 *
 * avatar_fetch() asks PSN for an account's profile with its access token on a worker thread,
 * downloads the avatar it names and keeps it next to hotaru.conf (avatar_path(): avatar-<account
 * id>.png), so later starts show it without the network. avatar_poll() tells the main thread a new
 * one arrived. Each arrival and each avatar_forget() moves avatar_generation() on: the UI decodes
 * the kept files (ui/art.h) and reloads them when it changes. Without libcurl (the simulator, the
 * host tests) nothing is fetched: avatar_fetch() hands the kept file over again. A picture that
 * arrives for an account signed out meanwhile is dropped with its file. */
#ifndef HOTARU_NET_AVATAR_H
#define HOTARU_NET_AVATAR_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define AVATAR_FILE_MAX (2 * 1024 * 1024) /* the largest picture kept, in bytes */

void avatar_fetch(const uint8_t account_id[8], const char *access_token); /* main thread */
bool avatar_poll(void);                                                   /* main thread: true once per new picture */
void avatar_forget(const uint8_t account_id[8]);                          /* signed out: delete the kept file */
void avatar_path(const uint8_t account_id[8], char *out, size_t cap);     /* where the account's picture is kept */
unsigned avatar_generation(void); /* main thread: moves on with each arrival and forget */

#endif
