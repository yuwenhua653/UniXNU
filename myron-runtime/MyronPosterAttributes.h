// SPDX-License-Identifier: MIT
// Bounded observations of the attributes native PosterBoard requested.
enum { PosterRoles = 3, PosterStoreRoot = PosterRoles + 4, PosterReplySlots = PosterStoreRoot + 1 };
static struct {
 unsigned state, version, error, returned, value;
} poster_attrs[PosterRoles][2];
static unsigned poster_complete;

// Version 59 checks directories only. For each of 59, 60, 61 reserve
// four bits for the directory, Extensions, GalleryCache and the main DB.
// Keep both outcomes across retries. A later successful probe must not
// erase an earlier failed one. No paths or row values are recorded.
enum { PosterReadable, PosterNoRead, PosterNoAccessAttr, PosterNoClassAttr,
       PosterClassD, PosterOtherClass, PosterFdD, PosterFdOther, PosterMaskCount };
static unsigned poster_masks[PosterMaskCount];

static void poster_seen(unsigned field, unsigned version, unsigned role) {
 if (version < 59 || version > 61 || role > PosterRoles ||
     (version == 59 && role == PosterRoles)) return;
 unsigned shift = (version - 59) * 4 + role;
 __atomic_fetch_or(&poster_masks[field], 1u << shift, __ATOMIC_RELAXED);
}

unsigned myron_poster_attrs_pending(unsigned wanted) {
 unsigned done = __atomic_load_n(&poster_complete, __ATOMIC_RELAXED);
 unsigned mask = wanted | (wanted << 2) | (wanted << 4);
 return (mask & ~done) != 0;
}

static const char *poster_after(const char *p, const char *prefix) {
 while (*prefix && *prefix == *p) { ++p; ++prefix; }
 return *prefix ? NULL : p;
}

static const char *poster_store_tail(const char *path, unsigned *version) {
 const char *p = poster_after(path, "/private/var/");
 if (!p) p = poster_after(path, "/var/");
 if (!p || !(p = poster_after(p, "mobile/Containers/Data/Application/"))) return NULL;
 for (unsigned i = 0; i < 36; ++i) {
  char c = *p++;
  if (i == 8 || i == 13 || i == 18 || i == 23) {
   if (c != '-') return NULL;
  } else if (!((c >= '0' && c <= '9') || (c >= 'A' && c <= 'F') ||
               (c >= 'a' && c <= 'f'))) return NULL;
 }
 p = poster_after(p, "/Library/Application Support/PRBPosterExtensionDataStore");
 if (!p) return NULL;
 // This directory is the base URL shared by migration versions. Keep
 // version zero reserved for its exact path, never a numeric child.
 if (!*p) { *version = 0; return p; }
 if (*p++ != '/' || *p < '1' || *p > '9') return NULL;
 unsigned v = 0;
 do {
  unsigned digit = (unsigned)(*p++ - '0');
  if (v > (0xffffffffu - digit) / 10) return NULL;
  v = v * 10 + digit;
 } while (*p >= '0' && *p <= '9');
 *version = v;
 return p;
}

static int poster_numbered_role(const char *p, unsigned version) {
 if (!p || !version) return -1;
 if (!*p) return 0;
 const char *tail = poster_after(p, "/Extensions");
 if (tail && !*tail) return 1;
 tail = poster_after(p, "/GalleryCache");
 if (tail && !*tail) return 2;
 return -1;
}

static int poster_role(const char *path, unsigned *version) {
 const char *p = poster_store_tail(path, version);
 return p ? poster_numbered_role(p, *version) : -1;
}

// A zero slot never matches. Only metadata for the first complete reply per role
// is published, independently of the first native observation (possibly an error).
static struct {
 unsigned state, version, native_class, effective_class, cprotect, readonly, opt_in;
} poster_store_reply[PosterReplySlots];
static unsigned poster_fcntl_replies[PosterReplySlots];

unsigned myron_poster_store_slot(const char *path, unsigned *version, unsigned regular) {
 const char *p = poster_store_tail(path, version);
 if (!p) return 0;
 if (!*version) return regular ? 0 : PosterStoreRoot + 1;
 if (!regular) return (unsigned)(poster_numbered_role(p, *version) + 1);
 // Only the four SQLite members directly under the numbered store. Keep
 // unrelated files, extension assets and all directory discovery unchanged.
 if (!(p = poster_after(p, "/PBFPosterExtensionDataStoreSQLiteDatabase.sqlite3"))) return 0;
 if (!*p) return PosterRoles + 1;
 if (!strcmp(p, "-wal")) return PosterRoles + 2;
 if (!strcmp(p, "-shm")) return PosterRoles + 3;
 if (!strcmp(p, "-journal")) return PosterRoles + 4;
 return 0;
}

void myron_poster_store_reply(unsigned slot, unsigned version, unsigned native_class,
                                  unsigned effective_class, unsigned cprotect,
                                  unsigned readonly, unsigned opt_in, unsigned via_fd) {
 if (!slot || slot > PosterReplySlots) return;
 unsigned index = slot - 1, expected = 0;
 unsigned field = via_fd ? (effective_class == 4 ? PosterFdD : PosterFdOther) :
                           (effective_class == 4 ? PosterClassD : PosterOtherClass);
 poster_seen(field, version, index);
 if (via_fd) __atomic_fetch_add(&poster_fcntl_replies[index], 1, __ATOMIC_RELAXED);
 if (!__atomic_compare_exchange_n(&poster_store_reply[index].state, &expected, 1, 0,
                                  __ATOMIC_RELAXED, __ATOMIC_RELAXED)) return;
 poster_store_reply[index].version = version;
 poster_store_reply[index].native_class = native_class;
 poster_store_reply[index].effective_class = effective_class;
 poster_store_reply[index].cprotect = cprotect;
 poster_store_reply[index].readonly = readonly;
 poster_store_reply[index].opt_in = opt_in;
 __atomic_store_n(&poster_store_reply[index].state, 2, __ATOMIC_RELEASE);
}

void myron_poster_attrs_record(const char *path, unsigned wanted, unsigned returned,
                               unsigned protection, unsigned access, unsigned error) {
 unsigned version;
 int role = poster_role(path, &version);
 if (role < 0) return;
 if (wanted & 2u) {
  unsigned field = error || !(returned & 2u) ? PosterNoAccessAttr :
                   ((access & 4u) ? PosterReadable : PosterNoRead);
  poster_seen(field, version, (unsigned)role);
 }
 if ((wanted & 1u) && (error || !(returned & 1u)))
  poster_seen(PosterNoClassAttr, version, (unsigned)role);
 if (!myron_poster_attrs_pending(wanted)) return;
 for (unsigned k = 0; k < 2; ++k) {
  unsigned bit = 1u << k, expected = 0;
  if (!(wanted & bit) || !__atomic_compare_exchange_n(&poster_attrs[role][k].state,
      &expected, 1, 0, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) continue;
  poster_attrs[role][k].version = version;
  poster_attrs[role][k].error = error;
  poster_attrs[role][k].returned = !!(returned & bit);
  poster_attrs[role][k].value = k == 0 ? protection : access;
  __atomic_store_n(&poster_attrs[role][k].state, 2, __ATOMIC_RELEASE);
  __atomic_fetch_or(&poster_complete, bit << (2 * role), __ATOMIC_RELAXED);
 }
}

static void myron_log_poster_attrs(char *out, size_t cap, size_t *at) {
 static const char *const roles[] = {"version", "Extensions", "GalleryCache", "db", "wal", "shm", "journal", "store_root"};
 for (unsigned r = 0; r < PosterRoles; ++r) for (unsigned k = 0; k < 2; ++k) {
  if (__atomic_load_n(&poster_attrs[r][k].state, __ATOMIC_ACQUIRE) != 2) continue;
  log_text(out,cap,at,"[PosterBoard directory "); log_text(out,cap,at,roles[r]);
  log_text(out,cap,at,k == 0 ? " protection]\n" : " useraccess]\n");
  log_number(out,cap,at,"store_version=",poster_attrs[r][k].version);
  log_number(out,cap,at,"getattr_errno=",poster_attrs[r][k].error);
  log_number(out,cap,at,"attribute_returned=",poster_attrs[r][k].returned);
  if (poster_attrs[r][k].returned)
   log_number(out,cap,at,k == 0 ? "protection_class=" : "access_rwx=",poster_attrs[r][k].value);
 }
 for (unsigned r = 0; r < PosterReplySlots; ++r) {
  if (__atomic_load_n(&poster_store_reply[r].state, __ATOMIC_ACQUIRE) != 2) continue;
  unsigned directory = r < PosterRoles || r == PosterStoreRoot;
  log_text(out,cap,at,directory ? "[PosterBoard directory " : "[PosterBoard sqlite ");
  log_text(out,cap,at,roles[r]);
  log_text(out,cap,at," reply]\n");
  log_number(out,cap,at,"store_version=",poster_store_reply[r].version);
  log_number(out,cap,at,"native_class=",poster_store_reply[r].native_class);
  log_number(out,cap,at,"effective_class=",poster_store_reply[r].effective_class);
  log_number(out,cap,at,"mnt_cprotect=",poster_store_reply[r].cprotect);
  log_number(out,cap,at,"mnt_readonly=",poster_store_reply[r].readonly);
  log_number(out,cap,at,"dir_class_opt_in=",poster_store_reply[r].opt_in);
  unsigned count = __atomic_load_n(&poster_fcntl_replies[r], __ATOMIC_RELAXED);
  if (count) log_number(out,cap,at,directory ? "fcntl_dir_reads=" : "fcntl_file_reads=",count);
 }
 static const char *const fields[PosterMaskCount] = {
  "poster_readable=", "poster_no_read=", "poster_access_missing=", "poster_class_missing=",
  "poster_attr_d=", "poster_attr_other=", "poster_fd_d=", "poster_fd_other="
 };
 for (unsigned i = 0; i < PosterMaskCount; ++i) {
  unsigned mask = __atomic_load_n(&poster_masks[i], __ATOMIC_RELAXED);
  if (mask) log_number(out,cap,at,fields[i],mask);
 }
}
